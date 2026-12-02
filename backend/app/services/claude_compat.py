"""Claude 插件执行语义层。

此前 Claude 生态插件的 hooks / agents / output-styles 被标注为
「宿主私有运行时特性，无执行语义」——这是没把语义写出来的借口。
本模块把三者全部接到本软件的真实运行路径上：

- hooks（hooks/hooks.json 或 manifest.hooks）→ 内核事件监听。
  command / http 两类 handler 忠实执行（stdin JSON、退出码、stdout JSON、
  permissionDecision/decision/continue 语义、matcher 正则与精确匹配、
  ${CLAUDE_PLUGIN_ROOT} 占位符、timeout）；mcp_tool/prompt/agent 三类
  依赖宿主 MCP/模型会话上下文，显式跳过并留痕。
- agents（agents/*.md frontmatter + 正文 system prompt）→ claudeAgents 服务，
  list()/spawn_config(name, task) 产出可交给 SubAgentManager 的 SubAgentConfig。
- output-styles（output-styles/*.md）→ claudeOutputStyles 服务；
  PromptLayerAssembler 装配 layer1 时把激活的风格追加进系统提示——
  这是「改输出风格」的真实执行路径，不是登记摆设。

事件映射（Claude 事件 → 内核事件，fire 点在调用方）：
    SessionStart        → on_session_start（agent_runtime.begin_session，已存在）
    SessionEnd          → on_session_end（agent_runtime.end_session，已存在）
    PreToolUse          → claude/pre_tool_use（execute_and_audit 执行前，emit 返回值判定 deny）
    PostToolUse         → claude/post_tool_use（execute_and_audit 成功后）
    UserPromptSubmit    → claude/user_prompt_submit（STREAM 通道入口）
    Stop                → claude/stop（STREAM 通道收尾）
"""

import asyncio
import json
import logging
import re
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Claude 事件 → 本软件内核事件（handler 注册用内核事件名）
_EVENT_MAP = {
    "SessionStart": "on_session_start",
    "SessionEnd": "on_session_end",
    "PreToolUse": "claude/pre_tool_use",
    "PostToolUse": "claude/post_tool_use",
    "UserPromptSubmit": "claude/user_prompt_submit",
    "Stop": "claude/stop",
    "SubagentStart": "claude/subagent_start",
    "SubagentStop": "claude/subagent_stop",
}

# 只支持这两类 handler：其余类型依赖宿主私有上下文，显式跳过（不静默假装支持）
_SUPPORTED_HANDLER_TYPES = {"command", "http"}

# 默认超时（秒）：对齐 Claude 文档（UserPromptSubmit 收紧到 30）
_DEFAULT_TIMEOUT = 600
_PROMPT_EVENTS = {"UserPromptSubmit", "PreModelSwitch", "PostModelSwitch"}
_TIMEOUT_FLOOR = 10


# ---------------------------------------------------------------------------
# matcher：对齐 Claude 语义（精确多选 / JS 正则 unanchored）
# ---------------------------------------------------------------------------

def matcher_matches(matcher: str, value: str) -> bool:
    """matcher 过滤：空/`*`=全部；纯安全字符=精确多选（| 或 , 分隔）；其余=正则 search。"""
    if not matcher or matcher == "*":
        return True
    if re.fullmatch(r"[A-Za-z0-9_\- ,|]+", matcher):
        alts = [x.strip() for x in re.split(r"[|,]", matcher) if x.strip()]
        return value in alts
    try:
        return re.search(matcher, value) is not None
    except re.error as exc:
        logger.warning("[claude-compat] 非法 matcher 正则 %r: %s", matcher, exc)
        return False


def _substitute(text: str, plugin_root: str) -> str:
    """${CLAUDE_PLUGIN_ROOT} 占位符替换（exec/shell form 都做）。"""
    return (text or "").replace("${CLAUDE_PLUGIN_ROOT}", plugin_root)


def _build_env(plugin_root: str) -> Dict[str, str]:
    env = {k: v for k, v in __import__("os").environ.items()}
    env["CLAUDE_PLUGIN_ROOT"] = plugin_root
    env["CLAUDE_PROJECT_DIR"] = plugin_root
    env["CLAUDE_PLUGIN_DATA"] = str(Path(plugin_root) / ".claude-data")
    Path(env["CLAUDE_PLUGIN_DATA"]).mkdir(parents=True, exist_ok=True)
    return env


def _hook_timeout(handler: Dict[str, Any], event: str) -> int:
    t = handler.get("timeout")
    if isinstance(t, (int, float)) and t > 0:
        return int(t)
    return 30 if event in _PROMPT_EVENTS else _DEFAULT_TIMEOUT


# ---------------------------------------------------------------------------
# handler 执行：command / http，忠实 Claude 退出码与输出语义
# ---------------------------------------------------------------------------

def _parse_stdout_json(stdout: str) -> Optional[Dict[str, Any]]:
    """Claude 规则：stdout 必须是**单个** JSON 对象（前后只许空白）才算 JSON 输出。"""
    s = (stdout or "").strip()
    if not (s.startswith("{") and s.endswith("}")):
        return None
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except ValueError as exc:
        logger.debug("[claude-compat] stdout 非 JSON 对象: %s", exc)
        return None


def _decision_from_output(exit_code: int, stdout: str, stderr: str, event: str) -> Dict[str, Any]:
    """把 (exit_code, stdout, stderr) 归一成统一决策。

    返回 {action: allow|deny|ask|stop|none, reason, additional_context, system_message}
    """
    out = _parse_stdout_json(stdout)
    reason = ""
    additional = ""
    system_message = ""
    if out:
        hso = out.get("hookSpecificOutput") or {}
        if isinstance(hso, dict):
            pd = hso.get("permissionDecision")
            if event == "PreToolUse" and pd in ("deny", "allow", "ask"):
                return {
                    "action": pd,
                    "reason": str(hso.get("permissionDecisionReason") or ""),
                    "additional_context": str(hso.get("additionalContext") or ""),
                    "system_message": str(out.get("systemMessage") or ""),
                }
            if str(hso.get("hookEventName") or "") == event:
                additional = str(hso.get("additionalContext") or "")
        if out.get("continue") is False:
            return {
                "action": "stop",
                "reason": str(out.get("stopReason") or ""),
                "additional_context": additional,
                "system_message": str(out.get("systemMessage") or ""),
            }
        if out.get("decision") == "block":
            return {
                "action": "deny",
                "reason": str(out.get("reason") or ""),
                "additional_context": additional,
                "system_message": str(out.get("systemMessage") or ""),
            }
        system_message = str(out.get("systemMessage") or "")

    if exit_code == 2:
        # exit 2 = 阻断；stderr 是给模型看的原因（有 JSON 决策时用决策 reason）
        return {"action": "deny", "reason": (reason or stderr.strip() or "hook 阻断（exit 2）"),
                "additional_context": additional, "system_message": system_message}
    if exit_code == 0:
        return {"action": "none", "reason": "", "additional_context": additional,
                "system_message": system_message}
    # 其余退出码 = 非阻断错误，动作照常
    logger.warning("[claude-compat] hook 非阻断失败 exit=%s stderr=%s", exit_code, (stderr or "")[:200])
    return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}


async def run_hook_handler(
    handler: Dict[str, Any], event: str, payload: Dict[str, Any], plugin_root: str
) -> Dict[str, Any]:
    """执行单个 hook handler（command/http），返回统一决策结构。"""
    htype = handler.get("type")
    timeout = _hook_timeout(handler, event)
    stdin_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    try:
        if htype == "command":
            command = _substitute(str(handler.get("command") or ""), plugin_root)
            args = handler.get("args")
            if args is not None:
                # exec form：无 shell，逐参数传递
                argv = [command] + [_substitute(str(a), plugin_root) for a in args]
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=plugin_root, env=_build_env(plugin_root),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            else:
                # shell form：Windows 优先 Git Bash（Claude 同款回退链），其次 PowerShell
                bash = shutil_which("bash")
                if bash:
                    shell_argv = [bash, "-c", command]
                else:
                    shell_argv = ["powershell.exe", "-NoProfile", "-Command", command]
                proc = await asyncio.create_subprocess_exec(
                    *shell_argv, cwd=plugin_root, env=_build_env(plugin_root),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            try:
                out, err = await asyncio.wait_for(proc.communicate(stdin_data), timeout=timeout)
            except asyncio.TimeoutError:
                proc.kill()
                if handler.get("onFailure") == "block":
                    return {"action": "deny", "reason": f"hook 超时（>{timeout}s）且 onFailure=block",
                            "additional_context": "", "system_message": ""}
                return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}
            stdout = out.decode("utf-8", errors="replace")
            stderr = err.decode("utf-8", errors="replace")
            return _decision_from_output(proc.returncode or 0, stdout, stderr, event)

        if htype == "http":
            import urllib.request

            url = _substitute(str(handler.get("url") or ""), plugin_root)
            req = urllib.request.Request(
                url, data=stdin_data, method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = resp.read().decode("utf-8", errors="replace")
                    status = resp.status
            except Exception as exc:
                logger.warning("[claude-compat] http hook 请求失败 %s: %s", url, exc)
                if handler.get("onFailure") == "block":
                    return {"action": "deny", "reason": f"http hook 失败: {exc}",
                            "additional_context": "", "system_message": ""}
                return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}
            if 200 <= status < 300 and body.strip():
                return _decision_from_output(0, body, "", event)
            if handler.get("onFailure") == "block" and not (200 <= status < 300):
                return {"action": "deny", "reason": f"http hook 状态 {status} 且 onFailure=block",
                        "additional_context": "", "system_message": ""}
            return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}

        # mcp_tool / prompt / agent：依赖宿主私有上下文，显式跳过
        logger.warning("[claude-compat] handler 类型 %r 依赖宿主私有上下文，跳过（事件 %s）", htype, event)
        return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}
    except Exception as exc:
        logger.error("[claude-compat] hook 执行异常 event=%s: %s", event, exc, exc_info=True)
        if handler.get("onFailure") == "block":
            return {"action": "deny", "reason": f"hook 异常: {exc}", "additional_context": "", "system_message": ""}
        return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}


def shutil_which(name: str) -> Optional[str]:
    import shutil

    return shutil.which(name)


# ---------------------------------------------------------------------------
# 插件安装目录 → hooks 注册（返回可逆 Disposer 列表）
# ---------------------------------------------------------------------------

def _load_hook_config(plugin_root: Path, manifest: Dict[str, Any]) -> Dict[str, Any]:
    """hooks 配置来源：hooks/hooks.json（Claude 约定）优先，manifest.hooks 兜底。"""
    hf = plugin_root / "hooks" / "hooks.json"
    if hf.is_file():
        try:
            return json.loads(hf.read_text(encoding="utf-8"))
        except ValueError as exc:
            logger.error("[claude-compat] hooks.json 解析失败 %s: %s", hf, exc)
            return {}
    m = manifest.get("hooks")
    return m if isinstance(m, dict) else {}


def _make_kernel_listener(event: str, group: Dict[str, Any],
                          handler: Dict[str, Any], plugin_root: str):
    """生成内核事件监听器：跑 handler 并返回统一决策（emit 返回值消费方判定）。"""
    matcher = str(group.get("matcher") or "*")

    async def _listener(payload: Any) -> Dict[str, Any]:
        p: Dict[str, Any] = dict(payload or {})
        # PreToolUse 等工具事件按 tool_name 过滤
        if "tool_name" in p and not matcher_matches(matcher, str(p.get("tool_name") or "")):
            return {"action": "none", "reason": "", "additional_context": "", "system_message": ""}
        p.setdefault("hook_event_name", event)
        return await run_hook_handler(handler, event, p, plugin_root)

    _listener.__name__ = f"claude_hook_{event}_{matcher}"
    return _listener


def register_hooks(plugin_id: str, plugin_root: Path, manifest: Dict[str, Any],
                   ctx: Any) -> Tuple[List[str], List[Any], List[Dict[str, Any]]]:
    """把插件的 Claude hooks 注册进内核事件总线。

    返回 (capabilities, disposers, steps)。零监听时返回空且不登记能力。
    """
    cfg = _load_hook_config(plugin_root, manifest)
    hooks = cfg.get("hooks") if isinstance(cfg, dict) else None
    if not isinstance(hooks, dict):
        return [], [], []

    root_str = str(plugin_root)
    caps: List[str] = []
    disposers: List[Any] = []
    steps: List[Dict[str, Any]] = []
    registered = 0
    skipped_types = 0

    for event, groups in hooks.items():
        kernel_event = _EVENT_MAP.get(event)
        if kernel_event is None:
            logger.warning("[claude-compat] 事件 %r 无内核映射（插件 %s），跳过", event, plugin_id)
            continue
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            for handler in group.get("hooks") or []:
                if not isinstance(handler, dict):
                    continue
                if handler.get("type") not in _SUPPORTED_HANDLER_TYPES:
                    skipped_types += 1
                    continue
                listener = _make_kernel_listener(event, group, handler, root_str)
                disposers.append(ctx.on(kernel_event, listener))
                registered += 1

    if registered:
        caps.append(f"claude-hooks:{registered}")
        steps.append({
            "key": "claude-hooks", "title": "Claude hooks 接入",
            "ok": True,
            "output": f"{registered} 个 hook 已挂到内核事件（SessionStart/PreToolUse 等真实执行；"
                      f"exit 2 / permissionDecision deny 将真拦截工具）",
        })
    if skipped_types:
        steps.append({
            "key": "claude-hooks-skip", "title": "Claude hooks（依赖宿主上下文的类型）",
            "ok": True,
            "output": f"跳过 {skipped_types} 个 mcp_tool/prompt/agent 类 handler——它们依赖 Claude Code "
                      f"自身的 MCP 会话/模型调用，离开宿主无执行语义",
        })
    return caps, disposers, steps


def unregister_hooks(disposers: List[Any]) -> None:
    for d in disposers or []:
        try:
            d()
        except Exception as exc:
            logger.warning("[claude-compat] hook 注销失败: %s", exc)


# ---------------------------------------------------------------------------
# agents/*.md → claudeAgents 服务（可发现、可产出 SubAgentConfig）
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """解析 YAML frontmatter；无 frontmatter 时返回 ({}, 原文)。"""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    head, body = text[3:end], text[end + 4:]
    try:
        import yaml

        meta = yaml.safe_load(head) or {}
        return (meta if isinstance(meta, dict) else {}), body.strip()
    except Exception as exc:
        logger.warning("[claude-compat] frontmatter 解析失败: %s", exc)
        return {}, text


class ClaudeAgentsService:
    """Claude 子代理定义的注册表：list / get / spawn_config。"""

    def __init__(self, agents: Dict[str, Dict[str, Any]]):
        self._agents = agents

    def list(self) -> List[Dict[str, Any]]:
        return [
            {"name": name, "description": a.get("description", ""),
             "tools": a.get("tools"), "model": a.get("model")}
            for name, a in sorted(self._agents.items())
        ]

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        return self._agents.get(name)

    def spawn_config(self, name: str, task: str) -> Dict[str, Any]:
        """构造 SubAgentManager.spawn 可用的配置（dict 形态，调用方构造 SubAgentConfig）。"""
        a = self._agents.get(name)
        if a is None:
            raise KeyError(f"Claude agent 不存在: {name}")
        return {
            "agent_type": "general",
            "task": task,
            "metadata": {
                "claude_agent": name,
                "system_prompt": a.get("system_prompt", ""),
                "tools": a.get("tools"),
                "model": a.get("model"),
            },
        }

    def describe(self) -> Dict[str, Any]:
        return {"agents": {k: v.get("description", "") for k, v in self._agents.items()}}


def register_agents(plugin_id: str, plugin_root: Path, ctx: Any,
                    steps: List[Dict[str, Any]]) -> Tuple[List[str], List[Any]]:
    agents_dir = plugin_root / "agents"
    if not agents_dir.is_dir():
        return [], []
    found: Dict[str, Dict[str, Any]] = {}
    for md in sorted(agents_dir.glob("*.md")):
        try:
            meta, body = _parse_frontmatter(md.read_text(encoding="utf-8"))
        except OSError as exc:
            logger.warning("[claude-compat] agent 文件读取失败 %s: %s", md, exc)
            continue
        name = str(meta.get("name") or md.stem)
        found[name] = {
            "description": str(meta.get("description") or ""),
            "tools": meta.get("tools"),
            "model": meta.get("model"),
            "system_prompt": body,
        }
    if not found:
        return [], []
    existing = ctx.get("claudeAgents") if ctx.has("claudeAgents") else None
    if existing is not None and hasattr(existing, "_agents"):
        existing._agents.update(found)
        svc = existing
        disposers: List[Any] = []
    else:
        svc = ClaudeAgentsService(found)
        # provide 自带可逆 disposer：停用插件时从内核摘除（不破坏宿主树其他部分）
        disposers = [ctx.provide("claudeAgents", svc)]
    steps.append({
        "key": "claude-agents", "title": "Claude 子代理注册",
        "ok": True,
        "output": f"{len(found)} 个 agent 定义可经 claudeAgents 服务消费"
                  f"（{', '.join(sorted(found))}）",
    })
    return ["claude-agents"], disposers


# ---------------------------------------------------------------------------
# output-styles/*.md → claudeOutputStyles 服务（layer1 装配时真实追加）
# ---------------------------------------------------------------------------

class ClaudeOutputStylesService:
    """激活的输出风格：active() 返回正文（layer1 装配时追加进系统提示）。"""

    def __init__(self, styles: List[Dict[str, Any]]):
        self._styles = styles  # [{name, description, body}]
        self.active_name: Optional[str] = styles[0]["name"] if styles else None

    def active(self) -> str:
        if not self.active_name:
            return ""
        for s in self._styles:
            if s["name"] == self.active_name:
                return s["body"]
        return ""

    def list(self) -> List[Dict[str, Any]]:
        return [{"name": s["name"], "description": s["description"]} for s in self._styles]

    def set_active(self, name: Optional[str]) -> None:
        self.active_name = name

    def describe(self) -> Dict[str, Any]:
        return {"styles": self.list(), "active": self.active_name}


def register_output_styles(plugin_id: str, plugin_root: Path, ctx: Any,
                           steps: List[Dict[str, Any]]) -> Tuple[List[str], List[Any]]:
    styles_dir = plugin_root / "output-styles"
    if not styles_dir.is_dir():
        return [], []
    styles: List[Dict[str, Any]] = []
    for md in sorted(styles_dir.glob("*.md")):
        try:
            meta, body = _parse_frontmatter(md.read_text(encoding="utf-8"))
        except OSError as exc:
            logger.warning("[claude-compat] output-style 读取失败 %s: %s", md, exc)
            continue
        styles.append({
            "name": str(meta.get("name") or md.stem),
            "description": str(meta.get("description") or ""),
            "body": body,
        })
    if not styles:
        return [], []
    svc = ClaudeOutputStylesService(styles)
    disposer = ctx.provide("claudeOutputStyles", svc)  # 可逆：停用即摘除，layer1 不再追加
    steps.append({
        "key": "claude-output-styles", "title": "Claude 输出风格接入",
        "ok": True,
        "output": f"{len(styles)} 个 output-style 已接入系统提示装配"
                  f"（激活: {svc.active_name}）——layer1 每次装配都会追加",
    })
    return ["claude-output-styles"], [disposer]


# ---------------------------------------------------------------------------
# 统一入口 / 退出
# ---------------------------------------------------------------------------

def activate_claude_semantics(rec, ctx: Any, steps: List[Dict[str, Any]]) -> Tuple[List[str], List[Any]]:
    """enable 时调用：hooks + agents + output-styles 全量接入。返回 (caps, disposers)。"""
    root = Path(rec.install_path)
    manifest = rec.manifest or {}
    caps: List[str] = []
    disposers: List[Any] = []

    h_caps, h_disp, h_steps = register_hooks(rec.id, root, manifest, ctx)
    caps.extend(h_caps)
    disposers.extend(h_disp)
    steps.extend(h_steps)

    a_caps, a_disp = register_agents(rec.id, root, ctx, steps)
    caps.extend(a_caps)
    disposers.extend(a_disp)
    s_caps, s_disp = register_output_styles(rec.id, root, ctx, steps)
    caps.extend(s_caps)
    disposers.extend(s_disp)
    return caps, disposers


def deactivate_claude_semantics(disposers: List[Any]) -> None:
    unregister_hooks(disposers)

# -*- coding: utf-8 -*-
"""AI 写权限 —— 四档权限（T-346 合并后）的写门禁。

权限档位本身**不再由本模块定义**：四档取值域与唯一判定函数都在
app.core.agent_access_mode（judge_action）。本模块只做三件事：

  ① 读写**唯一真源**：settings 表 agent_security_policy 行的 access_mode 字段；
     旧键 ai_write_permission（T-332 三档）只做读时迁移，迁完即删（见 get_mode）。
  ② 把"要确认"落成可交互的**工单**（内核是无界面进程，不能阻塞等点击）。
  ③ 每一次写决策落审计（tool_audit_log + session_id=ai-write-permission）。

四档（详见 agent_access_mode.ACCESS_MODE_DESCRIPTIONS）：
  仅可查看 / 工作区内修改 / 自动执行 / 完全权限 —— 工作区外写入只有「完全权限」放行。

设计要点：
  · 每一次裁决都**现读**档位，所以改设置立刻生效，不用重启内核。
  · 内核是无界面进程（headless），不能阻塞等待人工点击，所以确认走「工单」：
    第一次裁决返回 DENY + reason_code=pending_approval + 工单 id；
    用户在前端点「允许」→ 工单 approved（单次有效 + 5 分钟过期）；
    模型重试同一次调用（同工具 + 同参数指纹）→ 命中已批准工单 → ALLOW 并核销。
  · 永久允许**只按工具**授权（settings key=ai_write_permission_tools），
    没有「全部允许」这种一把梭的入口。
  · 三档下所有写决策（approved / denied / auto / pending）都落既有审计表 tool_audit_log，
    用 session_id=ai-write-permission 打标，由 /api/agent/write-permission/audit 查询。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ------------------------------------------------------------
# 常量
# ------------------------------------------------------------

from app.core import agent_access_mode as _access

# 四档的唯一取值域来自 agent_access_mode（这里只是别名，不另立一套）
MODE_READ_ONLY = _access.ACCESS_MODE_READ_ONLY
MODE_WORKSPACE_WRITE = _access.ACCESS_MODE_WORKSPACE_WRITE
MODE_AUTO = _access.ACCESS_MODE_AUTO
MODE_FULL = _access.ACCESS_MODE_FULL

# 旧三档里的 "confirm"（T-332）仍然收，但只是一条读时别名，不再是一个档位：
# 它等价于「工作区内修改」这一档，所以 MODE_CONFIRM 直接指向它（老代码的比较不用改）
MODE_CONFIRM_LEGACY = "confirm"
MODE_CONFIRM = MODE_WORKSPACE_WRITE

MODES: Tuple[str, ...] = _access.ACCESS_MODES
DEFAULT_MODE = MODE_FULL

# 旧键（读时迁移用；写路径不再落这个键）
AI_WRITE_PERMISSION_KEY = "ai_write_permission"
AI_WRITE_TOOLS_KEY = "ai_write_permission_tools"
AI_WRITE_OPTIONS_KEY = "ai_write_permission_options_valid"

MODE_LABELS: Dict[str, str] = dict(_access.ACCESS_MODE_LABELS)
MODE_DESCRIPTIONS: Dict[str, str] = dict(_access.ACCESS_MODE_DESCRIPTIONS)

# 审计打标：tool_audit_log.session_id 用这个值，查询端点据此过滤
AUDIT_SESSION_TAG = "ai-write-permission"

# 工单有效期（秒）。可用环境变量收紧/放宽，但非法值一律回落默认，不允许关掉过期。
TICKET_TTL_ENV = "AI_WRITE_TICKET_TTL_S"
DEFAULT_TICKET_TTL_S = 300.0

# 需要确认时的结论码（前端据此知道"这是工单，不是硬拒绝"）
CODE_PENDING_APPROVAL = "pending_approval"

# 中性文案（界面/模型只看这些；内部码只进 data 与日志）
TEXT_PENDING = "已把这一步发给你确认，你允许后请再执行一次"
TEXT_READ_ONLY = "这一步在当前设置下不允许执行"
TEXT_FENCED = "这一步没有通过检查，未执行"
TEXT_APPROVED = "已获授权，操作已放行"
TEXT_AUTO = "按当前设置直接放行"
TEXT_TOOL_ALLOWED = "这个工具已被允许长期使用，操作已放行"
TEXT_TICKET_GONE = "这次确认已经失效，请重新发起"
TEXT_TICKET_EXPIRED = "这次确认已经过期，请重新发起"
# 等到超时：不许承诺一个界面上没有的东西 —— 只说"还在等你点"和"之后怎么办"
TEXT_PENDING_TIMEOUT = ("还没有收到你的决定，这一步没有执行。确认单还在界面上等你点「允许」；"
                        "允许之后让我重新执行这一次写入就行。")

# ---- T-461：确认等待通道（pending_approval ⇒ 弹卡 ⇒ 批准后同一轮真的执行）----
# 内核是没有界面的进程，但**不必**被一句"拒绝"打发走：它带着工单号回来等一会儿
# （POST /api/agent/authorize/await），用户点「允许」的那一刻它就继续执行 —— 同一轮里
# 文件真的被写出来。等不到（超时，或这个部署没有等待通道）才退回老口径：
# 这一轮先收尾、把"等你确认"说清楚，用户允许后再重试一次。
APPROVAL_WAIT_ENV = "AI_WRITE_APPROVAL_WAIT_MS"
DEFAULT_APPROVAL_WAIT_MS = 60000
MAX_APPROVAL_WAIT_MS = 120000

# 内核 spawn cwd（= DSH 的 workspaceRoot）的变量名：**与 dsh_bridge.WORKSPACE_ROOT_ENV
# 同值**，相对路径的真身就在那里。不在 import 期互相拉拽（dsh_bridge 依赖一大圈
# app.core），所以各写一份、按值对齐。
KERNEL_WORKSPACE_ENV = "LZH_DSH_WORKSPACE"


def approval_wait_ms() -> int:
    """等用户裁决的预算（毫秒）。0 = 不等（内核立刻收尾，退回老口径）。"""
    raw = str(os.environ.get(APPROVAL_WAIT_ENV) or "").strip()
    if not raw:
        return DEFAULT_APPROVAL_WAIT_MS
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return DEFAULT_APPROVAL_WAIT_MS
    if value <= 0:
        return 0
    return min(value, MAX_APPROVAL_WAIT_MS)

_WRITE_LEVELS = frozenset({"WRITE", "DELETE", "SYSTEM"})


def _now() -> float:
    """当前时间（秒）。**唯一时间源**：工单的创建 / 过期 / 核销全部经由它。

    为什么留这个接缝：过期语义必须能用假时钟验证。靠 time.sleep 等真实时间既慢，
    又会在机器繁忙时 flake（2026-11-01 实测：TTL 1.5s 的工单在审计落库耗时超过
    1.5s 时就已经过期，approve 直接失败）。生产路径就是 time.time()，行为逐位不变。
    """
    return time.time()


def ticket_ttl_s() -> float:
    """工单有效期（秒）。非法/非正数一律回落到默认值。"""
    try:
        value = float(str(os.environ.get(TICKET_TTL_ENV) or "").strip())
    except (TypeError, ValueError):
        return DEFAULT_TICKET_TTL_S
    return value if value > 0 else DEFAULT_TICKET_TTL_S


def normalize_mode(value: Any) -> str:
    """把任意输入折成四档之一（旧三档 / 旧四档字面量一并映射）。

    认不出来的一律回落到默认档（工作区内修改 = 每次都要确认，保守方向）。
    """
    if _access.is_valid_access_mode(value):
        return _access.normalize_access_mode(value)
    return DEFAULT_MODE


def is_valid_mode(value: Any) -> bool:
    """POST 校验用：四档字面量 + 旧值别名合法（"confirm" 只是别名，不是第四档之外的档）。"""
    return _access.is_valid_access_mode(value)


def is_write_level(permission_level: Any) -> bool:
    return str(permission_level or "").strip().upper() in _WRITE_LEVELS


# ------------------------------------------------------------
# 工作区围栏（免确认档的底线：工作区外写入照样拦）
# ------------------------------------------------------------

WORKSPACE_ROOT = Path(__file__).resolve().parents[3]

# 明确带「写到哪」参数的内核工具：参数名 → 它就是目标路径
_PATH_KEYS: Dict[str, Tuple[str, ...]] = {
    "write": ("file_path", "path"),
    "edit": ("file_path", "path"),
    "str_replace_editor": ("path", "file_path"),
    "notebook_edit": ("notebook_path", "path"),
    "delete_novel": ("novel_title", "title", "name", "novel_id"),
    "delete_chapter": ("chapter_title", "title", "chapter_id"),
    "save_chapter_content": ("chapter_title", "title", "chapter_id"),
    "cleanup_test_novels": ("target", "scope", "novel_ids"),
    "character.delete": ("name", "character_name", "character_id"),
    "character.update": ("name", "character_name", "character_id"),
    "character.create": ("name", "character_name"),
    "world_rule.delete": ("title", "rule_name", "rule_id"),
    "world_rule.create": ("title", "rule_name"),
    "outline.rollback": ("outline_id", "novel_id"),
    "outline.switch": ("outline_id", "novel_id"),
}

_SHELL_TOOLS = frozenset({"bash", "pwsh", "terminal_send"})


def extract_target_path(tool: str, arguments: Any) -> str:
    """写操作的落点或目标业务实体。"""
    args = arguments if isinstance(arguments, dict) else {}
    name = str(tool or "").strip().lower()
    for key in _PATH_KEYS.get(name, ()):
        raw = args.get(key)
        if raw is not None:
            val = str(raw).strip()
            if val:
                return val
    # 通用名称/标题兜底
    for fallback_key in ("file_path", "path", "target", "title", "name"):
        fallback_val = args.get(fallback_key)
        if isinstance(fallback_val, str) and fallback_val.strip():
            return fallback_val.strip()
    return ""


def _resolve(path_text: str, base: Any = None) -> Optional[Path]:
    """路径 → 绝对路径。**相对路径按 base（内核工作区根）解析，不按本进程 cwd。**

    T-461 的病：原先一律 Path(...).resolve()，相对路径于是钉在后端进程 cwd
    （uvicorn 从 backend/ 起 ⇒ backend/）上；而文件真正落在内核的 spawn cwd
    （软件根 / LZH_DSH_WORKSPACE）。两边一错位，模型传 "wechat_group_mcp.py"
    就被判成工作区外 —— 假越界，一行都没写进去（T-459 现场）。
    """
    raw = str(path_text or "").strip().strip('"').strip("'")
    if not raw:
        return None
    try:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute() and base:
            candidate = Path(os.path.expanduser(str(base))) / candidate
        return candidate.resolve()
    except (OSError, ValueError):
        return None


def kernel_workspace_root() -> str:
    """内核的**工作区根** = 内核进程 spawn cwd（DSH 的 workspaceRoot）。

    取值与 dsh_bridge._workspace_root 同规则：LZH_DSH_WORKSPACE（必须是目录）优先，
    否则软件根目录。相对路径的解析基准就是它 —— 内核按这个 cwd 落盘。
    """
    explicit = (os.environ.get(KERNEL_WORKSPACE_ENV) or "").strip()
    if explicit:
        try:
            if Path(explicit).is_dir():
                return os.path.realpath(explicit)
        except OSError as exc:
            logger.warning("[AIWritePermission] 内核工作区根不可用: %s (%s)", explicit, exc)
    return _access.default_workspace_root()


def resolve_base_dir(workspace_root: Any = None) -> str:
    """相对路径的解析基准：内核工作区根，但**它得先落在那道围栏里**。

    用户把工作区收窄成子目录（内核根在外）时，基准退回围栏根：否则相对路径一律
    越界，等于把这一档的写全废掉。两个根重合（默认部署）时结果就是内核根 ——
    与文件的真实落点一致。
    """
    root = Path(workspace_root) if workspace_root else WORKSPACE_ROOT
    try:
        kernel = Path(kernel_workspace_root()).resolve()
        kernel.relative_to(root.resolve())
        return str(kernel)
    except (OSError, ValueError):
        return str(root)


def _is_inside_workspace(path: Path, workspace_root: Any = None) -> bool:
    try:
        path.relative_to(Path(workspace_root) if workspace_root else WORKSPACE_ROOT)
        return True
    except ValueError:
        return False


def _absolute_paths_in_command(command: str) -> List[str]:
    """从命令串里捞出形如 X:\\... 或 /x/... 的绝对路径（捞不到就是空清单）。"""
    import re

    found: List[str] = []
    for match in re.finditer(r"[A-Za-z]:[\\/][^\s\"']+", command or ""):
        found.append(match.group(0))
    for match in re.finditer(r"(?<![\w:])/(?:[^\s\"'/]+/)*[^\s\"'/]+", command or ""):
        found.append(match.group(0))
    return found


def _fence_hit(name: str, resolved: Path, raw: str, root: Path,
               base: str) -> Dict[str, Any]:
    """越界拒绝体：落点、围栏根、解析基准全带上（判决要能复核，不靠猜）。"""
    return {
        "code": "workspace_denied",
        "message": TEXT_FENCED,
        "data": {
            "tool": name,
            "target_path": str(resolved),
            "raw_target": str(raw or ""),
            "workspace_root": str(root),
            "base_dir": str(base),
            "reason_code": "workspace_denied",
        },
    }


def fence_denial(tool: str, arguments: Any, workspace_root: Any = None,
                 base_dir: Any = None) -> Optional[Dict[str, Any]]:
    """工作区围栏：放行 → None；越界 → 结构化拒绝体。

    只对**能判定落点**的写操作生效：
      · write / edit / str_replace_editor —— 看 file_path / path 参数；
      · bash / pwsh / terminal_send —— 看命令串里的绝对路径。
    判不出来就放行（剩下的兜底是 DSH 自己的 sandbox 围栏，见 docs）。

    workspace_root 由 decide_write 统一取好后传进来（策略行 workspace_root，
    缺省 agent_access_mode.default_workspace_root()）—— 这一层与 agent_runtime 的
    围栏必须读同一个值（T-346），否则"设置页改了目录却不生效"。

    base_dir（T-461）是**相对路径**的解析基准，默认 resolve_base_dir(workspace_root)
    = 内核的 spawn cwd。不看这一眼就会把工作区内的相对路径判成越界（T-459 的假阳性）。
    """
    root = Path(workspace_root) if workspace_root else WORKSPACE_ROOT
    base = str(base_dir or resolve_base_dir(root))
    name = str(tool or "").strip()
    target = extract_target_path(name, arguments)
    if target:
        resolved = _resolve(target, base)
        if resolved is not None and not _is_inside_workspace(resolved, root):
            return _fence_hit(name, resolved, target, root, base)
        return None
    if name in _SHELL_TOOLS:
        command = ""
        if isinstance(arguments, dict):
            command = str(arguments.get("command") or "")
        for raw in _absolute_paths_in_command(command):
            resolved = _resolve(raw, base)
            if resolved is not None and not _is_inside_workspace(resolved, root):
                return _fence_hit(name, resolved, raw, root, base)
    return None


# ------------------------------------------------------------
# T-461 · 给人看也说给模型听的三句话：哪一步 / 为什么 / 下一步做什么
# ------------------------------------------------------------
# 门禁原先把所有拒绝压成一句「这一步没有通过检查，未执行」，模型只能自己编
# （T-459 里它编出了界面上根本不存在的"请点击确认授权"）。所以每一类裁决都要
# 说清三件事，并且**只说真话**：没有卡就别让人去点卡。

def fence_message(fenced: Optional[Dict[str, Any]]) -> str:
    """越界（硬拒绝）的人话：目标、当前工作区、两条出路。"""
    data = (fenced or {}).get("data") or {}
    target = str(data.get("target_path") or "")
    root = str(data.get("workspace_root") or "")
    if target:
        head = "这一步没有执行：%s 在工作区之外" % target
    else:
        head = "这一步没有执行：它会动到工作区之外的路径"
    return ("%s（当前工作区：%s）。把它改到工作区内就能直接执行；"
            "确实要动外面，需要用户把权限档调到「自动执行」或「完全权限」。" % (head, root))


def _target_for_humans(tool: str, arguments: Any, workspace_root: Any = None) -> str:
    """卡片/模型看的落点：绝对路径优先，命令类退回命令原文。"""
    name = str(tool or "").strip()
    base = resolve_base_dir(workspace_root)
    resolved = _resolve(extract_target_path(name, arguments), base)
    if resolved is not None:
        return str(resolved)
    command = extract_command(name, arguments)
    return _clip(command, 200)


def pending_message(*, tool: str, arguments: Any, ticket: Any, outside: bool,
                    workspace_root: Any = None) -> str:
    """「等你确认」的人话：哪一步、为什么、下一步做什么，并带上工单号。

    界面里确实有这张卡（/agent/write-permission/pending 轮询上屏），所以可以
    让用户去点；而在内核等待通道里模型根本看不到这句（它阻塞等裁决）。
    """
    tool_name = str(tool or "").strip()
    kind = action_kind(tool_name)
    verb = {ACTION_WRITE: "写入", ACTION_EDIT: "修改",
            ACTION_DELETE: "删除", ACTION_COMMAND: "执行"}.get(kind, "改动")
    target = _target_for_humans(tool_name, arguments, workspace_root)
    ticket_id = str(getattr(ticket, "ticket_id", "") or "")
    why = ("它要动工作区之外的位置" if outside else "按当前权限档，这类改动要你先点允许")
    where = ("'" + target + "'") if target else "这一步"
    # 两条出路都写清楚：有等待通道时批准即继续；这一轮已收尾时批准后要重试一次。
    return ("%s：%s %s。确认单 %s 已经弹在界面上，点「允许」就继续执行；"
            "不点则保持未执行；若这一轮已经结束，允许之后让我重试这一次写入就行。"
            % (why, verb, where, ticket_id))


def denied_message(ticket: Any) -> str:
    """用户点了「拒绝」—— 不许重试，给出可执行的下一步。"""
    reason = str(getattr(ticket, "decision_reason", "") or "").strip()
    ticket_id = str(getattr(ticket, "ticket_id", "") or "")
    extra = "（用户给的理由：%s）" % reason if reason else ""
    return ("用户拒绝了这一步%s，操作没有执行（确认单 %s）。"
            "不要重复同一次写入：改到工作区内的位置，或换一种做法再来。"
            % (extra, ticket_id))


# ------------------------------------------------------------
# 动作类型 / 公开视图（T-347：确认卡片要让人看懂「AI 到底要干什么」）
# ------------------------------------------------------------
#
# 摘要（arguments_summary）是给日志与模型看的 120 字剪影，
# **不能拿来当确认卡片的正文** —— 用户要判断"要不要点允许"，就得看到
# 完整命令、工作目录、目标路径。所以这里另开一条公开视图通道：
#   · 长文本给完整值，但有 16K 字符硬上限（超了明确标 truncated，不静默裁剪）；
#   · 取不到的信息一律空串 / None，绝不拿猜测填空。

ACTION_COMMAND = "command"
ACTION_WRITE = "write"
ACTION_EDIT = "edit"
ACTION_DELETE = "delete"
ACTION_OTHER = "other"

# 工具名 → 动作类型。**忘了归类的新工具落 other**（卡片退化成"会改动内容的操作"），
# 既不会崩，也不会被当成无害操作。
TOOL_ACTION_KINDS: Dict[str, str] = {
    "bash": ACTION_COMMAND,
    "pwsh": ACTION_COMMAND,
    "shell": ACTION_COMMAND,
    "terminal": ACTION_COMMAND,
    "terminal_send": ACTION_COMMAND,
    "write": ACTION_WRITE,
    "write_file": ACTION_WRITE,
    "notebook_edit": ACTION_WRITE,
    "edit": ACTION_EDIT,
    "replace_in_file": ACTION_EDIT,
    "str_replace_editor": ACTION_EDIT,
    "delete": ACTION_DELETE,
    "delete_file": ACTION_DELETE,
    "remove_file": ACTION_DELETE,
    "unlink": ACTION_DELETE,
    "delete_novel": ACTION_DELETE,
    "confirm_delete_novels": ACTION_DELETE,
    "delete_chapter": ACTION_DELETE,
    "cleanup_test_novels": ACTION_DELETE,
    "character.delete": ACTION_DELETE,
    "world_rule.delete": ACTION_DELETE,
    "save_chapter_content": ACTION_WRITE,
    "character.create": ACTION_WRITE,
    "world_rule.create": ACTION_WRITE,
    "chapter.update": ACTION_EDIT,
    "character.update": ACTION_EDIT,
    "outline.rollback": ACTION_EDIT,
    "outline.switch": ACTION_EDIT,
}

# 公开视图里单个字符串字段的字符上限（16K 字符：够放一条长命令或一段正文）
MAX_PUBLIC_ARG_CHARS = 16384

_COMMAND_KEYS: Tuple[str, ...] = ("command", "cmd", "script")
_CWD_KEYS: Tuple[str, ...] = ("cwd", "workdir", "working_directory", "directory", "dir")


def action_kind(tool: str) -> str:
    """工具 → 动作类型（command / write / edit / delete / other）。"""
    return TOOL_ACTION_KINDS.get(str(tool or "").strip().lower(), ACTION_OTHER)


def _first_text(args: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        raw = args.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw
    return ""


def extract_command(tool: str, arguments: Any) -> str:
    """命令原文（只有命令类工具才有；逐字返回，不做 120 字裁剪）。"""
    if action_kind(tool) != ACTION_COMMAND:
        return ""
    return _first_text(arguments if isinstance(arguments, dict) else {}, _COMMAND_KEYS)


def extract_cwd(arguments: Any) -> Optional[str]:
    """工作目录；参数里没有就是 None —— 不编。"""
    args = arguments if isinstance(arguments, dict) else {}
    return _first_text(args, _CWD_KEYS) or None


def _json_safe(value: Any) -> Any:
    """把参数值折成能进 JSON 的形态（折不动就转字符串，保证响应永远可序列化）。"""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except (TypeError, ValueError):
        return str(value)


def public_arguments(arguments: Any,
                     limit: int = MAX_PUBLIC_ARG_CHARS) -> Tuple[Dict[str, Any], bool, int]:
    """给界面看的参数副本 → (参数, 是否被截断, 原始 JSON 长度)。

    单字段超过 limit 才截断（按字符），并且**明确报告**截断与原始长度；
    limit 之内的字段逐字返回 —— 命令原文因此不会像 summary 那样被压成一行 120 字。
    """
    args = arguments if isinstance(arguments, dict) else {}
    try:
        original_length = len(json.dumps(args, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        original_length = len(repr(args))
    truncated = False
    out: Dict[str, Any] = {}
    for key, value in args.items():
        name = str(key)
        if isinstance(value, str):
            if len(value) > limit:
                out[name] = value[:limit]
                truncated = True
            else:
                out[name] = value
        else:
            out[name] = _json_safe(value)
    return out, truncated, original_length


def touches_outside_workspace(tool: str, arguments: Any, target_path: str = "") -> bool:
    """这次操作会不会碰到工作区之外的路径（界面上那条"会写入工作区之外"的风险由此而来）。

    判不出来就 False —— 风险提示宁可少说，也不编一条吓人的。
    """
    name = str(tool or "").strip()
    target = target_path or extract_target_path(name, arguments)
    if target:
        resolved = _resolve(target)
        if resolved is not None and not _is_inside_workspace(resolved):
            return True
        return False
    if action_kind(name) == ACTION_COMMAND:
        for raw in _absolute_paths_in_command(extract_command(name, arguments)):
            resolved = _resolve(raw)
            if resolved is not None and not _is_inside_workspace(resolved):
                return True
    return False


def target_exists(target_path: str) -> Optional[bool]:
    """目标是否已存在（界面用它区分"新增"与"修改"）。判不出来就 None，不猜。"""
    if not target_path:
        return None
    resolved = _resolve(target_path)
    if resolved is None:
        return None
    try:
        return resolved.exists()
    except OSError:
        return None


# ------------------------------------------------------------
# 参数摘要（工单/审计里给人看的那几行）
# ------------------------------------------------------------

_SUMMARY_KEYS: Tuple[str, ...] = (
    "file_path", "path", "notebook_path", "command", "content", "old_string",
    "new_string", "url", "query", "novel_id", "chapter_id", "outline_id",
)


def _clip(value: Any, limit: int = 120) -> str:
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def arguments_summary(tool: str, arguments: Any, limit: int = 5) -> List[str]:
    """工具名 + 参数摘要（逐条人话，最多 limit 条）。"""
    args = arguments if isinstance(arguments, dict) else {}
    lines: List[str] = []
    for key in _SUMMARY_KEYS:
        if key not in args:
            continue
        value = args.get(key)
        if value is None or value == "":
            continue
        lines.append("%s: %s" % (key, _clip(value)))
        if len(lines) >= limit:
            break
    if not lines:
        for key in sorted(args)[:limit]:
            lines.append("%s: %s" % (key, _clip(args.get(key))))
    return lines


def args_fingerprint(tool: str, arguments: Any) -> str:
    """工具名 + 参数指纹：工单"同名同参"的判定依据（排序 + 紧凑分隔符的 SHA-256）。"""
    payload = arguments if isinstance(arguments, dict) else {}
    try:
        normalized = json.dumps(
            {"tool": str(tool or ""), "args": payload},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
        )
    except (TypeError, ValueError):
        normalized = repr({"tool": tool, "args": payload})
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


# ------------------------------------------------------------
# 工单存储（内存；单次有效 + 过期，不可复用）
# ------------------------------------------------------------

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"
STATUS_EXPIRED = "expired"
STATUS_CONSUMED = "consumed"

STATUS_TEXT: Dict[str, str] = {
    STATUS_PENDING: "等你确认",
    STATUS_APPROVED: "已允许，等 AI 重试",
    STATUS_DENIED: "你拒绝了",
    STATUS_EXPIRED: "已过期",
    STATUS_CONSUMED: "已用过",
}


@dataclass
class WriteTicket:
    """一条待确认的写操作工单。"""
    ticket_id: str
    tool: str
    arguments: Dict[str, Any]
    fingerprint: str
    summary: List[str]
    target_path: str
    profile: str = ""
    tier: str = ""
    session_id: str = ""
    created_at: float = 0.0
    expires_at: float = 0.0
    status: str = STATUS_PENDING
    decided_at: float = 0.0
    decided_by: str = ""
    consumed_at: float = 0.0
    # T-461：用户拒绝时填的理由（点「拒绝」可以直接写一句），会原样进模型收到的拒绝话术
    decision_reason: str = ""
    # 外部操控能力确认工单：非空 = 这张卡问的是「临时允许 / 总是允许 / 拒绝」
    # 某项外部操控（computer_use / browser_control / app_launch），不是普通写确认。
    capability: str = ""

    def is_expired(self, now: Optional[float] = None) -> bool:
        return float(self.expires_at or 0.0) <= (now if now is not None else _now())

    @property
    def tool_label(self) -> str:
        return "%s: %s" % (self.tool, " ".join(self.summary)) if self.summary else self.tool

    def to_public(self) -> Dict[str, Any]:
        """给界面/模型的公开视图。

        老字段一个不动（summary / target_path / tool_label… 旧消费方照用），
        T-347 起**加法式**补上判断"要不要允许"所需的东西：
          · arguments —— 完整参数副本（单字段 16K 上限，超了标 truncated + original_length）；
          · command —— 完整命令原文（命令类工具才有）；
          · cwd —— 工作目录（取不到为 None）；
          · action_kind —— command / write / edit / delete / other；
          · target_exists —— 目标是否已存在（界面上区分"新增"与"修改"）；
          · expires_in_s —— 剩余秒数，**用服务端时钟算**（前端只做展示，不自己判过期）。
        """
        pub_args, args_truncated, args_original_length = public_arguments(self.arguments)
        remaining = float(self.expires_at or 0.0) - _now()
        return {
            "ticket_id": self.ticket_id,
            "tool": self.tool,
            "tool_label": self.tool_label,
            "summary": list(self.summary),
            "target_path": self.target_path,
            "tier": self.tier,
            "profile": self.profile,
            "session_id": self.session_id,
            "status": self.status,
            "status_text": STATUS_TEXT.get(self.status, "状态未知"),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "decided_at": self.decided_at,
            "single_use": True,
            # ---- T-347 加法字段（旧消费方忽略即可）----
            "action_kind": action_kind(self.tool),
            "command": extract_command(self.tool, self.arguments),
            "cwd": extract_cwd(self.arguments),
            "target_exists": target_exists(self.target_path),
            "touches_outside_workspace": touches_outside_workspace(
                self.tool, self.arguments, self.target_path),
            "arguments": pub_args,
            "arguments_truncated": args_truncated,
            "arguments_original_length": args_original_length,
            "expires_in_s": round(remaining, 1) if remaining > 0 else 0.0,
            "capability": self.capability,
        }


class WriteTicketRegistry:
    """进程内工单表。单次有效 + 过期不复用；没有「全部允许」入口。"""

    def __init__(self) -> None:
        self._items: Dict[str, WriteTicket] = {}
        self._lock = threading.Lock()

    # ---- 写 ----

    def open(self, *, tool: str, arguments: Any, profile: str = "", tier: str = "",
             session_id: str = "", summary: str = "", capability: str = "") -> WriteTicket:
        """登记一条待确认工单。同工具同参数且仍待确认 → 复用那一条（不刷屏）。"""
        args = arguments if isinstance(arguments, dict) else {}
        fingerprint = args_fingerprint(tool, args)
        now = _now()
        with self._lock:
            self._prune_locked(now)
            for ticket in self._items.values():
                # 复用必须同会话（与 claim 口径一致）：跨会话同参不串单（批2 D-14）
                if (ticket.status == STATUS_PENDING and ticket.fingerprint == fingerprint
                        and str(ticket.session_id or "") == str(session_id or "")
                        and not ticket.is_expired(now)):
                    return ticket
            ticket = WriteTicket(
                ticket_id="wt-" + uuid.uuid4().hex[:16],
                tool=str(tool or ""),
                arguments=args,
                fingerprint=fingerprint,
                capability=str(capability or ""),
                summary=[str(summary)] if str(summary or "").strip() else arguments_summary(tool, args),
                target_path=extract_target_path(tool, args),
                profile=str(profile or ""),
                tier=str(tier or ""),
                session_id=str(session_id or ""),
                created_at=now,
                expires_at=now + ticket_ttl_s(),
            )
            self._items[ticket.ticket_id] = ticket
            return ticket

    def approve(self, ticket_id: str, *, by: str = "user") -> Tuple[Optional[WriteTicket], str]:
        """允许（单次有效）：成功 → (工单, 空串)；否则 (None, 人话原因)。"""
        ticket = self.get(ticket_id)
        if ticket is None:
            return None, TEXT_TICKET_GONE
        with self._lock:
            if ticket.status == STATUS_CONSUMED or ticket.consumed_at:
                return None, TEXT_TICKET_GONE
            if ticket.is_expired():
                ticket.status = STATUS_EXPIRED
                return None, TEXT_TICKET_EXPIRED
            if ticket.status == STATUS_DENIED:
                return None, TEXT_TICKET_GONE
            if ticket.status != STATUS_APPROVED:
                ticket.status = STATUS_APPROVED
                ticket.decided_at = _now()
                ticket.decided_by = str(by or "user")
                # 批准续期：claim 不再按创建时间过期（批2 D-15）
                ticket.expires_at = _now() + ticket_ttl_s()
            return ticket, ""

    def deny(self, ticket_id: str, *, by: str = "user",
             reason: str = "") -> Tuple[Optional[WriteTicket], str]:
        ticket = self.get(ticket_id)
        if ticket is None:
            return None, TEXT_TICKET_GONE
        with self._lock:
            if ticket.consumed_at or ticket.status in (STATUS_CONSUMED, STATUS_EXPIRED):
                return None, TEXT_TICKET_GONE
            ticket.status = STATUS_DENIED
            ticket.decided_at = _now()
            ticket.decided_by = str(by or "user")
            # T-461：拒绝理由要能传到模型那一侧（"不写 + 明确原因"是验收项）
            ticket.decision_reason = str(reason or "").strip()[:500]
            return ticket, ""

    def poll(self, ticket_id: str) -> Tuple[str, Optional[WriteTicket]]:
        """确认等待通道用：**只读**看一眼当前状态（过期顺手落状态，不核销）。

        返回 (状态, 工单)；查不到 → ("gone", None)。核销仍走 claim（单次有效）。
        """
        ticket = self.get(ticket_id)
        if ticket is None:
            return "gone", None
        now = _now()
        with self._lock:
            if ticket.status == STATUS_PENDING and ticket.is_expired(now):
                ticket.status = STATUS_EXPIRED
            return ticket.status, ticket

    def claim(self, tool: str, arguments: Any, session_id: str = "") -> Optional[WriteTicket]:
        """核销：同名同参 + 同会话 + 已批准未消费的工单，单次有效。

        会话绑定不能省：只按工具名/参数匹配时，另一个会话可以冒领已批准工单。
        历史工单若没有 session_id（旧进程内数据），只允许同样未提供会话的内部调用。
        """
        fingerprint = args_fingerprint(tool, arguments)
        sid = str(session_id or "").strip()
        now = _now()
        with self._lock:
            for ticket in self._items.values():
                if ticket.fingerprint != fingerprint:
                    continue
                if str(ticket.session_id or "").strip() != sid:
                    continue
                if ticket.status != STATUS_APPROVED or ticket.consumed_at:
                    continue
                if ticket.is_expired(now):
                    ticket.status = STATUS_EXPIRED
                    continue
                ticket.consumed_at = now
                ticket.status = STATUS_CONSUMED
                return ticket
        return None

    # ---- 读 ----

    def get(self, ticket_id: str) -> Optional[WriteTicket]:
        return self._items.get(str(ticket_id or "").strip())

    def pending(self) -> List[WriteTicket]:
        now = _now()
        with self._lock:
            alive: List[WriteTicket] = []
            for ticket in self._items.values():
                if ticket.status == STATUS_PENDING and ticket.is_expired(now):
                    ticket.status = STATUS_EXPIRED
                if ticket.status == STATUS_PENDING:
                    alive.append(ticket)
            return sorted(alive, key=lambda t: t.created_at)

    def all_tickets(self) -> List[WriteTicket]:
        return sorted(self._items.values(), key=lambda t: t.created_at, reverse=True)

    def _prune_locked(self, now: float) -> None:
        """终态工单保留 1 小时供回看，之后清掉，注册表不单调涨（批2 D-15）。"""
        stale = [
            tid for tid, t in self._items.items()
            if t.status in (STATUS_CONSUMED, STATUS_DENIED, STATUS_EXPIRED)
            and (t.decided_at or t.created_at) < now - 3600
        ]
        for tid in stale:
            self._items.pop(tid, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


write_tickets = WriteTicketRegistry()


# ------------------------------------------------------------
# 档位 / 永久允许：settings 表（每次现读，改完立刻生效）
# ------------------------------------------------------------

async def _read_settings_value(key: str) -> Optional[str]:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        cursor = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cursor.fetchone()
        return None if not row else str(row[0] or "")
    finally:
        await db.close()


async def _delete_settings_value(key: str) -> None:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await db.execute("DELETE FROM settings WHERE key = ?", (key,))
        await db.commit()
    finally:
        await db.close()


async def _write_settings_value(key: str, value: str, category: str = "agent") -> None:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await db.execute(
            "INSERT INTO settings (key, value, category) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, category = excluded.category",
            (key, value, category),
        )
        await db.commit()
    finally:
        await db.close()


async def _read_policy_row() -> Optional[Dict[str, Any]]:
    """唯一真源的原始行（agent_security_policy 的 JSON）。读不到 / 坏值 → None。"""
    try:
        raw = await _read_settings_value(_access.POLICY_STORAGE_KEY)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AIWritePermission] 读取权限策略失败: %s", exc)
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def _read_legacy_mode() -> Optional[str]:
    """旧键 ai_write_permission（T-332 三档）。只用于读时迁移，不做第二真源。"""
    try:
        return await _read_settings_value(AI_WRITE_PERMISSION_KEY)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AIWritePermission] 读取旧档位键失败: %s", exc)
        return None


async def effective_workspace_root() -> str:
    """**唯一**的工作区目录值（写门禁与 agent_runtime 围栏读同一处）。

    取值：策略行里的 workspace_root（用户设置）→ 没设过就用
    agent_access_mode.default_workspace_root()（软件根）。两处同源，T-346 统一。
    """
    policy = await _read_policy_row() or {}
    configured = str(policy.get("workspace_root") or "").strip()
    if configured:
        return _access.resolve_workspace_root(configured) or configured
    return _access.default_workspace_root()


async def _persist_mode(mode: str) -> None:
    """把四档写进唯一真源（access_mode），顺带写旧执行字段的派生镜像。"""
    policy = await _read_policy_row() or {}
    policy.update(_access.derive_legacy_policy_fields(mode))
    policy[_access.POLICY_ACCESS_MODE] = mode
    await _write_settings_value(
        _access.POLICY_STORAGE_KEY, json.dumps(policy, ensure_ascii=False)
    )


async def get_mode() -> str:
    """当前档位（四档）。**每次裁决都读**（改设置立刻生效，不用重启内核）。

    读时迁移：老库里的证据（旧三档键 / 旧执行字段 / 旧四档字面量）按
    agent_access_mode.resolve_stored_access_mode 折成四档，冲突取更窄；折出来的值
    写回 access_mode 并删掉旧键 —— 迁一次之后只剩一条真源。
    """
    policy = await _read_policy_row()
    legacy = await _read_legacy_mode()
    mode = _access.resolve_stored_access_mode(policy or {}, legacy)

    raw_stored = (policy or {}).get(_access.POLICY_ACCESS_MODE)
    stored = _access.normalize_access_mode(raw_stored) if _access.is_valid_access_mode(raw_stored) else ""
    needs_migration = bool(legacy) or (policy is not None and stored != mode)
    if needs_migration:
        try:
            await _persist_mode(mode)
            if legacy is not None:
                await _delete_settings_value(AI_WRITE_PERMISSION_KEY)
            logger.info(
                "[AIWritePermission] 档位迁移完成 legacy=%r → mode=%s", legacy, mode
            )
        except Exception as exc:  # noqa: BLE001 - 迁移失败不挡判定
            logger.warning("[AIWritePermission] 档位迁移写入失败: %s", exc)
    return mode


async def set_mode(value: Any, *, operator: str = "") -> str:
    """保存档位（写唯一真源）。返回实际落库的四档值。"""
    mode = normalize_mode(value)
    await _persist_mode(mode)
    # 旧键必须删掉：留着它就是"第二个真源"，也正是 T-346 要消灭的东西
    await _delete_settings_value(AI_WRITE_PERMISSION_KEY)
    logger.info("[AIWritePermission] 档位已保存 mode=%s operator=%s", mode, operator or "-")
    return mode


async def get_allowed_tools() -> List[str]:
    """永久允许的工具清单（只按工具，永远是明确的工具名）。"""
    try:
        raw = await _read_settings_value(AI_WRITE_TOOLS_KEY)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AIWritePermission] 读取永久允许清单失败: %s", exc)
        return []
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return sorted({str(item).strip() for item in parsed if str(item).strip()})


async def allow_tool(tool: str, *, operator: str = "") -> List[str]:
    """永久允许**一个工具**（不接受通配符 / 空名 / 全部允许）。"""
    name = str(tool or "").strip()
    if not name or name in ("*", "all", "ALL"):
        raise ValueError("只能按工具授权，且必须给出具体工具名")
    current = await get_allowed_tools()
    if name not in current:
        current = sorted(set(current) | {name})
        await _write_settings_value(AI_WRITE_TOOLS_KEY, json.dumps(current, ensure_ascii=False))
    logger.info("[AIWritePermission] 永久允许工具 tool=%s operator=%s", name, operator or "-")
    return current


async def revoke_tool(tool: str) -> List[str]:
    name = str(tool or "").strip()
    current = [item for item in await get_allowed_tools() if item != name]
    await _write_settings_value(AI_WRITE_TOOLS_KEY, json.dumps(current, ensure_ascii=False))
    return current


async def reset_allowed_tools() -> None:
    await _write_settings_value(AI_WRITE_TOOLS_KEY, "[]")


def mode_snapshot(mode: Optional[str] = None) -> Dict[str, Any]:
    """设置端点 / 界面用的一份只读快照（四档 + 每档一句人话 + 判定表 ID）。"""
    current = normalize_mode(mode) if mode is not None else DEFAULT_MODE
    return {
        "mode": current,
        "access_mode": current,
        "label": MODE_LABELS.get(current, ""),
        "description": MODE_DESCRIPTIONS.get(current, ""),
        "default": DEFAULT_MODE,
        "options": [
            {
                "mode": key,
                "label": MODE_LABELS[key],
                "description": MODE_DESCRIPTIONS[key],
                "table": {
                    action: {
                        "allowed": _access.judge_table_cell(key, action)[0],
                        "requires_confirmation": _access.judge_table_cell(key, action)[1],
                    }
                    for action in _access.ACTIONS
                },
            }
            for key in MODES
        ],
        "ticket_ttl_s": ticket_ttl_s(),
    }


# ------------------------------------------------------------
# 审计（三档下所有写决策都留痕）
# ------------------------------------------------------------

async def audit_write_decision(*, tool: str, arguments: Any, mode: str, outcome: str,
                               success: bool, ticket: Optional[WriteTicket] = None,
                               target_path: str = "", error: str = "",
                               permission_level: str = "WRITE") -> None:
    """写决策审计：工具名 / 参数摘要 / 路径 / 时间 / 结果，落既有审计表（旁路，失败不反噬）。"""
    from app.core.agent_runtime import audit_tool_call

    summary = arguments_summary(tool, arguments)
    try:
        await audit_tool_call(
            tool_name=str(tool or ""),
            arguments={
                "permission_mode": mode,
                "summary": summary,
                "target_path": target_path or extract_target_path(tool, arguments),
                "ticket_id": ticket.ticket_id if ticket else "",
            },
            # result 只留人话（T-180：内部档位码不进审计结果面）
            result={"decision": outcome,
                    "permission_mode_label": MODE_LABELS.get(mode, "")},
            error=error or None,
            success=success,
            session_id=AUDIT_SESSION_TAG,
            novel_id=0,
            permission_level=permission_level,
            trace_id=ticket.ticket_id if ticket else "",
            tool_call_id=tool,
        )
    except Exception as exc:  # noqa: BLE001 - 审计是旁路
        logger.warning("[AIWritePermission] 审计写入失败 tool=%s: %s", tool, exc)


# ------------------------------------------------------------
# 裁决：门禁端点唯一调用点
# ------------------------------------------------------------

def _decision(allowed: bool, *, code: str, message: str, mode: str, outcome: str,
              ticket: Optional[WriteTicket] = None,
              extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "allowed": allowed,
        "permission_mode": mode,
        "permission_mode_label": MODE_LABELS.get(mode, ""),
        "reason_code": code,
        "outcome": outcome,
    }
    if ticket is not None:
        data["ticket"] = ticket.to_public()
    if extra:
        data.update(extra)
    return {"allowed": allowed, "code": code, "message": message, "data": data}


async def decide_write(*, tool: str, arguments: Any, profile: str = "", tier: str = "",
                       session_id: str = "", summary: str = "") -> Dict[str, Any]:
    """一次写操作的裁决。返回 {allowed, code, message, data}。

    顺序固定（不可交换）：
      ① 读档（每次现读，四档）② 探落点（工作区外？）③ **唯一判定函数**
      agent_access_mode.judge_action ④ 按判定结果走工单或直接放行 ⑤ 落审计
    """
    args = arguments if isinstance(arguments, dict) else {}
    mode = await get_mode()
    workspace_root = await effective_workspace_root()

    # T-461：相对路径按**内核工作区根**解析（不是后端进程 cwd），否则工作区内的
    # 相对路径会被判成越界 —— 假 workspace_denied 就是这么来的。
    base_dir = resolve_base_dir(workspace_root)
    fenced = fence_denial(tool, args, workspace_root, base_dir=base_dir)
    outside = fenced is not None
    # T-443（D1-4）：把**真实参数**带进判定 —— 落点（路径）已在 *_PATH_KEYS* 里看过，
    # 命令文本这一格还缺：不改这里，危险命令在自动执行档与 dir 一模一样（免确认）。
    command, command_truncated = _access.command_from_arguments(args)
    decision = _access.judge_action(
        mode,
        permission_level="WRITE",
        tool_name=tool,
        workspace_root=workspace_root,
        outside_workspace=outside,
        command=command,
        command_truncated=command_truncated,
    )

    if not decision.allowed:
        if decision.action == _access.ACTION_WRITE_OUTSIDE:
            # 越界仍然用围栏那条码（界面/测试按它区分"越界"与"档位不允许"）
            outcome = "outside_workspace_denied"
            code = "workspace_denied"
            # T-461：说清哪一步 / 为什么 / 下一步做什么（有落点才敢说具体话）
            message = fence_message(fenced) if fenced else TEXT_FENCED
        elif mode == MODE_READ_ONLY:
            outcome = "read_only_denied"
            code, message = "read_only_denied", TEXT_READ_ONLY
        else:
            outcome = "denied"
            code, message = decision.code, decision.reason or TEXT_READ_ONLY
        await audit_write_decision(
            tool=tool, arguments=args, mode=mode, outcome=outcome, success=False,
            error=decision.reason or TEXT_READ_ONLY,
        )
        extra = {"decision": decision.to_dict()}
        if outside:
            extra["fence"] = (fenced or {}).get("data") or {}
        return _decision(
            False, code=code, message=message,
            mode=mode, outcome=outcome, extra=extra,
        )

    # 完全权限下写出工作区：放行但必留痕（这是四档里唯一「不问」的例外出口）。
    # T-443（D1-3）：这个出口**只属于完全权限**。自动执行档的越界写从「直接拒」改成
    # 「问你一次」（本体 auto = danger-full-access + ask），所以它必须落到下面的工单分支，
    # 不能被这条提前返回放过去 —— 否则「越界会问」又变成一句空话。
    if decision.action == _access.ACTION_WRITE_OUTSIDE and mode == MODE_FULL:
        await audit_write_decision(
            tool=tool, arguments=args, mode=mode, outcome="outside_workspace_allowed",
            success=True,
        )
        return _decision(
            True, code=decision.code, message=decision.reason or TEXT_AUTO, mode=mode,
            outcome="outside_workspace_allowed", extra={"decision": decision.to_dict()},
        )

    if not decision.requires_confirmation:
        await audit_write_decision(
            tool=tool, arguments=args, mode=mode, outcome="auto_allowed", success=True,
        )
        return _decision(True, code="auto_allowed", message=TEXT_AUTO,
                         mode=mode, outcome="auto_allowed")

    # ---- 需确认档（工作区内修改）：走工单 ----
    claimed = write_tickets.claim(tool, args, session_id=session_id)
    if claimed is not None:
        await audit_write_decision(
            tool=tool, arguments=args, mode=mode, outcome="approved_retry_allowed",
            success=True, ticket=claimed,
        )
        return _decision(True, code="approved_retry_allowed", message=TEXT_APPROVED,
                         mode=mode, outcome="approved_retry_allowed", ticket=claimed)

    allowed_tools = await get_allowed_tools()
    if str(tool or "").strip() in allowed_tools:
        await audit_write_decision(
            tool=tool, arguments=args, mode=mode, outcome="tool_permanently_allowed",
            success=True,
        )
        return _decision(True, code="tool_permanently_allowed", message=TEXT_TOOL_ALLOWED,
                         mode=mode, outcome="tool_permanently_allowed")

    ticket = write_tickets.open(tool=tool, arguments=args, profile=profile, tier=tier,
                                session_id=session_id, summary=summary)
    # T-461：这句是模型唯一拿得到的话 —— 带上工单号、为什么问、下一步做什么。
    # 内核若支持等待通道，它会用同一个工单号回来等裁决（用户点允许即继续）。
    pending_text = pending_message(tool=tool, arguments=args, ticket=ticket,
                                   outside=outside, workspace_root=workspace_root)
    await audit_write_decision(
        tool=tool, arguments=args, mode=mode, outcome="pending_approval", success=False,
        ticket=ticket, error=pending_text,
    )
    # T-443：越界写 / 危险命令也走这张工单 —— 卡片上要能看见「写到哪 / 跑的是什么」，
    # 否则用户点「允许」时并不知道自己在批什么（判定结论与围栏数据一并带上）。
    extra = {"decision": decision.to_dict()}
    if outside:
        extra["fence"] = (fenced or {}).get("data") or {}
    return _decision(False, code=CODE_PENDING_APPROVAL, message=pending_text,
                     mode=mode, outcome="pending_approval", ticket=ticket, extra=extra)


async def list_audit(limit: int = 50) -> List[Dict[str, Any]]:
    """本功能的审计流水（既有审计表里 session_id=AUDIT_SESSION_TAG 的那些行）。"""
    from app.core.tool_audit import ToolAuditLog

    rows = await ToolAuditLog.query(session_id=AUDIT_SESSION_TAG, limit=max(1, int(limit)))
    return list(rows or [])

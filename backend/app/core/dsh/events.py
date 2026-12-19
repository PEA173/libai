"""DSH 事件解析、增量流拼装与状态追踪。

从 dsh_bridge 巨石中剥离的事件流核心模块，包含：
- parse_dsh_event: 单条内核事件归一化
- DshStateTracker: 将 todo/goal/schedule 投影为前端事件
- DshDeltaAssembler: 思考与正文增量流拼装与去重（T-394）
- _assemble_stream_event: 生产与单测共用的流事件组装器
- map_dsh_ndjson: NDJSON 映射流水线
- load_dsh_session / remember_dsh_session: 会话状态持久化
- detect_unverified_claims: 未经验证的工具调用与声明检测（T-390）
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from app.core import paths as lzh_paths

logger = logging.getLogger(__name__)

DSH_JSON_FLAG = "--json"
DSH_SESSION_STORE_NAME = "dsh-sessions.json"
DSH_SESSION_STORE_ENV = "LZH_DSH_SESSION_STORE"
_DSH_SESSION_STORE_LIMIT = 500

# 代码执行 = 这些工具名的 tool_call（内核没有独立的「代码」事件类型）
CODE_TOOL_NAMES = frozenset(
    {
        "win_bash",
        "bash",
        "pwsh",
        "powershell",
        "shell",
        "run_code",
        "execute",
        "python",
        "cmd",
    }
)
_TOOL_SUMMARY_LIMIT = 160
_TOOL_RESULT_PREVIEW_LIMIT = 600
_PRESENTED_MAX_FILES = 16
_PRESENTED_DESC_LIMIT = 200
_TOOL_SUMMARY_KEYS = ("command", "cmd", "url", "path", "pattern", "query", "queries", "prompt", "code")

# 梨白命名角色预置（与 workbench_contract.SUBAGENT_ROLE_PRESETS 同名）。
# 委派合同要求 brief 开头第一行标「【角色：排查员】」，状态行靠它显示角色名；
# 内核 agent_child_* 事件本身不带 brief/角色，靠 tool_call 参数解析后按序配对。
SUBAGENT_ROLE_NAMES = ("排查员", "核查员", "资料员", "修复员", "审查员")
_SUBAGENT_ROLE_RE = re.compile(
    r"【\s*角色\s*[:：]\s*(" + "|".join(SUBAGENT_ROLE_NAMES) + r")\s*】"
    r"|^\s*角色\s*[:：]\s*(" + "|".join(SUBAGENT_ROLE_NAMES) + r")\b",
    re.MULTILINE,
)
_SUBAGENT_BRIEF_KEYS = ("prompt", "task", "brief", "description", "instruction", "message", "input")


def extract_subagent_role(value: object) -> str:
    """从 brief 文本/参数 dict 里解析命名角色；解析不到返回空串，不猜。"""
    if isinstance(value, dict):
        for key in ("role", "label", "name"):
            text = str(value.get(key) or "").strip()
            if text in SUBAGENT_ROLE_NAMES:
                return text
        for key in _SUBAGENT_BRIEF_KEYS:
            role = extract_subagent_role(value.get(key))
            if role:
                return role
        return ""
    if not isinstance(value, str) or not value.strip():
        return ""
    # 只认 brief 开头（前 200 字内）的角色标记，避免正文里提到角色名误判
    match = _SUBAGENT_ROLE_RE.search(value[:200])
    if not match:
        return ""
    return match.group(1) or match.group(2) or ""

_UNVERIFIED_MIN_CHARS = 8
_UNVERIFIED_CLAIM_RE = re.compile(
    r"https?://|已打开|已检索|已读取|已搜索|已抓取|已访问|已浏览|已查询"
    r"|已经?(?:写入|创建|新建|生成|保存|写好|改好|修改|删除|安装|装好|部署|执行|落盘|连接|挂载|接入|配置)"
    r"|(?:工作区|目录|本地|磁盘|文件|脚本)已存在"
    r"|(?:建好|写好|改好|装好)了|新建了|创建了|写入了"
)


def is_code_tool(tool: str) -> bool:
    """这次工具调用算不算「代码执行」（前端渲染成代码卡）。"""
    return str(tool or "").strip().lower() in CODE_TOOL_NAMES


def _one_line_preview(text: str, limit: int) -> str:
    """压成一行并截断：事件摘要只用于列表显示，全文另存。"""
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[:limit] + "..."


def _tool_param_summary(tool: str, payload: dict | None) -> str:
    """工具参数 -> 人类可读的一行摘要（不编内容：只取真实参数值）。"""
    if not isinstance(payload, dict) or not payload:
        return ""
    for key in _TOOL_SUMMARY_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return _one_line_preview(value, _TOOL_SUMMARY_LIMIT)
        if isinstance(value, list) and value:
            joined = " ".join(str(v) for v in value if str(v).strip())
            if joined.strip():
                return _one_line_preview(joined, _TOOL_SUMMARY_LIMIT)
    key, value = next(iter(payload.items()))
    return _one_line_preview(str(key) + "=" + str(value), _TOOL_SUMMARY_LIMIT)


def parse_dsh_event(obj: dict) -> list[dict]:
    """一条 '--json' 事件对象 -> 归一化事件列表（纯函数，无状态）。

    归一化类型（前端 SSE 的 data.type 就用这几个名字，与内核同名不另起别名）：
      session / thinking / content / tool_call / tool_result / presented / status / error / other
    content 对应内核的 text（整步消息）；内核的 final 也归到 final，由调用方去重
    （见 run_assistant_stream 里的 final 兜底）。
    """
    if not isinstance(obj, dict):
        return []
    kind = str(obj.get("type") or "").strip()
    if kind == "session":
        return [
            {
                "type": "session",
                "session_id": str(obj.get("sessionId") or ""),
                "cwd": str(obj.get("cwd") or ""),
            }
        ]
    if kind == "user_question":
        raw_questions = obj.get("questions")
        questions = raw_questions if isinstance(raw_questions, list) else []
        return [
            {
                "type": "user_question",
                "call_id": str(obj.get("callId") or ""),
                "questions": questions,
                "wait": obj.get("wait") if isinstance(obj.get("wait"), dict) else None,
            }
        ]
    if kind == "user_question_answered":
        return [{"type": "user_question_answered", "call_id": str(obj.get("callId") or "")}]
    if kind == "plan_mode":
        return [{"type": "plan_mode", "active": obj.get("active") is True, "outcome": str(obj.get("outcome") or "")}]
    if kind == "thinking":
        text = str(obj.get("text") or "")
        if not text.strip():
            return []
        return [{"type": "thinking", "content": text, "streamed": obj.get("streamed") is True}]
    if kind == "thinking_delta":
        text = str(obj.get("text") or "")
        if not text:
            return []
        return [{"type": "thinking", "content": text, "delta": True, "step": obj.get("step")}]
    if kind == "text":
        text = str(obj.get("text") or "")
        if not text.strip():
            return []
        return [{"type": "content", "content": text, "streamed": obj.get("streamed") is True}]
    if kind == "text_delta":
        text = str(obj.get("text") or "")
        if not text:
            return []
        return [{"type": "content", "content": text, "delta": True, "step": obj.get("step")}]
    if kind == "text_retract":
        return [{"type": "text_retract", "step": obj.get("step")}]
    if kind == "final":
        text = str(obj.get("text") or "")
        return [{"type": "final", "content": text}] if text.strip() else []
    if kind == "tool_call":
        tool = str(obj.get("tool") or "") or "tool"
        raw_input = obj.get("input")
        payload = raw_input if isinstance(raw_input, dict) else {}
        return [
            {
                "type": "tool_call",
                "tool": tool,
                "tool_call_id": str(obj.get("callId") or ""),
                "arguments": payload,
                "summary": _tool_param_summary(tool, payload),
                "kind": "code" if is_code_tool(tool) else "tool",
            }
        ]
    if kind == "tool_result":
        raw_status = str(obj.get("status") or "").strip().lower()
        ok = raw_status in ("completed", "success", "done", "ok")
        result = str(obj.get("result") or "")
        item = {
            "type": "tool_result",
            "tool_call_id": str(obj.get("callId") or ""),
            "status": "done" if ok else "error",
            # 不截断工具结果：完整结果必须到达前端与后续判断（UI 自己滚动/折叠）。
            # result_chars 仍保留原始长度，便于核对是否真的被上游截断。
            "result": result,
            "result_chars": len(result),
        }
        if "error" in obj and obj["error"] is not None:
            item["error"] = obj["error"]
        if "meta" in obj and obj["meta"] is not None:
            item["meta"] = obj["meta"]
        return [item]
    if kind == "presented":
        raw_files = obj.get("files")
        files: list[dict] = []
        for item in raw_files if isinstance(raw_files, list) else []:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            entry = {"path": path}
            desc = item.get("description")
            if isinstance(desc, str) and desc.strip():
                entry["description"] = desc.strip()[:_PRESENTED_DESC_LIMIT]
            files.append(entry)
        if not files:
            return []
        return [
            {
                "type": "presented",
                "turn": obj.get("turn"),
                "tool_call_id": str(obj.get("callId") or ""),
                "files": files[:_PRESENTED_MAX_FILES],
            }
        ]
    if kind == "agent_child_started":
        return [{
            "type": "agent_child_started",
            "run_id": str(obj.get("runId") or ""),
            "provider": str(obj.get("provider") or ""),
            "child_session_id": str(obj.get("childSessionId") or ""),
            "local": obj.get("local") is True,
            # 内核若带角色/标签/brief 就直接解析；不带则由 DshStateTracker
            # 从先行的 subagent tool_call brief 首行按序配对补上。
            "role": extract_subagent_role(obj),
        }]
    if kind == "agent_child_finished":
        return [{
            "type": "agent_child_finished",
            "run_id": str(obj.get("runId") or ""),
            "provider": str(obj.get("provider") or ""),
            "child_session_id": str(obj.get("childSessionId") or ""),
            "stop_reason": str(obj.get("stopReason") or ""),
            "last_assistant_message": str(obj.get("lastAssistantMessage") or "")[:_TOOL_RESULT_PREVIEW_LIMIT],
            "role": extract_subagent_role(obj),
        }]
    if kind in (
        "workflow_started", "workflow_phase", "workflow_log",
        "workflow_agent_started", "workflow_agent_finished", "workflow_result",
    ):
        normalized = {
            "type": kind,
            "workflow_id": str(obj.get("workflowId") or ""),
            "meta": obj.get("meta") if isinstance(obj.get("meta"), dict) else {},
            "title": str(obj.get("title") or ""),
            "message": str(obj.get("message") or "")[:_TOOL_RESULT_PREVIEW_LIMIT],
            "seq": obj.get("seq"),
            "label": str(obj.get("label") or ""),
            "phase": str(obj.get("phase") or ""),
            "child_id": str(obj.get("childId") or ""),
            "outcome": str(obj.get("outcome") or ""),
            "stop_reason": str(obj.get("stopReason") or ""),
            "error": str(obj.get("error") or ""),
            "agents_started": obj.get("agentsStarted"),
        }
        keep = {
            "workflow_started": ("workflow_id", "meta"),
            "workflow_phase": ("workflow_id", "title"),
            "workflow_log": ("workflow_id", "message"),
            "workflow_agent_started": ("workflow_id", "seq", "label", "phase", "child_id"),
            "workflow_agent_finished": ("workflow_id", "seq", "label", "phase", "child_id", "outcome"),
            "workflow_result": ("workflow_id", "stop_reason", "error", "agents_started"),
        }[kind]
        return [{"type": kind, **{k: normalized[k] for k in keep if normalized.get(k) not in (None, "")}}]
    if kind == "job_event":
        job = obj.get("job")
        return [{
            "type": "job_event",
            "job_type": str(obj.get("jobType") or ""),
            "job": job if isinstance(job, dict) else None,
        }]
    if kind == "status":
        usage = obj.get("usage")
        reason_obj = obj.get("reason")
        return [
            {
                "type": "status",
                "phase": str(obj.get("phase") or ""),
                "turn": obj.get("turn"),
                "step": obj.get("step"),
                "usage": usage if isinstance(usage, dict) else None,
                "reason": str(reason_obj.get("kind") or "") if isinstance(reason_obj, dict) else "",
            }
        ]
    if kind == "error":
        return [{"type": "error", "status": "cli_error", "reason": str(obj.get("message") or "")}]
    return [{"type": "other", "dsh_type": kind or "unknown", "event": obj}]


class DshStateTracker:
    """把 todo / goal / schedule 的工具调用与结果投影成前端状态事件（P0-7）。"""

    _GOAL_TOOLS = frozenset({"get_goal", "create_goal", "update_goal"})
    _SCHEDULE_TOOLS = frozenset(
        {"schedule_create", "schedule_list", "schedule_update", "schedule_delete"}
    )
    _GATEWAY_TOOL = "lzh_tools_call"
    _PRODUCT_PREFIX = "lzh_"

    _SUBAGENT_TOOLS = frozenset({"subagent", "subagent_fork"})

    def __init__(self) -> None:
        self._calls: dict[str, tuple[str, dict]] = {}
        # 命名角色配对：subagent tool_call 先到、agent_child_started 后到，
        # 内核事件不带 brief，按派生顺序 FIFO 配对（并行上限 4，队列封顶防串轮）。
        self._pending_roles: list[str] = []
        self._run_roles: dict[str, str] = {}

    @classmethod
    def _inner_tool(cls, name: str) -> str:
        text = str(name or "").strip()
        if text.startswith(cls._PRODUCT_PREFIX):
            return text[len(cls._PRODUCT_PREFIX):]
        return text

    def feed(self, evt: dict) -> list[dict]:
        if not isinstance(evt, dict):
            return []
        kind = str(evt.get("type") or "")
        if kind == "tool_call":
            call_id = str(evt.get("tool_call_id") or "")
            tool = str(evt.get("tool") or "")
            args = evt.get("arguments") if isinstance(evt.get("arguments"), dict) else {}
            if tool == self._GATEWAY_TOOL:
                tool = self._inner_tool(args.get("tool"))
                args = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
            if call_id and tool in self._GOAL_TOOLS | self._SCHEDULE_TOOLS | {"todo_write"}:
                self._calls[call_id] = (tool, args)
            if tool in self._SUBAGENT_TOOLS:
                role = extract_subagent_role(args)
                if role:
                    self._pending_roles.append(role)
                    del self._pending_roles[:-8]
            return self._from_call(tool, args)
        if kind in ("agent_child_started", "agent_child_finished"):
            # feed 在事件 yield 之前调用，就地补 role 字段随原事件下发，
            # 不另发一条事件（避免前端重置 startedAt/状态）。
            run_id = str(evt.get("run_id") or "")
            if kind == "agent_child_started":
                if not evt.get("role") and self._pending_roles:
                    evt["role"] = self._pending_roles.pop(0)
                if run_id and evt.get("role"):
                    self._run_roles[run_id] = str(evt["role"])
            else:
                if not evt.get("role") and run_id:
                    evt["role"] = self._run_roles.pop(run_id, "")
                else:
                    self._run_roles.pop(run_id, None)
            return []
        if kind == "tool_result":
            call_id = str(evt.get("tool_call_id") or "")
            raw_tool = str(evt.get("tool") or "")
            known_tool, args = self._calls.pop(call_id, ("", {}))
            tool = known_tool or self._inner_tool(raw_tool)
            data = _state_json(evt.get("result"))
            if raw_tool == self._GATEWAY_TOOL:
                data = _unwrap_gateway_result(data)
                if data is None:
                    return []
            return self._from_result(tool, args, evt, data)
        return []

    @staticmethod
    def _from_call(tool: str, args: dict) -> list[dict]:
        if tool == "todo_write":
            todos = _normalize_todos(args.get("todos"))
            return [{"type": "todo", "todos": todos, "counts": _todo_counts(todos)}]
        if tool == "create_goal":
            objective = str(args.get("objective") or "").strip()
            return [{"type": "goal", "goal": None, "pending": True,
                     "objective": objective}] if objective else []
        if tool == "schedule_create":
            title = str(args.get("title") or "").strip()
            prompt = str(args.get("prompt") or "").strip()
            return [{"type": "schedule", "action": "create", "pending": True,
                     "item": None, "items": [], "title": title, "prompt": prompt}]
        return []

    def _from_result(self, tool: str, args: dict, evt: dict, data=None) -> list[dict]:
        if str(evt.get("status") or "") == "error":
            return []
        if data is None:
            data = _state_json(evt.get("result"))
        if tool in self._GOAL_TOOLS and isinstance(data, dict) and "goal" in data:
            goal = data.get("goal")
            return [{"type": "goal", "goal": goal if isinstance(goal, dict) else None}]
        if tool == "schedule_list":
            records = data.get("items") if isinstance(data, dict) else data
            items = [item for item in (_normalize_schedule(raw) for raw in (records or [])) if item]
            return [{"type": "schedule", "action": "list", "items": items,
                     "item": None, "id": ""}]
        if tool in ("schedule_create", "schedule_update") and isinstance(data, dict):
            raw_item = data.get("item") if isinstance(data.get("item"), dict) else data
            item = _normalize_schedule(raw_item)
            if item:
                return [{"type": "schedule", "action": tool.split("_", 1)[1],
                          "items": [], "item": item, "id": item["id"]}]
        if tool == "schedule_delete":
            raw = data if isinstance(data, dict) else {}
            schedule_id = str(raw.get("id") or args.get("id") or "").strip()
            if schedule_id:
                return [{"type": "schedule", "action": "delete", "items": [],
                         "item": None, "id": schedule_id}]
        return []


def _state_json(raw):
    """tool_result 的文本内容 -> 结构化值（不是 JSON 就返回 None）。"""
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _unwrap_gateway_result(data):
    """lzh_tools_call 的返回 -> 内层工具的真实结果（失败返回 None）。"""
    if not isinstance(data, dict):
        return None
    if data.get("success") is False:
        return None
    inner = data.get("data")
    if isinstance(inner, dict) and "result" in inner:
        return inner.get("result")
    return None


def _normalize_todos(raw) -> list[dict]:
    todos: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()
        status = str(item.get("status") or "").strip()
        if content and status in ("pending", "in_progress", "completed"):
            todos.append({"content": content, "status": status})
    return todos


def _todo_counts(todos: list[dict]) -> dict:
    return {
        "pending": sum(1 for t in todos if t["status"] == "pending"),
        "inProgress": sum(1 for t in todos if t["status"] == "in_progress"),
        "completed": sum(1 for t in todos if t["status"] == "completed"),
    }


def _normalize_schedule(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    schedule_id = str(raw.get("id") or "").strip()
    if not schedule_id:
        return None
    item: dict = {"id": schedule_id}
    for key in ("title", "prompt", "scheduledAt", "state", "kind"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            item[key] = value.strip()
    every = raw.get("everySeconds")
    if isinstance(every, (int, float)) and not isinstance(every, bool):
        item["everySeconds"] = every
    return item


class DshDeltaAssembler:
    """T-394：内核增量事件（text_delta / thinking_delta）的拼装与去重。"""

    def __init__(self) -> None:
        self._sent: dict[tuple[str, int], str] = {}
        self.step = -1

    def note(self, kind: str, step, text: str) -> None:
        if not isinstance(step, int) or isinstance(step, bool):
            step = self.step
        if step < 0:
            return
        self.step = step
        key = (kind, step)
        self._sent[key] = self._sent.get(key, "") + text

    def sent(self, kind: str, step=None) -> str:
        return self._sent.get((kind, self.step if step is None else step), "")

    def reset(self, kind: str, step=None) -> None:
        key = (kind, self.step if step is None else step)
        self._sent.pop(key, None)

    def settle(self, kind: str, evt: dict) -> dict | None:
        text = str(evt.get("content") or "")
        clean = {k: v for k, v in evt.items() if k != "streamed"}
        acc = self.sent(kind)
        if not acc:
            return clean
        if text == acc:
            self.reset(kind)
            return None
        if evt.get("streamed") is True and acc.startswith(text):
            # 内核声明「已流式」的步骤快照可能只是已下发内容的旧前缀
            # （max-tokens 截断 / 分段提交时实测出现：快照 3273 字 < 增量 11372 字）。
            # 再发一次会在前端拼出重复段落，这里按幂等快照丢掉。
            self.reset(kind)
            return None
        self.reset(kind)
        if text.startswith(acc):
            rest = text[len(acc):]
            if not rest:
                return None
            clean["content"] = rest
        return clean


def _assemble_stream_event(evt: dict, assembler: DshDeltaAssembler) -> dict | None:
    """一条归一化事件 -> 要往 SSE 下发的那一条（None = 吃掉不下发）。"""
    kind = evt.get("type")
    if kind == "content":
        text = str(evt.get("content") or "")
        if evt.get("delta"):
            assembler.note("text", evt.get("step"), text)
            return {"type": "content", "content": text} if text else None
        settled = assembler.settle("text", evt)
        if settled is None or not str(settled.get("content") or ""):
            return None
        return settled
    if kind == "thinking":
        text = str(evt.get("content") or "")
        if evt.get("delta"):
            assembler.note("thinking", evt.get("step"), text)
            return {"type": "thinking", "content": text} if text else None
        settled = assembler.settle("thinking", evt)
        if settled is None or not str(settled.get("content") or "").strip():
            return None
        return settled
    if kind == "text_retract":
        assembler.reset("text", evt.get("step"))
        assembler.reset("thinking", evt.get("step"))
        return None
    return evt


def map_dsh_ndjson(text: str) -> list[dict]:
    """把一段 NDJSON 文本映射成归一化事件（单测与排障用；无状态）。"""
    events: list[dict] = []
    seen_final = False
    assembler = DshDeltaAssembler()
    state_tracker = DshStateTracker()
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            events.append({"type": "other", "dsh_type": "unparsable", "event": {"raw": line[:400]}})
            continue
        for evt in parse_dsh_event(obj):
            assembled = _assemble_stream_event(evt, assembler)
            if assembled is None:
                continue
            if assembled.get("type") == "final":
                seen_final = True
            events.append(assembled)
            events.extend(state_tracker.feed(assembled))
    if seen_final:
        events.append({"type": "done"})
    return events


def _session_store_path() -> Path:
    override = (os.environ.get(DSH_SESSION_STORE_ENV) or "").strip()
    if override:
        return Path(override)
    return Path(lzh_paths.DATA_DIR) / DSH_SESSION_STORE_NAME


def load_dsh_session(chat_session_id: str) -> str:
    """取这个会话已经领养的内核 session id（没有 -> 空串，由内核新建）。"""
    key = str(chat_session_id or "").strip()
    if not key:
        return ""
    path = _session_store_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get(key) or "")


def remember_dsh_session(chat_session_id: str, dsh_session_id: str) -> bool:
    """记下这个会话领养的内核 session id（原子写；失败只记日志，不打断对话）。"""
    key = str(chat_session_id or "").strip()
    value = str(dsh_session_id or "").strip()
    if not key or not value:
        return False
    path = _session_store_path()
    data: dict[str, str] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = {str(k): str(v) for k, v in raw.items() if str(v or "").strip()}
    except (OSError, ValueError):
        data = {}
    data.pop(key, None)
    data[key] = value
    while len(data) > _DSH_SESSION_STORE_LIMIT:
        data.pop(next(iter(data)), None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("[dsh] 会话 id 落盘失败（%s），本轮仍按新会话继续", type(exc).__name__)
        return False
    return True


def detect_unverified_claims(answer: str, tool_call_count: int) -> bool:
    """本轮零工具调用却声称打开/检索/读取或给出链接 => 内容未经工具验证。"""
    try:
        calls = int(tool_call_count or 0)
    except (TypeError, ValueError):
        calls = 0
    if calls > 0:
        return False
    text = (answer or "").strip()
    if len(text) < _UNVERIFIED_MIN_CHARS:
        return False
    return bool(_UNVERIFIED_CLAIM_RE.search(text))

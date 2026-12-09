"""
P1-3：工具结果呈现层（结构化视图）。

DSH 原生工具的 `tool_result` 只有 `status` / `result` 两个字段；`bash` 的退出码、
`read` 的截断、`write` 的落点、`subagent`/`workflow` 的阶段全埋在纯文本里，
前端只能原样甩一段 pre。这里把**能从结果文本里确定的事实**抽成结构化字段：

- 确定性优先：抽不出来就留空，绝不猜一个默认值（`exit_code=0` 这种假值会让
  失败看起来像成功）。
- 只给结论与预览，不回传加工后的全文（全文仍由原 `result` 字段承载）。
- 纯函数、无 IO，方便逐种 view 单测。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

#: 预览长度（界面折叠态只显示这一小段；展开态仍用原 result）
RESULT_PREVIEW_CHARS = 800
#: 只有这些“可能大量输出”的工具才需要检查上游截断标记；
#: MCP/通用工具的 JSON 里出现 truncated 字样不代表结果被截断，不能误标。
_TRUNCATION_AWARE_KINDS = frozenset({"shell", "file_read", "search"})

_EXIT_CODE_RE = re.compile(
    r"(?:exit\s*code|exitCode|退出码|process\s+exited\s+with\s+(?:code|status))"
    r"\s*[:=：]?\s*(-?\d+)",
    re.IGNORECASE,
)
_SIGNAL_RE = re.compile(r"(?:signal|被杀信号|killed\s+by\s+signal)\s*[:=：]?\s*([A-Za-z0-9_]+)", re.IGNORECASE)
_TRUNCATED_RE = re.compile(
    r"(?:truncated|已截断|被截断|省略了|内容过长|output\s+clipped)", re.IGNORECASE
)
_PATH_TOKEN_RE = re.compile(r"(?:[A-Za-z]:)?[A-Za-z0-9_./\\\-\u4e00-\u9fff]{3,260}")
_PATH_EXTS = frozenset({
    "md", "markdown", "txt", "json", "jsonl", "yaml", "yml", "toml", "ini", "csv",
    "py", "pyi", "ts", "tsx", "js", "jsx", "vue", "html", "css", "scss", "less",
    "go", "rs", "java", "kt", "c", "h", "cpp", "hpp", "cs", "rb", "php", "xml",
    "sh", "ps1", "bat", "cmd", "sql", "log", "lock", "env",
})

_SHELL_TOOLS = frozenset({"bash", "pwsh", "shell", "win_bash", "terminal", "run_command", "exec_command"})
_READ_TOOLS = frozenset({"read", "read_file", "read_many_files", "read_chapter", "lzh_read_chapter"})
_WRITE_TOOLS = frozenset({
    "write", "write_file", "edit", "apply_patch", "multi_edit", "patch",
    "lzh_save_chapter_content", "lzh_update_outline",
})
_SEARCH_TOOLS = frozenset({"grep", "glob", "search", "find", "search_files"})
_SUBAGENT_TOOLS = frozenset({
    "subagent", "subagent_fork", "subagent_list_agents", "list_agents", "invoke_subagent",
})
_TODO_TOOLS = frozenset({"todo_write", "todo_read"})
_GOAL_TOOLS = frozenset({"create_goal", "get_goal", "update_goal"})
_SCHEDULE_TOOLS = frozenset({"schedule_create", "schedule_list", "schedule_update", "schedule_delete", "schedule_get"})
_WORKFLOW_TOOLS = frozenset({"workflow", "workflow_create", "workflow_run", "workflow_status"})
_PRESENT_TOOLS = frozenset({"present", "present_file", "deliverable", "deliverables"})
_ASK_TOOLS = frozenset({"ask_user_question", "exit_plan_mode"})


def _kind_of(tool: str) -> str:
    name = (tool or "").strip().lower()
    if name in _SHELL_TOOLS or name.startswith("terminal_"):
        return "shell"
    if name in _READ_TOOLS:
        return "file_read"
    if name in _WRITE_TOOLS:
        return "file_write"
    if name in _SEARCH_TOOLS:
        return "search"
    if name in _SUBAGENT_TOOLS:
        return "subagent"
    if name in _TODO_TOOLS:
        return "todo"
    if name in _GOAL_TOOLS:
        return "goal"
    if name in _SCHEDULE_TOOLS:
        return "schedule"
    if name in _WORKFLOW_TOOLS:
        return "workflow"
    if name in _PRESENT_TOOLS:
        return "present"
    if name in _ASK_TOOLS:
        return "ask"
    return "generic"


def _first_path(text: str) -> str:
    """从结果文本里取第一条像文件路径的 token（只认带白名单扩展名的）。"""
    for match in _PATH_TOKEN_RE.finditer(text or ""):
        token = match.group(0).strip().strip("`'\".,:;()[]<>，。；：！？、）】」》")
        norm = token.replace("\\", "/")
        if norm.startswith("/") or norm.startswith("."):
            continue
        last = norm.rsplit("/", 1)[-1]
        if "." not in last:
            continue
        ext = last.rsplit(".", 1)[-1].lower()
        if ext in _PATH_EXTS:
            return token
    return ""


def _paths(text: str, limit: int = 5) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for match in _PATH_TOKEN_RE.finditer(text or ""):
        token = match.group(0).strip().strip("`'\".,:;()[]<>，。；：！？、）】」》")
        norm = token.replace("\\", "/")
        if norm.startswith("/") or norm.startswith("."):
            continue
        last = norm.rsplit("/", 1)[-1]
        if "." not in last:
            continue
        ext = last.rsplit(".", 1)[-1].lower()
        if ext not in _PATH_EXTS:
            continue
        if norm in seen:
            continue
        seen.add(norm)
        out.append(token)
        if len(out) >= limit:
            break
    return out


def _error_kind(status: str, text: str, exit_code: Optional[int]) -> str:
    if (status or "").lower() not in ("error", "cancelled", "timeout"):
        return ""
    low = (text or "").lower()
    if any(k in low for k in ("permission denied", "not allowed", "forbidden", "权限不足", "没有权限", "denied")):
        return "permission"
    if any(k in low for k in ("not found", "no such file", "不存在", "未找到", "404")):
        return "not_found"
    if any(k in low for k in ("timeout", "timed out", "超时")):
        return "timeout"
    if any(k in low for k in ("econn", "network", "dns", "unreachable", "connect error", "连接失败")):
        return "network"
    if exit_code is not None:
        return "exit_code"
    return "unknown"


def build_tool_result_view(
    tool: str,
    status: str,
    result: Any,
    duration_ms: Any = None,
) -> Dict[str, Any]:
    """构造 tool_result 的结构化视图（纯函数）。抽不出的字段一律留空。"""
    text = "" if result is None else str(result)
    kind = _kind_of(tool)
    exit_code = None
    m = _EXIT_CODE_RE.search(text)
    if m:
        try:
            exit_code = int(m.group(1))
        except (TypeError, ValueError):
            exit_code = None

    signal = ""
    ms = _SIGNAL_RE.search(text)
    if ms:
        signal = ms.group(1).upper()

    # 只认结果文本里的显式截断标记；不再用长度阈值猜测。
    # 长结果本身不是错误，MCP 的 tools/list 等 JSON 经常上万字符，误标“截断”会误导模型。
    truncated = kind in _TRUNCATION_AWARE_KINDS and bool(_TRUNCATED_RE.search(text))
    error_kind = _error_kind(status, text, exit_code)

    view: Dict[str, Any] = {
        "kind": kind,
        "result_chars": len(text),
        "result_preview": text[:RESULT_PREVIEW_CHARS],
        "truncated": truncated,
    }
    if isinstance(duration_ms, (int, float)) and duration_ms >= 0:
        view["duration_ms"] = round(float(duration_ms), 1)
    if exit_code is not None:
        view["exit_code"] = exit_code
    if signal:
        view["signal"] = signal
    if error_kind:
        view["error_kind"] = error_kind

    if kind == "file_read":
        path = _first_path(text)
        if path:
            view["path"] = path
    elif kind == "file_write" or kind == "present":
        paths = _paths(text)
        if paths:
            view["artifacts"] = paths
    elif kind == "search":
        # 不猜命中数：文本里的 "3 matches" 各家格式不一，猜错比不显示更糟
        paths = _paths(text, limit=8)
        if paths:
            view["matches"] = paths

    return view

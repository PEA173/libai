"""P1-3：工具结果结构化视图（纯函数）验收用例。

原则：能从结果文本确定的事实才抽；抽不出来就留空，绝不补默认值。
"""
from app.core.tool_result_view import build_tool_result_view


def test_bash_退出码_1_与错误类别():
    view = build_tool_result_view(
        "bash", "error",
        "Command failed: pytest\nExit code: 1\n2 failed, 3 passed",
        123.4,
    )
    assert view["kind"] == "shell"
    assert view["exit_code"] == 1
    assert view["error_kind"] == "exit_code"
    assert view["duration_ms"] == 123.4
    assert view["result_chars"] > 0
    assert "Exit code: 1" in view["result_preview"]


def test_bash_信号杀进程():
    view = build_tool_result_view("pwsh", "error", "Process killed by signal SIGKILL", 3.0)
    assert view["kind"] == "shell"
    assert view["signal"] == "SIGKILL"


def test_超时与权限与找不到():
    assert build_tool_result_view("bash", "error", "Command timed out after 30s")["error_kind"] == "timeout"
    assert build_tool_result_view("bash", "error", "permission denied: /root/x")["error_kind"] == "permission"
    assert build_tool_result_view("bash", "error", "no such file or directory")["error_kind"] == "not_found"


def test_read_截断标记与路径():
    view = build_tool_result_view("read", "done", "path: backend/app/api/ai.py\n...(truncated, 12000 chars)")
    assert view["kind"] == "file_read"
    assert view["truncated"] is True
    assert view["path"].endswith("ai.py")


def test_write_落点_artifacts():
    view = build_tool_result_view(
        "write", "done", "Successfully wrote file: G:/repo/backend/app/api/ai.py", 10,
    )
    assert view["kind"] == "file_write"
    assert any(p.endswith("ai.py") for p in view["artifacts"])


def test_present_与_search_路径():
    present = build_tool_result_view("present", "done", "Presented backend/app/api/ai.py")
    assert present["kind"] == "present"
    assert any(p.endswith("ai.py") for p in present["artifacts"])

    search = build_tool_result_view(
        "grep", "done",
        "backend/app/api/ai.py:1\nbackend/app/services/trace_event_bus.py:2",
    )
    assert search["kind"] == "search"
    assert len(search["matches"]) == 2


def test_子代理_待办_目标_定时_工作流_提问():
    for tool, kind in [
        ("subagent", "subagent"),
        ("todo_write", "todo"),
        ("update_goal", "goal"),
        ("schedule_create", "schedule"),
        ("workflow", "workflow"),
        ("ask_user_question", "ask"),
    ]:
        assert build_tool_result_view(tool, "done", "ok")["kind"] == kind


def test_成功结果不许伪造错误字段():
    view = build_tool_result_view("bash", "done", "hello\nExit code: 0")
    assert view["kind"] == "shell"
    assert view["exit_code"] == 0
    assert "error_kind" not in view
    assert view["truncated"] is False


def test_超长结果不再按长度误标_truncated_但保留预览():
    text = "x" * 20000
    view = build_tool_result_view("read", "done", text)
    assert view["truncated"] is False
    assert len(view["result_preview"]) == 800
    assert view["result_chars"] == 20000


def test_mcp_长结果里的_truncated_字样不算截断():
    """MCP tools/list 等 JSON 自带 truncated 字段，不能因此给用户/模型标“截断”。"""
    text = '{"tools":[{"name":"read","inputSchema":{"properties":{"truncated":{"type":"boolean"}}}}]}' * 200
    view = build_tool_result_view("mcp_wechat-chat_wechat_get_messages", "done", text)
    assert view["kind"] == "generic"
    assert view["truncated"] is False
    assert view["result_chars"] > 12000


def test_未知工具只给通用视图():
    view = build_tool_result_view("some_future_tool", "done", "ok")
    assert view["kind"] == "generic"
    assert "exit_code" not in view
    assert view["result_chars"] == 2

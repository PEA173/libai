"""P0 修复回归：事件序号单调 + 工具事件继承 turn/step。

这些测试只钉住“日志可用性”的两条底线：
- 同一进程内 append 的 seq 必须严格递增，否则 fork(upto_seq) 会切进同一毫秒；
- execute_and_audit 写 tool/call、tool/result 时必须带上 contextvar 里的 turn/step，
  否则回放只能看到工具调用、不知道属于哪一轮。
"""
from __future__ import annotations

import pytest

from app.core import session_journal


@pytest.mark.asyncio
async def test_append_seq_is_strictly_increasing(tmp_path, monkeypatch):
    monkeypatch.setattr(session_journal, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(session_journal, "_ENABLED", True)

    sid = "audit-seq-test"
    for i in range(5):
        await session_journal.append(sid, "user/message", {"content": f"m{i}"})

    events = session_journal.read(sid)
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs), "同一毫秒内 append 不得共享 seq"


@pytest.mark.asyncio
async def test_tool_event_inherits_turn_and_step(monkeypatch):
    from app.core import agent_runtime

    captured = []

    async def fake_append(session_id, event_type, payload=None, **kwargs):
        captured.append((session_id, event_type, payload, kwargs))

    monkeypatch.setattr(session_journal, "append", fake_append)

    session_journal.set_current_session("s-audit")
    session_journal.set_current_turn("t7")
    session_journal.set_current_step("st3")
    try:
        await agent_runtime._journal_tool_event("tool/call", "file_read", "call-1", arguments="{}")
    finally:
        session_journal.set_current_turn("")
        session_journal.set_current_step("")
        session_journal.set_current_session("")

    assert captured, "工具事件必须落盘"
    sid, etype, payload, kwargs = captured[0]
    assert sid == "s-audit" and etype == "tool/call"
    assert payload["name"] == "file_read" and payload["call_id"] == "call-1"
    assert kwargs["turn_id"] == "t7"
    assert kwargs["step_id"] == "st3"


@pytest.mark.asyncio
async def test_assistant_loop_writes_turn_step_tagged_events(tmp_path, monkeypatch):
    """集成：带 session_id 跑一轮工具循环，事件流必须有 turn/step 归属。"""
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop

    monkeypatch.setattr(session_journal, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(session_journal, "_ENABLED", True)

    meta = [{
        "name": "web_search", "description": "搜索互联网", "category": "search",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        "permission_level": "READ",
    }]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names",
                        classmethod(lambda cls: {"web_search"}))
    monkeypatch.setattr(AgentToolRegistry, "get_tools_metadata_by_permission",
                        classmethod(lambda cls, level: meta if level == "READ" else []))
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "web_search": {"name": "web_search", "permission_level": "READ"},
    })

    async def fake_execute(cls, name, args, preview_mode=False):
        return {"success": True, "data": {"results": [{"title": "t", "url": "https://e.test"}]}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))

    rounds = [
        {"content": "", "tool_calls": [{"id": "call-1", "name": "web_search", "arguments": {"query": "x"}}]},
        {"content": "<DONE>", "tool_calls": []},
    ]

    async def fake_llm(messages, **kwargs):
        return rounds.pop(0)

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)

    async def emit(event_type, data):
        yield f"data: {event_type}\n\n"

    outcome = AssistantToolOutcome()
    async for _ in run_assistant_tool_loop(
        user_message="搜一下", history_messages=[], novel_id=None,
        emit=emit, outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        session_id="audit-integration", max_rounds=3,
    ):
        pass

    events = session_journal.read("audit-integration")
    types = [e["type"] for e in events]
    assert "session/start" in types
    assert "user/message" in types
    assert "request/header" in types
    assert "tool/call" in types and "tool/result" in types
    assert "turn/start" in types and "step/start" in types
    for etype in ("user/message", "tool/call", "tool/result"):
        rows = [e for e in events if e["type"] == etype]
        assert rows and all(e.get("turn_id") for e in rows), f"{etype} 必须带 turn_id"
    tool_rows = [e for e in events if e["type"] == "tool/call"]
    assert all(e.get("step_id") for e in tool_rows), "tool/call 必须带 step_id"


@pytest.mark.asyncio
async def test_assistant_context_can_come_from_event_log(tmp_path, monkeypatch):
    """ASSISTANT_CONTEXT_FROM_LOG=1 时，模型输入来自事件流，不再用前端 history。"""
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop

    monkeypatch.setattr(session_journal, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(session_journal, "_ENABLED", True)
    # 不设环境变量：验证“默认”就来自事件流；=0 才回退前端 history。
    monkeypatch.delenv("ASSISTANT_CONTEXT_FROM_LOG", raising=False)

    meta = [{
        "name": "web_search", "description": "search", "category": "search",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        "permission_level": "READ",
    }]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: {"web_search"}))
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "web_search": {"name": "web_search", "permission_level": "READ"},
    })

    await session_journal.append("audit-context-log", "user/message", {"content": "OLD-USER"}, turn_id="t0")
    await session_journal.append("audit-context-log", "assistant/message", {"content": "OLD-ANSWER"}, turn_id="t0", step_id="s0")

    captured = {}

    async def fake_llm(messages, **kwargs):
        captured["messages"] = [m.get("content", "") for m in messages]
        return {"content": "<DONE>", "tool_calls": []}

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)

    async def emit(event_type, data):
        yield f"data: {event_type}\n\n"

    async for _ in run_assistant_tool_loop(
        user_message="NEW-USER", history_messages=[{"role": "user", "content": "SHOULD_NOT_APPEAR"}],
        novel_id=None, emit=emit, outcome=AssistantToolOutcome(),
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        session_id="audit-context-log", max_rounds=2,
    ):
        pass

    joined = "\n".join(captured.get("messages") or [])
    assert "OLD-USER" in joined, "事件流里的历史应进入模型输入"
    assert "OLD-ANSWER" in joined
    assert "NEW-USER" in joined
    assert "SHOULD_NOT_APPEAR" not in joined, "开关打开后不得再混入前端 history"


@pytest.mark.asyncio
async def test_async_tool_timeout_returns_structured_error():
    import asyncio

    from app.core.agent_tool_registry import AgentToolRegistry

    async def slow_tool():
        await asyncio.sleep(1.0)
        return {"ok": True}

    name = "audit_slow_tool"
    AgentToolRegistry.register_tool(
        name=name, description="slow", func=slow_tool, schema={},
        category="test", permission_level="READ", timeout=0.01,
    )
    try:
        out = await AgentToolRegistry.execute_tool(name, {})
    finally:
        AgentToolRegistry.unregister_tool(name)

    assert out["success"] is False
    assert out["timeout"] is True
    assert "超时" in out["error"]


@pytest.mark.asyncio
async def test_parallel_read_tools_overlap(tmp_path, monkeypatch):
    """P0-4：同轮多个 READ 工具应并行；写/确认仍串行。"""
    import asyncio

    import app.core.assistant_tool_loop as atl
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop

    monkeypatch.setattr(session_journal, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(session_journal, "_ENABLED", True)
    monkeypatch.setattr(atl, "ASSISTANT_TOOL_NAMES", ["pa", "pb"])

    meta = [
        {"name": "pa", "description": "a", "category": "test",
         "parameters": {"type": "object", "properties": {}}, "permission_level": "READ"},
        {"name": "pb", "description": "b", "category": "test",
         "parameters": {"type": "object", "properties": {}}, "permission_level": "READ"},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names",
                        classmethod(lambda cls: {"pa", "pb"}))
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "pa": {"name": "pa", "permission_level": "READ"},
        "pb": {"name": "pb", "permission_level": "READ"},
    })

    a_started, b_started = asyncio.Event(), asyncio.Event()

    async def fake_execute(cls, name, args, preview_mode=False):
        if name == "pa":
            a_started.set()
            try:
                await asyncio.wait_for(b_started.wait(), timeout=0.8)
            except asyncio.TimeoutError:
                return {"success": False, "error": "serial"}
            return {"success": True, "data": "a"}
        b_started.set()
        try:
            await asyncio.wait_for(a_started.wait(), timeout=0.8)
        except asyncio.TimeoutError:
            return {"success": False, "error": "serial"}
        return {"success": True, "data": "b"}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))

    rounds = [
        {"content": "", "tool_calls": [
            {"id": "pa1", "name": "pa", "arguments": {}},
            {"id": "pb1", "name": "pb", "arguments": {}},
        ]},
        {"content": "<DONE>", "tool_calls": []},
    ]

    async def fake_llm(messages, **kwargs):
        return rounds.pop(0)

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)

    async def emit(event_type, data):
        yield f"data: {event_type}\n\n"

    outcome = AssistantToolOutcome()
    async for _ in run_assistant_tool_loop(
        user_message="parallel", history_messages=[], novel_id=None,
        emit=emit, outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        session_id="parallel-test", max_rounds=2,
    ):
        pass

    assert outcome.tool_calls_executed == 2
    assert outcome.kb_extra_context, "两个工具的结果都应进入上下文"
    assert "serial" not in "\n".join(outcome.kb_extra_context), "串行会让第一个工具等超时"
@pytest.mark.asyncio
async def test_thread_safe_sync_tool_timeout():
    """P1-10：显式 thread_safe 的同步工具可超时，普通同步工具不走线程池。"""
    import time

    from app.core.agent_tool_registry import AgentToolRegistry

    def slow_sync():
        time.sleep(0.2)
        return {"ok": True}

    name = "audit_slow_sync"
    AgentToolRegistry.register_tool(
        name=name, description="slow sync", func=slow_sync, schema={},
        category="test", permission_level="READ", timeout=0.01, thread_safe=True,
    )
    try:
        out = await AgentToolRegistry.execute_tool(name, {})
    finally:
        AgentToolRegistry.unregister_tool(name)

    assert out["success"] is False
    assert out["timeout"] is True


@pytest.mark.asyncio
async def test_workflow_runs_only_read_tools():
    """P0-4：线性 workflow 只允许 READ，写工具直接拒绝。"""
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.workflow_runtime import run_workflow

    AgentToolRegistry.register_tool(
        name="wf_read_probe", description="read", func=lambda: {"ok": True},
        schema={}, category="test", permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="wf_write_probe", description="write", func=lambda: {"ok": True},
        schema={}, category="test", permission_level="WRITE",
    )
    try:
        ok = await run_workflow([{"tool": "wf_read_probe", "arguments": {}}])
        assert ok["success"] is True
        assert ok["count"] == 1

        rejected = await run_workflow([{"tool": "wf_write_probe", "arguments": {}}])
        assert rejected["success"] is False
        assert "只读" in rejected["error"]
    finally:
        AgentToolRegistry.unregister_tool("wf_read_probe")
        AgentToolRegistry.unregister_tool("wf_write_probe")


@pytest.mark.asyncio
async def test_job_defer_persists_queued_then_runs(tmp_path, monkeypatch):
    """P0-4：defer 作业只入队；job_run_queued 才执行。"""
    from app.core import job_runtime
    from app.core.agent_tool_registry import AgentToolRegistry

    monkeypatch.setattr(job_runtime, "_JOBS_FILE", tmp_path / "jobs.json")
    AgentToolRegistry.register_tool(
        name="job_queue_probe", description="read", func=lambda: {"ok": True},
        schema={}, category="test", permission_level="READ",
    )
    try:
        started = await job_runtime.job_start("job_queue_probe", {}, defer=True)
        assert started["status"] == "queued"
        assert job_runtime.job_status(started["job_id"])["job"]["status"] == "queued"
        assert (tmp_path / "jobs.json").is_file()

        ran = await job_runtime.job_run_queued()
        assert ran["success"] is True
        assert ran["started"] == 1
        assert job_runtime.job_status(started["job_id"])["job"]["status"] == "completed"
    finally:
        AgentToolRegistry.unregister_tool("job_queue_probe")


@pytest.mark.asyncio
async def test_workflow_dag_orders_by_depends_on_and_rejects_cycle():
    """P0-4：workflow 支持 depends_on 拓扑排序，循环依赖显式报错。"""
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.workflow_runtime import run_workflow

    calls = []
    AgentToolRegistry.register_tool(
        name="dag_a", description="a", func=lambda: calls.append("a") or {"ok": True},
        schema={}, category="test", permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="dag_b", description="b", func=lambda: calls.append("b") or {"ok": True},
        schema={}, category="test", permission_level="READ",
    )
    try:
        out = await run_workflow([
            {"id": "b", "tool": "dag_b", "depends_on": ["a"]},
            {"id": "a", "tool": "dag_a"},
        ])
        assert out["success"] is True
        assert calls == ["a", "b"]

        cyc = await run_workflow([
            {"id": "x", "tool": "dag_a", "depends_on": ["y"]},
            {"id": "y", "tool": "dag_b", "depends_on": ["x"]},
        ])
        assert cyc["success"] is False
        assert "循环" in cyc["error"]
    finally:
        AgentToolRegistry.unregister_tool("dag_a")
        AgentToolRegistry.unregister_tool("dag_b")


@pytest.mark.asyncio
async def test_job_start_runs_only_read_tools(tmp_path, monkeypatch):
    """P0-4：后台作业只允许 READ，且能查询完成态。"""
    import asyncio

    from app.core import job_runtime
    from app.core.agent_tool_registry import AgentToolRegistry

    monkeypatch.setattr(job_runtime, "_JOBS_FILE", tmp_path / "jobs.json")

    async def probe():
        await asyncio.sleep(0.01)
        return {"ok": True}

    AgentToolRegistry.register_tool(
        name="job_read_probe", description="read", func=probe,
        schema={}, category="test", permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_write_probe", description="write", func=lambda: {"ok": True},
        schema={}, category="test", permission_level="WRITE",
    )
    try:
        started = await job_runtime.job_start("job_read_probe", {})
        assert started["success"] is True
        job_id = started["job_id"]
        for _ in range(100):
            state = job_runtime.job_status(job_id)
            if state.get("job", {}).get("status") != "running":
                break
            await asyncio.sleep(0.01)
        assert state["job"]["status"] == "completed"
        assert state["job"]["result"]["success"] is True

        rejected = await job_runtime.job_start("job_write_probe", {})
        assert rejected["success"] is False
        assert "只读" in rejected["error"]
    finally:
        AgentToolRegistry.unregister_tool("job_read_probe")
        AgentToolRegistry.unregister_tool("job_write_probe")


def test_llm_cache_key_includes_sampling_and_tools():
    """P2-12：top_p/max_tokens/tools/session_type 不同不得共享缓存。"""
    from app.core.llm_helper import _make_cache_key

    msgs = [{"role": "user", "content": "same"}]
    base = _make_cache_key(msgs, "m", 0.7, top_p=0.9, max_tokens=1000, tools=[])
    assert base == _make_cache_key(msgs, "m", 0.7, top_p=0.9, max_tokens=1000, tools=[])
    assert base != _make_cache_key(msgs, "m", 0.7, top_p=0.5, max_tokens=1000, tools=[])
    assert base != _make_cache_key(msgs, "m", 0.7, top_p=0.9, max_tokens=2000, tools=[])
    assert base != _make_cache_key(
        msgs, "m", 0.7, top_p=0.9, max_tokens=1000,
        tools=[{"type": "function", "function": {"name": "x"}}],
    )
    assert base != _make_cache_key(msgs, "m", 0.7, top_p=0.9, max_tokens=1000, tools=[], session_type="sandbox")
    assert base != _make_cache_key(msgs, "m", 0.7, top_p=0.9, max_tokens=1000, tools=[], seed=42)
    assert base != _make_cache_key(msgs, "m", 0.7, top_p=0.9, max_tokens=1000, tools=[], num_ctx=8192)


def test_iteration_budget_has_token_dimension():
    from app.core.agent_runtime import IterationBudget

    b = IterationBudget(max_iterations=3, max_tokens=1000)
    assert b.compression_trigger == 800
    b.observe_tokens(799)
    assert b.tokens_exhausted is False
    b.observe_tokens(1000)
    assert b.tokens_exhausted is True
    assert b.remaining_tokens == 0

    child = b.create_child_budget(2)
    assert child.max_tokens == 1000
    assert child.remaining_tokens == 0


def test_inference_journal_preserves_tool_call_shape():
    """推理日志不能把 tool_calls/tool_call_id 丢掉，否则无法重建工具回合。"""
    from app.core.inference_journal import _serialize_messages

    rows, _ = _serialize_messages([
        {
            "role": "assistant", "content": "",
            "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "web_search", "arguments": '{"query":"x"}'},
            }],
        },
        {"role": "tool", "tool_call_id": "call_1", "name": "web_search", "content": "ok"},
    ])
    assert rows[0]["tool_calls"][0]["function"]["name"] == "web_search"
    assert rows[0]["tool_calls"][0]["id"] == "call_1"
    assert rows[1]["tool_call_id"] == "call_1"
    assert rows[1]["name"] == "web_search"


@pytest.mark.asyncio
async def test_todo_tools_are_session_scoped_and_stateful():
    from app.core.todo_tools import register_todo_tools, todo_read, todo_write
    from app.services.kanban_service import reset_kanban_service

    reset_kanban_service()
    session_journal.set_current_session("todo-session-a")
    try:
        out = await todo_write([
            {"title": "查角色", "status": "pending"},
            {"title": "写大纲", "status": "in_progress", "description": "先列卷"},
        ])
        assert out["success"] is True and out["count"] == 2
        assert [t["status"] for t in out["todos"]] == ["pending", "in_progress"]

        rows = (await todo_read())["todos"]
        assert {r["title"] for r in rows} == {"查角色", "写大纲"}
        target = next(r for r in rows if r["title"] == "查角色")

        out = await todo_write([{"id": target["id"], "title": "查角色", "status": "completed"}])
        assert out["todos"][0]["status"] == "completed"

        # 另一个会话看不到 A 的待办
        session_journal.set_current_session("todo-session-b")
        assert (await todo_read())["todos"] == []
    finally:
        session_journal.set_current_session("")
        reset_kanban_service()

    register_todo_tools()
    names = set(__import__("app.core.agent_tool_registry", fromlist=["AgentToolRegistry"]).AgentToolRegistry.get_tool_names())
    assert {"todo_write", "todo_read"} <= names


def test_session_journal_fork_service_slices_at_event(tmp_path, monkeypatch):
    """分叉能力钉在服务层（T-077：/api/health/session-journal* 与 inference-journal
    这 5 条 HTTP 路由已随死前端 api/harness.ts 一并删除，导出格式化代码随之消失；
    fork 本身是回放的地基，仍在服务层，必须继续钉住）。

    钉的是行为本身：全量分叉得到逐条相同的事件流；upto_seq 切在指定事件点，
    宁可少一条也不许把之后的轮次带过去——回放实验正是靠这条边界。
    """
    import asyncio

    monkeypatch.setattr(session_journal, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(session_journal, "_ENABLED", True)

    sid = "audit-fork-session"
    asyncio.run(session_journal.append(sid, "user/message", {"content": "hi"}, turn_id="t1"))
    asyncio.run(session_journal.append(sid, "assistant/message", {"content": "hello"}, turn_id="t1", step_id="st1"))

    source = session_journal.read(sid)
    assert len(source) == 2

    assert session_journal.fork(sid, "audit-fork-full") == "audit-fork-full"
    full = session_journal.read("audit-fork-full")
    assert [e["type"] for e in full] == [e["type"] for e in source]
    assert [e["seq"] for e in full] == [e["seq"] for e in source]

    first_seq = int(source[0]["seq"])
    assert session_journal.fork(sid, "audit-fork-cut", upto_seq=first_seq) == "audit-fork-cut"
    cut = session_journal.read("audit-fork-cut")
    assert [e["seq"] for e in cut] == [first_seq], "upto_seq 之后的轮次被带进了分叉"


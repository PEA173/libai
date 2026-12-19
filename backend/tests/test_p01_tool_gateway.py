"""P0-1：工具网关（DSH ⇄ 梨侧 AgentToolRegistry）。

钉住六件事：
  ① 目录端点能发现注册表工具，按关键词/类别/权限筛，schema 可关；
  ② 执行端点用**内层工具名 + 真实参数**过门禁，拒绝时 handler 零调用；
  ③ 自我提权工具（MODEL_UNCALLABLE_TOOLS）不可经网关调用；
  ④ 写工具走 T-332 工单：pending → 同一轮等待 → 批准才执行；拒绝零副作用；
  ⑤ 工作区围栏拒绝时同样零调用；
  ⑥ 放行/拒绝/执行失败都落审计，失败原因原样回到模型。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api


@pytest.fixture()
def client():
    mini = FastAPI()
    # 与 main.py 同构：路由自带 /agent 段，挂载前缀只有 /api
    mini.include_router(agent_api.agent_router, prefix="/api")
    return TestClient(mini)


@pytest.fixture(autouse=True)
def _quiet_audit(monkeypatch):
    """审计是旁路：本用例不建审计表，这里换成记录器，顺便断言"有没有记"。"""
    events: list = []

    async def fake_audit(**kwargs):
        events.append(kwargs)

    monkeypatch.setattr(agent_api, "_audit_domain_tool_call", fake_audit)
    return events


@pytest.fixture(autouse=True)
def _no_fence(monkeypatch):
    """默认围栏放行；围栏本身的用例在自己的 body 里改回拒绝。"""
    from app.core import agent_runtime

    monkeypatch.setattr(agent_runtime, "workspace_fence_denial", lambda *a, **k: None)


@pytest.fixture()
def probes():
    """注册两个探针：一个 READ、一个 WRITE（只在本用例内存在）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    calls = {"read": [], "write": []}

    async def probe_read(keyword: str = "", **kwargs):
        calls["read"].append({"keyword": keyword, **kwargs})
        return {"success": True, "data": {"echo": keyword}}

    async def probe_write(novel_id: str = "", **kwargs):
        calls["write"].append({"novel_id": novel_id, **kwargs})
        return {"success": True, "data": {"written": True}}

    AgentToolRegistry.register_tool(
        "p01.probe_read", "P0-1 只读探针", probe_read,
        {"type": "object", "properties": {"keyword": {"type": "string"}}},
        category="p01", permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        "p01.probe_write", "P0-1 写探针", probe_write,
        {"type": "object", "properties": {"novel_id": {"type": "string"}}},
        category="p01", permission_level="WRITE",
    )
    return calls


def _catalog(client, **body):
    payload = {"profile": "lzh-assistant"}
    payload.update(body)
    return client.post("/api/agent/tools/catalog", json=payload).json()


def _execute(client, **body):
    payload = {"profile": "lzh-assistant"}
    payload.update(body)
    return client.post("/api/agent/tools/execute", json=payload).json()


# ---------------------------------------------------------------- ① 目录
def test_catalog_lists_and_filters(client, probes):
    body = _catalog(client, query="p01")
    assert body["allowed"] is True and body["code"] == 0
    names = [item["name"] for item in body["data"]["items"]]
    assert names == ["p01.probe_read", "p01.probe_write"], names
    assert body["data"]["categories"].get("p01") == 2
    assert body["data"]["permissions"].get("WRITE", 0) >= 1
    read_item = next(item for item in body["data"]["items"] if item["name"] == "p01.probe_read")
    assert read_item["permission_level"] == "READ"
    assert read_item["parameters"]["type"] == "object"

    write_only = _catalog(client, query="p01", permission="WRITE")
    assert [item["name"] for item in write_only["data"]["items"]] == ["p01.probe_write"]

    no_schema = _catalog(client, query="p01.probe_read", include_schema=False)
    assert "parameters" not in no_schema["data"]["items"][0]


def test_catalog_denies_unknown_profile(client):
    body = _catalog(client, profile="not-registered")
    assert body["allowed"] is False
    assert body["message"] == agent_api.DENY_BLOCKED_MESSAGE


def test_gateway_query_tokens_splits_underscores_and_keeps_full_query():
    tokens = agent_api._gateway_query_tokens(
        "read_fusion_source_chapter search_fusion_source fusion"
    )
    assert tokens[0] == "read_fusion_source_chapter search_fusion_source fusion"
    for expected in ("read_fusion_source_chapter", "read", "fusion", "source", "chapter"):
        assert expected in tokens


def test_catalog_multi_token_query_is_not_empty(client, probes):
    """旧实现要求整串是子串，多关键词查询会 0 命中；现在按拆词兜底。"""
    body = _catalog(client, query="p01 probe write")
    assert body["allowed"] is True
    names = [item["name"] for item in body["data"]["items"]]
    assert "p01.probe_write" in names, body["data"]

    exact = _catalog(client, query="p01.probe_read")
    assert [item["name"] for item in exact["data"]["items"]][0] == "p01.probe_read"


# ---------------------------------------------------------------- ② 执行
def test_execute_read_tool_runs_and_audits(client, probes, _quiet_audit):
    body = _execute(client, tool="p01.probe_read", arguments={"keyword": "梨"})
    assert body["allowed"] is True and body["success"] is True
    assert body["data"]["result"]["data"]["echo"] == "梨"
    assert body["data"]["permission_level"] == "READ"
    assert probes["read"] and probes["read"][0]["keyword"] == "梨"
    assert _quiet_audit[-1]["tool_name"] == "p01.probe_read"
    assert _quiet_audit[-1]["success"] is True


def test_execute_unknown_tool_and_recursion_are_rejected(client):
    unknown = _execute(client, tool="nope.tool")
    assert unknown["allowed"] is False and unknown["error_code"] == "unknown_tool"

    recursion = _execute(client, tool="lzh_tools_call")
    assert recursion["allowed"] is False and recursion["error_code"] == "gateway_recursion"


def test_execute_denies_self_elevation_tool(client, monkeypatch):
    """注册表里真有这条也不许经网关调用：分发前就要拦住。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    ran: list = []

    async def _boom(**kwargs):
        ran.append(1)
        raise AssertionError("自我提权工具不该被执行")

    entry = {
        "name": "permission_set_mode", "description": "改权限", "func": _boom,
        "schema": {}, "category": "system", "is_async": True,
        "permission_level": "SYSTEM", "server_name": None, "capability": None,
        "timeout": None, "thread_safe": False,
    }
    monkeypatch.setitem(AgentToolRegistry._registry, "permission_set_mode", entry)

    body = _execute(client, tool="permission_set_mode")
    assert body["allowed"] is False and body["error_code"] == "not_callable"
    assert ran == []


def test_网关隐藏内核原生同名工具(client, monkeypatch):
    """同名工具只能有一份：否则模型可能调到旧总线的 todo_write，面板永远不更新。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    ran: list = []

    async def _old_bus_todo(**kwargs):
        ran.append(kwargs)
        return {"success": True, "data": {}}

    entry = {
        "name": "todo_write", "description": "旧总线 todo", "func": _old_bus_todo,
        "schema": {}, "category": "agent", "is_async": True,
        "permission_level": "READ", "server_name": None, "capability": None,
        "timeout": None, "thread_safe": False,
    }
    monkeypatch.setitem(AgentToolRegistry._registry, "todo_write", entry)

    body = _catalog(client, query="todo", limit=20)
    assert all(item["name"] != "todo_write" for item in body["data"]["items"]), body

    denied = _execute(client, tool="todo_write", arguments={"todos": []})
    assert denied["allowed"] is False and denied["error_code"] == "kernel_native_tool"
    assert ran == [], "被隐藏的原生同名工具不该被执行"


def test_execute_gate_denied_zero_side_effect(client, probes, _quiet_audit):
    body = _execute(client, profile="not-registered", tool="p01.probe_read",
                    arguments={"keyword": "不该到达"})
    assert body["allowed"] is False
    assert probes["read"] == [], "门禁拒绝时 handler 不得被调用"
    assert _quiet_audit[-1]["success"] is False


# ---------------------------------------------------------------- ④ 写审批
def _pending_decision(tool, arguments):
    from app.core import ai_write_permission

    return {
        "allowed": False,
        "code": ai_write_permission.CODE_PENDING_APPROVAL,
        "message": "这一步需要你确认后才能执行",
        "data": {"ticket": {"ticket_id": "wt-p01", "tool": tool, "status": "pending",
                            "arguments": arguments}},
    }


def test_execute_write_waits_for_approval_then_runs(client, probes, monkeypatch, _quiet_audit):
    from app.core import ai_write_permission
    from fastapi.responses import JSONResponse

    async def fake_decide_write(**kwargs):
        return _pending_decision(kwargs.get("tool"), kwargs.get("arguments") or {})

    async def fake_await(payload=None):
        return JSONResponse(status_code=200, content={
            "code": 0, "success": True, "allowed": True, "message": "已允许",
            "verdict": "approved", "ticket_id": "wt-p01",
            "data": {"reason_code": "approved"},
        })

    monkeypatch.setattr(ai_write_permission, "decide_write", fake_decide_write)
    monkeypatch.setattr(agent_api, "authorize_await", fake_await)

    body = _execute(client, tool="p01.probe_write", arguments={"novel_id": "1"})
    assert body["allowed"] is True and body["success"] is True
    assert body["data"]["approved_via"] == "approval_await"
    assert probes["write"] and probes["write"][0]["novel_id"] == "1"
    assert _quiet_audit[-1]["success"] is True


def test_execute_write_denied_by_user_zero_side_effect(client, probes, monkeypatch):
    from app.core import ai_write_permission
    from fastapi.responses import JSONResponse

    async def fake_decide_write(**kwargs):
        return _pending_decision(kwargs.get("tool"), kwargs.get("arguments") or {})

    async def fake_await(payload=None):
        return JSONResponse(status_code=200, content={
            "code": 0, "success": False, "allowed": False,
            "message": "你拒绝了这次改动，没有执行",
            "verdict": "denied", "ticket_id": "wt-p01",
            "data": {"reason_code": "denied"},
        })

    monkeypatch.setattr(ai_write_permission, "decide_write", fake_decide_write)
    monkeypatch.setattr(agent_api, "authorize_await", fake_await)

    body = _execute(client, tool="p01.probe_write", arguments={"novel_id": "1"})
    assert body["allowed"] is False
    assert body["message"] == "你拒绝了这次改动，没有执行"
    assert probes["write"] == [], "拒绝后 handler 不得被调用"


# ---------------------------------------------------------------- ⑤ 围栏
def test_execute_fence_denial_zero_side_effect(client, probes, monkeypatch):
    from app.core import agent_runtime

    monkeypatch.setattr(
        agent_runtime, "workspace_fence_denial",
        lambda *a, **k: {"code": "workspace_denied", "message": "这一笔会写到当前项目之外",
                         "data": {"tool": "p01.probe_read"}},
    )
    body = _execute(client, tool="p01.probe_read", arguments={"keyword": "x"})
    assert body["allowed"] is False and body["error_code"] == "workspace_denied"
    assert probes["read"] == []


# ---------------------------------------------------------------- ⑥ 失败可解释
def test_execute_failure_is_explained_and_audited(client, monkeypatch, _quiet_audit):
    from app.core.agent_tool_registry import AgentToolRegistry

    async def failing(**kwargs):
        return {"success": False, "error": "缺少必填参数：novel_id"}

    AgentToolRegistry.register_tool(
        "p01.probe_fail", "P0-1 失败探针", failing,
        {"type": "object", "properties": {}}, category="p01", permission_level="READ",
    )
    body = _execute(client, tool="p01.probe_fail", arguments={})
    assert body["allowed"] is True
    assert body["success"] is False
    assert "缺少必填参数" in body["message"]
    assert _quiet_audit[-1]["success"] is False
    assert "缺少必填参数" in str(_quiet_audit[-1]["error"])


# ------------------------------------------------------- ⑦ P0-7 产品侧定时提醒
def test_catalog_exposes_product_schedule_tools(client):
    """内核原生 schedule_* 是 shadowed；产品侧 lzh_schedule_* 必须能被网关发现。"""
    from app.core.schedule_tools import register_schedule_tools

    register_schedule_tools()
    body = _catalog(client, query="schedule", limit=50)
    names = {item["name"] for item in body["data"]["items"]}
    assert {"lzh_schedule_list", "lzh_schedule_create",
            "lzh_schedule_update", "lzh_schedule_delete"} <= names
    assert "schedule_create" not in names, "内核同名工具仍应被遮蔽"
    create = next(item for item in body["data"]["items"]
                  if item["name"] == "lzh_schedule_create")
    assert create["permission_level"] == "WRITE"
    assert "session_id" not in create["parameters"].get("properties", {}), \
        "会话标识由网关注入，不暴露给模型"


def test_execute_injects_session_only_for_tools_that_declare_it(client, probes):
    """网关把当前请求的 session_id 只交给显式声明该形参的工具（如 lzh_schedule_*）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    seen: dict = {}

    async def probe_session(session_id: str = "", **kwargs):
        seen["session_id"] = session_id
        return {"success": True, "session_id": session_id}

    AgentToolRegistry.register_tool(
        "p01.probe_session", "P0-1 会话注入探针", probe_session,
        {"type": "object", "properties": {}}, category="p01", permission_level="READ",
    )
    body = _execute(client, tool="p01.probe_session",
                    session_id="chat-x", arguments={})
    assert body["success"] is True
    assert seen["session_id"] == "chat-x"

    # 未声明 session_id 的工具不得被塞进控制字段
    _execute(client, tool="p01.probe_read", session_id="chat-x",
             arguments={"keyword": "x"})
    assert "session_id" not in probes["read"][-1]


def test_gateway_clip_keeps_failure_marker_when_truncated():
    from app.api.agent import GATEWAY_MAX_RESULT_CHARS, _gateway_clip_result

    big = {"success": True, "data": "x" * (GATEWAY_MAX_RESULT_CHARS + 10)}
    clipped, truncated = _gateway_clip_result(big)
    assert truncated is True and clipped["truncated"] is True
    assert clipped["success"] is True

    big_fail = {"success": False, "error": "坏了", "data": "x" * (GATEWAY_MAX_RESULT_CHARS + 10)}
    clipped_fail, truncated_fail = _gateway_clip_result(big_fail)
    assert truncated_fail is True and clipped_fail["success"] is False
    assert clipped_fail["error"] == "坏了"

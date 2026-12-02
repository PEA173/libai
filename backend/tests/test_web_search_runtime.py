"""Web Search → 统一 Agent Runtime 管线（阶段三·步骤一）。

钉四件事（与冻结边界 test_web_chain / test_context_scope_gate 同族）：
1. web_search 工具闭包与冻结块同源 query 清洗（app.api.ai._clean_web_query 单一清洗源）；
2. 内核 classify_failure 的 SEARCH 分类（tool:web_search 优先于泛 tool，不旁路）；
3. execute_and_audit 失败携带 failure_class，审计 payload 逐位不动；
4. STREAM 折叠空结果诚实归一 → 见 tests/llm/test_assistant_tool_loop.py。
"""
from unittest.mock import patch

import pytest

from app.core.agent_runtime import (
    FailureClass,
    RuntimeContext,
    classify_failure,
    execute_and_audit,
)


# ------------------------------------------------------------
# 1. 工具闭包：query 清洗与出网前守卫（两通道共享同一闭包）
# ------------------------------------------------------------

@pytest.mark.asyncio
async def test_web_search_cleans_query_before_network():
    """清洗仍在出网之前（app.api.ai._clean_web_query 唯一清洗源）。

    T-162 起检索后端换成内置浏览器引擎，清洗与出网的先后顺序不变：
    清洗后的词才进 URL，原始问句不出网。
    """
    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
    initialize_v10_tools()
    captured = {}

    async def _fake_payload(query, engine=None, max_results=None, **kwargs):
        captured["q"] = query
        return {"results": [{"title": "T", "url": "https://example.com/a",
                             "snippet": "S", "source": "bing",
                             "fetched_at": "2026-10-27T00:00:00+08:00"}],
                "count": 1, "reason_code": "ok", "message": "",
                "query": query, "engine": engine or "bing"}

    with patch("app.services.local_browser_search.web_search_payload", _fake_payload):
        out = await AgentToolRegistry.execute_tool(
            "web_search", {"query": "帮我搜索一下人工智能的最新进展"},
        )

    assert captured["q"] == "人工智能的最新进展"  # 与 test_web_chain 清洗契约同源
    assert out.get("success") is True
    payload = out.get("data")
    assert isinstance(payload, dict) and payload["count"] == 1
    hit = payload["results"][0]
    assert set(hit) >= {"title", "url", "snippet", "source", "fetched_at"}


@pytest.mark.asyncio
async def test_web_search_empty_query_short_circuits():
    """清洗为空 → 直接空结果，不触网（也不启动浏览器）。"""
    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
    initialize_v10_tools()

    async def _never(*args, **kwargs):
        raise AssertionError("空 query 不应出网")

    with patch("app.services.local_browser_search.web_search_payload", _never):
        out = await AgentToolRegistry.execute_tool("web_search", {"query": ""})

    assert out.get("success") is True
    payload = out.get("data")
    assert payload["results"] == [] and payload["count"] == 0
    assert payload["message"] == "没有找到结果"


# ------------------------------------------------------------
# 2. classify_failure：SEARCH 分类（入口唯一，不旁路）
# ------------------------------------------------------------

def test_classify_search_family_wins_over_generic_tool():
    assert classify_failure(RuntimeError("ddg timeout"), context="tool:web_search") == FailureClass.SEARCH
    assert classify_failure(None, context="tool:reach_bilibili_search") == FailureClass.SEARCH
    # 泛工具仍落 TOOL_EXEC（原规则回归）
    assert classify_failure(ValueError("boom"), context="tool:write_chapter") == FailureClass.TOOL_EXEC
    # 既有 LLM 分类不受新规则影响（回归）
    assert classify_failure(RuntimeError("HTTP 429 rate limit")) == FailureClass.LLM_RATE_LIMIT
    assert classify_failure(context="guard: function calling") == FailureClass.LLM_UNSUPPORTED


# ------------------------------------------------------------
# 3. execute_and_audit：失败分类进 result，审计 payload 逐位不动
# ------------------------------------------------------------

class _FakeRegistry:
    def __init__(self, exc=None):
        self._exc = exc

    async def execute_tool(self, name, args, preview_mode=False):
        if self._exc is not None:
            raise self._exc
        return {"success": True, "data": {"ok": 1}}


@pytest.mark.asyncio
async def test_success_result_carries_no_failure_class(monkeypatch):
    async def _fake_audit(**kw):
        pass

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    tr = await execute_and_audit(
        {"name": "web_search", "arguments": {"query": "x"}},
        RuntimeContext(), registry=_FakeRegistry(),
    )
    assert tr.success is True
    assert tr.failure_class is None


@pytest.mark.asyncio
async def test_failure_carries_search_class_audit_payload_untouched(monkeypatch):
    captured = {}

    async def _fake_audit(**kw):
        captured.update(kw)

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    ctx = RuntimeContext()
    tr = await execute_and_audit(
        {"name": "web_search", "arguments": {}},
        ctx, registry=_FakeRegistry(exc=RuntimeError("provider exploded")),
    )

    assert tr.success is False
    assert tr.failure_class == FailureClass.SEARCH
    assert ctx.tool_errors == 1
    # 审计逐位兼容：失败审计不带 permission_level，也不携带分类字段
    assert captured["success"] is False
    assert "permission_level" not in captured
    assert "failure_class" not in captured

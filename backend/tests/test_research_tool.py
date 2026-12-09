"""DSH 深度研究工具：复用既有 Controller，保留证据与来源。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core import research_tools


@pytest.mark.asyncio
async def test_deep_research_returns_evidence_sources_and_unknowns(monkeypatch):
    from app.services.research import controller as controller_module

    candidate = SimpleNamespace(title="测试作品", url="https://example.com/book/1")
    pack = SimpleNamespace(
        status="DONE",
        objective="研究都市高武",
        summary="找到 1 个候选",
        verified=[{"candidate": candidate}],
        unverified=[],
        sources=[{"title": "作品页", "url": "https://example.com/book/1"}],
        conflicts=["字数无法确认"],
        conflict_resolutions=[],
        queries=["都市高武 榜单"],
        pages_read=2,
        unknowns=["字数无法确认"],
        intent=None,
    )
    controller = MagicMock()
    controller.run = AsyncMock(return_value=pack)
    controller_cls = MagicMock(return_value=controller)
    monkeypatch.setattr(controller_module, "ResearchController", controller_cls)

    result = await research_tools.deep_research("深度研究都市高武", depth="deep")

    assert result["success"] is True
    assert result["status"] == "DONE"
    assert result["verified_count"] == 1
    assert result["sources"][0]["url"] == "https://example.com/book/1"
    assert "字数无法确认" in result["answer_context"]
    assert "不得编造" in result["answer_context"]
    controller.run.assert_awaited_once()
    task = controller_cls.call_args.args[2]
    assert task.task_type.value == "S4"


@pytest.mark.asyncio
async def test_deep_research_empty_query_fails():
    result = await research_tools.deep_research("  ")
    assert result["success"] is False


def test_research_tool_registers_read_permission():
    from app.core.agent_tool_registry import AgentToolRegistry

    research_tools.initialize_research_tools()
    meta = AgentToolRegistry._registry.get("research.deep")
    assert meta is not None
    assert meta["permission_level"] == "READ"
    assert meta["schema"]["required"] == ["query"]

"""tool_decision 统一工具决策层测试。

覆盖四态决策 + 需求示例回归（含真实 reasoning_code 断言），
确保「全局 AI 默认联网 / 创作 AI 条件联网 / 项目检索与联网严格区分」策略正确。
"""

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.tool_decision import (  # noqa: E402
    ToolDecision,
    ToolMode,
    decide_tools,
    wants_project,
    wants_web,
)


class TestToolDecisionBasics:
    def test_empty_query_defaults_no_tool(self):
        dec = decide_tools("", has_project_context=True)
        assert dec.mode == ToolMode.NO_TOOL
        assert dec.reason_code == "empty_query"
        assert dec.confidence == 1.0

    def test_returns_auditable_dict(self):
        dec = decide_tools("最近网文趋势如何", has_project_context=False)
        d = dec.to_dict()
        assert d["mode"] in {m.value for m in ToolMode}
        assert isinstance(d["reason_code"], str)
        assert 0.0 <= d["confidence"] <= 1.0
        assert isinstance(d["signals"], list)


class TestToolDecisionWiring:
    """需求示例回归：与验收规格逐条对齐。"""

    def test_style_pressure_no_tool(self):
        dec = decide_tools("把这段压迫感加强", has_project_context=True)
        assert dec.mode == ToolMode.NO_TOOL
        assert dec.reason_code == "style_edit_task"

    def test_polish_no_tool(self):
        dec = decide_tools("润色这一段", has_project_context=True)
        assert dec.mode == ToolMode.NO_TOOL
        assert dec.reason_code == "style_edit_task"

    def test_entity_conflict_project_search(self):
        dec = decide_tools("这个人物之前和谁发生过冲突", has_project_context=True)
        assert dec.mode == ToolMode.PROJECT_SEARCH
        assert wants_project(dec) and not wants_web(dec)

    def test_entity_relationship_project_search(self):
        dec = decide_tools("这个人物和我小说里的谁关系最接近", has_project_context=True)
        assert dec.mode == ToolMode.PROJECT_SEARCH

    def test_external_fact_web(self):
        dec = decide_tools("19世纪伦敦贫民窟服饰有什么特点", has_project_context=False)
        assert dec.mode == ToolMode.WEB_SEARCH
        assert wants_web(dec) and not wants_project(dec)

    def test_market_trend_web(self):
        dec = decide_tools("最近三个月哪些题材在上涨", has_project_context=False)
        assert dec.mode == ToolMode.WEB_SEARCH

    def test_trope_trend_web_no_context(self):
        dec = decide_tools("最近网文里这种反套路写法有哪些", has_project_context=False)
        assert dec.mode == ToolMode.WEB_SEARCH

    def test_mixed_proj_web(self):
        dec = decide_tools(
            "我小说里的学院体系和现实中的贵族学院有什么区别",
            has_project_context=True,
        )
        assert dec.mode == ToolMode.PROJECT_SEARCH_AND_WEB_SEARCH
        assert wants_web(dec) and wants_project(dec)

    def test_mixed_project_anchored_history(self):
        dec = decide_tools(
            "结合我当前小说的世界观，哪些现实历史设定适合借鉴",
            has_project_context=True,
        )
        assert dec.mode == ToolMode.PROJECT_SEARCH_AND_WEB_SEARCH

    def test_llm_knowledge_no_tool(self):
        dec = decide_tools("什么是爽点循环", has_project_context=False)
        assert dec.mode == ToolMode.NO_TOOL
        assert dec.reason_code == "llm_knowledge"


class TestToolDecisionContextPolicy:
    def test_global_ai_allows_web_by_default(self):
        """全局 AI：无项目上下文，联网信号 → WEB_SEARCH。"""
        dec = decide_tools("最近有哪些新题材", has_project_context=False, enable_web=True)
        assert dec.mode in (ToolMode.WEB_SEARCH, ToolMode.NO_TOOL)
        # 联网信号明确时必须是 WEB
        dec2 = decide_tools("最近有哪些新题材在上涨", has_project_context=False)
        assert dec2.mode == ToolMode.WEB_SEARCH

    def test_creative_ai_project_in_context_default(self):
        """创作 AI：有项目上下文，普通项目问题（含"现在"这类时间词）不联网。"""
        dec = decide_tools("我的人物现在到什么境界了", has_project_context=True)
        assert dec.mode == ToolMode.PROJECT_SEARCH

    def test_creative_trend_query_still_web(self):
        """创作 AI 中明确的市场趋势问题仍应联网。"""
        dec = decide_tools("最近有哪些新题材在上涨", has_project_context=True)
        assert dec.mode == ToolMode.WEB_SEARCH

    def test_disable_web_respects_flag(self):
        """enable_web=False 时即使有联网信号也不进入 WEB_SEARCH。"""
        dec = decide_tools("19世纪服饰", has_project_context=False, enable_web=False)
        assert not wants_web(dec)

    def test_disable_project_respects_flag(self):
        dec = decide_tools("这个人物之前经历了什么", has_project_context=True, enable_project=False)
        assert not wants_project(dec)


def test_tool_decision_is_pure_dataclass():
    """可序列化、无副作用、可哈希幂等。"""
    a = decide_tools("最近网文趋势", has_project_context=False)
    b = decide_tools("最近网文趋势", has_project_context=False)
    assert a.to_dict() == b.to_dict()
    assert isinstance(a, ToolDecision)
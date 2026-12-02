# backend/tests/services/m2_18/test_summary_analyzer.py
"""
M2.18 T10 - Summary Analyzer (LLM + Fallback) 测试

验证 SummaryLLMAnalyzer 的以下行为：
1. LLM 成功时返回 IntelligenceResult
2. LLM 失败时 Fallback 到 M2.17 SummaryGeneratorService
3. use_llm=False 时直接调用 M2.17
4. 实现 IntelligenceAnalyzer Protocol
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from typing import Any

from app.services.m2_18.analyzers.base import IntelligenceAnalyzer
from app.services.m2_18.analyzers.summary import SummaryLLMAnalyzer
from app.services.m2_18.models.intelligence_context import (
    IntelligenceContext,
    WorldSnapshot,
    NarrativeContext,
    EnhancementResult,
)
from app.services.m2_18.models.intelligence_result import (
    IntelligenceResult,
    StructuredIntelligence,
    EvaluationScores,
)
from app.services.m2_18.models.enums import (
    AnalysisFocus,
    AnalysisDepth,
    ValidationStatus,
)


def _build_mock_context() -> IntelligenceContext:
    """构建测试用 IntelligenceContext"""
    return IntelligenceContext(
        world_snapshot=WorldSnapshot(
            characters={
                "char_001": {"name": "李明", "role": "protagonist"},
            },
            locations={"loc_001": {"name": "京城"}},
            events=[{"id": "evt_001", "type": "meeting"}],
        ),
        narrative_context=NarrativeContext(
            recent_events=[{"id": "evt_001", "description": "相遇"}],
            active_arcs=[{"id": "arc_001", "name": "主线"}],
            tension_level=0.5,
        ),
        enhancement_result=EnhancementResult(
            emotion_scores={"char_001": 0.6},
            motivation_chains=[{"character_id": "char_001", "motivation": "复仇"}],
            conflict_predictions=[{"type": "interpersonal", "probability": 0.7}],
            narrative_summary={"content": "故事发生在古代"},
        ),
        target_characters=["char_001"],
        analysis_focus=AnalysisFocus.CHARACTER,
        depth=AnalysisDepth.STANDARD,
        novel_id="novel_test_001",
        timestamp=1700000000.0,
        request_id="req_test_001",
    )


def _build_mock_llm_adapter() -> Any:
    """构建 Mock LLM Adapter"""
    mock_adapter = MagicMock()
    mock_adapter.model_name = "test-llm-v1"
    mock_adapter.max_tokens = 4096
    mock_adapter.generate = AsyncMock(
        return_value='{"narrative_intelligent_summary": {"summary": "测试摘要", "themes": {"primary": "爱情", "secondary": ["友情"]}}}'
    )
    return mock_adapter


def _build_mock_prompt_resolver() -> Any:
    """构建 Mock Prompt Resolver"""
    mock_resolver = MagicMock()
    mock_resolver.render.return_value = "rendered prompt for summary"
    mock_resolver.resolve.return_value = "summary template"
    return mock_resolver


def _build_mock_fallback() -> Any:
    """构建 Mock M2.17 SummaryGeneratorService"""
    mock_fallback = MagicMock()
    mock_fallback.generate.return_value = MagicMock(
        summary_id="sum_test_001",
        chapter_id="ch_001",
        summary_content="Fallback summary content",
        metadata=MagicMock(
            word_count=100,
            key_themes=["theme1"],
            narrative_arc_phase="setup",
            importance_score=0.5,
        ),
        version=1,
    )
    return mock_fallback


class TestSummaryLLMAnalyzerProtocol:
    """验证 SummaryLLMAnalyzer 实现 IntelligenceAnalyzer Protocol"""

    def test_implements_intelligence_analyzer_protocol(self):
        """验证 SummaryLLMAnalyzer 实例通过 isinstance 检查"""
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert isinstance(analyzer, IntelligenceAnalyzer)

    def test_analyzer_type_is_summary(self):
        """验证 analyzer_type 属性为 'summary'"""
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert analyzer.analyzer_type == "summary"

    def test_has_analyze_method(self):
        """验证 analyze 方法存在且为 async"""
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert hasattr(analyzer, "analyze")
        assert callable(analyzer.analyze)

    def test_has_analyze_deterministic_method(self):
        """验证 analyze_deterministic 方法存在且为 async"""
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert hasattr(analyzer, "analyze_deterministic")
        assert callable(analyzer.analyze_deterministic)


class TestSummaryLLMAnalyzerLLMPath:
    """验证 LLM 路径（use_llm=True）"""

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_returns_intelligence_result(self):
        """LLM 成功时返回 IntelligenceResult"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.return_value = (
            '{"narrative_intelligent_summary": '
            '{"summary": "这是一个测试摘要", "themes": {"primary": "成长", "secondary": ["友情", "爱情"]}, '
            '"narrative_phase": {"phase": "发展", "progress": 0.5}, '
            '"key_moments": [{"event": "相遇", "significance": "故事开端"}]}}'
        )

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=True)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "test-llm-v1"
        assert result.request_id == "req_test_001"
        assert result.validation_status == ValidationStatus.PASSED

    @pytest.mark.asyncio
    async def test_analyze_with_llm_calls_generate(self):
        """LLM 路径调用 llm_adapter.generate"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.return_value = (
            '{"narrative_intelligent_summary": '
            '{"summary": "测试摘要", "themes": {"primary": "主题1"}}}'
        )

        mock_resolver = _build_mock_prompt_resolver()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=mock_resolver,
            fallback=_build_mock_fallback(),
        )

        context = _build_mock_context()
        await analyzer.analyze(context, use_llm=True)

        mock_llm.generate.assert_called_once()
        mock_resolver.render.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_with_llm_populates_structured_output(self):
        """LLM 成功时正确填充 structured_output"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.return_value = (
            '{"narrative_intelligent_summary": '
            '{"summary": "测试摘要内容", "themes": {"primary": "成长"}, '
            '"narrative_phase": {"phase": "发展", "progress": 0.6}}}'
        )

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=True)

        assert result.structured_output.narrative_intelligent_summary is not None
        assert "summary" in result.structured_output.narrative_intelligent_summary


class TestSummaryLLMAnalyzerFallbackPath:
    """验证 Fallback 路径（LLM 失败）"""

    @pytest.mark.asyncio
    async def test_analyze_llm_fails_falls_back_to_m2_17(self):
        """LLM 失败时 Fallback 到 M2.17 SummaryGeneratorService"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.side_effect = Exception("LLM API Error: 503 Service Unavailable")

        mock_fallback = _build_mock_fallback()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=True)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"
        assert result.validation_status == ValidationStatus.PASSED
        assert "fallback" in result.validation_messages[0].lower() or "deterministic" in result.validation_messages[0].lower()

    @pytest.mark.asyncio
    async def test_analyze_llm_fails_calls_fallback_generate(self):
        """LLM 失败时调用 fallback.generate"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.side_effect = Exception("LLM API Error")

        mock_fallback = _build_mock_fallback()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        await analyzer.analyze(context, use_llm=True)

        mock_fallback.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_llm_invalid_json_falls_back(self):
        """LLM 返回无效 JSON 时 Fallback"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.return_value = "This is not valid JSON {{{"

        mock_fallback = _build_mock_fallback()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=True)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"


class TestSummaryLLMAnalyzerDeterministicPath:
    """验证确定性路径（use_llm=False）"""

    @pytest.mark.asyncio
    async def test_analyze_deterministic_returns_intelligence_result(self):
        """analyze_deterministic 返回 IntelligenceResult"""
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )

        context = _build_mock_context()
        result = await analyzer.analyze_deterministic(context)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"
        assert result.validation_status == ValidationStatus.PASSED

    @pytest.mark.asyncio
    async def test_analyze_deterministic_calls_fallback(self):
        """analyze_deterministic 调用 fallback.generate"""
        mock_fallback = _build_mock_fallback()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        await analyzer.analyze_deterministic(context)

        mock_fallback.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_with_use_llm_false_calls_deterministic(self):
        """use_llm=False 时直接调用 analyze_deterministic"""
        mock_fallback = _build_mock_fallback()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=False)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"
        mock_fallback.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_deterministic_does_not_call_llm(self):
        """analyze_deterministic 不调用 LLM"""
        mock_llm = _build_mock_llm_adapter()

        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )

        context = _build_mock_context()
        await analyzer.analyze_deterministic(context)

        mock_llm.generate.assert_not_called()


class TestSummaryLLMAnalyzerInit:
    """验证初始化"""

    def test_init_stores_llm_adapter(self):
        """__init__ 正确存储 llm_adapter"""
        mock_llm = _build_mock_llm_adapter()
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert analyzer.llm is mock_llm

    def test_init_stores_prompt_resolver(self):
        """__init__ 正确存储 prompt_resolver"""
        mock_resolver = _build_mock_prompt_resolver()
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=mock_resolver,
            fallback=_build_mock_fallback(),
        )
        assert analyzer.prompts is mock_resolver

    def test_init_stores_fallback(self):
        """__init__ 正确存储 fallback"""
        mock_fallback = _build_mock_fallback()
        analyzer = SummaryLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )
        assert analyzer.fallback is mock_fallback

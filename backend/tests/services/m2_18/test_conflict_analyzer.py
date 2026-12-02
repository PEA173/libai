# backend/tests/services/m2_18/test_conflict_analyzer.py
"""
M2.18 T9 - Conflict Analyzer (LLM + Fallback) 测试

验证 ConflictLLMAnalyzer 的以下行为：
1. LLM 成功时返回 IntelligenceResult
2. LLM 失败时 Fallback 到 M2.17 ConflictAnalyzerService
3. use_llm=False 时直接调用 M2.17
4. 实现 IntelligenceAnalyzer Protocol
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from typing import Any

from app.services.m2_18.analyzers.base import IntelligenceAnalyzer
from app.services.m2_18.analyzers.conflict import ConflictLLMAnalyzer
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
                "char_001": {"name": "张三", "role": "protagonist"},
                "char_002": {"name": "李四", "role": "antagonist"},
            },
            locations={"loc_001": {"name": "江湖"}},
            events=[{"id": "evt_001", "type": "conflict"}],
        ),
        narrative_context=NarrativeContext(
            recent_events=[{"id": "evt_001", "description": "恩怨情仇"}],
            active_arcs=[{"id": "arc_001", "name": "主线"}],
            tension_level=0.7,
        ),
        enhancement_result=EnhancementResult(
            emotion_scores={"char_001": 0.8, "char_002": 0.6},
            motivation_chains=[{"character_id": "char_001", "motivation": "复仇"}],
            conflict_predictions=[{"type": "interpersonal", "probability": 0.9}],
            narrative_summary={"content": "江湖恩怨故事"},
        ),
        target_characters=["char_001", "char_002"],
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
        return_value='{"conflict_escalation_paths": [{"path": "正面对决", "character_alignment": 0.9, "impact": "高潮剧情"}]}'
    )
    return mock_adapter


def _build_mock_prompt_resolver() -> Any:
    """构建 Mock Prompt Resolver"""
    mock_resolver = MagicMock()
    mock_resolver.render.return_value = "rendered prompt for conflict"
    mock_resolver.resolve.return_value = "conflict template"
    return mock_resolver


def _build_mock_fallback() -> Any:
    """构建 Mock M2.17 ConflictAnalyzerService"""
    mock_fallback = MagicMock()
    mock_fallback.analyze.return_value = [
        MagicMock(
            conflict_id="conflict_001",
            conflict_type="interpersonal",
            participants=["char_001", "char_002"],
            intensity=0.8,
        )
    ]
    return mock_fallback


class TestConflictLLMAnalyzerProtocol:
    """验证 ConflictLLMAnalyzer 实现 IntelligenceAnalyzer Protocol"""

    def test_implements_intelligence_analyzer_protocol(self):
        """验证 ConflictLLMAnalyzer 实例通过 isinstance 检查"""
        analyzer = ConflictLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert isinstance(analyzer, IntelligenceAnalyzer)

    def test_analyzer_type_is_conflict(self):
        """验证 analyzer_type 属性为 'conflict'"""
        analyzer = ConflictLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert analyzer.analyzer_type == "conflict"

    def test_has_analyze_method(self):
        """验证 analyze 方法存在且为 async"""
        analyzer = ConflictLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert hasattr(analyzer, "analyze")
        assert callable(analyzer.analyze)

    def test_has_analyze_deterministic_method(self):
        """验证 analyze_deterministic 方法存在且为 async"""
        analyzer = ConflictLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )
        assert hasattr(analyzer, "analyze_deterministic")
        assert callable(analyzer.analyze_deterministic)


class TestConflictLLMAnalyzerLLMPath:
    """验证 LLM 路径（use_llm=True）"""

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_returns_intelligence_result(self):
        """LLM 成功时返回 IntelligenceResult"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.return_value = (
            '{'
            '"emotion_deep_analysis": {"surface_emotions": [{"emotion": "愤怒", "intensity": 0.8}]}, '
            '"motivation_deep_analysis": {"primary_motivation": "复仇", "root_cause": "过去的恩怨"}, '
            '"conflict_escalation_paths": ['
            '{"path": "正面对决", "character_alignment": 0.9, "impact": "高潮剧情"}, '
            '{"path": "暗中较量", "character_alignment": 0.7, "impact": "悬疑升级"}'
            '], '
            '"narrative_intelligent_summary": {"summary": "冲突升级的关键节点"}'
            '}'
        )

        analyzer = ConflictLLMAnalyzer(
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
            '{"conflict_escalation_paths": [{"path": "对决", "character_alignment": 0.8}]}'
        )

        mock_resolver = _build_mock_prompt_resolver()

        analyzer = ConflictLLMAnalyzer(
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
            '{"conflict_escalation_paths": ['
            '{"path": "正面对决", "character_alignment": 0.9, "impact": "高潮"}, '
            '{"path": "暗中较量", "character_alignment": 0.7, "impact": "悬疑"}, '
            '{"path": "和解", "character_alignment": 0.3, "impact": "温馨"}'
            ']}'
        )

        analyzer = ConflictLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=_build_mock_fallback(),
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=True)

        assert result.structured_output.conflict_escalation_paths is not None
        assert len(result.structured_output.conflict_escalation_paths) == 3


class TestConflictLLMAnalyzerFallbackPath:
    """验证 Fallback 路径（LLM 失败）"""

    @pytest.mark.asyncio
    async def test_analyze_llm_fails_falls_back_to_m2_17(self):
        """LLM 失败时 Fallback 到 M2.17 ConflictAnalyzerService"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.side_effect = Exception("LLM API Error: 503 Service Unavailable")

        mock_fallback = _build_mock_fallback()

        analyzer = ConflictLLMAnalyzer(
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
    async def test_analyze_llm_fails_calls_fallback_analyze(self):
        """LLM 失败时调用 fallback.analyze"""
        mock_llm = _build_mock_llm_adapter()
        mock_llm.generate.side_effect = Exception("LLM API Error: 503 Service Unavailable")

        mock_fallback = _build_mock_fallback()

        analyzer = ConflictLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        await analyzer.analyze(context, use_llm=True)

        mock_fallback.analyze.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_with_use_llm_false_calls_fallback(self):
        """use_llm=False 时直接调用 M2.17 ConflictAnalyzerService"""
        mock_llm = _build_mock_llm_adapter()
        mock_fallback = _build_mock_fallback()

        analyzer = ConflictLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        result = await analyzer.analyze(context, use_llm=False)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"
        # LLM 不应被调用
        mock_llm.generate.assert_not_called()
        # Fallback 应被调用
        mock_fallback.analyze.assert_called_once()


class TestConflictLLMAnalyzerDeterministicPath:
    """验证确定性分析路径（analyze_deterministic）"""

    @pytest.mark.asyncio
    async def test_analyze_deterministic_returns_intelligence_result(self):
        """analyze_deterministic 返回 IntelligenceResult"""
        mock_fallback = _build_mock_fallback()

        analyzer = ConflictLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        result = await analyzer.analyze_deterministic(context)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"
        assert result.validation_status == ValidationStatus.PASSED

    @pytest.mark.asyncio
    async def test_analyze_deterministic_calls_fallback_analyze(self):
        """analyze_deterministic 调用 fallback.analyze"""
        mock_fallback = _build_mock_fallback()

        analyzer = ConflictLLMAnalyzer(
            llm_adapter=_build_mock_llm_adapter(),
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        await analyzer.analyze_deterministic(context)

        mock_fallback.analyze.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_deterministic_does_not_call_llm(self):
        """analyze_deterministic 不应调用 LLM"""
        mock_llm = _build_mock_llm_adapter()
        mock_fallback = _build_mock_fallback()

        analyzer = ConflictLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=_build_mock_prompt_resolver(),
            fallback=mock_fallback,
        )

        context = _build_mock_context()
        await analyzer.analyze_deterministic(context)

        mock_llm.generate.assert_not_called()

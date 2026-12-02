# backend/tests/services/m2_18/test_emotion_analyzer.py
"""
M2.18 T7 - Emotion Analyzer (LLM + Fallback) 测试

验证 EmotionLLMAnalyzer 的三种工作模式：
1. LLM 成功时返回 IntelligenceResult
2. LLM 失败时 Fallback 到 M2.17
3. use_llm=False 时直接调用 M2.17
"""
import pytest
from unittest.mock import AsyncMock, MagicMock

from app.services.m2_18.analyzers.emotion import EmotionLLMAnalyzer
from app.services.m2_18.models.intelligence_context import (
    IntelligenceContext,
    WorldSnapshot,
    NarrativeContext,
    EnhancementResult,
)
from app.services.m2_18.models.enums import AnalysisFocus, AnalysisDepth, ValidationStatus


def _create_mock_context() -> IntelligenceContext:
    """创建用于测试的 IntelligenceContext 实例"""
    return IntelligenceContext(
        world_snapshot=WorldSnapshot(
            characters={"char_001": {"name": "Test Character", "age": 25}},
            locations={"loc_001": {"name": "Test Location"}},
            events=[{"id": "evt_001", "description": "Test event"}],
        ),
        narrative_context=NarrativeContext(
            recent_events=[{"id": "evt_001"}],
            active_arcs=[{"id": "arc_001"}],
            tension_level=0.5,
        ),
        enhancement_result=EnhancementResult(
            emotion_scores={"joy": 0.6, "sadness": 0.3},
            motivation_chains=[],
            conflict_predictions=[],
        ),
        target_characters=["char_001"],
        analysis_focus=AnalysisFocus.CHARACTER,
        depth=AnalysisDepth.STANDARD,
        novel_id="test-novel-001",
        timestamp=1700000000.0,
        request_id="test-request-001",
    )


class TestEmotionLLMAnalyzer:
    """EmotionLLMAnalyzer 测试套件"""

    @pytest.fixture
    def analyzer(self) -> EmotionLLMAnalyzer:
        """创建配置好的 EmotionLLMAnalyzer 实例"""
        # LLM Adapter Mock
        llm_adapter = AsyncMock()
        llm_adapter.generate = AsyncMock(
            return_value='{"emotion_deep_analysis": {"surface_emotions": []}}'
        )
        llm_adapter.model_name = "gpt-4"

        # Prompt Resolver Mock
        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt")

        # Fallback Mock (M2.17 EmotionAnalyzerService)
        fallback = MagicMock()
        fallback.analyze = MagicMock(return_value={"fallback": True})

        return EmotionLLMAnalyzer(llm_adapter, prompt_resolver, fallback)

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success(self, analyzer: EmotionLLMAnalyzer):
        """验证 LLM 成功时返回 IntelligenceResult 且状态为 PASSED"""
        context = _create_mock_context()

        result = await analyzer.analyze(context, use_llm=True)

        # 验证返回类型
        assert isinstance(result, IntelligenceResult)
        # 验证模型版本来自 LLM Adapter
        assert result.model_version == "gpt-4"
        # 验证验证状态为 PASSED
        assert result.validation_status == ValidationStatus.PASSED
        # 验证 LLM 被调用
        analyzer.llm.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_fallback_on_llm_failure(self, analyzer: EmotionLLMAnalyzer):
        """验证 LLM 失败时 Fallback 到 M2.17 确定性分析器"""
        # 模拟 LLM 调用失败
        analyzer.llm.generate = AsyncMock(side_effect=Exception("LLM error"))
        context = _create_mock_context()

        result = await analyzer.analyze(context, use_llm=True)

        # 验证返回类型
        assert isinstance(result, IntelligenceResult)
        # 验证模型版本为确定性版本
        assert result.model_version == "m2_17_deterministic"
        # 验证验证消息包含 fallback 提示
        assert len(result.validation_messages) > 0
        assert "fallback" in result.validation_messages[0].lower()
        # 验证 fallback 被调用
        analyzer.fallback.analyze.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_deterministic_directly(self, analyzer: EmotionLLMAnalyzer):
        """验证 use_llm=False 时直接调用 M2.17 确定性分析器"""
        context = _create_mock_context()

        result = await analyzer.analyze(context, use_llm=False)

        # 验证返回类型
        assert isinstance(result, IntelligenceResult)
        # 验证模型版本为确定性版本
        assert result.model_version == "m2_17_deterministic"
        # 验证 fallback 被调用
        analyzer.fallback.analyze.assert_called_once()
        # 验证 LLM 未被调用
        analyzer.llm.generate.assert_not_called()

    @pytest.mark.asyncio
    async def test_analyze_deterministic_method_directly(self, analyzer: EmotionLLMAnalyzer):
        """验证 analyze_deterministic 方法直接调用 Fallback"""
        context = _create_mock_context()

        result = await analyzer.analyze_deterministic(context)

        # 验证返回类型
        assert isinstance(result, IntelligenceResult)
        # 验证模型版本为确定性版本
        assert result.model_version == "m2_17_deterministic"
        # 验证 fallback 被调用
        analyzer.fallback.analyze.assert_called_once()

    def test_analyzer_type_is_emotion(self, analyzer: EmotionLLMAnalyzer):
        """验证 analyzer_type 为 emotion"""
        assert analyzer.analyzer_type == "emotion"

    def test_implements_intelligence_analyzer_protocol(self, analyzer: EmotionLLMAnalyzer):
        """验证实现 IntelligenceAnalyzer Protocol"""
        from app.services.m2_18.analyzers.base import IntelligenceAnalyzer

        assert isinstance(analyzer, IntelligenceAnalyzer)


# 导入 IntelligenceResult 用于类型检查
from app.services.m2_18.models.intelligence_result import IntelligenceResult

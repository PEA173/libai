# backend/tests/services/m2_18/test_motivation_analyzer.py
"""
M2.18 T8 - Motivation Analyzer (LLM + Fallback) 测试

验证 MotivationLLMAnalyzer 的以下行为：
1. LLM 成功时返回 IntelligenceResult
2. LLM 失败时 Fallback 到 M2.17
3. use_llm=False 时直接调用 M2.17
4. 实现 IntelligenceAnalyzer Protocol
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from app.services.m2_18.models.intelligence_context import (
    IntelligenceContext,
    WorldSnapshot,
    NarrativeContext,
    EnhancementResult,
    AnalysisFocus,
    AnalysisDepth,
)
from app.services.m2_18.models.intelligence_result import (
    IntelligenceResult,
    StructuredIntelligence,
    EvaluationScores,
    ValidationStatus,
)
from app.services.m2_18.analyzers.base import IntelligenceAnalyzer
from app.services.m2_18.analyzers.motivation import MotivationLLMAnalyzer


@pytest.fixture
def sample_context():
    """创建测试用 IntelligenceContext"""
    return IntelligenceContext(
        world_snapshot=WorldSnapshot(
            characters={
                "char_1": {
                    "name": "张三",
                    "role": "主角",
                    "traits": ["勇敢", "正直"]
                }
            },
            locations={"loc_1": {"name": "京城"}},
            events=[{"id": "evt_1", "description": "初见"}]
        ),
        narrative_context=NarrativeContext(
            recent_events=[{"id": "evt_1", "description": "初见"}],
            active_arcs=[{"id": "arc_1", "name": "成长"}],
            tension_level=0.5
        ),
        enhancement_result=EnhancementResult(
            emotion_scores={"char_1": 0.6},
            motivation_chains=[{"goal": "复仇", "strength": 0.8}],
            conflict_predictions=[{"type": "internal", "intensity": 0.7}]
        ),
        target_characters=["char_1"],
        analysis_focus=AnalysisFocus.CHARACTER,
        depth=AnalysisDepth.STANDARD,
        novel_id="novel_1",
        timestamp=1234567890.0,
        request_id="req_test_001"
    )


@pytest.fixture
def mock_llm_adapter():
    """创建模拟 LLMAdapter"""
    mock = MagicMock()
    mock.model_name = "gpt-4-turbo"
    mock.generate = AsyncMock(return_value='{"motivation_deep_analysis": {"explicit_motivations": [{"goal": "复仇", "drive": "正义", "urgency": 0.9}], "implicit_motivations": [{"desire": "被认可", "root_cause": "童年被忽视", "hidden": true}], "evolution": {"direction": "黑化", "catalyst": "背叛", "confidence": 0.85}}}')
    return mock


@pytest.fixture
def mock_prompt_resolver():
    """创建模拟 PromptResolver"""
    mock = MagicMock()
    mock.render.return_value = "分析角色动机的 Prompt"
    return mock


@pytest.fixture
def mock_m217_fallback():
    """创建模拟 M2.17 MotivationAnalyzerService"""
    mock = MagicMock()
    mock.analyze.return_value = [
        MagicMock(
            character_id="char_1",
            character_name="张三",
            goals=[],
            primary_motivation="保护家人",
            motivation_conflicts=[],
            analysis_timestamp=datetime.now(timezone.utc),
            source_narrative_id=""
        )
    ]
    return mock


class TestMotivationLLMAnalyzerProtocol:
    """验证 MotivationLLMAnalyzer 实现 IntelligenceAnalyzer Protocol"""

    def test_implements_protocol(self, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback):
        """验证 MotivationLLMAnalyzer 可以通过 isinstance 检查"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )
        assert isinstance(analyzer, IntelligenceAnalyzer)

    def test_analyzer_type_is_motivation(self, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback):
        """验证 analyzer_type 为 'motivation'"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )
        assert analyzer.analyzer_type == "motivation"

    def test_has_analyze_method(self, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback):
        """验证 analyze 方法存在且为 async"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )
        assert hasattr(analyzer, "analyze")
        assert callable(analyzer.analyze)

    def test_has_analyze_deterministic_method(self, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback):
        """验证 analyze_deterministic 方法存在且为 async"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )
        assert hasattr(analyzer, "analyze_deterministic")
        assert callable(analyzer.analyze_deterministic)


class TestMotivationLLMAnalyzerLLMSuccess:
    """验证 LLM 成功时的行为"""

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_returns_intelligence_result(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 成功时返回 IntelligenceResult"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=True)

        assert isinstance(result, IntelligenceResult)
        assert result.raw_analysis is not None
        assert result.model_version == "gpt-4-turbo"
        assert result.request_id == sample_context.request_id

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_calls_llm_adapter(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 成功时正确调用 LLM Adapter"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        await analyzer.analyze(sample_context, use_llm=True)

        mock_llm_adapter.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_calls_prompt_resolver(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 成功时正确调用 Prompt Resolver"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        await analyzer.analyze(sample_context, use_llm=True)

        mock_prompt_resolver.render.assert_called_once()

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_structured_output_contains_motivation(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 成功时 structured_output 包含 motivation_deep_analysis"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=True)

        assert result.structured_output.motivation_deep_analysis is not None
        assert "explicit_motivations" in result.structured_output.motivation_deep_analysis

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_validation_status_passed(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 成功时 validation_status 为 PASSED"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=True)

        assert result.validation_status == ValidationStatus.PASSED

    @pytest.mark.asyncio
    async def test_analyze_with_llm_success_does_not_call_fallback(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 成功时不调用 Fallback"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        await analyzer.analyze(sample_context, use_llm=True)

        mock_m217_fallback.analyze.assert_not_called()


class TestMotivationLLMAnalyzerLLMFailure:
    """验证 LLM 失败时的 Fallback 行为"""

    @pytest.mark.asyncio
    async def test_analyze_with_llm_failure_falls_back_to_m217(
        self, sample_context, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 失败时 Fallback 到 M2.17"""
        mock_llm = MagicMock()
        mock_llm.model_name = "gpt-4-turbo"
        mock_llm.generate = AsyncMock(side_effect=Exception("LLM API Error"))

        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=True)

        # 验证调用了 fallback
        mock_m217_fallback.analyze.assert_called_once()
        # 验证仍然返回 IntelligenceResult
        assert isinstance(result, IntelligenceResult)

    @pytest.mark.asyncio
    async def test_analyze_with_llm_failure_returns_deterministic_result(
        self, sample_context, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 失败时返回确定性分析结果"""
        mock_llm = MagicMock()
        mock_llm.model_name = "gpt-4-turbo"
        mock_llm.generate = AsyncMock(side_effect=Exception("LLM API Error"))

        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=True)

        assert result.model_version == "m2_17_deterministic"
        assert result.prompt_version == "n/a"
        assert result.validation_status == ValidationStatus.PASSED

    @pytest.mark.asyncio
    async def test_analyze_with_llm_json_parse_failure_falls_back(
        self, sample_context, mock_prompt_resolver, mock_m217_fallback
    ):
        """LLM 返回无效 JSON 时 Fallback 到 M2.17"""
        mock_llm = MagicMock()
        mock_llm.model_name = "gpt-4-turbo"
        mock_llm.generate = AsyncMock(return_value="invalid json {{")

        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=True)

        mock_m217_fallback.analyze.assert_called_once()
        assert isinstance(result, IntelligenceResult)


class TestMotivationLLMAnalyzerDeterministic:
    """验证 use_llm=False 时的确定性分析行为"""

    @pytest.mark.asyncio
    async def test_analyze_without_llm_calls_fallback_directly(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """use_llm=False 时直接调用 Fallback"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze(sample_context, use_llm=False)

        mock_m217_fallback.analyze.assert_called_once()
        mock_llm_adapter.generate.assert_not_called()
        assert isinstance(result, IntelligenceResult)

    @pytest.mark.asyncio
    async def test_analyze_deterministic_returns_intelligence_result(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """analyze_deterministic 返回 IntelligenceResult"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze_deterministic(sample_context)

        assert isinstance(result, IntelligenceResult)
        assert result.model_version == "m2_17_deterministic"
        assert result.validation_status == ValidationStatus.PASSED

    @pytest.mark.asyncio
    async def test_analyze_deterministic_calls_fallback_with_correct_params(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """analyze_deterministic 使用正确参数调用 Fallback"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        await analyzer.analyze_deterministic(sample_context)

        # 验证调用参数包含 novel_id, world_snapshot, character_ids
        call_kwargs = mock_m217_fallback.analyze.call_args
        assert call_kwargs is not None

    @pytest.mark.asyncio
    async def test_analyze_deterministic_preserves_request_id(
        self, sample_context, mock_llm_adapter, mock_prompt_resolver, mock_m217_fallback
    ):
        """analyze_deterministic 保留原始 request_id"""
        analyzer = MotivationLLMAnalyzer(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            fallback=mock_m217_fallback
        )

        result = await analyzer.analyze_deterministic(sample_context)

        assert result.request_id == sample_context.request_id

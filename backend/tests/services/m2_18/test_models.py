# backend/tests/services/m2_18/test_models.py
"""M2.18 IntelligenceContext/Result 模型测试 (TDD)"""
import pytest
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


class TestIntelligenceContext:
    """IntelligenceContext 输入契约测试"""

    def test_create_valid_context(self):
        """验证可以创建有效的 IntelligenceContext 实例"""
        ctx = IntelligenceContext(
            world_snapshot=WorldSnapshot(
                characters={"c1": {"name": "Test"}},
                locations={},
                events=[]
            ),
            narrative_context=NarrativeContext(
                recent_events=[],
                active_arcs=[],
                tension_level=0.5
            ),
            enhancement_result=EnhancementResult(
                emotion_scores={"c1": 0.5},
                motivation_chains=[],
                conflict_predictions=[],
                narrative_summary=None
            ),
            target_characters=["c1"],
            analysis_focus=AnalysisFocus.CHARACTER,
            depth=AnalysisDepth.STANDARD,
            novel_id="n1",
            timestamp=1234567890.0,
            request_id="req_1"
        )
        assert ctx.novel_id == "n1"
        assert ctx.depth == AnalysisDepth.STANDARD
        assert ctx.analysis_focus == AnalysisFocus.CHARACTER
        assert ctx.request_id == "req_1"
        assert ctx.target_characters == ["c1"]

    def test_narrative_result_is_reserved(self):
        """验证 narrative_result 字段标注为 Reserved 扩展点"""
        ctx = IntelligenceContext(
            world_snapshot=WorldSnapshot(
                characters={"c1": {"name": "Test"}},
                locations={},
                events=[]
            ),
            narrative_context=NarrativeContext(
                recent_events=[],
                active_arcs=[],
                tension_level=0.5
            ),
            enhancement_result=EnhancementResult(
                emotion_scores={"c1": 0.5},
                motivation_chains=[],
                conflict_predictions=[],
                narrative_summary=None
            ),
            target_characters=["c1"],
            analysis_focus=AnalysisFocus.CHARACTER,
            depth=AnalysisDepth.STANDARD,
            novel_id="n1",
            timestamp=1234567890.0,
            request_id="req_1"
        )
        # narrative_result 默认为 None
        assert ctx.narrative_result is None
        # 验证字段元数据标注为 reserved (Pydantic v2 使用 json_schema_extra)
        field_info = IntelligenceContext.model_fields["narrative_result"]
        assert field_info.json_schema_extra is not None
        assert field_info.json_schema_extra.get("status") == "reserved"

    def test_extra_fields_forbidden(self):
        """验证额外字段被拒绝 (extra="forbid")"""
        with pytest.raises(Exception):
            IntelligenceContext(
                world_snapshot=WorldSnapshot(
                    characters={},
                    locations={},
                    events=[]
                ),
                narrative_context=NarrativeContext(
                    recent_events=[],
                    active_arcs=[],
                    tension_level=0.0
                ),
                enhancement_result=EnhancementResult(
                    emotion_scores={},
                    motivation_chains=[],
                    conflict_predictions=[],
                    narrative_summary=None
                ),
                target_characters=[],
                analysis_focus=AnalysisFocus.CHARACTER,
                depth=AnalysisDepth.STANDARD,
                novel_id="n1",
                timestamp=1234567890.0,
                request_id="req_1",
                unknown_field="should_fail"  # type: ignore
            )

    def test_depth_default_standard(self):
        """验证 depth 默认值为 STANDARD"""
        ctx = IntelligenceContext(
            world_snapshot=WorldSnapshot(
                characters={},
                locations={},
                events=[]
            ),
            narrative_context=NarrativeContext(
                recent_events=[],
                active_arcs=[],
                tension_level=0.0
            ),
            enhancement_result=EnhancementResult(
                emotion_scores={},
                motivation_chains=[],
                conflict_predictions=[],
                narrative_summary=None
            ),
            target_characters=[],
            analysis_focus=AnalysisFocus.CHARACTER,
            novel_id="n1",
            timestamp=1234567890.0,
            request_id="req_1"
        )
        assert ctx.depth == AnalysisDepth.STANDARD


class TestIntelligenceResult:
    """IntelligenceResult 输出契约测试"""

    def test_create_valid_result(self):
        """验证可以创建有效的 IntelligenceResult 实例"""
        result = IntelligenceResult(
            raw_analysis='{"test": true}',
            structured_output=StructuredIntelligence(
                emotion_deep_analysis={"test": True}
            ),
            model_version="gpt-4-turbo",
            prompt_version="emotion/v1",
            confidence_score=0.85,
            evaluation_scores=EvaluationScores(
                coherence=0.9,
                hallucination=0.1,
                relevance=0.8,
                consistency=0.95
            ),
            validation_status=ValidationStatus.PASSED,
            request_id="req_1",
            processing_time_ms=1500
        )
        assert result.validation_status == ValidationStatus.PASSED
        assert result.cache_hit is False
        assert result.model_version == "gpt-4-turbo"
        assert result.prompt_version == "emotion/v1"
        assert result.confidence_score == 0.85
        assert result.processing_time_ms == 1500

    def test_evaluation_scores_values(self):
        """验证评估分数在有效范围内"""
        scores = EvaluationScores(
            coherence=0.9,
            hallucination=0.1,
            relevance=0.8,
            consistency=0.95
        )
        assert 0.0 <= scores.coherence <= 1.0
        assert 0.0 <= scores.hallucination <= 1.0
        assert 0.0 <= scores.relevance <= 1.0
        assert 0.0 <= scores.consistency <= 1.0

    def test_structured_intelligence_optional_fields(self):
        """验证 StructuredIntelligence 所有字段都是可选的"""
        structured = StructuredIntelligence()
        assert structured.emotion_deep_analysis is None
        assert structured.motivation_deep_analysis is None
        assert structured.conflict_escalation_paths is None
        assert structured.narrative_intelligent_summary is None

    def test_validation_status_enum_values(self):
        """验证 ValidationStatus 枚举值正确"""
        assert ValidationStatus.PASSED.value == "passed"
        assert ValidationStatus.WARNING.value == "warning"
        assert ValidationStatus.FAILED.value == "failed"

    def test_extra_fields_forbidden(self):
        """验证额外字段被拒绝 (extra="forbid")"""
        with pytest.raises(Exception):
            IntelligenceResult(
                raw_analysis='{"test": true}',
                structured_output=StructuredIntelligence(),
                model_version="gpt-4-turbo",
                prompt_version="emotion/v1",
                confidence_score=0.85,
                evaluation_scores=EvaluationScores(
                    coherence=0.9,
                    hallucination=0.1,
                    relevance=0.8,
                    consistency=0.95
                ),
                validation_status=ValidationStatus.PASSED,
                request_id="req_1",
                processing_time_ms=1500,
                unknown_field="should_fail"  # type: ignore
            )

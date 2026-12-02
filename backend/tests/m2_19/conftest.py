"""M2.19 共享 fixtures — 验证 M2.18 → M2.19 导入链"""
import pytest
from datetime import datetime
from app.services.m2_18.models.intelligence_result import (
    IntelligenceResult, StructuredIntelligence, EvaluationScores
)
from app.services.m2_18.models.enums import ValidationStatus


@pytest.fixture
def mock_structured_intelligence() -> StructuredIntelligence:
    return StructuredIntelligence(
        emotion_deep_analysis={
            "surface_emotions": [{"emotion": "anger", "intensity": 0.8, "trigger": "betrayal"}],
            "deep_emotions": [{"emotion": "trust_issues", "root_cause": "past_trauma"}],
            "trajectory": {"direction": "escalating", "confidence": 0.85}
        },
        motivation_deep_analysis={
            "inferred_motivations": [{"motivation": "seek_justice", "confidence": 0.75}],
            "hidden_desires": [{"desire": "revenge"}],
            "motivation_conflicts": [{"conflict_type": "duty_vs_desire"}]
        },
        conflict_escalation_paths=[{
            "path_id": "path_001",
            "current_stage": "escalation",
            "next_stages": [{"stage": "confrontation", "probability": 0.6}],
            "escalation_potential": 0.8
        }],
        narrative_intelligent_summary={
            "summary_text": "Protagonist discovers ally betrayal.",
            "key_themes": ["betrayal", "trust"],
            "narrative_arc_analysis": {"current_phase": "rising_action"},
            "character_insights": [
                {"character_id": "char_001", "development_trajectory": "descending_into_anger"}
            ]
        }
    )


@pytest.fixture
def mock_evaluation_scores() -> EvaluationScores:
    return EvaluationScores(coherence=0.9, hallucination=0.1, relevance=0.85, consistency=0.95)


@pytest.fixture
def mock_intelligence_result(mock_structured_intelligence, mock_evaluation_scores) -> IntelligenceResult:
    return IntelligenceResult(
        raw_analysis='{"emotion": "anger"}',
        structured_output=mock_structured_intelligence,
        model_version="gpt-4-turbo",
        prompt_version="emotion/v1",
        confidence_score=0.88,
        evaluation_scores=mock_evaluation_scores,
        validation_status=ValidationStatus.PASSED,
        validation_messages=["验证通过"],
        request_id="req_m2_19_001",
        processing_time_ms=2500,
        cache_hit=False
    )

# backend/app/world_model/m2_11/tests/test_models.py
import pytest
from app.world_model.m2_11.models import (
    NarrativeOptions, NarrativeTask,
    EventContext, EntityState, TimelineContext, NarrativeContext,
    EventImportance, Motivation, MotivationAnalysis, CausalityExplanation,
    LLMUsage, LLMOutput, NarrativeResult,
)


class TestModels:
    def test_narrative_options_defaults(self):
        opts = NarrativeOptions()
        assert opts.enable_llm is False
        assert opts.max_depth == 10
        assert opts.task == "summarize_chain"
        assert opts.include_context is False

    def test_event_context_creation(self):
        ctx = EventContext(
            event_id="evt_1",
            event_type="battle",
            description="Battle",
            story_position=5,
            entity_ids=["char_zs"],
            depth=3,
        )
        assert ctx.event_id == "evt_1"
        assert ctx.depth == 3

    def test_entity_state_snapshot_field(self):
        state = EntityState(
            entity_id="char_zs",
            entity_type="character",
            name="张三",
            version=1,
            state_snapshot={"status": "active"},
        )
        assert state.state_snapshot["status"] == "active"

    def test_narrative_context_creation(self):
        ctx = NarrativeContext(
            event_chain=[],
            entities=[],
            timeline=TimelineContext(current_chapter=1, event_sequence=[]),
            branch_id="main",
            root_event_id="evt_root",
        )
        assert ctx.branch_id == "main"

    def test_event_importance_factors_typed(self):
        imp = EventImportance(
            event_id="evt_1",
            score=0.8,
            reasons=["major_conflict"],
            factors={"impact_scope": 0.9, "dependency_count": 5},
        )
        assert imp.score == 0.8
        assert imp.factors["dependency_count"] == 5

    def test_llm_usage_optional_fields(self):
        usage = LLMUsage(prompt_tokens=100, completion_tokens=50)
        assert usage.total_tokens is None  # optional

    def test_narrative_result_defaults(self):
        result = NarrativeResult(
            summary="test",
            key_events=[],
            motivations=[],
        )
        assert result.llm_output is None
        assert result.causality_explanations == []
        assert result.warnings == []

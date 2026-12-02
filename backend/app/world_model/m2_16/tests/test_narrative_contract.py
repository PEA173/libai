# backend/app/world_model/m2_16/tests/test_narrative_contract.py
"""M2.16 Schema Validation Tests - TDD Red Phase.

Validates Pydantic schemas:
- NarrativeRequest
- NarrativeExplainResponse
- NarrativeSuggestResponse
- SuggestionItem
- NarrativeContextDTO
- WorldSnapshotDTO
- SuggestionType
"""
import pytest
from pydantic import ValidationError


class TestNarrativeRequest:
    """NarrativeRequest schema validation."""

    def test_narrative_request_minimum_fields(self):
        """NarrativeRequest requires simulation_id and source_branch_id."""
        from app.world_model.m2_16.schemas import NarrativeRequest

        # Should succeed with minimum required fields
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
        )
        assert req.simulation_id == "sim_001"
        assert req.source_branch_id == "main"
        assert req.narrative_mode == "explain"

    def test_narrative_request_all_fields(self):
        """NarrativeRequest with all optional fields."""
        from app.world_model.m2_16.schemas import NarrativeRequest

        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="suggest",
            perspective="first_person",
            focus_entity_ids=["char_001"],
            tone="dramatic",
            style="dramatic",
            language="zh",
            max_suggestions=5,
        )
        assert req.perspective == "first_person"
        assert req.tone == "dramatic"
        assert req.max_suggestions == 5

    def test_narrative_request_missing_simulation_id_raises(self):
        """NarrativeRequest without simulation_id should raise ValidationError."""
        from app.world_model.m2_16.schemas import NarrativeRequest

        with pytest.raises(ValidationError):
            NarrativeRequest(source_branch_id="main")


class TestNarrativeExplainResponse:
    """NarrativeExplainResponse schema validation."""

    def test_explain_response_minimum_fields(self):
        """NarrativeExplainResponse with minimum fields."""
        from app.world_model.m2_16.schemas import NarrativeExplainResponse

        resp = NarrativeExplainResponse(
            simulation_id="sim_001",
            explanation="张三与李四关系缓和。",
        )
        assert resp.simulation_id == "sim_001"
        assert resp.confidence == 0.0

    def test_explain_response_all_fields(self):
        """NarrativeExplainResponse with all fields."""
        from app.world_model.m2_16.schemas import NarrativeExplainResponse

        resp = NarrativeExplainResponse(
            simulation_id="sim_001",
            explanation="由于张三年龄增长...",
            style="dramatic",
            perspective="third_person",
            confidence=0.85,
            referenced_entities=["char_001"],
            referenced_events=["evt_001"],
            warnings=["测试警告"],
            created_at="2026-08-05T10:00:00Z",
        )
        assert resp.confidence == 0.85
        assert len(resp.referenced_entities) == 1


class TestNarrativeSuggestResponse:
    """NarrativeSuggestResponse schema validation."""

    def test_suggest_response_empty(self):
        """NarrativeSuggestResponse with no suggestions."""
        from app.world_model.m2_16.schemas import NarrativeSuggestResponse

        resp = NarrativeSuggestResponse(simulation_id="sim_001")
        assert resp.simulation_id == "sim_001"
        assert resp.suggestions == []

    def test_suggest_response_with_suggestions(self):
        """NarrativeSuggestResponse with suggestions."""
        from app.world_model.m2_16.schemas import NarrativeSuggestResponse, SuggestionItem

        sugg = SuggestionItem(
            id="sugg_001",
            type="event_creation",
            title="测试建议",
            description="测试描述",
            confidence=0.78,
            related_entity_ids=["char_001"],
        )
        resp = NarrativeSuggestResponse(
            simulation_id="sim_001",
            suggestions=[sugg],
            perspective_used="third_person",
        )
        assert len(resp.suggestions) == 1
        assert resp.suggestions[0].confidence == 0.78


class TestSuggestionType:
    """SuggestionType enum validation."""

    def test_suggestion_type_values(self):
        """SuggestionType should have correct values."""
        from app.world_model.m2_16.schemas import SuggestionType

        assert SuggestionType.EVENT_CREATION == "event_creation"
        assert SuggestionType.RELATIONSHIP_CHANGE == "relationship_change"
        assert SuggestionType.ENTITY_FATE == "entity_fate"
        assert SuggestionType.PLOT_BRANCH == "plot_branch"
        assert SuggestionType.CHARACTER_DECISION == "character_decision"
        assert SuggestionType.CONFLICT_ESCALATION == "conflict_escalation"


class TestNarrativeContextDTO:
    """NarrativeContextDTO schema validation."""

    def test_context_dto_defaults(self):
        """NarrativeContextDTO with default values."""
        from app.world_model.m2_16.schemas import NarrativeContextDTO

        ctx = NarrativeContextDTO()
        assert ctx.perspective == "third_person"
        assert ctx.pace == "normal"
        assert ctx.focus_entity_ids == []
        assert ctx.available_perspectives == []
        assert ctx.available_tones == []

    def test_context_dto_with_values(self):
        """NarrativeContextDTO with values."""
        from app.world_model.m2_16.schemas import NarrativeContextDTO

        ctx = NarrativeContextDTO(
            perspective="first_person",
            pace="slow",
            focus_entity_ids=["char_001"],
            available_perspectives=["first_person", "third_person", "omniscient"],
            available_tones=["neutral", "dramatic"],
        )
        assert ctx.perspective == "first_person"
        assert len(ctx.available_perspectives) == 3


class TestWorldSnapshotDTO:
    """WorldSnapshotDTO schema validation."""

    def test_snapshot_dto_with_entities(self):
        """WorldSnapshotDTO with entity data."""
        from app.world_model.m2_16.schemas import WorldSnapshotDTO

        snap = WorldSnapshotDTO(
            branch_id="main",
            entity_count=10,
            relationship_count=5,
            event_count=3,
            entities=[
                {"entity_id": "char_001", "name": "张三", "entity_type": "character", "state": {"age": 25}}
            ],
        )
        assert snap.branch_id == "main"
        assert snap.entity_count == 10
        assert len(snap.entities) == 1

# backend/app/world_model/m2_16/tests/test_narrative_service.py
"""M2.16 NarrativeService Tests - TDD Red Phase.

Validates NarrativeService:
- explain() generates text explanation
- suggest() generates suggestions
- build_context() builds narrative context
- accept_suggestion() converts suggestion to intervention
- get_suggestion() retrieves suggestion details
- reject_suggestion() rejects suggestion
"""
import pytest
from unittest.mock import MagicMock, patch


class TestNarrativeServiceExplain:
    """NarrativeService.explain() validation."""

    def test_explain_returns_explanation_response(self):
        """explain() should return NarrativeExplainResponse."""
        from app.world_model.m2_16.narrative_service import NarrativeService
        from app.world_model.m2_16.schemas import NarrativeRequest

        service = NarrativeService()
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="explain",
        )

        with patch.object(service, "_call_ai", return_value="模拟解释文本"):
            resp = service.explain(req)

        assert resp.simulation_id == "sim_001"
        assert resp.explanation is not None
        assert len(resp.explanation) > 0

    def test_explain_with_style(self):
        """explain() should apply style parameter."""
        from app.world_model.m2_16.narrative_service import NarrativeService
        from app.world_model.m2_16.schemas import NarrativeRequest

        service = NarrativeService()
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="explain",
            style="dramatic",
        )

        with patch.object(service, "_call_ai", return_value="戏剧性解释"):
            resp = service.explain(req)

        assert resp.style == "dramatic"

    def test_explain_handles_ai_failure(self):
        """explain() should gracefully handle AI failure."""
        from app.world_model.m2_16.narrative_service import NarrativeService
        from app.world_model.m2_16.schemas import NarrativeRequest

        service = NarrativeService()
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="explain",
        )

        with patch.object(service, "_call_ai", side_effect=Exception("AI 错误")):
            resp = service.explain(req)

        # Should return default explanation on failure
        assert resp.explanation is not None
        assert "无法生成" in resp.explanation or "默认" in resp.explanation


class TestNarrativeServiceSuggest:
    """NarrativeService.suggest() validation."""

    def test_suggest_returns_suggestions(self):
        """suggest() should return NarrativeSuggestResponse with suggestions."""
        from app.world_model.m2_16.narrative_service import NarrativeService
        from app.world_model.m2_16.schemas import NarrativeRequest

        service = NarrativeService()
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="suggest",
            max_suggestions=3,
        )

        with patch.object(service, "_call_ai", return_value="建议1\n建议2"):
            resp = service.suggest(req)

        assert resp.simulation_id == "sim_001"
        assert len(resp.suggestions) > 0

    def test_suggest_respects_max_suggestions(self):
        """suggest() should respect max_suggestions parameter."""
        from app.world_model.m2_16.narrative_service import NarrativeService
        from app.world_model.m2_16.schemas import NarrativeRequest

        service = NarrativeService()
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="suggest",
            max_suggestions=2,
        )

        with patch.object(service, "_call_ai", return_value="s1\ns2\ns3"):
            resp = service.suggest(req)

        # Should limit to max_suggestions
        assert len(resp.suggestions) <= 2


class TestNarrativeServiceContext:
    """NarrativeService.build_context() validation."""

    def test_build_context_returns_context(self):
        """build_context() should return NarrativeContextResponse."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        resp = service.build_context(branch_id="main")

        assert resp.branch_id == "main"
        assert resp.context is not None
        assert resp.context.perspective == "third_person"

    def test_build_context_with_focus_entities(self):
        """build_context() should accept focus_entity_ids."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        resp = service.build_context(
            branch_id="main",
            focus_entity_ids=["char_001"],
        )

        assert resp.context.focus_entity_ids == ["char_001"]


class TestNarrativeServiceAcceptSuggestion:
    """NarrativeService.accept_suggestion() validation."""

    def test_accept_suggestion_creates_intervention(self):
        """accept_suggestion() should create Intervention."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        # Create a suggestion first
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        resp = service.accept_suggestion(
            suggestion_id=sugg_id,
            simulation_id="sim_001",
            target_branch_id="main",
        )

        assert resp.intervention is not None
        assert resp.simulation_preview is not None

    def test_accept_suggestion_returns_preview(self):
        """accept_suggestion() should return simulation preview."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        # Create a suggestion first
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        resp = service.accept_suggestion(
            suggestion_id=sugg_id,
            simulation_id="sim_001",
            target_branch_id="main",
        )

        assert resp.new_simulation_id is not None
        assert resp.new_simulation_id != ""

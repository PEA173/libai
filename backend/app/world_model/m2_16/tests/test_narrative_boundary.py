# backend/app/world_model/m2_16/tests/test_narrative_boundary.py
"""M2.16 Boundary Tests - TDD Red Phase.

Validates AI World Mutation Permission boundary:
- AI Suggestion cannot directly mutate World Model
- NarrativeService does not access World DB directly
- Suggestion must go through Intervention → Simulation → Commit
- AI Provider belongs to implementation layer (not in Contract)
- Only Commit Event can update World
"""
import pytest


class TestAIMutationPermission:
    """AI cannot mutate World Model directly."""

    def test_narrative_service_has_no_db_connection(self):
        """NarrativeService should not have direct World DB connection."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        # NarrativeService should not have db_connection or similar attribute
        assert not hasattr(service, "db_connection")
        assert not hasattr(service, "world_db")

    def test_suggestion_does_not_mutate_world(self):
        """Creating a Suggestion should not modify any World state."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        # Create a suggestion - this should NOT modify any world state
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        # Suggestion is just stored in memory
        sugg = store.get(sugg_id)
        assert sugg is not None
        assert sugg["title"] == "测试建议"

    def test_explanation_does_not_mutate_world(self):
        """Narrative Explanation should be read-only."""
        from app.world_model.m2_16.schemas import NarrativeExplainResponse

        resp = NarrativeExplainResponse(
            simulation_id="sim_001",
            explanation="这是一个解释",
        )
        # Explanation should not have any mutation methods
        assert not hasattr(resp, "apply_to_world")
        assert not hasattr(resp, "commit")

    def test_narrative_service_uses_snapshot_resolver(self):
        """NarrativeService should get World data through Snapshot Resolver."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        # NarrativeService should have or use a snapshot_resolver
        # but should NOT directly query world DB
        assert hasattr(service, "snapshot_resolver") or hasattr(service, "_get_snapshot")


class TestM215AdapterBoundary:
    """M2.16 does not directly access M2.15 internal structures."""

    def test_narrative_service_does_not_import_m215_internal(self):
        """NarrativeService should not import M2.15 internal structures."""
        import inspect
        from app.world_model import m2_16

        source = inspect.getsource(m2_16)
        # Should not directly import m2_15 internal modules
        assert "m2_15.simulation_service" not in source

    def test_narrative_api_uses_m215_adapter(self):
        """Narrative API should use M2.15 adapter interface."""
        from app.world_model.m2_16.narrative_service import NarrativeService

        service = NarrativeService()
        # Should have adapter for getting simulation results
        assert hasattr(service, "get_simulation_result") or hasattr(service, "_get_simulation")


class TestAIProviderIsolation:
    """AI Provider belongs to implementation layer, not Contract."""

    def test_narrative_request_has_no_provider_field(self):
        """NarrativeRequest should not have provider field."""
        from app.world_model.m2_16.schemas import NarrativeRequest

        # Provider is implementation detail, not in Contract
        assert "provider" not in NarrativeRequest.model_fields

    def test_narrative_response_has_no_model_field(self):
        """NarrativeResponse should not expose model information."""
        from app.world_model.m2_16.schemas import NarrativeExplainResponse

        # Model info is implementation detail
        assert "model" not in NarrativeExplainResponse.model_fields
        assert "provider" not in NarrativeExplainResponse.model_fields


class TestSuggestionCommitPermission:
    """Only Commit Event can update World, not Suggestion."""

    def test_suggestion_cannot_mutate_world(self):
        """Suggestion should not have any method to mutate World."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        sugg = store.get(sugg_id)
        # Suggestion should not have mutation methods
        assert "apply_to_world" not in sugg
        assert "commit" not in sugg
        assert "mutate" not in sugg

    def test_suggestion_status_stays_pending_without_user_action(self):
        """Suggestion should stay PENDING without user accept."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        sugg = store.get(sugg_id)
        assert sugg["status"] == "pending"

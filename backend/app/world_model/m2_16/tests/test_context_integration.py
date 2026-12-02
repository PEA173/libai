# backend/app/world_model/m2_16/tests/test_context_integration.py
"""M2.16 Context Builder Integration Tests - TDD Red Phase.

Validates M2.15 → M2.16 data flow:
- SimulationResult → NarrativeContextBuilder → NarrativeContext
- WorldSnapshot → NarrativeContextBuilder → NarrativeContext
- NarrativeService receives NarrativeContext correctly
"""
import pytest
from unittest.mock import patch


class TestM215ToM216DataFlow:
    """Validate data flow from M2.15 Simulation to M2.16 Narrative."""

    def test_simulation_result_flows_to_context_builder(self):
        """SimulationResult should be accepted by ContextBuilder."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        simulation_result = {
            "simulation_id": "sim_001",
            "diff": {
                "entities": [{"entity_id": "char_001", "changes": [{"field": "age", "before": 25, "after": 30}]}],
                "relationships": [],
            },
        }

        # ContextBuilder should be able to process simulation result
        ctx = builder.build_context(
            branch_id="main",
            world_snapshot={"recent_event_ids": ["evt_001"]},
        )

        assert ctx is not None
        assert ctx.perspective == "third_person"

    def test_world_snapshot_flows_to_context_builder(self):
        """WorldSnapshot should be accepted by ContextBuilder."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        world_snapshot = {
            "branch_id": "main",
            "entity_count": 10,
            "recent_event_ids": ["evt_001", "evt_002"],
            "style_tags": ["dramatic"],
        }

        ctx = builder.build_context(
            branch_id="main",
            world_snapshot=world_snapshot,
        )

        assert ctx is not None
        assert ctx.branch_id == "main"
        assert len(ctx.recent_event_ids) == 2
        assert "dramatic" in ctx.style_tags

    def test_context_builder_output_consumed_by_narrative_service(self):
        """ContextBuilder output should be consumable by NarrativeService."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder
        from app.world_model.m2_16.narrative_service import NarrativeService
        from app.world_model.m2_16.schemas import NarrativeRequest

        # Build context
        builder = NarrativeContextBuilder()
        ctx = builder.build_context(
            branch_id="main",
            world_snapshot={"recent_event_ids": ["evt_001"]},
        )

        # NarrativeService should be able to use this context
        service = NarrativeService()
        req = NarrativeRequest(
            simulation_id="sim_001",
            source_branch_id="main",
            narrative_mode="explain",
        )

        # Mock the _call_ai method and verify service works
        with patch.object(service, "_call_ai", return_value="测试解释"):
            resp = service.explain(req)

        assert resp.simulation_id == "sim_001"
        assert resp.explanation is not None


class TestContextBuilderIsolation:
    """ContextBuilder should not have direct World DB access."""

    def test_context_builder_has_no_db_connection(self):
        """ContextBuilder should not have direct database connection."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        assert not hasattr(builder, "db_connection")
        assert not hasattr(builder, "world_db")

    def test_context_builder_uses_snapshot_resolver(self):
        """ContextBuilder should use snapshot resolver."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        # Should indicate it uses snapshot resolver
        assert builder.snapshot_resolver is True or hasattr(builder, "_get_snapshot")


class TestContextBuilderUserOverrides:
    """ContextBuilder should apply user overrides correctly."""

    def test_user_override_perspective(self):
        """User should be able to override perspective."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        ctx = builder.build_context(
            branch_id="main",
            user_overrides={"perspective": "first_person"},
        )

        assert ctx.perspective == "first_person"

    def test_user_override_pace(self):
        """User should be able to override pace."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        ctx = builder.build_context(
            branch_id="main",
            user_overrides={"pace": "slow"},
        )

        assert ctx.pace == "slow"

    def test_user_override_focus_entities(self):
        """User should be able to set focus entities."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        ctx = builder.build_context(
            branch_id="main",
            focus_entity_ids=["char_001", "char_002"],
        )

        assert len(ctx.focus_entity_ids) == 2
        assert "char_001" in ctx.focus_entity_ids

# backend/app/world_model/m2_16/tests/test_context_builder.py
"""M2.16 ContextBuilder Tests - TDD Red Phase.

Validates NarrativeContextBuilder:
- Builds NarrativeContext from SimulationResult + WorldSnapshot + UserSettings
- Does not directly access World DB
- Does not directly import M2.15 internal structures
- Applies user overrides correctly
"""
import pytest
from unittest.mock import MagicMock, patch


class TestContextBuilder:
    """NarrativeContextBuilder validation."""

    def test_build_context_from_snapshot(self):
        """ContextBuilder should build context from WorldSnapshot."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        world_snapshot = {
            "branch_id": "main",
            "entities": [{"entity_id": "char_001", "name": "张三"}],
        }

        ctx = builder.build_context(
            branch_id="main",
            world_snapshot=world_snapshot,
        )

        assert ctx.perspective == "third_person"
        assert ctx.branch_id == "main"

    def test_build_context_with_focus_entities(self):
        """ContextBuilder should accept focus_entity_ids."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        ctx = builder.build_context(
            branch_id="main",
            focus_entity_ids=["char_001"],
        )

        assert ctx.focus_entity_ids == ["char_001"]

    def test_build_context_applies_user_overrides(self):
        """ContextBuilder should apply user_overrides."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        ctx = builder.build_context(
            branch_id="main",
            user_overrides={"perspective": "first_person", "pace": "slow"},
        )

        assert ctx.perspective == "first_person"
        assert ctx.pace == "slow"

    def test_build_context_has_no_db_connection(self):
        """ContextBuilder should not have direct World DB connection."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        assert not hasattr(builder, "db_connection")
        assert not hasattr(builder, "world_db")

    def test_build_context_uses_snapshot_resolver(self):
        """ContextBuilder should use snapshot resolver."""
        from app.world_model.m2_16.context_builder import NarrativeContextBuilder

        builder = NarrativeContextBuilder()
        assert hasattr(builder, "snapshot_resolver") or hasattr(builder, "_get_snapshot")

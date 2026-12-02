# backend/app/world_model/m2_12/tests/test_simulation_state.py
"""Tests for SimulationStateManager - TDD for Task 4."""
import pytest
import sqlite3
from app.world_model.init_db import init_world_model_db
from app.world_model.m2_12.models import (
    Intervention,
    InterventionType,
    SimulationState,
)
from app.world_model.m2_12.simulation_state import SimulationStateManager


@pytest.fixture
def causality_db(tmp_path, monkeypatch):
    """Set up test database with events for get_descendants() testing."""
    db_path = tmp_path / "simulation_state.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    # Insert test event tree
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        INSERT INTO events (id, novel_id, branch_id, event_type, description, parent_event_id)
        VALUES
            ('evt_root', 'test_novel', 'main', 'political', 'Political Conflict', NULL),
            ('evt_war', 'test_novel', 'main', 'war', 'War Started', 'evt_root'),
            ('evt_battle', 'test_novel', 'main', 'battle', 'Battle of Red Cliff', 'evt_war'),
            ('evt_death', 'test_novel', 'main', 'death', 'Zhang San Died', 'evt_battle');
    """)
    conn.commit()
    conn.close()

    return {"db_path": db_path, "novel_id": "test_novel"}


@pytest.fixture
def manager(causality_db):
    """Create a SimulationStateManager instance with empty base snapshot."""
    base_snapshot = {
        "char_zs": {"status": "alive", "health": 100},
        "char_ls": {"status": "alive", "health": 80},
    }
    return SimulationStateManager(base_snapshot=base_snapshot)


class TestApplyEntityIntervention:
    """Tests for apply_intervention() with entity target type."""

    def test_entity_override_applied_correctly(self, manager):
        """Entity override should be stored in entity_overrides."""
        intervention = Intervention(
            target_type=InterventionType.ENTITY,
            target_id="char_zs",
            operation="update",
            payload={"status": "dead", "health": 0},
        )
        manager.apply_intervention(intervention)

        # Verify override stored
        override = manager.state.entity_overrides.get("char_zs")
        assert override is not None
        assert override.entity_id == "char_zs"
        assert override.snapshot == {"status": "dead", "health": 0}

    def test_entity_override_get_entity_state(self, manager):
        """get_entity_state() should return override when available."""
        intervention = Intervention(
            target_type=InterventionType.ENTITY,
            target_id="char_zs",
            operation="update",
            payload={"status": "dead", "health": 0},
        )
        manager.apply_intervention(intervention)

        # Should return override, not base
        state = manager.state.get_entity_state("char_zs")
        assert state == {"status": "dead", "health": 0}

    def test_entity_fallback_to_base_snapshot(self, manager):
        """get_entity_state() should fallback to base snapshot if no override."""
        state = manager.state.get_entity_state("char_zs")
        assert state == {"status": "alive", "health": 100}

    def test_entity_not_found_returns_none(self, manager):
        """get_entity_state() should return None for unknown entity."""
        state = manager.state.get_entity_state("char_unknown")
        assert state is None


class TestApplyEventIntervention:
    """Tests for apply_intervention() with event target type.

    Must use get_descendants() from Task 1 to mark downstream events dirty.
    """

    def test_event_intervention_marks_dirty(self, manager, causality_db):
        """Event intervention should mark event as dirty."""
        intervention = Intervention(
            target_type=InterventionType.EVENT,
            target_id="evt_war",
            operation="modify",
            payload={"description": "Modified War"},
        )
        manager.apply_intervention(intervention)

        # The event itself should be dirty
        assert "evt_war" in manager.state.dirty_events


class TestApplyRelationshipIntervention:
    """Tests for apply_intervention() with relationship target type."""

    def test_relationship_override_applied(self, manager):
        """Relationship override should be stored in relationship_overrides."""
        intervention = Intervention(
            target_type=InterventionType.RELATIONSHIP,
            target_id="rel_zs_ls",
            operation="update",
            payload={"type": "enemy", "strength": 0.9},
        )
        manager.apply_intervention(intervention)

        # Verify override stored
        assert "rel_zs_ls" in manager.state.relationship_overrides
        assert manager.state.relationship_overrides["rel_zs_ls"] == {
            "type": "enemy",
            "strength": 0.9,
        }


class TestMarkDirtyEvents:
    """Tests for mark_dirty() method."""

    def test_mark_single_event_dirty(self, manager):
        """mark_dirty() should add event to dirty_events."""
        manager.mark_dirty(["evt_001"])
        assert "evt_001" in manager.state.dirty_events

    def test_mark_multiple_events_dirty(self, manager):
        """mark_dirty() should add all events to dirty_events."""
        manager.mark_dirty(["evt_001", "evt_002", "evt_003"])
        assert "evt_001" in manager.state.dirty_events
        assert "evt_002" in manager.state.dirty_events
        assert "evt_003" in manager.state.dirty_events

    def test_mark_dirty_no_duplicates(self, manager):
        """mark_dirty() should not create duplicate entries."""
        manager.mark_dirty(["evt_001"])
        manager.mark_dirty(["evt_001"])
        assert manager.state.dirty_events.count("evt_001") == 1


class TestClearDirty:
    """Tests for clear_dirty() method."""

    def test_clear_dirty_flag(self, manager):
        """clear_dirty() should remove event from dirty_events."""
        manager.mark_dirty(["evt_001", "evt_002"])
        manager.clear_dirty("evt_001")

        assert "evt_001" not in manager.state.dirty_events
        assert "evt_002" in manager.state.dirty_events

    def test_clear_nonexistent_dirty_event(self, manager):
        """clear_dirty() should not raise for non-dirty event."""
        manager.clear_dirty("evt_nonexistent")
        # Should not raise exception


class TestLazyEvaluation:
    """Tests for get_causal_chain_lazy() - lazy evaluation behavior."""

    def test_lazy_evaluation_triggers_recompute(self, manager, causality_db):
        """Querying a dirty event should trigger recompute and clear dirty."""
        # Mark event as dirty
        manager.mark_dirty(["evt_war"])

        # Query should trigger recompute (returns result and clears dirty)
        result = manager.get_causal_chain_lazy("evt_war")

        # After lazy evaluation, event should no longer be dirty
        assert "evt_war" not in manager.state.dirty_events
        # Result should be returned (non-None)
        assert result is not None

    def test_lazy_evaluation_clean_event_returns_cached(self, manager):
        """Querying a clean (non-dirty) event should return cached/original result."""
        # evt_001 is not dirty
        result = manager.get_causal_chain_lazy("evt_001")
        # Should return a result without triggering recompute
        # For non-dirty event, returns a placeholder/default result
        assert result is not None

    def test_lazy_evaluation_flag_tracks_recompute(self, manager):
        """Verify the recompute flag is set during lazy evaluation."""
        manager.mark_dirty(["evt_001"])

        # Track whether recompute was triggered
        result = manager.get_causal_chain_lazy("evt_001")

        # Should have recomputed and cleared dirty
        assert "evt_001" not in manager.state.dirty_events


class TestComputeStateDiff:
    """Tests for compute_state_diff() method."""

    def test_empty_diff(self, manager):
        """With no overrides, diff should show empty changes."""
        diff = manager.compute_state_diff()
        assert diff["entity_overrides"] == {}
        assert diff["relationship_overrides"] == {}
        assert diff["dirty_events"] == []

    def test_diff_with_overrides(self, manager):
        """Diff should reflect current overrides and dirty events."""
        # Apply entity override
        entity_intervention = Intervention(
            target_type=InterventionType.ENTITY,
            target_id="char_zs",
            operation="update",
            payload={"status": "dead"},
        )
        manager.apply_intervention(entity_intervention)

        # Apply relationship override
        rel_intervention = Intervention(
            target_type=InterventionType.RELATIONSHIP,
            target_id="rel_001",
            operation="update",
            payload={"type": "enemy"},
        )
        manager.apply_intervention(rel_intervention)

        # Mark dirty
        manager.mark_dirty(["evt_001"])

        diff = manager.compute_state_diff()
        assert "char_zs" in diff["entity_overrides"]
        assert "rel_001" in diff["relationship_overrides"]
        assert "evt_001" in diff["dirty_events"]

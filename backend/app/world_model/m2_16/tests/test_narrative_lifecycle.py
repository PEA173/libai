# backend/app/world_model/m2_16/tests/test_narrative_lifecycle.py
"""M2.16 Suggestion Lifecycle Tests - TDD Red Phase.

Validates Suggestion status state machine:
PENDING → ACCEPTED → INTERVENTION_CREATED → SIMULATION_PREVIEW → COMMITTED
      ↓ (can go to)
   REJECTED / EXPIRED / FAILED
"""
import pytest


class TestSuggestionStatusTransitions:
    """Suggestion status transition validation."""

    def test_suggestion_starts_in_pending_state(self):
        """New suggestion should start with status PENDING."""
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

    def test_suggestion_can_be_accepted(self):
        """PENDING suggestion can transition to ACCEPTED."""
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
        store.accept(sugg_id, target_branch_id="main")
        sugg = store.get(sugg_id)
        assert sugg["status"] == "accepted"

    def test_suggestion_can_be_rejected(self):
        """PENDING suggestion can transition to REJECTED."""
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
        store.reject(sugg_id, reason="不采纳")
        sugg = store.get(sugg_id)
        assert sugg["status"] == "rejected"

    def test_suggestion_can_expire(self):
        """PENDING suggestion can transition to EXPIRED."""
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
        store.expire(sugg_id)
        sugg = store.get(sugg_id)
        assert sugg["status"] == "expired"

    def test_accepted_suggestion_cannot_be_rejected(self):
        """ACCEPTED suggestion cannot be rejected."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore
        from app.world_model.m2_16.errors import InvalidStateTransitionError

        store = SuggestionStore()
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        store.accept(sugg_id, target_branch_id="main")

        with pytest.raises(InvalidStateTransitionError):
            store.reject(sugg_id, reason="无法拒绝")

    def test_rejected_suggestion_cannot_transition(self):
        """REJECTED suggestion cannot transition to any other state."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore
        from app.world_model.m2_16.errors import InvalidStateTransitionError

        store = SuggestionStore()
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        store.reject(sugg_id, reason="不采纳")

        with pytest.raises(InvalidStateTransitionError):
            store.accept(sugg_id, target_branch_id="main")

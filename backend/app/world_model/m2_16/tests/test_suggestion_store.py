# backend/app/world_model/m2_16/tests/test_suggestion_store.py
"""M2.16 SuggestionStore Tests - TDD Red Phase.

Validates SuggestionStore:
- create() creates new suggestion in PENDING state
- get() retrieves suggestion by ID
- accept() transitions to ACCEPTED
- reject() transitions to REJECTED
- expire() transitions to EXPIRED
- list_all() returns all suggestions
"""
import pytest


class TestSuggestionStore:
    """SuggestionStore validation."""

    def test_create_returns_suggestion_id(self):
        """create() should return a suggestion ID."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试描述",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        assert sugg_id is not None
        assert isinstance(sugg_id, str)

    def test_get_returns_suggestion(self):
        """get() should return suggestion data."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        sugg_id = store.create(
            type="event_creation",
            title="测试建议",
            description="测试描述",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        sugg = store.get(sugg_id)
        assert sugg is not None
        assert sugg["type"] == "event_creation"
        assert sugg["title"] == "测试建议"

    def test_get_nonexistent_returns_none(self):
        """get() for non-existent ID should return None."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        sugg = store.get("nonexistent_id")
        assert sugg is None

    def test_list_all_returns_all_suggestions(self):
        """list_all() should return all suggestions."""
        from app.world_model.m2_16.suggestion_store import SuggestionStore

        store = SuggestionStore()
        store.create(
            type="event_creation",
            title="建议1",
            description="描述1",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        store.create(
            type="event_creation",
            title="建议2",
            description="描述2",
            confidence=0.7,
            related_entity_ids=["char_002"],
            source_simulation_id="sim_001",
        )
        all_suggs = store.list_all()
        assert len(all_suggs) == 2

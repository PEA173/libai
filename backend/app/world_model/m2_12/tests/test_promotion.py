# backend/app/world_model/m2_12/tests/test_promotion.py
import pytest
from app.world_model.m2_12.promotion import PromotionService
from app.world_model.m2_12.models import SimulationState


class TestPromotionService:
    def test_generate_change_set_from_state(self):
        state = SimulationState(
            base_snapshot={},
            entity_overrides={"char_zs": {"status": "dead"}},
        )
        service = PromotionService()
        change_set = service.generate_change_set(state)
        assert "char_zs" in change_set

    def test_promote_creates_branch_id(self):
        state = SimulationState(
            base_snapshot={},
            entity_overrides={"char_zs": {"status": "dead"}},
        )
        service = PromotionService()
        branch_id = service.promote(state, source_branch_id="main")
        assert branch_id.startswith("what_if_")

    def test_intervention_history_preserved(self):
        state = SimulationState(
            base_snapshot={},
            entity_overrides={"char_zs": {"status": "dead"}},
        )
        service = PromotionService()
        history = service.get_intervention_history(state)
        assert "char_zs" in history

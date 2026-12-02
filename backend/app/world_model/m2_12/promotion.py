# backend/app/world_model/m2_12/promotion.py
"""M2.12 Promotion - converts simulation state to persistent branch."""
import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.world_model.m2_12.models import SimulationState


class PromotionService:
    """Handles promotion from ephemeral simulation to persistent branch."""
    
    def generate_change_set(self, state: "SimulationState") -> dict:
        """Generate change set from simulation state.
        
        Returns:
            Dict mapping entity_id -> override snapshot
        """
        return dict(state.entity_overrides)
    
    def promote(self, state: "SimulationState", source_branch_id: str) -> str:
        """Promote simulation to persistent what-if branch.
        
        Args:
            state: SimulationState with overrides
            source_branch_id: Source branch to fork from
            
        Returns:
            New branch ID
        """
        # Generate what-if branch ID
        branch_id = f"what_if_{uuid.uuid4().hex[:8]}"
        
        # TODO: Integrate with M2.3 Change Processor for actual persistence
        # change_set = self.generate_change_set(state)
        # M2.3.apply_changes(source_branch_id, branch_id, change_set)
        
        return branch_id
    
    def get_intervention_history(self, state: "SimulationState") -> dict:
        """Get intervention history as source of truth.
        
        Returns:
            Dict mapping target_id -> override data
        """
        return {
            **state.entity_overrides,
            **state.relationship_overrides,
        }

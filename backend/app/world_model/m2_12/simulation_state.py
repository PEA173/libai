# backend/app/world_model/m2_12/simulation_state.py
"""SimulationStateManager - manages simulation state with delta layer and dirty marking."""
from typing import Any, Optional

from app.world_model.m2_12.models import (
    EntityOverride,
    Intervention,
    InterventionType,
    SimulationState,
)


class SimulationStateManager:
    """Manages simulation state with delta layer overrides and dirty marking.

    This manager provides:
    - Base snapshot (from M2.8, simplified as empty for now)
    - Delta layer (entity/relationship overrides)
    - Dirty marking (track affected events for lazy recompute)
    - Lazy evaluation (recompute only when dirty events are queried)
    """

    def __init__(
        self,
        base_snapshot: dict[str, dict[str, Any]],
        branch_id: str = "main",
        max_depth: int = 10,
    ):
        """Initialize the simulation state manager.

        Args:
            base_snapshot: Base entity snapshot (entity_id -> state dict).
            branch_id: Branch ID for event graph traversal isolation.
            max_depth: Maximum depth for descendant traversal.
        """
        self.state = SimulationState(
            base_snapshot=base_snapshot,
            entity_overrides={},
            relationship_overrides={},
            dirty_events=[],
        )
        self.branch_id = branch_id
        self.max_depth = max_depth
        # Cache for lazy evaluation results
        self._causal_chain_cache: dict[str, dict] = {}

    def apply_intervention(self, intervention: Intervention) -> None:
        """Apply an intervention and mark affected events dirty.

        Args:
            intervention: The intervention to apply.

        Behavior:
            - Entity override: Store in entity_overrides
            - Event intervention: Mark event dirty, plus mark all descendants dirty
            - Relationship override: Store in relationship_overrides
        """
        if intervention.target_type == InterventionType.ENTITY:
            self._apply_entity_override(intervention)
        elif intervention.target_type == InterventionType.EVENT:
            self._apply_event_intervention(intervention)
        elif intervention.target_type == InterventionType.RELATIONSHIP:
            self._apply_relationship_override(intervention)

    def _apply_entity_override(self, intervention: Intervention) -> None:
        """Apply entity intervention - store override in entity_overrides."""
        override = EntityOverride(
            entity_id=intervention.target_id,
            snapshot=intervention.payload,
            source="intervention",
        )
        self.state.entity_overrides[intervention.target_id] = override

    def _apply_event_intervention(self, intervention: Intervention) -> None:
        """Apply event intervention - mark event and descendants dirty."""
        # Mark the event itself dirty
        self._mark_dirty_unique(intervention.target_id)

        # Use get_descendants() from Task 1 to mark downstream events dirty
        try:
            from app.world_model.event_causality import get_descendants

            descendants_result = get_descendants(
                event_id=intervention.target_id,
                branch_id=self.branch_id,
                max_depth=self.max_depth,
            )
            for descendant_id in descendants_result.descendant_ids:
                self._mark_dirty_unique(descendant_id)
        except Exception:
            # If get_descendants fails (e.g., event not in DB), just mark the event itself
            pass

    def _apply_relationship_override(self, intervention: Intervention) -> None:
        """Apply relationship intervention - store override."""
        self.state.relationship_overrides[intervention.target_id] = intervention.payload

    def mark_dirty(self, event_ids: list[str]) -> None:
        """Mark events as needing recompute.

        Args:
            event_ids: List of event IDs to mark dirty.
        """
        for event_id in event_ids:
            self._mark_dirty_unique(event_id)

    def _mark_dirty_unique(self, event_id: str) -> None:
        """Add event to dirty_events without creating duplicates.

        Args:
            event_id: Event ID to mark dirty.
        """
        if event_id not in self.state.dirty_events:
            self.state.dirty_events.append(event_id)

    def clear_dirty(self, event_id: str) -> None:
        """Clear dirty flag after recompute.

        Args:
            event_id: Event ID to clear dirty flag for.
        """
        if event_id in self.state.dirty_events:
            self.state.dirty_events.remove(event_id)

    def get_causal_chain_lazy(self, event_id: str) -> dict:
        """Lazy evaluation: recompute only if dirty.

        If event_id is in dirty_events, triggers a recompute, clears the dirty flag,
        and returns the fresh result. If not dirty, returns cached/original result.

        Args:
            event_id: Event ID to query causal chain for.

        Returns:
            Dict containing causal chain result.
        """
        if event_id in self.state.dirty_events:
            # Trigger recompute
            result = self._recompute_causal_chain(event_id)
            # Clear dirty after successful recompute
            self.clear_dirty(event_id)
            # Cache the result
            self._causal_chain_cache[event_id] = result
            return result

        # Not dirty: return cached result if available
        if event_id in self._causal_chain_cache:
            return self._causal_chain_cache[event_id]

        # Not cached: compute and cache (without dirty marking)
        result = self._recompute_causal_chain(event_id)
        self._causal_chain_cache[event_id] = result
        return result

    def _recompute_causal_chain(self, event_id: str) -> dict:
        """Recompute causal chain for an event.

        This is a placeholder for the actual causal chain computation.
        In production, this would call get_causal_chain() from event_causality.py
        or similar logic.

        Args:
            event_id: Event ID to compute causal chain for.

        Returns:
            Dict with causal chain information.
        """
        try:
            from app.world_model.event_causality import (
                get_causal_chain,
                get_descendants,
                DomainType,
            )

            # Try to find causal chain via entity/relationship versions
            # This is a simplified implementation
            descendants_result = get_descendants(
                event_id=event_id,
                branch_id=self.branch_id,
                max_depth=self.max_depth,
            )

            return {
                "event_id": event_id,
                "branch_id": self.branch_id,
                "descendants": descendants_result.descendant_ids,
                "depth_reached": descendants_result.depth_reached,
                "truncated": descendants_result.truncated,
                "recomputed": True,
            }
        except Exception:
            # Return minimal result if computation fails
            return {
                "event_id": event_id,
                "branch_id": self.branch_id,
                "descendants": [],
                "depth_reached": 0,
                "truncated": False,
                "recomputed": True,
            }

    def compute_state_diff(self) -> dict:
        """Compute state diff from base to current overrides.

        Returns:
            Dict containing entity_overrides, relationship_overrides, and dirty_events.
        """
        # Convert entity_overrides to serializable format
        entity_overrides_dict = {}
        for entity_id, override in self.state.entity_overrides.items():
            entity_overrides_dict[entity_id] = {
                "entity_id": override.entity_id,
                "snapshot": override.snapshot,
                "source": override.source,
            }

        return {
            "entity_overrides": entity_overrides_dict,
            "relationship_overrides": dict(self.state.relationship_overrides),
            "dirty_events": list(self.state.dirty_events),
        }

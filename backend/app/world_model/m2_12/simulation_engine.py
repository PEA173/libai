# backend/app/world_model/m2_12/simulation_engine.py
"""SimulationEngine - main entry point for M2.12 simulation workflow."""
import uuid
from datetime import datetime
from typing import Optional

from app.world_model.m2_12.models import (
    AnalyzerOutput,
    CausalImpact,
    EntityChange,
    EntityOverride,
    Intervention,
    InterventionSummary,
    InterventionType,
    NarrativeImpact,
    RelationshipChange,
    SimulationMetrics,
    SimulationRequest,
    SimulationResult,
    SimulationState,
    StateDiff,
)


class SimulationEngine:
    """Simulation engine for what-if analysis.

    Provides two modes:
    - preview(): Ephemeral simulation without persistence
    - commit(): Persistent simulation that creates a what-if branch
    """

    def __init__(self, world_model_service: Optional[object] = None):
        """Initialize the simulation engine.

        Args:
            world_model_service: Optional service for M2.8 snapshot access.
                                Not used in preview/commit core logic.
        """
        self._world_model = world_model_service

    def preview(self, request: SimulationRequest) -> SimulationResult:
        """Run ephemeral simulation (no persistence).

        Flow:
        1. Generate simulation_id (sim_xxx)
        2. Build SimulationState (base snapshot from M2.8 - simplified as empty for now)
        3. Apply interventions to state
        4. Compute state diff
        5. Return SimulationResult (no persistence)

        Args:
            request: Simulation request with interventions and options.

        Returns:
            SimulationResult with diff, impacts, and metrics.
        """
        simulation_id = f"sim_{uuid.uuid4().hex[:12]}"

        # Step 2: Build simulation state (simplified - empty base for now)
        state = SimulationState(
            base_snapshot={},
            entity_overrides={},
            relationship_overrides={},
            dirty_events=[],
        )

        # Step 3: Apply interventions to state
        entity_changes, relationship_changes = self._apply_interventions(
            request.interventions, state
        )

        # Step 4: Compute intervention summary
        intervention_summary = self._compute_intervention_summary(request.interventions)

        # Step 5: Compute state diff
        state_diff = StateDiff(
            entity_changes=entity_changes,
            relationship_changes=relationship_changes,
        )

        # Step 6: Compute causal impact (simplified)
        causal_impact = CausalImpact(
            affected_events=[],
            added_events=[],
            removed_events=[],
        )

        # Step 7: Compute narrative impact (simplified)
        narrative_impact = NarrativeImpact(
            character_arcs={},
            theme_changes={},
            summary="",
        )

        # Step 8: Compute metrics
        metrics = SimulationMetrics(
            duration_ms=0,
            entities_affected=len(entity_changes),
            events_affected=0,
            dirty_events_count=len(state.dirty_events),
        )

        # Step 9: Build result
        result = SimulationResult(
            simulation_id=simulation_id,
            source_branch_id=request.source_branch_id,
            intervention_summary=intervention_summary,
            state_diff=state_diff,
            causal_impact=causal_impact,
            narrative_impact=narrative_impact,
            metrics=metrics,
            analyzer_outputs=[],
            warnings=[],
        )

        return result

    def commit(self, request: SimulationRequest) -> tuple[SimulationResult, str]:
        """Run persistent simulation, returns (result, branch_id).

        Flow:
        1. Run preview() first
        2. Generate branch_id (what_if_xxx)
        3. TODO: Persist via M2.3 (Task 6)
        4. Return (SimulationResult, branch_id)

        Args:
            request: Simulation request with interventions and options.

        Returns:
            Tuple of (SimulationResult, branch_id).
        """
        # Step 1: Run preview first
        result = self.preview(request)

        # Step 2: Generate branch ID
        branch_id = f"what_if_{uuid.uuid4().hex[:12]}"

        # Step 3: TODO: Persist via M2.3 (Task 6)
        # Persistence logic will be implemented in Task 6

        # Step 4: Return result with branch ID
        return result, branch_id

    def _apply_interventions(
        self,
        interventions: list[Intervention],
        state: SimulationState,
    ) -> tuple[list[EntityChange], list[RelationshipChange]]:
        """Apply interventions to simulation state and compute changes.

        Args:
            interventions: List of interventions to apply.
            state: Current simulation state (mutated in place).

        Returns:
            Tuple of (entity_changes, relationship_changes).
        """
        entity_changes: list[EntityChange] = []
        relationship_changes: list[RelationshipChange] = []

        for intervention in interventions:
            if intervention.target_type == InterventionType.ENTITY:
                # Create entity override
                override = EntityOverride(
                    entity_id=intervention.target_id,
                    snapshot=intervention.payload,
                    source="intervention",
                )
                state.entity_overrides[intervention.target_id] = override

                # Compute entity changes
                before = state.base_snapshot.get(intervention.target_id, {})
                after = intervention.payload

                # Track field-level changes
                all_fields = set(before.keys()) | set(after.keys())
                for field in all_fields:
                    before_val = before.get(field)
                    after_val = after.get(field)
                    if before_val != after_val:
                        change = EntityChange(
                            entity_id=intervention.target_id,
                            field=field,
                            before=before_val,
                            after=after_val,
                        )
                        entity_changes.append(change)

            elif intervention.target_type == InterventionType.RELATIONSHIP:
                # Track relationship override
                state.relationship_overrides[intervention.target_id] = (
                    intervention.payload
                )

                # Compute relationship changes
                change = RelationshipChange(
                    relationship_id=intervention.target_id,
                    field="payload",
                    before=None,
                    after=intervention.payload,
                )
                relationship_changes.append(change)

            elif intervention.target_type == InterventionType.EVENT:
                # Track dirty events
                state.dirty_events.append(intervention.target_id)

        return entity_changes, relationship_changes

    def _compute_intervention_summary(
        self, interventions: list[Intervention]
    ) -> InterventionSummary:
        """Compute summary of interventions by type.

        Args:
            interventions: List of interventions.

        Returns:
            InterventionSummary with counts by type.
        """
        summary = InterventionSummary(
            total=len(interventions),
            entity=sum(
                1 for i in interventions if i.target_type == InterventionType.ENTITY
            ),
            event=sum(
                1 for i in interventions if i.target_type == InterventionType.EVENT
            ),
            relationship=sum(
                1 for i in interventions
                if i.target_type == InterventionType.RELATIONSHIP
            ),
            applied_at=datetime.now(),
        )
        return summary

# backend/app/world_model/m2_16/intervention/preview.py
"""M2.16 Preview operations (FP6, FP8).

Handles preview generation via SimulationIntegrationPort.
Does NOT modify World - read-only operation.
"""
from __future__ import annotations

from typing import Any

from app.world_model.m2_16.intervention.models import (
    Intervention,
    InterventionStatus,
)
from app.world_model.m2_16.intervention.lifecycle import assert_transition
from app.world_model.m2_16.intervention.errors import PreviewGenerationError
from app.world_model.m2_16.integration.ports import SimulationIntegrationPort


class PreviewRuntime:
    """Manages preview generation - read-only Simulation operation.

    Encapsulates preview logic for dependency injection into InterventionService.
    """

    def __init__(
        self,
        snapshot_resolver: Any,
        simulation_port: SimulationIntegrationPort,
    ) -> None:
        self._snapshot_resolver = snapshot_resolver
        self._simulation_port = simulation_port

    def generate_preview(self, intervention: Intervention) -> Intervention:
        """Generate preview for intervention - read-only, does NOT modify World."""
        assert_transition(intervention.status, InterventionStatus.PREVIEWING)

        intervention.status = InterventionStatus.PREVIEWING

        try:
            branch_snapshot = self._snapshot_resolver.get(intervention.target_branch_id)
            preview_result = self._simulation_port.generate_preview(
                intervention=intervention.to_contract(),
            )
            intervention.preview = preview_result
            intervention.status = InterventionStatus.PREVIEWED
            return intervention
        except PreviewGenerationError:
            intervention.status = InterventionStatus.PREVIEW_FAILED
            return intervention

    def retry_preview(self, intervention: Intervention) -> Intervention:
        """Retry failed preview."""
        if intervention.status != InterventionStatus.PREVIEW_FAILED:
            raise ValueError(
                f"Intervention must be in PREVIEW_FAILED state, got {intervention.status.value}"
            )
        intervention.status = InterventionStatus.ACCEPTED
        return self.generate_preview(intervention)
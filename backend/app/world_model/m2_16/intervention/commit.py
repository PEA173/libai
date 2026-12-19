# backend/app/world_model/m2_16/intervention/commit.py
"""M2.16 Commit boundary (FP6, FP8).

The ONLY World-mutation entry point: executes commit via
SimulationIntegrationPort.commit(). Mirrors PreviewRuntime's shape so
InterventionService can inject either component in tests.
"""
from __future__ import annotations

from app.world_model.m2_16.intervention.models import (
    Intervention,
    InterventionStatus,
)
from app.world_model.m2_16.intervention.lifecycle import assert_transition
from app.world_model.m2_16.intervention.errors import CommitFailedError
from app.world_model.m2_16.integration.ports import SimulationIntegrationPort


class CommitBoundary:
    """Executes commit of a previewed intervention via the simulation port."""

    def __init__(self, simulation_port: SimulationIntegrationPort) -> None:
        self._simulation_port = simulation_port

    def execute_commit(self, intervention: Intervention) -> Intervention:
        """Commit a PREVIEWED (or COMMIT_FAILED, on retry) intervention."""
        assert_transition(intervention.status, InterventionStatus.COMMITTING)
        if intervention.preview is None:
            raise ValueError(
                f"Intervention {intervention.id} has no preview to commit"
            )

        intervention.status = InterventionStatus.COMMITTING
        intervention.error = None
        try:
            receipt = self._simulation_port.commit(preview=intervention.preview)
        except CommitFailedError as exc:
            intervention.status = InterventionStatus.COMMIT_FAILED
            intervention.error = str(exc)
            return intervention

        intervention.commit_receipt = receipt
        if receipt is not None and getattr(receipt, "success", True):
            intervention.status = InterventionStatus.COMMITTED
        else:
            intervention.status = InterventionStatus.COMMIT_FAILED
            intervention.error = "Commit receipt reported failure"
        return intervention

    def retry_commit(self, intervention: Intervention) -> Intervention:
        """Retry a failed commit (COMMIT_FAILED -> COMMITTING is valid)."""
        if intervention.status != InterventionStatus.COMMIT_FAILED:
            raise ValueError(
                f"Intervention must be in COMMIT_FAILED state, got {intervention.status.value}"
            )
        intervention.retry_count += 1
        return self.execute_commit(intervention)

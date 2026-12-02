# backend/app/world_model/m2_16/integration/ports.py
"""M2.16 Simulation Integration Port (FP6).

M2.16 does NOT own Simulation implementation - only the adaptation boundary.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.world_model.m2_16.integration.contracts import (
    InterventionContract,
    PreviewResult,
    CommitReceipt,
)


@runtime_checkable
class SimulationIntegrationPort(Protocol):
    """M2.16 adaptation boundary to Simulation layer.

    M2.16 does NOT own Simulation implementation - only the adaptation boundary.
    """

    def generate_preview(
        self,
        intervention: InterventionContract,
    ) -> PreviewResult:
        """Generate preview - read-only Simulation, does NOT modify World."""

    def commit(
        self,
        preview: PreviewResult,
    ) -> CommitReceipt:
        """Commit preview - the ONLY World Mutation entry point."""
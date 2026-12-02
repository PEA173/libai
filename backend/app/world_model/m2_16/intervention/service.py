# backend/app/world_model/m2_16/intervention/service.py
"""M2.16 Intervention Service - facade for Accept -> Preview -> Commit pipeline (FP8).

Orchestrates:
- create: Validates SuggestionContract, creates Intervention
- preview: Generates preview via SimulationIntegrationPort (read-only)
- commit: Executes commit via SimulationIntegrationPort (World Mutation)

Dependency injection:
- lifecycle_engine: State machine rules
- preview_runtime: Preview generation handler
- commit_boundary: Commit execution boundary

Does NOT directly mutate World - all mutations go through SimulationIntegrationPort.
"""
from __future__ import annotations

import uuid
from typing import Any

from app.world_model.m2_16.intervention.models import (
    Intervention,
    InterventionStatus,
)
from app.world_model.m2_16.intervention.lifecycle import LifecycleEngine
from app.world_model.m2_16.intervention.preview import PreviewRuntime
from app.world_model.m2_16.intervention.commit import CommitBoundary
from app.world_model.m2_16.integration.contracts import (
    SuggestionContract,
    PreviewResult,
)
from app.world_model.m2_16.integration.ports import SimulationIntegrationPort
from app.world_model.m2_16.errors import IntegrationContractError


class InterventionService:
    """M2.16 Intervention Service - facade for Accept -> Preview -> Commit pipeline.

    Uses dependency injection for lifecycle, preview, and commit components.
    This enables unit testing with mocked components.
    """

    def __init__(
        self,
        snapshot_resolver: Any,
        simulation_port: SimulationIntegrationPort | None = None,
        lifecycle_engine: LifecycleEngine | None = None,
        preview_runtime: PreviewRuntime | None = None,
        commit_boundary: CommitBoundary | None = None,
    ) -> None:
        from unittest.mock import MagicMock

        self._snapshot_resolver = snapshot_resolver
        self._simulation_port = simulation_port or MagicMock()
        self._lifecycle = lifecycle_engine or LifecycleEngine()
        self._preview_runtime = preview_runtime or PreviewRuntime(snapshot_resolver, self._simulation_port)
        self._commit_boundary = commit_boundary or CommitBoundary(self._simulation_port)
        self._interventions: dict[str, Intervention] = {}

    # ========== Accept ==========

    def create(
        self,
        contract: SuggestionContract,
        target_branch_id: str,
    ) -> Intervention:
        """Create Intervention from SuggestionContract (FP5 validation)."""
        # Validate contract boundaries
        if not (0.0 <= contract.confidence <= 1.0):
            raise IntegrationContractError(
                f"confidence must be in [0.0, 1.0], got {contract.confidence}"
            )
        if not contract.title or not contract.title.strip():
            raise IntegrationContractError("title must not be empty")

        intervention_id = f"int_{uuid.uuid4().hex[:8]}"
        intervention = Intervention(
            id=intervention_id,
            suggestion_id=contract.suggestion_id,
            target_branch_id=target_branch_id,
            status=InterventionStatus.ACCEPTED,
            suggestion=contract,
        )
        self._interventions[intervention_id] = intervention
        return intervention

    # ========== Preview ==========

    def preview(self, intervention_id: str) -> Intervention:
        """Generate preview via SimulationIntegrationPort (FP6)."""
        intervention = self._get_intervention_or_raise(intervention_id)
        return self._preview_runtime.generate_preview(intervention)

    def retry_preview(self, intervention_id: str) -> Intervention:
        """Retry failed preview."""
        intervention = self._get_intervention_or_raise(intervention_id)
        return self._preview_runtime.retry_preview(intervention)

    # ========== Commit ==========

    def commit(self, preview_result: PreviewResult | None = None, *, intervention_id: str | None = None) -> Intervention:
        """Commit preview via SimulationIntegrationPort."""
        if intervention_id is not None and preview_result is None:
            intervention = self._get_intervention_or_raise(intervention_id)
            if intervention.status != InterventionStatus.PREVIEWED:
                raise ValueError(
                    f"Intervention must be in PREVIEWED state to commit, got {intervention.status.value}"
                )
            return self._commit_boundary.execute_commit(intervention)

        if preview_result is not None:
            intervention = self._find_intervention_by_preview(preview_result.preview_id)
            return self._commit_boundary.execute_commit(intervention)

        raise ValueError("Must provide preview_result or valid intervention_id")

    def retry_commit(self, intervention_id: str) -> Intervention:
        """Retry failed commit."""
        intervention = self._get_intervention_or_raise(intervention_id)
        return self._commit_boundary.retry_commit(intervention)

    # ========== Queries ==========

    def get_intervention(self, intervention_id: str) -> Intervention | None:
        """Get intervention by ID."""
        return self._interventions.get(intervention_id)

    def get_preview(self, intervention_id: str) -> PreviewResult | None:
        """Get preview by intervention ID."""
        intervention = self._interventions.get(intervention_id)
        return intervention.preview if intervention else None

    def get_commit_receipt(self, commit_event_id: str) -> Any | None:
        """Get commit receipt by event ID."""
        for intervention in self._interventions.values():
            if intervention.commit_receipt and intervention.commit_receipt.commit_event_id == commit_event_id:
                return intervention.commit_receipt
        return None

    def get_commit_events(self) -> list[Any]:
        """Get all commit receipts."""
        return [
            i.commit_receipt for i in self._interventions.values()
            if i.commit_receipt is not None
        ]

    def get_world_fingerprint(self, branch_id: str) -> dict:
        """Get world snapshot fingerprint for isolation verification."""
        return self._snapshot_resolver.get(branch_id)

    # ========== Internal ==========

    def _get_intervention_or_raise(self, intervention_id: str) -> Intervention:
        intervention = self._interventions.get(intervention_id)
        if intervention is None:
            raise ValueError(f"Intervention {intervention_id} not found")
        return intervention

    def _find_intervention_by_preview(self, preview_id: str) -> Intervention:
        for intervention in self._interventions.values():
            if intervention.preview and intervention.preview.preview_id == preview_id:
                return intervention
        raise ValueError(f"No intervention found for preview {preview_id}")
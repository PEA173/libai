# backend/app/world_model/m2_16/integration/contracts.py
"""M2.16 Public Integration Contracts.

These are the "public language" DTOs exchanged between Narrative and Simulation layers.
No dependencies on Narrative, Simulation, or database.

Frozen contracts:
- SuggestionContract: output from Narrative, input to Intervention
- InterventionContract: internal to Intervention layer
- PreviewResult: output from SimulationIntegrationPort.preview()
- CommitReceipt: output from SimulationIntegrationPort.commit()
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class SuggestionContract:
    """Contract FROM Narrative layer -> INTO Intervention layer.

    This is the output of NarrativeService.suggested().
    Contains NO intervention_id - that gets assigned by Intervention layer.
    """
    suggestion_id: str
    type: str
    title: str
    description: str
    confidence: float          # [0.0, 1.0]
    related_entity_ids: tuple[str, ...]  # immutable sequence
    source_simulation_id: str
    perspective: str | None = None
    tone: str | None = None


@dataclass(frozen=True)
class InterventionContract:
    """Contract created BY InterventionService - internal to Intervention layer.

    Has intervention_id assigned by the service.
    Links back to source Suggestion via suggestion_id.
    """
    intervention_id: str
    suggestion_id: str
    target_branch_id: str


@dataclass(frozen=True)
class PreviewResult:
    """Result of preview generation via SimulationIntegrationPort."""
    preview_id: str
    intervention_id: str
    changes: tuple[Any, ...]
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class CommitReceipt:
    """Receipt of commit operation - record of World mutation."""
    commit_event_id: str
    branch_id: str
    success: bool
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
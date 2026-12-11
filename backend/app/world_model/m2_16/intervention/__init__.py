"""M2.16 Intervention Bridge - Integration Layer.

Per FP5-FP10 of task5-integration-contract.md.

Re-exports from integration layer for backward compatibility:
- SuggestionContract, InterventionContract, PreviewResult, CommitReceipt
- SimulationIntegrationPort
"""
from app.world_model.m2_16.integration.contracts import (
    SuggestionContract,
    InterventionContract,
    PreviewResult,
    CommitReceipt,
)
from app.world_model.m2_16.integration.ports import SimulationIntegrationPort

# Intervention-specific models and services
from app.world_model.m2_16.intervention.models import (
    Intervention,
    InterventionStatus,
)
from app.world_model.m2_16.intervention.service import InterventionService
from app.world_model.m2_16.intervention.errors import (
    InterventionCreationError,
    PreviewGenerationError,
    CommitFailedError,
)
from app.world_model.m2_16.intervention.lifecycle import (
    InvalidStateTransitionError,
    VALID_TRANSITIONS,
    can_transition,
    assert_transition,
)

__all__ = [
    # Contracts (from integration layer)
    "SuggestionContract",
    "InterventionContract",
    "PreviewResult",
    "CommitReceipt",
    "SimulationIntegrationPort",
    # Intervention models
    "Intervention",
    "InterventionStatus",
    # Service
    "InterventionService",
    # Errors
    "InterventionCreationError",
    "PreviewGenerationError",
    "CommitFailedError",
    "InvalidStateTransitionError",
    # Lifecycle
    "VALID_TRANSITIONS",
    "can_transition",
    "assert_transition",
]
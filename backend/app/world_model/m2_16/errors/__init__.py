"""M2.16 Error Hierarchy.

Layered error structure aligned with domain boundaries:
- narrative.py: Narrative layer errors
- intervention.py: Intervention layer errors (creation)
- integration.py: Integration layer errors (contract violations)
- simulation.py: Simulation layer errors (for future use)
"""
from app.world_model.m2_16.errors.narrative import (
    NarrativeError,
    InvalidStateTransitionError,
    SuggestionNotFoundError,
    AIServiceUnavailableError,
    SuggestionError,
)
from app.world_model.m2_16.errors.intervention import (
    InterventionError,
    InterventionCreationError,
)
from app.world_model.m2_16.errors.integration import (
    IntegrationContractError,
    PreviewError,
    PreviewGenerationError,
    CommitError,
    CommitFailedError,
)

__all__ = [
    # Narrative
    "NarrativeError",
    "InvalidStateTransitionError",
    "SuggestionNotFoundError",
    "AIServiceUnavailableError",
    "SuggestionError",
    # Intervention
    "InterventionError",
    "InterventionCreationError",
    # Integration
    "IntegrationContractError",
    "PreviewError",
    "PreviewGenerationError",
    "CommitError",
    "CommitFailedError",
]
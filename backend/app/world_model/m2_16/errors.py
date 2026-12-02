# backend/app/world_model/m2_16/errors.py
"""M2.16 custom errors - backward compatible re-exports.

Use app.world_model.m2_16.errors for new code.
"""
from app.world_model.m2_16.errors.narrative import (
    NarrativeError,
    InvalidStateTransitionError,
    SuggestionNotFoundError,
    AIServiceUnavailableError,
    SuggestionError,
)
from app.world_model.m2_16.errors.integration import IntegrationContractError

__all__ = [
    "NarrativeError",
    "InvalidStateTransitionError",
    "SuggestionNotFoundError",
    "AIServiceUnavailableError",
    "SuggestionError",
    "IntegrationContractError",
]
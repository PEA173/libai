"""Narrative layer errors."""
from dataclasses import dataclass


class NarrativeError(Exception):
    """Base error for Narrative Layer."""
    pass


class InvalidStateTransitionError(NarrativeError):
    """Raised when attempting an invalid state transition."""
    pass


class SuggestionNotFoundError(NarrativeError):
    """Raised when suggestion ID is not found."""
    pass


class AIServiceUnavailableError(NarrativeError):
    """Raised when AI service is unavailable."""
    pass


class SuggestionError(NarrativeError):
    """Suggestion stage error."""
    pass
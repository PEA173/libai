# backend/app/world_model/m2_16/intervention/lifecycle.py
"""M2.16 Lifecycle Engine - state machine logic (FP7 + Amendment A1).

Pure state transition rules - no I/O, no Simulation calls.
"""
from __future__ import annotations

from app.world_model.m2_16.intervention.models import InterventionStatus

# Valid state transitions per FP7 + Amendment A1
VALID_TRANSITIONS: dict[InterventionStatus, set[InterventionStatus]] = {
    InterventionStatus.PENDING: {
        InterventionStatus.ACCEPTED,
        InterventionStatus.CANCELLED,
        InterventionStatus.EXPIRED,
    },
    InterventionStatus.ACCEPTED: {
        InterventionStatus.PREVIEWING,
        InterventionStatus.CANCELLED,
    },
    InterventionStatus.PREVIEWING: {
        InterventionStatus.PREVIEWED,
        InterventionStatus.PREVIEW_FAILED,
    },
    InterventionStatus.PREVIEWED: {
        InterventionStatus.COMMITTING,
        InterventionStatus.CANCELLED,
    },
    InterventionStatus.PREVIEW_FAILED: {
        InterventionStatus.PREVIEWING,  # retry
        InterventionStatus.CANCELLED,
    },
    InterventionStatus.COMMITTING: {
        InterventionStatus.COMMITTED,
        InterventionStatus.COMMIT_FAILED,
    },
    InterventionStatus.COMMIT_FAILED: {
        InterventionStatus.COMMITTING,  # retry
        InterventionStatus.CANCELLED,
    },
    # Terminal states
    InterventionStatus.COMMITTED: set(),
    InterventionStatus.CANCELLED: set(),
    InterventionStatus.EXPIRED: set(),
}


class LifecycleEngine:
    """Lifecycle state machine engine.

    Encapsulates state transition rules for Intervention lifecycle.
    Enables unit testing with mocked or custom rules.
    """

    def __init__(self, valid_transitions: dict[InterventionStatus, set[InterventionStatus]] | None = None) -> None:
        self._transitions = valid_transitions or VALID_TRANSITIONS

    def can_transition(self, from_status: InterventionStatus, to_status: InterventionStatus) -> bool:
        """Check if state transition is valid."""
        return to_status in self._transitions.get(from_status, set())

    def assert_transition(self, from_status: InterventionStatus, to_status: InterventionStatus) -> None:
        """Assert state transition is valid, raise error if not."""
        if not self.can_transition(from_status, to_status):
            raise InvalidStateTransitionError(
                f"Cannot transition from {from_status.value} to {to_status.value}"
            )


def can_transition(from_status: InterventionStatus, to_status: InterventionStatus) -> bool:
    """Check if state transition is valid."""
    return to_status in VALID_TRANSITIONS.get(from_status, set())


def assert_transition(from_status: InterventionStatus, to_status: InterventionStatus) -> None:
    """Assert state transition is valid, raise error if not."""
    if not can_transition(from_status, to_status):
        raise InvalidStateTransitionError(
            f"Cannot transition from {from_status.value} to {to_status.value}"
        )


class InvalidStateTransitionError(ValueError):
    """Raised when attempting an invalid state transition."""
    pass
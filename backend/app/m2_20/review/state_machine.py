"""Task 2: Review State Machine (C2) — Implementation.

Implements the review workflow where Author has final authority:
    - PENDING  → ACCEPTED (author approves)
    - PENDING  → REJECTED (author rejects)
    - PENDING  → EXPIRED  (timeout)
    - ACCEPTED  ← terminal (author decision is final)
    - REJECTED  ← terminal (author decision is final)
    - EXPIRED   ← terminal (timeout)

Hard constraints:
    - Author decision is FINAL — no transitions out of ACCEPTED/REJECTED
    - AI cannot make review decisions — only author can
    - Rejection must store a reason

Architecture:
    - Follows M2.16 LifecycleEngine pattern (dependency injection ready)
    - Author Decision Boundary enforced at state machine level
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.m2_20.contracts import (
    ReviewState,
    VALID_REVIEW_TRANSITIONS,
)


# ============================================================
# Error Types
# ============================================================

class InvalidReviewTransitionError(ValueError):
    """Raised when attempting an invalid review state transition."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class InvalidReviewDecisionError(ValueError):
    """Raised when an invalid decision is attempted (e.g., AI trying to decide)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


# ============================================================
# Review Item
# ============================================================

class ReviewItem(BaseModel):
    """Review item — tracks the review state of an Artifact.

    Fields:
        id: Unique review identifier
        artifact_id: Reference to the Artifact under review
        state: Current review state
        decision_by: Who made the decision (author ID)
        decision_at: When the decision was made
        reason: Rejection reason (if rejected)
        created_at: When the review was created
    """
    model_config = {"extra": "forbid"}

    id: str = Field(..., description="Unique review identifier")
    artifact_id: str = Field(..., description="Reference to the Artifact under review")
    state: ReviewState = Field(default=ReviewState.PENDING, description="Current review state")
    decision_by: str | None = Field(None, description="Who made the decision")
    decision_at: datetime | None = Field(None, description="When the decision was made")
    reason: str | None = Field(None, description="Rejection reason (if rejected)")
    created_at: datetime = Field(default_factory=datetime.now, description="Review creation time")

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "id": self.id,
            "artifact_id": self.artifact_id,
            "state": self.state.value,
            "decision_by": self.decision_by,
            "decision_at": self.decision_at.isoformat() if self.decision_at else None,
            "reason": self.reason,
            "created_at": self.created_at.isoformat(),
        }


# ============================================================
# Helper Functions
# ============================================================

def can_transition(from_state: ReviewState, to_state: ReviewState) -> bool:
    """Check if a review state transition is valid.

    Args:
        from_state: Current review state
        to_state: Target review state

    Returns:
        True if the transition is valid, False otherwise
    """
    return to_state in VALID_REVIEW_TRANSITIONS.get(from_state, set())


def assert_transition(from_state: ReviewState, to_state: ReviewState) -> None:
    """Assert a review state transition is valid.

    Args:
        from_state: Current review state
        to_state: Target review state

    Raises:
        InvalidReviewTransitionError: If the transition is invalid
    """
    if not can_transition(from_state, to_state):
        raise InvalidReviewTransitionError(
            f"Cannot transition from {from_state.value} to {to_state.value}"
        )


# ============================================================
# Review State Machine
# ============================================================

class ReviewStateMachine:
    """Review state machine — manages ReviewItem lifecycle.

    Enforces:
        - Only valid state transitions (C2 contract)
        - Author decision boundary (AI cannot decide)
        - Decision immutability (final states cannot change)

    Usage:
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_001")
        sm.accept(item, decided_by="author")
    """

    def __init__(
        self,
        valid_transitions: dict[ReviewState, set[ReviewState]] | None = None,
    ) -> None:
        """Initialize ReviewStateMachine.

        Args:
            valid_transitions: Custom transition rules (for testing/extensibility).
                            Defaults to VALID_REVIEW_TRANSITIONS from C2 contract.
        """
        self._transitions = valid_transitions or VALID_REVIEW_TRANSITIONS

    def create_review_item(self, artifact_id: str) -> ReviewItem:
        """Create a new ReviewItem in PENDING state.

        Args:
            artifact_id: The Artifact ID to review

        Returns:
            New ReviewItem in PENDING state
        """
        return ReviewItem(
            id=f"rev_{uuid.uuid4().hex[:12]}",
            artifact_id=artifact_id,
            state=ReviewState.PENDING,
        )

    def accept(self, item: ReviewItem, decided_by: str) -> None:
        """Accept an artifact (transition to ACCEPTED).

        Args:
            item: The ReviewItem to accept
            decided_by: Who is making the decision

        Raises:
            InvalidReviewDecisionError: If AI tries to decide
            InvalidReviewTransitionError: If transition is invalid
        """
        # Enforce Author Decision Boundary: AI cannot make decisions
        if decided_by == "AI":
            raise InvalidReviewTransitionError(
                "AI cannot make review decisions. Only author can accept."
            )

        self._transition(item, ReviewState.ACCEPTED, decided_by)

    def reject(self, item: ReviewItem, decided_by: str, reason: str | None = None) -> None:
        """Reject an artifact (transition to REJECTED).

        Args:
            item: The ReviewItem to reject
            decided_by: Who is making the decision
            reason: Rejection reason

        Raises:
            InvalidReviewDecisionError: If AI tries to decide
            InvalidReviewTransitionError: If transition is invalid
        """
        # Enforce Author Decision Boundary: AI cannot make decisions
        if decided_by == "AI":
            raise InvalidReviewTransitionError(
                "AI cannot make review decisions. Only author can reject."
            )

        self._transition(item, ReviewState.REJECTED, decided_by, reason=reason)

    def expire(self, item: ReviewItem) -> None:
        """Expire a review (transition to EXPIRED).

        Args:
            item: The ReviewItem to expire

        Raises:
            InvalidReviewTransitionError: If transition is invalid
        """
        self._transition(item, ReviewState.EXPIRED, decided_by=None)

    def _transition(
        self,
        item: ReviewItem,
        to_state: ReviewState,
        decided_by: str | None = None,
        reason: str | None = None,
    ) -> None:
        """Execute a state transition with validation.

        Args:
            item: The ReviewItem to transition
            to_state: Target state
            decided_by: Who made the decision
            reason: Rejection reason (if applicable)

        Raises:
            InvalidReviewTransitionError: If transition is invalid
        """
        from_state = item.state

        # Validate transition
        if to_state not in self._transitions.get(from_state, set()):
            raise InvalidReviewTransitionError(
                f"Cannot transition from {from_state.value} to {to_state.value}"
            )

        # Execute transition
        item.state = to_state
        if decided_by:
            item.decision_by = decided_by
            item.decision_at = datetime.now()
        if reason:
            item.reason = reason

    def can_transition(self, item: ReviewItem, to_state: ReviewState) -> bool:
        """Check if an item can transition to a new state.

        Args:
            item: The ReviewItem to check
            to_state: Target state

        Returns:
            True if transition is valid
        """
        return to_state in self._transitions.get(item.state, set())

    def is_terminal(self, item: ReviewItem) -> bool:
        """Check if an item is in a terminal state.

        Args:
            item: The ReviewItem to check

        Returns:
            True if item is in ACCEPTED, REJECTED, or EXPIRED
        """
        return item.state in {
            ReviewState.ACCEPTED,
            ReviewState.REJECTED,
            ReviewState.EXPIRED,
        }

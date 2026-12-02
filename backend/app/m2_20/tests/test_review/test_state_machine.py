"""Task 2: Review State Machine — TDD RED Phase.

Tests for the Review State Machine (C2) implementation.

C2 Contract:
    - PENDING  → ACCEPTED (author approves)
    - PENDING  → REJECTED (author rejects)
    - PENDING  → EXPIRED  (timeout)
    - ACCEPTED  ← terminal (author decision is final)
    - REJECTED  ← terminal (author decision is final)
    - EXPIRED   ← terminal (timeout)

Hard constraint: Author decision is FINAL — no transitions out of ACCEPTED/REJECTED.
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    ReviewState,
    ReviewDecision,
    VALID_REVIEW_TRANSITIONS,
)

# Import the state machine to be implemented (will fail until GREEN phase)
from app.m2_20.review.state_machine import (
    ReviewStateMachine,
    ReviewItem,
    can_transition,
    assert_transition,
    InvalidReviewTransitionError,
)


class TestReviewStateMachineBasics:
    """Test ReviewStateMachine basic functionality."""

    def test_review_state_enum_values(self):
        """Verify ReviewState has all required states."""
        states = {s.value for s in ReviewState}
        assert states == {"pending", "accepted", "rejected", "expired"}

    def test_review_decision_enum_values(self):
        """Verify ReviewDecision has all required decisions."""
        decisions = {d.value for d in ReviewDecision}
        assert decisions == {"accept", "reject"}

    def test_valid_transitions_from_pending(self):
        """Verify valid transitions from PENDING state."""
        assert ReviewState.ACCEPTED in VALID_REVIEW_TRANSITIONS[ReviewState.PENDING]
        assert ReviewState.REJECTED in VALID_REVIEW_TRANSITIONS[ReviewState.PENDING]
        assert ReviewState.EXPIRED in VALID_REVIEW_TRANSITIONS[ReviewState.PENDING]

    def test_accepted_is_terminal(self):
        """Verify ACCEPTED is a terminal state."""
        assert VALID_REVIEW_TRANSITIONS[ReviewState.ACCEPTED] == set()

    def test_rejected_is_terminal(self):
        """Verify REJECTED is a terminal state."""
        assert VALID_REVIEW_TRANSITIONS[ReviewState.REJECTED] == set()

    def test_expired_is_terminal(self):
        """Verify EXPIRED is a terminal state."""
        assert VALID_REVIEW_TRANSITIONS[ReviewState.EXPIRED] == set()


class TestReviewItem:
    """Test ReviewItem model."""

    def test_review_item_creation(self):
        """Verify ReviewItem can be created with required fields."""
        item = ReviewItem(
            id="rev_test_001",
            artifact_id="art_test_001",
            state=ReviewState.PENDING,
        )
        assert item.id == "rev_test_001"
        assert item.artifact_id == "art_test_001"
        assert item.state == ReviewState.PENDING
        assert item.decision_by is None
        assert item.reason is None

    def test_review_item_with_decision(self):
        """Verify ReviewItem stores decision metadata."""
        item = ReviewItem(
            id="rev_test_002",
            artifact_id="art_test_001",
            state=ReviewState.ACCEPTED,
            decision_by="author",
            decision_at=datetime.now(),
        )
        assert item.decision_by == "author"
        assert item.state == ReviewState.ACCEPTED

    def test_review_item_rejection_with_reason(self):
        """Verify REJECTED ReviewItem stores rejection reason."""
        item = ReviewItem(
            id="rev_test_003",
            artifact_id="art_test_001",
            state=ReviewState.REJECTED,
            decision_by="author",
            decision_at=datetime.now(),
            reason="Does not fit narrative",
        )
        assert item.reason == "Does not fit narrative"


class TestReviewStateMachineTransitions:
    """Test ReviewStateMachine state transition logic."""

    def test_can_transition_function(self):
        """Verify can_transition helper function."""
        assert can_transition(ReviewState.PENDING, ReviewState.ACCEPTED) is True
        assert can_transition(ReviewState.PENDING, ReviewState.REJECTED) is True
        assert can_transition(ReviewState.ACCEPTED, ReviewState.REJECTED) is False
        assert can_transition(ReviewState.REJECTED, ReviewState.ACCEPTED) is False

    def test_assert_transition_valid(self):
        """Verify assert_transition passes for valid transitions."""
        # Should not raise
        assert_transition(ReviewState.PENDING, ReviewState.ACCEPTED)
        assert_transition(ReviewState.PENDING, ReviewState.REJECTED)
        assert_transition(ReviewState.PENDING, ReviewState.EXPIRED)

    def test_assert_transition_invalid(self):
        """Verify assert_transition raises for invalid transitions."""
        with pytest.raises(InvalidReviewTransitionError):
            assert_transition(ReviewState.ACCEPTED, ReviewState.REJECTED)
        with pytest.raises(InvalidReviewTransitionError):
            assert_transition(ReviewState.REJECTED, ReviewState.ACCEPTED)
        with pytest.raises(InvalidReviewTransitionError):
            assert_transition(ReviewState.ACCEPTED, ReviewState.PENDING)

    def test_state_machine_initial_state(self):
        """Verify ReviewStateMachine starts in PENDING state."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        assert item.state == ReviewState.PENDING

    def test_state_machine_accept(self):
        """Verify accept() transitions to ACCEPTED."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.accept(item, decided_by="author")
        assert item.state == ReviewState.ACCEPTED
        assert item.decision_by == "author"
        assert item.decision_at is not None

    def test_state_machine_reject(self):
        """Verify reject() transitions to REJECTED."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.reject(item, decided_by="author", reason="Not suitable")
        assert item.state == ReviewState.REJECTED
        assert item.decision_by == "author"
        assert item.reason == "Not suitable"

    def test_state_machine_expire(self):
        """Verify expire() transitions to EXPIRED."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.expire(item)
        assert item.state == ReviewState.EXPIRED

    def test_state_machine_cannot_accept_after_accept(self):
        """Verify cannot accept an already accepted item."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.accept(item, decided_by="author")
        with pytest.raises(InvalidReviewTransitionError):
            sm.accept(item, decided_by="author")

    def test_state_machine_cannot_reject_after_reject(self):
        """Verify cannot reject an already rejected item."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.reject(item, decided_by="author", reason="Bad")
        with pytest.raises(InvalidReviewTransitionError):
            sm.reject(item, decided_by="author", reason="Still bad")

    def test_state_machine_cannot_transition_from_expired(self):
        """Verify cannot transition from EXPIRED."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.expire(item)
        with pytest.raises(InvalidReviewTransitionError):
            sm.accept(item, decided_by="author")


class TestAuthorDecisionBoundary:
    """Test Author Decision Boundary enforcement."""

    def test_author_accept_is_final(self):
        """Verify author ACCEPT decision is final."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.accept(item, decided_by="author")
        # No way to reverse
        assert item.state == ReviewState.ACCEPTED
        assert VALID_REVIEW_TRANSITIONS[ReviewState.ACCEPTED] == set()

    def test_author_reject_is_final(self):
        """Verify author REJECT decision is final."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        sm.reject(item, decided_by="author", reason="Not fitting")
        # No way to reverse
        assert item.state == ReviewState.REJECTED
        assert VALID_REVIEW_TRANSITIONS[ReviewState.REJECTED] == set()

    def test_ai_cannot_decide(self):
        """Verify AI cannot make review decisions (only author can)."""
        sm = ReviewStateMachine()
        item = sm.create_review_item("art_test_001")
        # AI should not be able to accept/reject
        # The state machine should reject AI decisions
        with pytest.raises(InvalidReviewTransitionError):
            sm.accept(item, decided_by="AI")
        with pytest.raises(InvalidReviewTransitionError):
            sm.reject(item, decided_by="AI", reason="AI says no")

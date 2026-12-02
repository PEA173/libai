# backend/app/world_model/m2_16/suggestion_store.py
"""M2.16 Suggestion Store.

Manages suggestion lifecycle:
PENDING → ACCEPTED → INTERVENTION_CREATED → SIMULATION_PREVIEW → COMMITTED
      ↓ (can go to)
   REJECTED / EXPIRED / FAILED
"""
import uuid
from datetime import datetime, timezone

from app.world_model.m2_16.errors import (
    InvalidStateTransitionError,
    SuggestionNotFoundError,
)


# Valid status transitions
VALID_TRANSITIONS = {
    "pending": ["accepted", "rejected", "expired"],
    "accepted": ["intervention_created", "failed"],
    "intervention_created": ["simulation_preview", "failed"],
    "simulation_preview": ["committed", "failed"],
    "committed": [],
    "rejected": [],
    "expired": [],
    "failed": [],
}


class SuggestionStore:
    """In-memory suggestion store.

    Manages suggestion lifecycle without touching World Model.
    Suggestions are stored in memory only.
    """

    def __init__(self) -> None:
        """Initialize SuggestionStore."""
        self._store: dict[str, dict] = {}

    def create(
        self,
        type: str,
        title: str,
        description: str,
        confidence: float,
        related_entity_ids: list[str] | None = None,
        source_simulation_id: str = "",
        potential_chain: list[str] | None = None,
        perspective: str | None = None,
        tone: str | None = None,
    ) -> str:
        """Create a new suggestion.

        Returns:
            Suggestion ID
        """
        sugg_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()

        self._store[sugg_id] = {
            "id": sugg_id,
            "type": type,
            "title": title,
            "description": description,
            "confidence": confidence,
            "related_entity_ids": related_entity_ids or [],
            "source_simulation_id": source_simulation_id,
            "potential_chain": potential_chain or [],
            "perspective": perspective,
            "tone": tone,
            "status": "pending",
            "created_at": now,
            "target_branch_id": None,
        }
        return sugg_id

    def get(self, suggestion_id: str) -> dict | None:
        """Get suggestion by ID.

        Args:
            suggestion_id: Suggestion ID

        Returns:
            Suggestion data or None if not found
        """
        return self._store.get(suggestion_id)

    def accept(self, suggestion_id: str, target_branch_id: str) -> None:
        """Accept a suggestion.

        Raises:
            SuggestionNotFoundError: If suggestion not found
            InvalidStateTransitionError: If transition is invalid
        """
        sugg = self._store.get(suggestion_id)
        if sugg is None:
            raise SuggestionNotFoundError(f"Suggestion {suggestion_id} not found")

        current_status = sugg["status"]
        if "accepted" not in VALID_TRANSITIONS.get(current_status, []):
            raise InvalidStateTransitionError(
                f"Cannot transition from {current_status} to accepted"
            )

        sugg["status"] = "accepted"
        sugg["target_branch_id"] = target_branch_id

    def reject(self, suggestion_id: str, reason: str | None = None) -> None:
        """Reject a suggestion.

        Raises:
            SuggestionNotFoundError: If suggestion not found
            InvalidStateTransitionError: If transition is invalid
        """
        sugg = self._store.get(suggestion_id)
        if sugg is None:
            raise SuggestionNotFoundError(f"Suggestion {suggestion_id} not found")

        current_status = sugg["status"]
        if "rejected" not in VALID_TRANSITIONS.get(current_status, []):
            raise InvalidStateTransitionError(
                f"Cannot transition from {current_status} to rejected"
            )

        sugg["status"] = "rejected"
        sugg["reject_reason"] = reason

    def expire(self, suggestion_id: str) -> None:
        """Expire a suggestion.

        Raises:
            SuggestionNotFoundError: If suggestion not found
            InvalidStateTransitionError: If transition is invalid
        """
        sugg = self._store.get(suggestion_id)
        if sugg is None:
            raise SuggestionNotFoundError(f"Suggestion {suggestion_id} not found")

        current_status = sugg["status"]
        if "expired" not in VALID_TRANSITIONS.get(current_status, []):
            raise InvalidStateTransitionError(
                f"Cannot transition from {current_status} to expired"
            )

        sugg["status"] = "expired"

    def list_all(self) -> list[dict]:
        """List all suggestions.

        Returns:
            List of all suggestions
        """
        return list(self._store.values())

    def _transition(self, suggestion_id: str, new_status: str) -> None:
        """Transition suggestion to new status (internal)."""
        sugg = self._store.get(suggestion_id)
        if sugg is None:
            raise SuggestionNotFoundError(f"Suggestion {suggestion_id} not found")

        current_status = sugg["status"]
        if new_status not in VALID_TRANSITIONS.get(current_status, []):
            raise InvalidStateTransitionError(
                f"Cannot transition from {current_status} to {new_status}"
            )

        sugg["status"] = new_status

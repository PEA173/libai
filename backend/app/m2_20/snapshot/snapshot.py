"""Task 3: Snapshot Version System (C3) — Implementation.

Implements the immutable snapshot system with version chains:
    - Immutable Snapshot — once created, NEVER modified
    - Version chain: v1 → v2 → v3 (monotonically increasing)
    - New changes create NEW Snapshots, old ones preserved
    - content_hash for integrity verification
    - Bound to accepted Review (review_id)

Creation triggers:
    - Review ACCEPT → auto-create Snapshot (via create_snapshot_from_review)
    - Author Manual Save → create new Snapshot version (via SnapshotManager.create_snapshot)
    - Publishing Boundary → Snapshot is source of truth for export

Architecture:
    - SnapshotManager manages in-memory snapshot storage
    - Can be extended to persistent storage in Task 8 (Database Migration)
    - Follows M2.19 repository pattern
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.m2_20.contracts import (
    Snapshot,
    ReviewState,
    compute_content_hash,
)


# ============================================================
# Snapshot Manager
# ============================================================

class SnapshotManager:
    """Manages Snapshot creation, version chains, and retrieval.

    Features:
        - Auto-incrementing version numbers per artifact
        - Parent-child chain linking
        - Latest snapshot retrieval
        - Full chain traversal

    Storage:
        - In-memory storage (dict-based)
        - Designed for extension to persistent storage (Task 8)
    """

    def __init__(self) -> None:
        """Initialize SnapshotManager with empty storage."""
        self._snapshots: dict[str, Snapshot] = {}  # id → Snapshot
        self._artifact_snapshots: dict[str, list[str]] = {}  # artifact_id → [snapshot_ids]

    def create_snapshot(
        self,
        artifact_id: str,
        content: str,
        created_by: str = "author",
        review_id: str | None = None,
    ) -> Snapshot:
        """Create a new Snapshot for an artifact.

        Auto-increments version number based on existing snapshots.
        Links to previous snapshot via parent_snapshot_id.

        Args:
            artifact_id: The artifact this snapshot belongs to
            content: The Markdown canonical content
            created_by: Who created this snapshot
            review_id: Reference to the accepted Review (if from review)

        Returns:
            New Snapshot with auto-assigned version and parent link
        """
        # Determine next version number
        existing = self._artifact_snapshots.get(artifact_id, [])
        version = len(existing) + 1

        # Find parent (previous latest snapshot)
        parent_snapshot_id: str | None = None
        if existing:
            parent_snapshot_id = existing[-1]  # Last snapshot is parent

        # Create snapshot
        snapshot = Snapshot(
            id=f"snap_{uuid.uuid4().hex[:12]}",
            artifact_id=artifact_id,
            version=version,
            content=content,
            content_hash=compute_content_hash(content),
            created_at=datetime.now(),
            created_by=created_by,
            review_id=review_id,
            parent_snapshot_id=parent_snapshot_id,
        )

        # Store snapshot
        self._snapshots[snapshot.id] = snapshot
        if artifact_id not in self._artifact_snapshots:
            self._artifact_snapshots[artifact_id] = []
        self._artifact_snapshots[artifact_id].append(snapshot.id)

        return snapshot

    def get_snapshot(self, snapshot_id: str) -> Snapshot | None:
        """Retrieve a Snapshot by ID.

        Args:
            snapshot_id: The unique snapshot identifier

        Returns:
            The Snapshot, or None if not found
        """
        return self._snapshots.get(snapshot_id)

    def get_latest_snapshot(self, artifact_id: str) -> Snapshot | None:
        """Retrieve the latest version of an artifact's Snapshot.

        Args:
            artifact_id: The artifact identifier

        Returns:
            The latest Snapshot, or None if artifact has no snapshots
        """
        snapshot_ids = self._artifact_snapshots.get(artifact_id, [])
        if not snapshot_ids:
            return None
        # Last snapshot in list is the latest
        return self._snapshots.get(snapshot_ids[-1])

    def get_snapshot_chain(self, artifact_id: str) -> list[Snapshot]:
        """Retrieve the full version chain for an artifact.

        Args:
            artifact_id: The artifact identifier

        Returns:
            List of Snapshots ordered by version (v1, v2, v3, ...)
        """
        snapshot_ids = self._artifact_snapshots.get(artifact_id, [])
        return [self._snapshots[sid] for sid in snapshot_ids if sid in self._snapshots]

    def get_version(self, artifact_id: str, version: int) -> Snapshot | None:
        """Retrieve a specific version of an artifact's Snapshot.

        Args:
            artifact_id: The artifact identifier
            version: The version number (1-indexed)

        Returns:
            The Snapshot at the specified version, or None
        """
        chain = self.get_snapshot_chain(artifact_id)
        for snap in chain:
            if snap.version == version:
                return snap
        return None

    def has_snapshots(self, artifact_id: str) -> bool:
        """Check if an artifact has any snapshots.

        Args:
            artifact_id: The artifact identifier

        Returns:
            True if the artifact has at least one snapshot
        """
        return artifact_id in self._artifact_snapshots and len(self._artifact_snapshots[artifact_id]) > 0

    def count_snapshots(self, artifact_id: str) -> int:
        """Count snapshots for an artifact.

        Args:
            artifact_id: The artifact identifier

        Returns:
            Number of snapshots for the artifact
        """
        return len(self._artifact_snapshots.get(artifact_id, []))


# ============================================================
# Factory Functions
# ============================================================

def create_snapshot_from_review(
    review: Any,
    content: str,
    created_by: str = "author",
) -> Snapshot:
    """Create a Snapshot from an accepted Review.

    Factory function for the "Review ACCEPT" trigger.

    Args:
        review: The ReviewItem (must be in ACCEPTED state)
        content: The Markdown canonical content to snapshot
        created_by: Who is creating the snapshot

    Returns:
        New Snapshot linked to the review

    Raises:
        ValueError: If review is not in ACCEPTED state
    """
    from app.m2_20.review.state_machine import ReviewItem

    if not isinstance(review, ReviewItem):
        raise ValueError("Invalid review object")

    if review.state != ReviewState.ACCEPTED:
        raise ValueError(
            f"Cannot create snapshot from review in state {review.state.value}. "
            "Review must be ACCEPTED."
        )

    manager = SnapshotManager()
    return manager.create_snapshot(
        artifact_id=review.artifact_id,
        content=content,
        created_by=created_by,
        review_id=review.id,
    )


def create_snapshot_from_artifact(
    artifact_id: str,
    content: str,
    created_by: str = "author",
    review_id: str | None = None,
) -> Snapshot:
    """Create a Snapshot directly from artifact content.

    Factory function for the "Author Manual Save" trigger.

    Args:
        artifact_id: The artifact identifier
        content: The Markdown canonical content
        created_by: Who is creating the snapshot
        review_id: Optional review reference

    Returns:
        New Snapshot
    """
    manager = SnapshotManager()
    return manager.create_snapshot(
        artifact_id=artifact_id,
        content=content,
        created_by=created_by,
        review_id=review_id,
    )

"""Task 3: Snapshot Version System — TDD RED Phase.

Tests for the Snapshot System (C3) implementation.

C3 Contract:
    - Immutable Snapshot — once created, NEVER modified
    - Version chain: v1 → v2 → v3 (monotonically increasing)
    - New changes create NEW Snapshots, old ones preserved
    - content_hash for integrity verification
    - Bound to accepted Review (review_id)

Creation triggers:
    - Review ACCEPT → auto-create Snapshot
    - Author Manual Save → create new Snapshot version
    - Publishing Boundary → Snapshot is source of truth for export
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    Snapshot,
    ReviewState,
    compute_content_hash,
)

# Import the snapshot system to be implemented (will fail until GREEN phase)
from app.m2_20.snapshot.snapshot import (
    SnapshotManager,
    create_snapshot_from_review,
    create_snapshot_from_artifact,
)


class TestSnapshotModel:
    """Test Snapshot model (C3 contract)."""

    def test_snapshot_frozen_config(self):
        """Verify Snapshot has frozen model_config for immutability."""
        assert Snapshot.model_config.get("frozen") is True

    def test_snapshot_creation(self):
        """Verify Snapshot can be created with all required fields."""
        content = "# Version 1\n\nInitial content."
        snapshot = Snapshot(
            id="snap_test_001",
            artifact_id="art_test_001",
            version=1,
            content=content,
            content_hash=compute_content_hash(content),
            created_at=datetime.now(),
            created_by="author",
            review_id="rev_test_001",
            parent_snapshot_id=None,
        )
        assert snapshot.id == "snap_test_001"
        assert snapshot.version == 1
        assert snapshot.parent_snapshot_id is None

    def test_snapshot_version_chain(self):
        """Verify Snapshot supports version chain linking."""
        content_v1 = "# Version 1\n\nFirst."
        content_v2 = "# Version 2\n\nUpdated."

        snap_v1 = Snapshot(
            id="snap_test_001",
            artifact_id="art_test_001",
            version=1,
            content=content_v1,
            content_hash=compute_content_hash(content_v1),
            created_at=datetime.now(),
            created_by="author",
            review_id="rev_test_001",
            parent_snapshot_id=None,
        )

        snap_v2 = Snapshot(
            id="snap_test_002",
            artifact_id="art_test_001",
            version=2,
            content=content_v2,
            content_hash=compute_content_hash(content_v2),
            created_at=datetime.now(),
            created_by="author",
            review_id="rev_test_002",
            parent_snapshot_id="snap_test_001",
        )

        assert snap_v1.version == 1
        assert snap_v2.version == 2
        assert snap_v2.parent_snapshot_id == snap_v1.id

    def test_snapshot_immutability(self):
        """Verify Snapshot is immutable (frozen Pydantic model)."""
        content = "# Immutable\n\nCannot change."
        snapshot = Snapshot(
            id="snap_test_001",
            artifact_id="art_test_001",
            version=1,
            content=content,
            content_hash=compute_content_hash(content),
            created_at=datetime.now(),
            created_by="author",
            review_id="rev_test_001",
        )
        # Attempting to modify should raise an error
        with pytest.raises(Exception):  # TypeError or ValidationError for frozen
            snapshot.content = "Modified content"

    def test_snapshot_version_must_be_positive(self):
        """Verify version must be >= 1."""
        content = "Test"
        with pytest.raises(Exception):
            Snapshot(
                id="snap_test",
                artifact_id="art_test",
                version=0,  # Invalid
                content=content,
                content_hash=compute_content_hash(content),
                created_at=datetime.now(),
                created_by="author",
                review_id="rev_test",
            )


class TestSnapshotManager:
    """Test SnapshotManager for creating and managing snapshots."""

    def test_create_snapshot_from_review(self):
        """Verify Snapshot is created from an accepted Review."""
        from app.m2_20.review.state_machine import ReviewItem

        manager = SnapshotManager()
        content = "# Artifact Content\n\nAccepted content."

        # Simulate an accepted review
        review = ReviewItem(
            id="rev_test_001",
            artifact_id="art_test_001",
            state=ReviewState.ACCEPTED,
            decision_by="author",
            decision_at=datetime.now(),
        )

        snapshot = create_snapshot_from_review(review, content, created_by="author")

        assert snapshot.artifact_id == "art_test_001"
        assert snapshot.version == 1
        assert snapshot.review_id == "rev_test_001"
        assert snapshot.content == content
        assert snapshot.parent_snapshot_id is None

    def test_create_new_version_snapshot(self):
        """Verify new Snapshot version is created for existing artifact."""
        manager = SnapshotManager()
        content_v1 = "# Version 1\n\nFirst."
        content_v2 = "# Version 2\n\nUpdated."

        # Create v1
        snap_v1 = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content_v1,
            created_by="author",
            review_id="rev_test_001",
        )

        # Create v2
        snap_v2 = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content_v2,
            created_by="author",
            review_id="rev_test_002",
        )

        assert snap_v1.version == 1
        assert snap_v2.version == 2
        assert snap_v2.parent_snapshot_id == snap_v1.id

    def test_create_snapshot_preserves_history(self):
        """Verify old Snapshots are preserved when creating new ones."""
        manager = SnapshotManager()
        content_v1 = "# Version 1\n\nOriginal."
        content_v2 = "# Version 2\n\nModified."

        snap_v1 = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content_v1,
            created_by="author",
            review_id="rev_test_001",
        )

        snap_v2 = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content_v2,
            created_by="author",
            review_id="rev_test_002",
        )

        # v1 should still exist and be unchanged
        retrieved_v1 = manager.get_snapshot(snap_v1.id)
        assert retrieved_v1.content == content_v1
        assert retrieved_v1.version == 1

    def test_get_latest_snapshot(self):
        """Verify retrieving the latest version."""
        manager = SnapshotManager()

        manager.create_snapshot(
            artifact_id="art_test_001",
            content="# Version 1",
            created_by="author",
            review_id="rev_test_001",
        )
        snap_v2 = manager.create_snapshot(
            artifact_id="art_test_001",
            content="# Version 2",
            created_by="author",
            review_id="rev_test_002",
        )

        latest = manager.get_latest_snapshot("art_test_001")
        assert latest.id == snap_v2.id
        assert latest.version == 2


class TestSnapshotChain:
    """Test SnapshotChain for version traversal."""

    def test_snapshot_chain_traversal(self):
        """Verify version chain can be traversed."""
        manager = SnapshotManager()

        snap_v1 = manager.create_snapshot(
            artifact_id="art_test_001",
            content="# V1",
            created_by="author",
            review_id="rev_test_001",
        )
        snap_v2 = manager.create_snapshot(
            artifact_id="art_test_001",
            content="# V2",
            created_by="author",
            review_id="rev_test_002",
        )
        snap_v3 = manager.create_snapshot(
            artifact_id="art_test_001",
            content="# V3",
            created_by="author",
            review_id="rev_test_003",
        )

        chain = manager.get_snapshot_chain("art_test_001")
        assert len(chain) == 3
        assert chain[0].version == 1
        assert chain[1].version == 2
        assert chain[2].version == 3

    def test_snapshot_chain_integrity(self):
        """Verify chain integrity: content_hash matches."""
        manager = SnapshotManager()
        content = "# Content\n\nIntegrity check."

        snap = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content,
            created_by="author",
            review_id="rev_test_001",
        )

        assert snap.content_hash == compute_content_hash(content)


class TestSnapshotCreationTriggers:
    """Test Snapshot creation triggers."""

    def test_trigger_on_review_accept(self):
        """Verify Snapshot is triggered when Review is ACCEPTED."""
        from app.m2_20.review.state_machine import ReviewItem

        content = "# Accepted Artifact\n\nContent."
        review = ReviewItem(
            id="rev_test_001",
            artifact_id="art_test_001",
            state=ReviewState.ACCEPTED,
            decision_by="author",
            decision_at=datetime.now(),
        )

        snapshot = create_snapshot_from_review(review, content, created_by="author")

        assert snapshot is not None
        assert snapshot.artifact_id == "art_test_001"
        assert snapshot.review_id == "rev_test_001"

    def test_trigger_on_manual_save(self):
        """Verify Snapshot is created on Author manual save."""
        manager = SnapshotManager()
        content = "# Manual Save\n\nAuthor saved this."

        snapshot = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content,
            created_by="author",
        )

        assert snapshot is not None
        assert snapshot.version == 1
        assert snapshot.created_by == "author"

    def test_publishing_boundary_uses_snapshot(self):
        """Verify Publishing uses Snapshot as source of truth."""
        manager = SnapshotManager()
        content = "# Published Content\n\nFor export."

        snap = manager.create_snapshot(
            artifact_id="art_test_001",
            content=content,
            created_by="author",
            review_id="rev_test_001",
        )

        # Snapshot should be the source for publishing
        latest = manager.get_latest_snapshot("art_test_001")
        assert latest.content == content
        assert latest.content_hash == compute_content_hash(content)

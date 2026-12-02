"""Task 0: Contract Validation Tests (TDD RED Phase).

Validates that the frozen C1-C5 contracts are correctly implemented.
These tests verify the contract structure before Task 1 implementation.
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    Artifact,
    ArtifactType,
    CharacterArtifact,
    ChapterArtifact,
    PlotArtifact,
    WorldArtifact,
    TimelineArtifact,
    Review,
    ReviewState,
    ReviewDecision,
    Snapshot,
    PublishingExport,
    ExportFormat,
    PlotPlanMetadata,
    compute_content_hash,
    can_transition_review,
    VALID_REVIEW_TRANSITIONS,
)


class TestC1ArtifactContract:
    """Test C1 Artifact Data Model contract."""

    def test_artifact_type_enum_has_all_five_types(self):
        """Verify ArtifactType enum contains all 5 required types."""
        types = {t.value for t in ArtifactType}
        assert types == {"character", "chapter", "plot", "world", "timeline"}

    def test_base_artifact_creation(self, base_artifact):
        """Verify base Artifact can be created with required fields."""
        assert base_artifact.id == "art_test_001"
        assert base_artifact.type == ArtifactType.CHARACTER
        assert base_artifact.title == "Test Character"
        assert base_artifact.created_by == "AI"

    def test_artifact_content_hash_matches(self, base_artifact, sample_content):
        """Verify content_hash is correct SHA-256."""
        expected_hash = compute_content_hash(sample_content)
        assert base_artifact.content_hash == expected_hash

    def test_artifact_extra_forbidden(self):
        """Verify extra fields are forbidden (Pydantic strict)."""
        with pytest.raises(Exception):  # ValidationError
            Artifact(
                id="art_test",
                type=ArtifactType.CHARACTER,
                title="Test",
                content="Test content",
                content_hash="hash",
                created_by="AI",
                unknown_field="should_fail",
            )

    def test_character_artifact_type_frozen(self, character_artifact):
        """Verify CharacterArtifact has frozen type=CHARACTER."""
        assert character_artifact.type == ArtifactType.CHARACTER

    def test_chapter_artifact_type_frozen(self, chapter_artifact):
        """Verify ChapterArtifact has frozen type=CHAPTER."""
        assert chapter_artifact.type == ArtifactType.CHAPTER

    def test_plot_artifact_type_frozen(self, plot_artifact):
        """Verify PlotArtifact has frozen type=PLOT."""
        assert plot_artifact.type == ArtifactType.PLOT

    def test_artifact_title_length_validation(self):
        """Verify title must be 1-200 characters."""
        content = "Test"
        with pytest.raises(Exception):  # ValidationError for empty title
            Artifact(
                id="art_test",
                type=ArtifactType.CHARACTER,
                title="",  # Empty title should fail
                content=content,
                content_hash=compute_content_hash(content),
                created_by="AI",
            )


class TestC2ReviewContract:
    """Test C2 Review State Machine contract."""

    def test_review_state_enum_values(self):
        """Verify ReviewState enum has all required states."""
        states = {s.value for s in ReviewState}
        assert states == {"pending", "accepted", "rejected", "expired"}

    def test_pending_review_creation(self, pending_review):
        """Verify pending review can be created."""
        assert pending_review.state == ReviewState.PENDING
        assert pending_review.decision_by is None

    def test_accepted_review_is_terminal(self, accepted_review):
        """Verify ACCEPTED is a terminal state."""
        assert accepted_review.state == ReviewState.ACCEPTED
        assert can_transition_review(ReviewState.ACCEPTED, ReviewState.PENDING) is False

    def test_rejected_review_is_terminal(self, rejected_review):
        """Verify REJECTED is a terminal state."""
        assert rejected_review.state == ReviewState.REJECTED
        assert can_transition_review(ReviewState.REJECTED, ReviewState.PENDING) is False

    def test_valid_transitions_from_pending(self):
        """Verify valid transitions from PENDING."""
        assert can_transition_review(ReviewState.PENDING, ReviewState.ACCEPTED) is True
        assert can_transition_review(ReviewState.PENDING, ReviewState.REJECTED) is True
        assert can_transition_review(ReviewState.PENDING, ReviewState.EXPIRED) is True
        assert can_transition_review(ReviewState.PENDING, ReviewState.PENDING) is False


class TestC3SnapshotContract:
    """Test C3 Snapshot contract."""

    def test_snapshot_creation(self, sample_snapshot):
        """Verify Snapshot can be created with all required fields."""
        assert sample_snapshot.id == "snap_test_001"
        assert sample_snapshot.version == 1
        assert sample_snapshot.parent_snapshot_id is None

    def test_snapshot_version_chain(self, sample_snapshot, sample_snapshot_v2):
        """Verify version chain linking."""
        assert sample_snapshot.version == 1
        assert sample_snapshot_v2.version == 2
        assert sample_snapshot_v2.parent_snapshot_id == sample_snapshot.id

    def test_snapshot_frozen_config(self):
        """Verify Snapshot has frozen model_config for immutability."""
        assert Snapshot.model_config.get("frozen") is True

    def test_snapshot_version_must_be_positive(self):
        """Verify version must be >= 1."""
        with pytest.raises(Exception):
            Snapshot(
                id="snap_test",
                artifact_id="art_test",
                version=0,  # Invalid: must be >= 1
                content="Test",
                content_hash="hash",
                created_at=datetime.now(),
                created_by="author",
                review_id="rev_test",
            )


class TestC4PublishingExportContract:
    """Test C4 Publishing Export contract."""

    def test_export_format_enum(self):
        """Verify ExportFormat has required formats."""
        formats = {f.value for f in ExportFormat}
        assert "markdown" in formats
        assert "docx" in formats

    def test_export_creation(self, sample_export):
        """Verify PublishingExport can be created."""
        assert sample_export.snapshot_id == "snap_test_001"
        assert sample_export.format == ExportFormat.DOCX

    def test_export_bound_to_snapshot(self, sample_export):
        """Verify export references Snapshot, not Artifact."""
        assert sample_export.snapshot_id is not None
        assert sample_export.snapshot_id.startswith("snap_")


class TestC5IntegrationContract:
    """Test C5 M2.19 → M2.20 Integration contract."""

    def test_plot_plan_metadata_creation(self, plot_plan_metadata):
        """Verify PlotPlanMetadata can be created."""
        assert plot_plan_metadata.source == "m2_19"
        assert len(plot_plan_metadata.candidate_ids) == 3

    def test_plot_plan_metadata_has_arc_structure(self, plot_plan_metadata):
        """Verify PlotPlanMetadata contains arc_structure."""
        assert "chapters" in plot_plan_metadata.arc_structure
        assert "turning_points" in plot_plan_metadata.arc_structure


class TestHelperFunctions:
    """Test contract helper functions."""

    def test_compute_content_hash_deterministic(self):
        """Verify hash is deterministic."""
        content = "Test content"
        assert compute_content_hash(content) == compute_content_hash(content)

    def test_compute_content_hash_unique(self):
        """Verify different content produces different hashes."""
        assert compute_content_hash("A") != compute_content_hash("B")

    def test_can_transition_review_function(self):
        """Verify can_transition_review helper."""
        assert can_transition_review(ReviewState.PENDING, ReviewState.ACCEPTED) is True
        assert can_transition_review(ReviewState.ACCEPTED, ReviewState.REJECTED) is False

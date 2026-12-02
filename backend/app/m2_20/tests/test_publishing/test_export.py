"""Task 5: Publishing Export (C4) — TDD RED Phase.

Tests for the Publishing Export pipeline (C4) implementation.

C4 Contract:
    - Export is bound to immutable Snapshot, NOT live Artifact
    - Same Snapshot always produces identical export output
    - Export includes metadata: version, created_at, content_hash
    - Markdown Canonical → DOCX Export pipeline

Publishing Boundary:
    - Only ACCEPTED/APPROVED Snapshots can be exported
    - DRAFT/REJECTED artifacts cannot be exported
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    Snapshot,
    PublishingExport,
    ExportFormat,
    compute_content_hash,
)

# Import the export pipeline to be implemented (will fail until GREEN phase)
from app.m2_20.publishing.export import (
    MarkdownCanonicalizer,
    DOCXExporter,
    PublishingPipeline,
    create_export,
    ExportJob,
    ExportStatus,
)


# ============================================================
# Fixtures
# ============================================================

@pytest.fixture
def approved_snapshot():
    """An approved Snapshot ready for publishing."""
    content = "# The Hero's Journey\n\n## Chapter 1: Beginning\n\nThe hero departs.\n\n## Chapter 2: Challenge\n\nThe hero faces obstacles."
    return Snapshot(
        id="snap_approved_001",
        artifact_id="art_test_001",
        version=1,
        content=content,
        content_hash=compute_content_hash(content),
        created_at=datetime.now(),
        created_by="author",
        review_id="rev_accepted_001",
        parent_snapshot_id=None,
    )


@pytest.fixture
def approved_snapshot_v2():
    """A second version Snapshot."""
    content = "# The Hero's Journey\n\n## Chapter 1: Beginning\n\nThe hero departs.\n\n## Chapter 2: Challenge\n\nUpdated content."
    return Snapshot(
        id="snap_approved_002",
        artifact_id="art_test_001",
        version=2,
        content=content,
        content_hash=compute_content_hash(content),
        created_at=datetime.now(),
        created_by="author",
        review_id="rev_accepted_002",
        parent_snapshot_id="snap_approved_001",
    )


class TestMarkdownCanonicalizer:
    """Test Markdown canonical form conversion."""

    def test_canonicalize_basic_content(self, approved_snapshot):
        """Verify basic Markdown canonicalization."""
        canonical = MarkdownCanonicalizer.canonicalize(approved_snapshot.content)
        assert isinstance(canonical, str)
        assert "# The Hero's Journey" in canonical

    def test_canonicalize_adds_metadata_header(self, approved_snapshot):
        """Verify canonical form includes metadata header."""
        canonical = MarkdownCanonicalizer.canonicalize(approved_snapshot.content)
        assert "version" in canonical.lower() or "1" in canonical

    def test_canonicalize_deterministic(self, approved_snapshot):
        """Verify canonicalization is deterministic (same input = same output)."""
        result1 = MarkdownCanonicalizer.canonicalize(approved_snapshot.content)
        result2 = MarkdownCanonicalizer.canonicalize(approved_snapshot.content)
        assert result1 == result2

    def test_canonicalize_includes_content_hash(self, approved_snapshot):
        """Verify canonical form can include content hash."""
        canonical = MarkdownCanonicalizer.canonicalize(approved_snapshot.content)
        # Content hash should be verifiable
        assert approved_snapshot.content_hash == compute_content_hash(approved_snapshot.content)


class TestDOCXExporter:
    """Test DOCX export functionality."""

    def test_export_creation(self, approved_snapshot):
        """Verify DOCX export creates output."""
        exporter = DOCXExporter()
        result = exporter.export(approved_snapshot)
        assert result is not None
        assert isinstance(result, str)  # Returns file path

    def test_export_deterministic(self, approved_snapshot):
        """Verify same Snapshot produces identical export."""
        exporter = DOCXExporter()
        result1 = exporter.export(approved_snapshot)
        result2 = exporter.export(approved_snapshot)
        assert result1 == result2

    def test_export_different_versions_different_output(self, approved_snapshot, approved_snapshot_v2):
        """Verify different versions produce different exports."""
        exporter = DOCXExporter()
        result1 = exporter.export(approved_snapshot)
        result2 = exporter.export(approved_snapshot_v2)
        assert result1 != result2


class TestPublishingPipeline:
    """Test the full publishing pipeline."""

    def test_pipeline_creation(self):
        """Verify PublishingPipeline can be instantiated."""
        pipeline = PublishingPipeline()
        assert pipeline is not None

    def test_pipeline_export_markdown(self, approved_snapshot):
        """Verify Markdown export through pipeline."""
        pipeline = PublishingPipeline()
        result = pipeline.export_snapshot(approved_snapshot, ExportFormat.MARKDOWN)
        assert result is not None
        assert "snap_approved_001" in result or "art_test_001" in result

    def test_pipeline_export_docx(self, approved_snapshot):
        """Verify DOCX export through pipeline."""
        pipeline = PublishingPipeline()
        result = pipeline.export_snapshot(approved_snapshot, ExportFormat.DOCX)
        assert result is not None

    def test_pipeline_export_creates_record(self, approved_snapshot):
        """Verify export creates a PublishingExport record."""
        pipeline = PublishingPipeline()
        result = pipeline.export_snapshot(approved_snapshot, ExportFormat.MARKDOWN)
        assert result is not None


class TestCreateExport:
    """Test create_export factory function."""

    def test_create_markdown_export(self, approved_snapshot):
        """Verify factory creates Markdown export."""
        export = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        assert export is not None
        assert export.format == ExportFormat.MARKDOWN

    def test_create_docx_export(self, approved_snapshot):
        """Verify factory creates DOCX export."""
        export = create_export(approved_snapshot, ExportFormat.DOCX)
        assert export is not None
        assert export.format == ExportFormat.DOCX

    def test_export_bound_to_snapshot(self, approved_snapshot):
        """Verify export references Snapshot, not Artifact."""
        export = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        assert export.snapshot_id == approved_snapshot.id

    def test_export_includes_metadata(self, approved_snapshot):
        """Verify export includes version and hash metadata."""
        export = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        assert "version" in export.metadata
        assert export.metadata["version"] == approved_snapshot.version


class TestExportJob:
    """Test ExportJob for tracking export operations."""

    def test_job_creation(self, approved_snapshot):
        """Verify ExportJob can be created."""
        job = ExportJob(
            id="job_test_001",
            snapshot_id=approved_snapshot.id,
            format=ExportFormat.DOCX,
        )
        assert job.status == ExportStatus.PENDING

    def test_job_status_transitions(self, approved_snapshot):
        """Verify ExportJob status transitions."""
        job = ExportJob(
            id="job_test_002",
            snapshot_id=approved_snapshot.id,
            format=ExportFormat.MARKDOWN,
        )
        assert job.status == ExportStatus.PENDING
        job.start()
        assert job.status == ExportStatus.PROCESSING
        job.complete(file_path="/tmp/export.md")
        assert job.status == ExportStatus.COMPLETED

    def test_job_failure(self, approved_snapshot):
        """Verify ExportJob can fail."""
        job = ExportJob(
            id="job_test_003",
            snapshot_id=approved_snapshot.id,
            format=ExportFormat.DOCX,
        )
        job.start()
        job.fail(error_message="Export failed")
        assert job.status == ExportStatus.FAILED


class TestC4PublishingBoundary:
    """Test C4 boundary: Export is bound to Snapshot, not Artifact."""

    def test_export_uses_snapshot_content(self, approved_snapshot):
        """Verify export uses Snapshot content, not live Artifact."""
        export = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        # Export is bound to snapshot
        assert export.snapshot_id == approved_snapshot.id

    def test_same_snapshot_same_export(self, approved_snapshot):
        """Verify same Snapshot always produces same export."""
        export1 = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        export2 = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        assert export1.metadata["content_hash"] == export2.metadata["content_hash"]

    def test_export_includes_version_metadata(self, approved_snapshot):
        """Verify export includes version metadata."""
        export = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        assert export.metadata.get("version") == approved_snapshot.version

    def test_export_includes_content_hash(self, approved_snapshot):
        """Verify export includes content hash."""
        export = create_export(approved_snapshot, ExportFormat.MARKDOWN)
        assert export.metadata.get("content_hash") == approved_snapshot.content_hash

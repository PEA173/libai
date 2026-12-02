"""M2.20 Test Configuration and Shared Fixtures.

Follows the M2.16 test pattern: conftest.py with shared fixtures,
fixtures/ subdirectory for test data.
"""
import sys
from pathlib import Path

# Add backend directory to Python path
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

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
)


# ============================================================
# Artifact Fixtures (C1)
# ============================================================

@pytest.fixture
def sample_content():
    """Sample Markdown content for testing."""
    return "# Test Character\n\nThis is a test character description.\n\n## Background\n\nBorn in a small village."


@pytest.fixture
def sample_content_hash(sample_content):
    """Pre-computed hash for sample content."""
    return compute_content_hash(sample_content)


@pytest.fixture
def base_artifact(sample_content, sample_content_hash):
    """Base Artifact fixture for C1 testing."""
    return Artifact(
        id="art_test_001",
        type=ArtifactType.CHARACTER,
        title="Test Character",
        content=sample_content,
        content_hash=sample_content_hash,
        created_by="AI",
        metadata={"source": "test"},
    )


@pytest.fixture
def character_artifact():
    """CharacterArtifact fixture for C1 type-specific testing."""
    content = "# Zhang San\n\nA brave warrior.\n\n## Traits\n\n- Brave\n- Loyal"
    return CharacterArtifact(
        id="art_char_001",
        title="Zhang San",
        content=content,
        content_hash=compute_content_hash(content),
        created_by="AI",
        metadata={"traits": ["brave", "loyal"], "background": "warrior"},
    )


@pytest.fixture
def chapter_artifact():
    """ChapterArtifact fixture for C1 type-specific testing."""
    content = "# Chapter 1: The Beginning\n\nIt was a dark and stormy night.\n\nThe hero arrived at the inn."
    return ChapterArtifact(
        id="art_chap_001",
        title="Chapter 1: The Beginning",
        content=content,
        content_hash=compute_content_hash(content),
        created_by="AI",
        metadata={"chapter_number": 1, "word_count": 1500, "pov_character": "zhang_san"},
    )


@pytest.fixture
def plot_artifact():
    """PlotArtifact fixture for C1 type-specific testing."""
    content = "## Plot: The Hero's Journey\n\nThe hero leaves home.\n\nFaces challenges.\n\nReturns transformed."
    return PlotArtifact(
        id="art_plot_001",
        title="The Hero's Journey",
        content=content,
        content_hash=compute_content_hash(content),
        created_by="AI",
        metadata={"source": "m2_19", "candidate_ids": ["cand_001", "cand_002"]},
    )


# ============================================================
# Review Fixtures (C2)
# ============================================================

@pytest.fixture
def pending_review():
    """Pending review fixture for C2 testing."""
    return Review(
        id="rev_test_001",
        artifact_id="art_test_001",
        state=ReviewState.PENDING,
    )


@pytest.fixture
def accepted_review():
    """Accepted review fixture for C2 terminal state testing."""
    return Review(
        id="rev_test_002",
        artifact_id="art_test_001",
        state=ReviewState.ACCEPTED,
        decision_by="author",
        decision_at=datetime.now(),
        reason=None,
    )


@pytest.fixture
def rejected_review():
    """Rejected review fixture for C2 terminal state testing."""
    return Review(
        id="rev_test_003",
        artifact_id="art_test_001",
        state=ReviewState.REJECTED,
        decision_by="author",
        decision_at=datetime.now(),
        reason="Does not fit current narrative direction",
    )


# ============================================================
# Snapshot Fixtures (C3)
# ============================================================

@pytest.fixture
def sample_snapshot():
    """Snapshot fixture for C3 immutability testing."""
    content = "# Version 1 Content\n\nThis is the first snapshot."
    return Snapshot(
        id="snap_test_001",
        artifact_id="art_test_001",
        version=1,
        content=content,
        content_hash=compute_content_hash(content),
        created_at=datetime.now(),
        created_by="author",
        review_id="rev_test_002",
        parent_snapshot_id=None,
    )


@pytest.fixture
def sample_snapshot_v2():
    """Second version snapshot for C3 version chain testing."""
    content = "# Version 2 Content\n\nThis is the second snapshot with updates."
    return Snapshot(
        id="snap_test_002",
        artifact_id="art_test_001",
        version=2,
        content=content,
        content_hash=compute_content_hash(content),
        created_at=datetime.now(),
        created_by="author",
        review_id="rev_test_002",
        parent_snapshot_id="snap_test_001",
    )


# ============================================================
# Publishing Export Fixtures (C4)
# ============================================================

@pytest.fixture
def sample_export():
    """PublishingExport fixture for C4 testing."""
    return PublishingExport(
        id="exp_test_001",
        snapshot_id="snap_test_001",
        format=ExportFormat.DOCX,
        file_path="/tmp/exports/art_test_001_v1.docx",
        metadata={
            "version": 1,
            "content_hash": "abc123",
            "artifact_title": "Test Character",
        },
    )


# ============================================================
# M2.19 Integration Fixtures (C5)
# ============================================================

@pytest.fixture
def plot_plan_metadata():
    """PlotPlanMetadata fixture for C5 integration testing."""
    return PlotPlanMetadata(
        source="m2_19",
        candidate_ids=["cand_001", "cand_002", "cand_003"],
        arc_structure={
            "chapters": [
                {"chapter_number": 1, "title": "Beginning", "description": "Hero starts journey"},
                {"chapter_number": 2, "title": "Challenge", "description": "Hero faces obstacle"},
            ],
            "turning_points": [
                {"chapter_number": 1, "event": "Call to adventure", "impact": "high"},
            ],
        },
    )

"""Task 4: Plot Adapter (C5) — TDD RED Phase.

Tests for M2.19 PlotPlan → M2.20 PlotArtifact conversion.

C5 Contract:
    - PlotPlan → PlotArtifact transformation
    - AI cannot directly publish — output is Candidate (PENDING review)
    - Preserve: causal_refs, simulation_refs, narrative_refs
    - Preserve: candidate_ids, arc_structure

Boundary enforcement:
    - M2.19 ACCEPTED → M2.20 PENDING (must go through Review)
    - AI is creator, not publisher
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    ArtifactType,
    PlotPlanMetadata,
    compute_content_hash,
)

# Import the adapter to be implemented (will fail until GREEN phase)
from app.m2_20.adapters.plot_adapter import (
    PlotPlanAdapter,
    PlotPlanDTO,
    convert_plot_plan_to_artifact,
    convert_plot_arc_to_markdown,
)


# ============================================================
# Fixtures — M2.19 PlotPlan-like structures for testing
# ============================================================

@pytest.fixture
def m219_chapter_plan():
    """M2.19 ChapterPlan structure."""
    return {
        "chapter_number": 1,
        "title": "The Beginning",
        "description": "The hero starts their journey in a small village.",
    }


@pytest.fixture
def m219_turning_point():
    """M2.19 TurningPoint structure."""
    return {
        "chapter_number": 1,
        "event": "Call to adventure",
        "impact": "high",
    }


@pytest.fixture
def m219_plot_arc(m219_chapter_plan, m219_turning_point):
    """M2.19 PlotArc structure."""
    return {
        "chapters": [m219_chapter_plan],
        "turning_points": [m219_turning_point],
    }


@pytest.fixture
def m219_plot_plan(m219_plot_arc):
    """M2.19 PlotPlan structure (ACCEPTED status)."""
    return {
        "id": "pp_test_001",
        "title": "The Hero's Journey",
        "status": "accepted",
        "arc": m219_plot_arc,
        "candidate_ids": ["cand_001", "cand_002", "cand_003"],
        "created_by": "AI",
        "approved_by": "author",
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
    }


class TestPlotPlanDTO:
    """Test PlotPlanDTO for data transfer."""

    def test_dto_creation(self, m219_plot_plan):
        """Verify PlotPlanDTO can be created from M2.19 data."""
        dto = PlotPlanDTO(
            id=m219_plot_plan["id"],
            title=m219_plot_plan["title"],
            arc=m219_plot_plan["arc"],
            candidate_ids=m219_plot_plan["candidate_ids"],
            created_by=m219_plot_plan["created_by"],
        )
        assert dto.id == "pp_test_001"
        assert dto.title == "The Hero's Journey"
        assert len(dto.candidate_ids) == 3

    def test_dto_from_dict(self, m219_plot_plan):
        """Verify PlotPlanDTO can be created from dictionary."""
        dto = PlotPlanDTO.from_dict(m219_plot_plan)
        assert dto.id == m219_plot_plan["id"]
        assert dto.title == m219_plot_plan["title"]


class TestPlotArcToMarkdown:
    """Test PlotArc to Markdown conversion."""

    def test_convert_empty_arc(self):
        """Verify empty PlotArc converts to minimal Markdown."""
        arc = {"chapters": [], "turning_points": []}
        markdown = convert_plot_arc_to_markdown(arc)
        assert isinstance(markdown, str)
        assert len(markdown) > 0

    def test_convert_arc_with_chapters(self, m219_chapter_plan):
        """Verify chapters are included in Markdown output."""
        arc = {"chapters": [m219_chapter_plan], "turning_points": []}
        markdown = convert_plot_arc_to_markdown(arc)
        assert "The Beginning" in markdown
        assert "Chapter 1" in markdown

    def test_convert_arc_with_turning_points(self, m219_turning_point):
        """Verify turning points are included in Markdown output."""
        arc = {"chapters": [], "turning_points": [m219_turning_point]}
        markdown = convert_plot_arc_to_markdown(arc)
        assert "Call to adventure" in markdown
        assert "high" in markdown

    def test_markdown_contains_structure_headers(self, m219_plot_arc):
        """Verify Markdown has proper headers."""
        markdown = convert_plot_arc_to_markdown(m219_plot_arc)
        assert "#" in markdown  # Has headers


class TestPlotPlanAdapter:
    """Test PlotPlanAdapter for M2.19 → M2.20 conversion."""

    def test_adapter_creation(self):
        """Verify PlotPlanAdapter can be instantiated."""
        adapter = PlotPlanAdapter()
        assert adapter is not None

    def test_convert_plot_plan_to_artifact(self, m219_plot_plan):
        """Verify PlotPlan → PlotArtifact conversion."""
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        assert artifact.type == ArtifactType.PLOT
        assert artifact.title == "The Hero's Journey"
        assert artifact.created_by == "AI"

    def test_converted_artifact_is_pending_review(self, m219_plot_plan):
        """Verify converted artifact starts as DRAFT (PENDING review).

        C5 Hard constraint: AI cannot directly publish.
        Even if M2.19 status is ACCEPTED, M2.20 starts at DRAFT.
        """
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        # Must start as DRAFT, not ACCEPTED
        from app.m2_20.models.artifact import ArtifactStatus
        assert artifact.status == ArtifactStatus.DRAFT

    def test_convert_preserves_candidate_ids(self, m219_plot_plan):
        """Verify candidate_ids are preserved in metadata."""
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        assert "candidate_ids" in artifact.metadata
        assert artifact.metadata["candidate_ids"] == ["cand_001", "cand_002", "cand_003"]

    def test_convert_preserves_arc_structure(self, m219_plot_plan):
        """Verify arc_structure is preserved in metadata."""
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        assert "arc_structure" in artifact.metadata
        assert "chapters" in artifact.metadata["arc_structure"]

    def test_convert_includes_source_reference(self, m219_plot_plan):
        """Verify source is marked as m2_19."""
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        assert artifact.metadata.get("source") == "m2_19"

    def test_converted_content_is_markdown(self, m219_plot_plan):
        """Verify artifact content is Markdown canonical form."""
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        # Content should be Markdown with headers
        assert "#" in artifact.content
        assert "The Hero's Journey" in artifact.content

    def test_converted_content_hash_valid(self, m219_plot_plan):
        """Verify content_hash is valid SHA-256."""
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(m219_plot_plan)

        expected_hash = compute_content_hash(artifact.content)
        assert artifact.content_hash == expected_hash


class TestConvertPlotPlanToArtifact:
    """Test convert_plot_plan_to_artifact factory function."""

    def test_factory_conversion(self, m219_plot_plan):
        """Verify factory function creates PlotArtifact."""
        artifact = convert_plot_plan_to_artifact(m219_plot_plan)

        assert artifact.type == ArtifactType.PLOT
        assert artifact.title == "The Hero's Journey"

    def test_factory_preserves_all_metadata(self, m219_plot_plan):
        """Verify factory preserves all relevant metadata."""
        artifact = convert_plot_plan_to_artifact(m219_plot_plan)

        assert "candidate_ids" in artifact.metadata
        assert "arc_structure" in artifact.metadata
        assert artifact.metadata["source"] == "m2_19"


class TestC5BoundaryEnforcement:
    """Test C5 boundary: AI cannot directly publish."""

    def test_ai_plotplan_becomes_candidate(self, m219_plot_plan):
        """Verify AI-generated PlotPlan becomes Candidate, not Published."""
        artifact = convert_plot_plan_to_artifact(m219_plot_plan)

        from app.m2_20.models.artifact import ArtifactStatus
        # Must be DRAFT (candidate for review)
        assert artifact.status == ArtifactStatus.DRAFT
        assert artifact.status != ArtifactStatus.ACCEPTED

    def test_requires_author_review(self, m219_plot_plan):
        """Verify artifact requires author review before publishing."""
        from app.m2_20.review.state_machine import ReviewStateMachine

        artifact = convert_plot_plan_to_artifact(m219_plot_plan)

        # Create review for the artifact
        sm = ReviewStateMachine()
        review = sm.create_review_item(artifact.id)

        # Must start as PENDING
        from app.m2_20.contracts import ReviewState
        assert review.state == ReviewState.PENDING

    def test_no_direct_publish_path(self, m219_plot_plan):
        """Verify there is no direct path from PlotPlan to Published.

        The only path: PlotPlan → Artifact(DRAFT) → Review → ACCEPTED → Snapshot → Export
        """
        artifact = convert_plot_plan_to_artifact(m219_plot_plan)

        from app.m2_20.models.artifact import ArtifactStatus
        # Artifact is DRAFT, cannot be directly ACCEPTED
        assert artifact.status == ArtifactStatus.DRAFT

        # Cannot skip review
        assert not artifact.can_transition_to(ArtifactStatus.ACCEPTED)

    def test_m219_accepted_does_not_bypass_review(self):
        """Verify M2.19 ACCEPTED status does not bypass M2.20 Review."""
        plot_plan = {
            "id": "pp_test_002",
            "title": "Already Accepted Plan",
            "status": "accepted",  # M2.19 says ACCEPTED
            "arc": {"chapters": [], "turning_points": []},
            "candidate_ids": [],
            "created_by": "AI",
            "approved_by": "author",
        }

        artifact = convert_plot_plan_to_artifact(plot_plan)

        from app.m2_20.models.artifact import ArtifactStatus
        # Still starts as DRAFT in M2.20
        assert artifact.status == ArtifactStatus.DRAFT

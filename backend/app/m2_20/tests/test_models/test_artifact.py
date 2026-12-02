"""Task 1: Artifact Core Model — TDD RED Phase.

Tests for the Artifact domain model implementations.
These tests define the expected behavior before implementation.

Test Categories:
    - Type constraints: Each artifact type has correct frozen type field
    - Source boundary: AI vs Author creation tracking
    - Status lifecycle: Draft → Review → Accepted → Rejected → Archived
    - Reference integrity: Content hash validation
    - Validation: Pydantic strict mode enforcement
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    ArtifactType,
    compute_content_hash,
)

# Import the models to be implemented (will fail until GREEN phase)
from app.m2_20.models.artifact import (
    Artifact,
    CharacterArtifact,
    ChapterArtifact,
    PlotArtifact,
    WorldArtifact,
    TimelineArtifact,
    ArtifactStatus,
    ArtifactReference,
)


class TestArtifactStatus:
    """Test ArtifactStatus lifecycle enum."""

    def test_status_enum_has_all_states(self):
        """Verify ArtifactStatus contains all required lifecycle states."""
        statuses = {s.value for s in ArtifactStatus}
        assert statuses == {"draft", "review", "accepted", "rejected", "archived"}

    def test_status_transitions_defined(self):
        """Verify valid status transitions are defined."""
        from app.m2_20.models.artifact import VALID_STATUS_TRANSITIONS
        assert ArtifactStatus.DRAFT in VALID_STATUS_TRANSITIONS
        assert ArtifactStatus.REVIEW in VALID_STATUS_TRANSITIONS
        assert ArtifactStatus.ACCEPTED in VALID_STATUS_TRANSITIONS

    def test_draft_can_transition_to_review(self):
        """Verify DRAFT → REVIEW is valid."""
        from app.m2_20.models.artifact import VALID_STATUS_TRANSITIONS
        assert ArtifactStatus.REVIEW in VALID_STATUS_TRANSITIONS[ArtifactStatus.DRAFT]

    def test_accepted_can_archive(self):
        """Verify ACCEPTED can transition to ARCHIVED (archive after snapshot)."""
        from app.m2_20.models.artifact import VALID_STATUS_TRANSITIONS
        assert ArtifactStatus.ARCHIVED in VALID_STATUS_TRANSITIONS[ArtifactStatus.ACCEPTED]

    def test_archived_is_terminal(self):
        """Verify ARCHIVED is a true terminal state (no outgoing transitions)."""
        from app.m2_20.models.artifact import VALID_STATUS_TRANSITIONS
        assert VALID_STATUS_TRANSITIONS[ArtifactStatus.ARCHIVED] == set()


class TestBaseArtifact:
    """Test base Artifact model."""

    def test_artifact_creation_with_required_fields(self):
        """Verify Artifact can be created with minimal required fields."""
        content = "# Test Content\n\nSample content."
        artifact = Artifact(
            id="art_test_001",
            title="Test Artifact",
            content=content,
        )
        assert artifact.id == "art_test_001"
        assert artifact.title == "Test Artifact"
        assert artifact.content == content
        assert artifact.status == ArtifactStatus.DRAFT
        assert artifact.created_by == "AI"

    def test_artifact_content_hash_auto_computed(self):
        """Verify content_hash is auto-computed from content."""
        content = "# Auto Hash\n\nThis should be hashed."
        artifact = Artifact(
            id="art_test_002",
            title="Hash Test",
            content=content,
        )
        expected_hash = compute_content_hash(content)
        assert artifact.content_hash == expected_hash

    def test_artifact_title_validation(self):
        """Verify title must be 1-200 characters."""
        content = "Test"
        with pytest.raises(Exception):
            Artifact(
                id="art_test",
                title="",  # Empty title should fail
                content=content,
            )
        with pytest.raises(Exception):
            Artifact(
                id="art_test",
                title="X" * 201,  # Too long should fail
                content=content,
            )

    def test_artifact_extra_fields_forbidden(self):
        """Verify Pydantic strict mode rejects extra fields."""
        with pytest.raises(Exception):
            Artifact(
                id="art_test",
                title="Test",
                content="Test",
                unknown_field="should_fail",
            )

    def test_artifact_type_defaults_to_character(self):
        """Verify default type is CHARACTER."""
        content = "Test"
        artifact = Artifact(
            id="art_test_003",
            title="Default Type",
            content=content,
        )
        assert artifact.type == ArtifactType.CHARACTER

    def test_artifact_timestamps_auto_set(self):
        """Verify created_at and updated_at are auto-set."""
        content = "Test"
        artifact = Artifact(
            id="art_test_004",
            title="Timestamp Test",
            content=content,
        )
        assert artifact.created_at is not None
        assert artifact.updated_at is not None


class TestCharacterArtifact:
    """Test CharacterArtifact type-specific model."""

    def test_character_type_frozen(self):
        """Verify CharacterArtifact always has type=CHARACTER."""
        content = "# Zhang San\n\nA warrior."
        artifact = CharacterArtifact(
            id="art_char_001",
            title="Zhang San",
            content=content,
        )
        assert artifact.type == ArtifactType.CHARACTER

    def test_character_metadata_structure(self):
        """Verify character metadata has expected fields."""
        content = "# Li Si\n\nA scholar."
        artifact = CharacterArtifact(
            id="art_char_002",
            title="Li Si",
            content=content,
            metadata={"traits": ["wise", "cunning"], "background": "scholar"},
        )
        assert "traits" in artifact.metadata
        assert artifact.metadata["background"] == "scholar"


class TestChapterArtifact:
    """Test ChapterArtifact type-specific model."""

    def test_chapter_type_frozen(self):
        """Verify ChapterArtifact always has type=CHAPTER."""
        content = "# Chapter 1\n\nIt began."
        artifact = ChapterArtifact(
            id="art_chap_001",
            title="Chapter 1",
            content=content,
        )
        assert artifact.type == ArtifactType.CHAPTER

    def test_chapter_metadata_structure(self):
        """Verify chapter metadata has expected fields."""
        content = "# Chapter 2\n\nContinued."
        artifact = ChapterArtifact(
            id="art_chap_002",
            title="Chapter 2",
            content=content,
            metadata={"chapter_number": 2, "word_count": 2500, "pov_character": "zhang_san"},
        )
        assert artifact.metadata["chapter_number"] == 2
        assert artifact.metadata["word_count"] == 2500


class TestPlotArtifact:
    """Test PlotArtifact type-specific model."""

    def test_plot_type_frozen(self):
        """Verify PlotArtifact always has type=PLOT."""
        content = "## The Quest\n\nHero departs."
        artifact = PlotArtifact(
            id="art_plot_001",
            title="The Quest",
            content=content,
        )
        assert artifact.type == ArtifactType.PLOT

    def test_plot_metadata_structure(self):
        """Verify plot metadata has expected fields."""
        content = "## Battle Plan\n\nAttack at dawn."
        artifact = PlotArtifact(
            id="art_plot_002",
            title="Battle Plan",
            content=content,
            metadata={"source": "m2_19", "candidate_ids": ["cand_001"]},
        )
        assert artifact.metadata["source"] == "m2_19"


class TestWorldArtifact:
    """Test WorldArtifact type-specific model."""

    def test_world_type_frozen(self):
        """Verify WorldArtifact always has type=WORLD."""
        content = "## Kingdom\n\nA vast empire."
        artifact = WorldArtifact(
            id="art_world_001",
            title="Kingdom",
            content=content,
        )
        assert artifact.type == ArtifactType.WORLD

    def test_world_metadata_structure(self):
        """Verify world metadata has expected fields."""
        content = "## Magic System\n\nMana flows."
        artifact = WorldArtifact(
            id="art_world_002",
            title="Magic System",
            content=content,
            metadata={"era": "medieval", "location": "continent"},
        )
        assert artifact.metadata["era"] == "medieval"


class TestTimelineArtifact:
    """Test TimelineArtifact type-specific model."""

    def test_timeline_type_frozen(self):
        """Verify TimelineArtifact always has type=TIMELINE."""
        content = "## Timeline\n\nYear 1: Founding."
        artifact = TimelineArtifact(
            id="art_timeline_001",
            title="History",
            content=content,
        )
        assert artifact.type == ArtifactType.TIMELINE

    def test_timeline_metadata_structure(self):
        """Verify timeline metadata has expected fields."""
        content = "## Events\n\nBattle of Red Cliff."
        artifact = TimelineArtifact(
            id="art_timeline_002",
            title="Major Events",
            content=content,
            metadata={"events": ["battle_001", "battle_002"], "chronology": "linear"},
        )
        assert len(artifact.metadata["events"]) == 2


class TestArtifactReference:
    """Test ArtifactReference for linking artifacts."""

    def test_reference_creation(self):
        """Verify ArtifactReference can link two artifacts."""
        ref = ArtifactReference(
            source_id="art_char_001",
            target_id="art_plot_001",
            relation_type="participates_in",
        )
        assert ref.source_id == "art_char_001"
        assert ref.target_id == "art_plot_001"
        assert ref.relation_type == "participates_in"

    def test_reference_with_metadata(self):
        """Verify ArtifactReference supports metadata."""
        ref = ArtifactReference(
            source_id="art_char_001",
            target_id="art_plot_001",
            relation_type="protagonist",
            metadata={"importance": "main"},
        )
        assert ref.metadata["importance"] == "main"

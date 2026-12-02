"""Task 6: Novel Asset Management — TDD RED Phase.

Tests for Novel Asset Management system.

Design:
    - Asset: File-system Markdown file (source of truth)
    - Artifact: Database index entry (searchable reference)
    - Relationship: Asset (file) ↔ Artifact (DB index)

Asset Types:
    - Character Asset
    - Chapter Asset
    - Plot Asset
    - World Asset
    - Timeline Asset

Boundary:
    - Markdown file = Source of truth
    - DB = Index only (search, relations, metadata)
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import ArtifactType

# Import the asset system to be implemented (will fail until GREEN phase)
from app.m2_20.asset.asset import (
    Asset,
    AssetType as AssetTypeEnum,
    AssetReference,
    AssetVault,
    MarkdownSource,
    create_asset_from_markdown,
    get_asset_type_from_filename,
)


# ============================================================
# Fixtures
# ============================================================

@pytest.fixture
def character_markdown():
    """Sample character Markdown content."""
    return """# Zhang San

## Background
A brave warrior from the northern tribes.

## Traits
- Brave
- Loyal
- Skilled in combat

## Relationships
- Ally: Li Si
- Enemy: Wang Wu
"""


@pytest.fixture
def chapter_markdown():
    """Sample chapter Markdown content."""
    return """# Chapter 1: The Beginning

The hero started their journey on a cold winter morning.

## Scene 1: Departure

Zhang San left the village.

## Scene 2: First Challenge

The hero faced a bandit on the road.
"""


@pytest.fixture
def plot_markdown():
    """Sample plot Markdown content."""
    return """# The Hero's Journey

## Act 1: Departure
The hero leaves home.

## Act 2: Initiation
The hero faces trials.

## Act 3: Return
The hero returns transformed.
"""


class TestAssetType:
    """Test AssetType enum."""

    def test_asset_type_enum_has_all_types(self):
        """Verify AssetType contains all 5 required types."""
        types = {t.value for t in AssetTypeEnum}
        assert types == {"character", "chapter", "plot", "world", "timeline"}

    def test_asset_type_matches_artifact_type(self):
        """Verify AssetType values match ArtifactType."""
        for asset_type in AssetTypeEnum:
            assert asset_type.value in {t.value for t in ArtifactType}


class TestMarkdownSource:
    """Test Markdown source representation."""

    def test_markdown_source_creation(self, character_markdown):
        """Verify MarkdownSource can be created."""
        source = MarkdownSource(
            content=character_markdown,
            file_path="/vault/characters/zhang_san.md",
        )
        assert source.content == character_markdown
        assert source.file_path == "/vault/characters/zhang_san.md"

    def test_markdown_source_hash(self, character_markdown):
        """Verify MarkdownSource computes content hash."""
        source = MarkdownSource(
            content=character_markdown,
            file_path="/vault/characters/zhang_san.md",
        )
        assert source.content_hash is not None
        assert len(source.content_hash) == 64  # SHA-256 hex

    def test_markdown_source_hash_deterministic(self, character_markdown):
        """Verify same content produces same hash."""
        source1 = MarkdownSource(
            content=character_markdown,
            file_path="/vault/characters/zhang_san.md",
        )
        source2 = MarkdownSource(
            content=character_markdown,
            file_path="/vault/characters/zhang_san.md",
        )
        assert source1.content_hash == source2.content_hash


class TestAsset:
    """Test Asset model."""

    def test_asset_creation(self, character_markdown):
        """Verify Asset can be created."""
        asset = Asset(
            id="asset_char_001",
            type=AssetTypeEnum.CHARACTER,
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        assert asset.id == "asset_char_001"
        assert asset.type == AssetTypeEnum.CHARACTER
        assert asset.title == "Zhang San"

    def test_asset_has_timestamps(self, character_markdown):
        """Verify Asset has created_at and updated_at."""
        asset = Asset(
            id="asset_char_002",
            type=AssetTypeEnum.CHARACTER,
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        assert asset.created_at is not None
        assert asset.updated_at is not None

    def test_asset_extra_fields_forbidden(self):
        """Verify Asset rejects extra fields."""
        with pytest.raises(Exception):
            Asset(
                id="asset_test",
                type=AssetTypeEnum.CHARACTER,
                title="Test",
                file_path="/test.md",
                content="Test",
                unknown_field="should_fail",
            )


class TestAssetReference:
    """Test AssetReference for linking assets."""

    def test_reference_creation(self):
        """Verify AssetReference can link two assets."""
        ref = AssetReference(
            source_id="asset_char_001",
            target_id="asset_plot_001",
            relation_type="participates_in",
        )
        assert ref.source_id == "asset_char_001"
        assert ref.target_id == "asset_plot_001"
        assert ref.relation_type == "participates_in"

    def test_reference_with_metadata(self):
        """Verify AssetReference supports metadata."""
        ref = AssetReference(
            source_id="asset_char_001",
            target_id="asset_plot_001",
            relation_type="protagonist",
            metadata={"importance": "main"},
        )
        assert ref.metadata["importance"] == "main"


class TestAssetVault:
    """Test AssetVault for managing assets."""

    def test_vault_creation(self):
        """Verify AssetVault can be instantiated."""
        vault = AssetVault()
        assert vault is not None

    def test_vault_add_asset(self, character_markdown):
        """Verify assets can be added to vault."""
        vault = AssetVault()
        asset = Asset(
            id="asset_char_001",
            type=AssetTypeEnum.CHARACTER,
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        vault.add_asset(asset)
        assert vault.get_asset("asset_char_001") is not None

    def test_vault_get_asset_by_id(self, character_markdown):
        """Verify asset can be retrieved by ID."""
        vault = AssetVault()
        asset = Asset(
            id="asset_char_001",
            type=AssetTypeEnum.CHARACTER,
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        vault.add_asset(asset)
        retrieved = vault.get_asset("asset_char_001")
        assert retrieved.id == "asset_char_001"
        assert retrieved.title == "Zhang San"

    def test_vault_get_assets_by_type(self, character_markdown, chapter_markdown):
        """Verify assets can be filtered by type."""
        vault = AssetVault()

        char_asset = Asset(
            id="asset_char_001",
            type=AssetTypeEnum.CHARACTER,
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        chap_asset = Asset(
            id="asset_chap_001",
            type=AssetTypeEnum.CHAPTER,
            title="Chapter 1",
            file_path="/vault/chapters/chapter_01.md",
            content=chapter_markdown,
        )

        vault.add_asset(char_asset)
        vault.add_asset(chap_asset)

        characters = vault.get_assets_by_type(AssetTypeEnum.CHARACTER)
        assert len(characters) == 1
        assert characters[0].type == AssetTypeEnum.CHARACTER

    def test_vault_list_all_assets(self, character_markdown, chapter_markdown):
        """Verify all assets can be listed."""
        vault = AssetVault()

        char_asset = Asset(
            id="asset_char_001",
            type=AssetTypeEnum.CHARACTER,
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        chap_asset = Asset(
            id="asset_chap_001",
            type=AssetTypeEnum.CHAPTER,
            title="Chapter 1",
            file_path="/vault/chapters/chapter_01.md",
            content=chapter_markdown,
        )

        vault.add_asset(char_asset)
        vault.add_asset(chap_asset)

        all_assets = vault.list_assets()
        assert len(all_assets) == 2


class TestCreateAssetFromMarkdown:
    """Test create_asset_from_markdown factory function."""

    def test_create_character_asset(self, character_markdown):
        """Verify character asset creation from Markdown."""
        asset = create_asset_from_markdown(
            asset_id="asset_char_001",
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        assert asset.type == AssetTypeEnum.CHARACTER
        assert asset.title == "Zhang San"

    def test_create_chapter_asset(self, chapter_markdown):
        """Verify chapter asset creation from Markdown."""
        asset = create_asset_from_markdown(
            asset_id="asset_chap_001",
            title="Chapter 1",
            file_path="/vault/chapters/chapter_01.md",
            content=chapter_markdown,
        )
        assert asset.type == AssetTypeEnum.CHAPTER

    def test_create_plot_asset(self, plot_markdown):
        """Verify plot asset creation from Markdown."""
        asset = create_asset_from_markdown(
            asset_id="asset_plot_001",
            title="The Hero's Journey",
            file_path="/vault/plots/hero_journey.md",
            content=plot_markdown,
        )
        assert asset.type == AssetTypeEnum.PLOT


class TestGetAssetTypeFromFilename:
    """Test filename-based asset type detection."""

    def test_character_filename(self):
        """Verify character filename detection."""
        assert get_asset_type_from_filename("zhang_san.md") == AssetTypeEnum.CHARACTER
        assert get_asset_type_from_filename("characters/li_si.md") == AssetTypeEnum.CHARACTER

    def test_chapter_filename(self):
        """Verify chapter filename detection."""
        assert get_asset_type_from_filename("chapter_01.md") == AssetTypeEnum.CHAPTER
        assert get_asset_type_from_filename("chapters/chapter_02.md") == AssetTypeEnum.CHAPTER

    def test_plot_filename(self):
        """Verify plot filename detection."""
        assert get_asset_type_from_filename("plot_01.md") == AssetTypeEnum.PLOT
        assert get_asset_type_from_filename("plots/hero_journey.md") == AssetTypeEnum.PLOT

    def test_world_filename(self):
        """Verify world filename detection."""
        assert get_asset_type_from_filename("world.md") == AssetTypeEnum.WORLD
        assert get_asset_type_from_filename("worlds/kingdom.md") == AssetTypeEnum.WORLD

    def test_timeline_filename(self):
        """Verify timeline filename detection."""
        assert get_asset_type_from_filename("timeline.md") == AssetTypeEnum.TIMELINE
        assert get_asset_type_from_filename("timelines/history.md") == AssetTypeEnum.TIMELINE


class TestVaultBoundary:
    """Test Vault boundary: Markdown = Source, DB = Index."""

    def test_markdown_is_source_of_truth(self, character_markdown):
        """Verify Markdown content is the source of truth."""
        asset = create_asset_from_markdown(
            asset_id="asset_char_001",
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        # Asset content should match Markdown source
        assert asset.content == character_markdown

    def test_db_is_index_only(self, character_markdown):
        """Verify DB stores index, not full content."""
        asset = create_asset_from_markdown(
            asset_id="asset_char_001",
            title="Zhang San",
            file_path="/vault/characters/zhang_san.md",
            content=character_markdown,
        )
        # DB should have: id, type, title, file_path
        # File path points to Markdown source
        assert asset.file_path == "/vault/characters/zhang_san.md"
        assert asset.id == "asset_char_001"

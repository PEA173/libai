"""Task 6: Novel Asset Management — Implementation.

Novel Asset Management system for file-system Markdown assets.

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
from __future__ import annotations

import os
import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.m2_20.contracts import compute_content_hash


# ============================================================
# Asset Type Enum
# ============================================================

class AssetType(str, Enum):
    """Asset type classification.

    Values match ArtifactType for consistency.
    """
    CHARACTER = "character"
    CHAPTER = "chapter"
    PLOT = "plot"
    WORLD = "world"
    TIMELINE = "timeline"


# ============================================================
# Markdown Source
# ============================================================

class MarkdownSource(BaseModel):
    """Represents a Markdown file as source of truth.

    The Markdown file is the canonical source. The DB (Asset) only
    stores an index pointing to this file.
    """
    model_config = {"extra": "forbid"}

    content: str = Field(..., description="Markdown content (source of truth)")
    file_path: str = Field(..., description="Path to Markdown file")
    content_hash: str | None = Field(None, description="SHA-256 hash (auto-computed)")

    def model_post_init(self, __context: Any) -> None:
        """Auto-compute content_hash from content if not provided."""
        if self.content_hash is None:
            self.content_hash = compute_content_hash(self.content)


# ============================================================
# Asset (Database Index)
# ============================================================

class Asset(BaseModel):
    """Asset — Database index entry for a Markdown source.

    The Asset is an index that points to the actual Markdown file
    (source of truth). It contains searchable metadata but the
    content itself lives in the file system.

    Fields:
        id: Unique asset identifier
        type: Asset type classification
        title: Asset title (searchable)
        file_path: Path to Markdown source file
        content: Cached content (optional, for quick access)
        created_at: Creation timestamp
        updated_at: Last update timestamp
    """
    model_config = {"extra": "forbid"}

    id: str = Field(..., description="Unique asset identifier")
    type: AssetType = Field(..., description="Asset type classification")
    title: str = Field(min_length=1, max_length=200, description="Asset title")
    file_path: str = Field(..., description="Path to Markdown source file")
    content: str = Field(default="", description="Cached content (optional)")
    created_at: datetime = Field(default_factory=datetime.now, description="Creation timestamp")
    updated_at: datetime = Field(default_factory=datetime.now, description="Last update timestamp")


# ============================================================
# Asset Reference
# ============================================================

class AssetReference(BaseModel):
    """Reference linking two assets with a typed relation.

    Used for:
        - Character → Plot (participates_in, protagonist, antagonist)
        - Chapter → Character (features, introduces)
        - Plot → World (set_in, affects)
        - Timeline → Event (contains, precedes)
    """
    model_config = {"extra": "forbid"}

    source_id: str = Field(..., description="Source asset ID")
    target_id: str = Field(..., description="Target asset ID")
    relation_type: str = Field(..., description="Type of relation")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Relation metadata")


# ============================================================
# Asset Vault
# ============================================================

class AssetVault:
    """Manages Asset storage and retrieval.

    In-memory storage for assets. Can be extended to persistent
    storage in Task 8 (Database Migration).

    Features:
        - Add/retrieve assets
        - Filter by type
        - List all assets
    """

    def __init__(self) -> None:
        """Initialize AssetVault with empty storage."""
        self._assets: dict[str, Asset] = {}  # id → Asset

    def add_asset(self, asset: Asset) -> None:
        """Add an asset to the vault.

        Args:
            asset: The Asset to add
        """
        self._assets[asset.id] = asset

    def get_asset(self, asset_id: str) -> Asset | None:
        """Retrieve an asset by ID.

        Args:
            asset_id: The unique asset identifier

        Returns:
            The Asset, or None if not found
        """
        return self._assets.get(asset_id)

    def get_assets_by_type(self, asset_type: AssetType) -> list[Asset]:
        """Retrieve all assets of a specific type.

        Args:
            asset_type: The type to filter by

        Returns:
            List of Assets matching the type
        """
        return [a for a in self._assets.values() if a.type == asset_type]

    def list_assets(self) -> list[Asset]:
        """List all assets in the vault.

        Returns:
            List of all Assets
        """
        return list(self._assets.values())

    def remove_asset(self, asset_id: str) -> bool:
        """Remove an asset from the vault.

        Args:
            asset_id: The ID of the asset to remove

        Returns:
            True if removed, False if not found
        """
        if asset_id in self._assets:
            del self._assets[asset_id]
            return True
        return False

    def count(self) -> int:
        """Count total assets in the vault.

        Returns:
            Number of assets
        """
        return len(self._assets)

    def has_asset(self, asset_id: str) -> bool:
        """Check if an asset exists in the vault.

        Args:
            asset_id: The asset ID to check

        Returns:
            True if asset exists
        """
        return asset_id in self._assets


# ============================================================
# Factory Functions
# ============================================================

def create_asset_from_markdown(
    asset_id: str,
    title: str,
    file_path: str,
    content: str,
) -> Asset:
    """Create an Asset from Markdown content.

    Factory function that:
        - Detects asset type from file path
        - Creates Asset index entry
        - Content is stored in file system (Asset is index only)

    Args:
        asset_id: Unique asset identifier
        title: Asset title
        file_path: Path to Markdown source file
        content: Markdown content (cached in asset)

    Returns:
        New Asset index entry
    """
    asset_type = get_asset_type_from_filename(file_path)

    return Asset(
        id=asset_id,
        type=asset_type,
        title=title,
        file_path=file_path,
        content=content,
    )


# ============================================================
# Helper Functions
# ============================================================

def get_asset_type_from_filename(file_path: str) -> AssetType:
    """Detect asset type from file path.

    Uses path patterns to determine type:
        - characters/ or *.md with character name → CHARACTER
        - chapters/ or chapter_*.md → CHAPTER
        - plots/ or plot_*.md → PLOT
        - worlds/ or world*.md → WORLD
        - timelines/ or timeline*.md → TIMELINE

    Args:
        file_path: Path to the Markdown file

    Returns:
        Detected AssetType (defaults to CHARACTER if unknown)
    """
    # Normalize path for matching
    path_lower = file_path.lower().replace("\\", "/")

    # Check directory patterns (with or without leading slash)
    dir_patterns = [
        ("characters/", AssetType.CHARACTER),
        ("chapters/", AssetType.CHAPTER),
        ("plots/", AssetType.PLOT),
        ("worlds/", AssetType.WORLD),
        ("timelines/", AssetType.TIMELINE),
    ]
    for pattern, asset_type in dir_patterns:
        if pattern in path_lower or path_lower.startswith(pattern):
            return asset_type

    # Check filename patterns
    basename = os.path.basename(path_lower)

    if basename.startswith("chapter_"):
        return AssetType.CHAPTER
    if basename.startswith("plot_"):
        return AssetType.PLOT
    if basename.startswith("world") or basename == "world.md":
        return AssetType.WORLD
    if basename.startswith("timeline"):
        return AssetType.TIMELINE

    # Default: character (for files like zhang_san.md)
    return AssetType.CHARACTER

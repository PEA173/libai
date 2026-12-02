"""M2.20 Frozen Contracts (C1-C5) — Schema Definitions

This module implements the frozen contract specifications from Phase 4.
All data structures defined here are immutable contracts that the implementation
must adhere to.

Contracts:
    C1 Artifact Data Model      — Base Artifact + Character/Chapter/Plot/World/Timeline
    C2 Review State Machine     — PENDING → ACCEPT/REJECT, Author final authority
    C3 Snapshot Contract        — Immutable Snapshot, no history overwrite
    C4 Publishing Export        — Markdown Canonical → DOCX Export, bound to Snapshot
    C5 M2.19→M2.20 Integration — PlotPlan → PlotArtifact, AI cannot directly publish
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ============================================================
# C1 Artifact Data Model
# ============================================================

class ArtifactType(str, Enum):
    """C1: Artifact type enumeration."""
    CHARACTER = "character"
    CHAPTER = "chapter"
    PLOT = "plot"
    WORLD = "world"
    TIMELINE = "timeline"


class Artifact(BaseModel):
    """C1: Base Artifact — all types share these fields.

    This is the core data model for M2.20. All artifacts flow through
    the Review process before being snapshotted.
    """
    model_config = {"extra": "forbid"}

    id: str = Field(..., description="Unique artifact identifier")
    type: ArtifactType = Field(..., description="Artifact type classification")
    title: str = Field(min_length=1, max_length=200, description="Artifact title")
    content: str = Field(..., description="Markdown canonical content")
    content_hash: str = Field(..., description="SHA-256 hash for integrity verification")
    created_by: str = Field(..., description="Creator identifier ('AI' or author ID)")
    created_at: datetime = Field(default_factory=datetime.now, description="Creation timestamp")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Type-specific metadata")


class CharacterArtifact(Artifact):
    """C1: Character-specific artifact with type-safe metadata."""
    type: ArtifactType = Field(default=ArtifactType.CHARACTER, frozen=True)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Character-specific: traits, background, relationships"
    )


class ChapterArtifact(Artifact):
    """C1: Chapter-specific artifact with type-safe metadata."""
    type: ArtifactType = Field(default=ArtifactType.CHAPTER, frozen=True)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Chapter-specific: chapter_number, word_count, pov_character"
    )


class PlotArtifact(Artifact):
    """C1: Plot-specific artifact — receives M2.19 PlotPlan conversions."""
    type: ArtifactType = Field(default=ArtifactType.PLOT, frozen=True)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Plot-specific: source, candidate_ids, arc_structure"
    )


class WorldArtifact(Artifact):
    """C1: World-building artifact with type-safe metadata."""
    type: ArtifactType = Field(default=ArtifactType.WORLD, frozen=True)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="World-specific: location, era, rules"
    )


class TimelineArtifact(Artifact):
    """C1: Timeline artifact with type-safe metadata."""
    type: ArtifactType = Field(default=ArtifactType.TIMELINE, frozen=True)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Timeline-specific: events, chronology"
    )


# ============================================================
# C2 Review State Machine
# ============================================================

class ReviewState(str, Enum):
    """C2: Review workflow states.

    State transitions:
        PENDING  → ACCEPTED (author approves)
        PENDING  → REJECTED (author rejects)
        PENDING  → EXPIRED  (timeout)

    Terminal states: ACCEPTED, REJECTED, EXPIRED
    """
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ReviewDecision(str, Enum):
    """C2: Author review decisions."""
    ACCEPT = "accept"
    REJECT = "reject"


# Valid state transitions for C2 Review State Machine
VALID_REVIEW_TRANSITIONS: dict[ReviewState, set[ReviewState]] = {
    ReviewState.PENDING: {ReviewState.ACCEPTED, ReviewState.REJECTED, ReviewState.EXPIRED},
    ReviewState.ACCEPTED: set(),  # Terminal — Author decision is final
    ReviewState.REJECTED: set(),  # Terminal — Author decision is final
    ReviewState.EXPIRED: set(),   # Terminal — timeout
}


class Review(BaseModel):
    """C2: Review record — tracks author decision on an Artifact.

    Hard constraint: Author decision is FINAL — no transitions out of ACCEPTED/REJECTED.
    """
    model_config = {"extra": "forbid"}

    id: str = Field(..., description="Unique review identifier")
    artifact_id: str = Field(..., description="Reference to the Artifact under review")
    state: ReviewState = Field(default=ReviewState.PENDING, description="Current review state")
    decision_by: str | None = Field(None, description="Author who made the decision")
    decision_at: datetime | None = Field(None, description="Timestamp of decision")
    reason: str | None = Field(None, description="Rejection reason (if rejected)")
    created_at: datetime = Field(default_factory=datetime.now, description="Review creation time")


# ============================================================
# C3 Snapshot Contract
# ============================================================

class Snapshot(BaseModel):
    """C3: Immutable Snapshot — versioned, never overwritten.

    Hard constraints:
    - Once created, a Snapshot is NEVER modified
    - Each Artifact has a version chain: v1 → v2 → v3
    - New changes create NEW Snapshots, old ones preserved
    - content_hash provides integrity verification
    """
    model_config = {"extra": "forbid", "frozen": True}

    id: str = Field(..., description="Unique snapshot identifier")
    artifact_id: str = Field(..., description="Reference to parent Artifact")
    version: int = Field(ge=1, description="Monotonically increasing version number")
    content: str = Field(..., description="Markdown canonical content at snapshot time")
    content_hash: str = Field(..., description="SHA-256 hash for integrity verification")
    created_at: datetime = Field(..., description="Snapshot creation time (immutable)")
    created_by: str = Field(..., description="Creator of this snapshot")
    review_id: str | None = Field(None, description="Reference to the accepted Review that triggered this snapshot (None for manual save)")
    parent_snapshot_id: str | None = Field(None, description="Previous version in chain (None for v1)")


# ============================================================
# C4 Publishing Export
# ============================================================

class ExportFormat(str, Enum):
    """C4: Supported export formats."""
    MARKDOWN = "markdown"
    DOCX = "docx"


class PublishingExport(BaseModel):
    """C4: Publishing Export — bound to Snapshot, not Artifact.

    Hard constraints:
    - Export is bound to an immutable Snapshot, NOT the live Artifact
    - Same Snapshot always produces identical export output
    - Export includes metadata: version, created_at, content_hash
    """
    model_config = {"extra": "forbid"}

    id: str = Field(..., description="Unique export identifier")
    snapshot_id: str = Field(..., description="Reference to the immutable Snapshot being exported")
    format: ExportFormat = Field(..., description="Export format")
    file_path: str = Field(..., description="Output file path")
    created_at: datetime = Field(default_factory=datetime.now, description="Export creation time")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Export metadata: version, content_hash, artifact_title"
    )


# ============================================================
# C5 M2.19 → M2.20 Integration
# ============================================================

class PlotPlanMetadata(BaseModel):
    """C5: Metadata specific to M2.19 PlotPlan → PlotArtifact conversion.

    Hard constraint: AI cannot directly publish — PlotPlan must go through Review.
    """
    model_config = {"extra": "forbid"}

    source: str = Field(default="m2_19", description="Source system identifier")
    candidate_ids: list[str] = Field(default_factory=list, description="M2.19 candidate IDs")
    arc_structure: dict[str, Any] = Field(
        default_factory=dict,
        description="Serialized PlotArc structure"
    )


# ============================================================
# Contract Validation Helpers
# ============================================================

def compute_content_hash(content: str) -> str:
    """Compute SHA-256 hash for content integrity verification."""
    import hashlib
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def can_transition_review(from_state: ReviewState, to_state: ReviewState) -> bool:
    """Check if a C2 review state transition is valid."""
    return to_state in VALID_REVIEW_TRANSITIONS.get(from_state, set())

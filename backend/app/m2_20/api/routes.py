"""Task 7: API Layer — Implementation.

M2.20 RESTful API routes for Artifact, Review, Snapshot, Publishing, Asset.

Endpoints:
    POST   /api/v1/m2-20/artifacts              # Create artifact
    GET    /api/v1/m2-20/artifacts              # List artifacts
    GET    /api/v1/m2-20/artifacts/{id}         # Get artifact
    POST   /api/v1/m2-20/artifacts/{id}/review  # Submit review decision
    GET    /api/v1/m2-20/artifacts/{id}/snapshots  # List snapshots
    POST   /api/v1/m2-20/snapshots/{id}/export     # Export to DOCX/Markdown
    GET    /api/v1/m2-20/assets                  # List assets
    GET    /api/v1/m2-20/assets/{id}             # Get asset metadata

Boundary:
    API Layer = Orchestration only (no business rules)
    Domain Services = Business rules
    Models / Repository = Data access
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from app.m2_20.contracts import (
    ArtifactType,
    ReviewState,
    ReviewDecision,
    ExportFormat,
    compute_content_hash,
)
from app.m2_20.models.artifact import (
    Artifact,
    ArtifactStatus,
    CharacterArtifact,
    ChapterArtifact,
    PlotArtifact,
    WorldArtifact,
    TimelineArtifact,
)
from app.m2_20.review.state_machine import (
    ReviewStateMachine,
    ReviewItem,
    InvalidReviewTransitionError,
)
from app.m2_20.snapshot.snapshot import SnapshotManager
from app.m2_20.publishing.export import (
    PublishingPipeline,
    ExportJob,
    ExportStatus,
)
from app.m2_20.asset.asset import AssetVault, Asset, AssetType


# ============================================================
# Router
# ============================================================

router = APIRouter(prefix="/api/v1/m2-20", tags=["m2_20"])


# ============================================================
# Request Schemas
# ============================================================

class CreateArtifactRequest(BaseModel):
    """Create artifact request.

    API Layer: validates input format only.
    Business rules (e.g., type validation) handled by domain layer.
    """
    model_config = {"extra": "forbid"}

    title: str = Field(min_length=1, max_length=200, description="Artifact title")
    content: str = Field(..., description="Markdown canonical content")
    type: ArtifactType = Field(default=ArtifactType.CHARACTER, description="Artifact type")
    created_by: str = Field(default="AI", description="Creator identifier")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Type-specific metadata")


class ReviewDecisionRequest(BaseModel):
    """Review decision request.

    API Layer: validates decision format.
    Authority check (author only) handled by domain layer.
    """
    model_config = {"extra": "forbid"}

    decision: str = Field(..., description="Review decision: accept or reject")
    reviewer: str = Field(default="author", description="Reviewer identifier")
    reason: str | None = Field(None, description="Rejection reason (if rejected)")

    @field_validator("decision")
    @classmethod
    def validate_decision(cls, v: str) -> str:
        """Validate decision is accept or reject."""
        if v not in ("accept", "reject"):
            raise ValueError(f"Invalid decision: {v}. Must be 'accept' or 'reject'.")
        return v


class ExportRequest(BaseModel):
    """Export request.

    API Layer: validates format only.
    Snapshot binding check handled by domain layer.
    """
    model_config = {"extra": "forbid"}

    format: ExportFormat = Field(default=ExportFormat.MARKDOWN, description="Export format")
    snapshot_id: str = Field(..., description="Snapshot ID to export")


# ============================================================
# Response Schemas
# ============================================================

class ArtifactResponse(BaseModel):
    """Artifact response.

    Read-only representation of an Artifact.
    """
    model_config = {"extra": "forbid"}

    id: str
    title: str
    content: str
    type: str
    status: str
    created_by: str
    created_at: datetime
    content_hash: str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_model(cls, artifact: Artifact) -> ArtifactResponse:
        """Create response from Artifact model."""
        return cls(
            id=artifact.id,
            title=artifact.title,
            content=artifact.content,
            type=artifact.type.value,
            status=artifact.status.value,
            created_by=artifact.created_by,
            created_at=artifact.created_at,
            content_hash=artifact.content_hash or "",
            metadata=artifact.metadata,
        )


class ReviewResponse(BaseModel):
    """Review response.

    Read-only representation of a ReviewItem.
    """
    model_config = {"extra": "forbid"}

    id: str
    artifact_id: str
    state: str
    decision_by: str | None = None
    decision_at: datetime | None = None
    reason: str | None = None

    @classmethod
    def from_model(cls, review: ReviewItem) -> ReviewResponse:
        """Create response from ReviewItem model."""
        return cls(
            id=review.id,
            artifact_id=review.artifact_id,
            state=review.state.value,
            decision_by=review.decision_by,
            decision_at=review.decision_at,
            reason=review.reason,
        )


class SnapshotResponse(BaseModel):
    """Snapshot response.

    Read-only representation of a Snapshot.
    """
    model_config = {"extra": "forbid"}

    id: str
    artifact_id: str
    version: int
    content: str
    content_hash: str
    created_by: str
    created_at: datetime = Field(default_factory=datetime.now)
    review_id: str | None = None
    parent_snapshot_id: str | None = None

    @classmethod
    def from_model(cls, snapshot: Any) -> SnapshotResponse:
        """Create response from Snapshot model."""
        return cls(
            id=snapshot.id,
            artifact_id=snapshot.artifact_id,
            version=snapshot.version,
            content=snapshot.content,
            content_hash=snapshot.content_hash,
            created_by=snapshot.created_by,
            created_at=snapshot.created_at,
            review_id=snapshot.review_id,
            parent_snapshot_id=snapshot.parent_snapshot_id,
        )


class ExportResponse(BaseModel):
    """Export response.

    Read-only representation of an export operation result.
    """
    model_config = {"extra": "forbid"}

    id: str
    snapshot_id: str
    format: str
    file_path: str
    status: str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_export(cls, export: Any) -> ExportResponse:
        """Create response from PublishingExport model."""
        return cls(
            id=export.id,
            snapshot_id=export.snapshot_id,
            format=export.format.value,
            file_path=export.file_path,
            status="completed",
            metadata=export.metadata,
        )

    @classmethod
    def from_job(cls, job: ExportJob) -> ExportResponse:
        """Create response from ExportJob model."""
        return cls(
            id=job.id,
            snapshot_id=job.snapshot_id,
            format=job.format.value,
            file_path=job.file_path or "",
            status=job.status.value,
        )


class AssetResponse(BaseModel):
    """Asset response.

    Read-only representation of an Asset.
    """
    model_config = {"extra": "forbid"}

    id: str
    title: str
    type: str
    file_path: str
    content_hash: str
    created_at: datetime = Field(default_factory=datetime.now)

    @classmethod
    def from_model(cls, asset: Asset) -> AssetResponse:
        """Create response from Asset model."""
        return cls(
            id=asset.id,
            title=asset.title,
            type=asset.type.value,
            file_path=asset.file_path,
            content_hash=compute_content_hash(asset.content) if asset.content else "",
            created_at=asset.created_at,
        )


# ============================================================
# In-Memory Storage (for API orchestration demo)
# In Task 8, this will be replaced with persistent storage
# ============================================================

_artifacts: dict[str, Artifact] = {}
_reviews: dict[str, ReviewItem] = {}
_snapshot_manager = SnapshotManager()
_asset_vault = AssetVault()


# ============================================================
# Artifact Endpoints
# ============================================================

@router.post("/artifacts", response_model=ArtifactResponse, status_code=status.HTTP_201_CREATED)
async def create_artifact(request: CreateArtifactRequest) -> ArtifactResponse:
    """Create a new artifact.

    API Layer: orchestrates creation.
    Domain Layer: Artifact model handles validation.
    """
    # Create artifact via domain model
    artifact = Artifact(
        id=f"art_{uuid.uuid4().hex[:12]}",
        title=request.title,
        content=request.content,
        type=request.type,
        created_by=request.created_by,
        metadata=request.metadata,
    )

    # Store artifact
    _artifacts[artifact.id] = artifact

    return ArtifactResponse.from_model(artifact)


@router.get("/artifacts", response_model=list[ArtifactResponse])
async def list_artifacts() -> list[ArtifactResponse]:
    """List all artifacts."""
    return [ArtifactResponse.from_model(a) for a in _artifacts.values()]


@router.get("/artifacts/{artifact_id}", response_model=ArtifactResponse)
async def get_artifact(artifact_id: str) -> ArtifactResponse:
    """Get artifact by ID."""
    artifact = _artifacts.get(artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="产物不存在")
    return ArtifactResponse.from_model(artifact)


# ============================================================
# Review Endpoints
# ============================================================

@router.post("/artifacts/{artifact_id}/review", response_model=ReviewResponse)
async def submit_review(artifact_id: str, request: ReviewDecisionRequest) -> ReviewResponse:
    """Submit review decision for an artifact.

    API Layer: orchestrates review.
    Domain Layer: ReviewStateMachine enforces authority rules.
    """
    # Check artifact exists
    artifact = _artifacts.get(artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="产物不存在")

    # Get or create review
    review = _reviews.get(artifact_id)
    if not review:
        sm = ReviewStateMachine()
        review = sm.create_review_item(artifact_id)
        _reviews[artifact_id] = review

    # Apply decision via domain layer (enforces authority)
    sm = ReviewStateMachine()
    try:
        if request.decision == ReviewDecision.ACCEPT.value:
            sm.accept(review, decided_by=request.reviewer)
            # Update artifact status
            artifact.status = ArtifactStatus.ACCEPTED
        elif request.decision == ReviewDecision.REJECT.value:
            sm.reject(review, decided_by=request.reviewer, reason=request.reason)
            # Update artifact status
            artifact.status = ArtifactStatus.REJECTED
        else:
            raise HTTPException(status_code=400, detail=f"Invalid decision: {request.decision}")
    except InvalidReviewTransitionError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return ReviewResponse.from_model(review)


# ============================================================
# Snapshot Endpoints
# ============================================================

@router.get("/artifacts/{artifact_id}/snapshots", response_model=list[SnapshotResponse])
async def list_snapshots(artifact_id: str) -> list[SnapshotResponse]:
    """List snapshots for an artifact."""
    chain = _snapshot_manager.get_snapshot_chain(artifact_id)
    return [SnapshotResponse.from_model(s) for s in chain]


# ============================================================
# Publishing Endpoints
# ============================================================

@router.post("/snapshots/{snapshot_id}/export", response_model=ExportResponse)
async def export_snapshot(snapshot_id: str, request: ExportRequest) -> ExportResponse:
    """Export a snapshot to specified format.

    API Layer: orchestrates export.
    Domain Layer: PublishingPipeline handles format conversion.
    """
    # Get snapshot
    snapshot = _snapshot_manager.get_snapshot(request.snapshot_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail="快照不存在")

    # Export via domain layer
    pipeline = PublishingPipeline()
    try:
        file_path = pipeline.export_snapshot(snapshot, request.format)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return ExportResponse(
        id=f"exp_{uuid.uuid4().hex[:12]}",
        snapshot_id=snapshot.id,
        format=request.format.value,
        file_path=file_path,
        status="completed",
        metadata={
            "version": snapshot.version,
            "content_hash": snapshot.content_hash,
        },
    )


# ============================================================
# Asset Endpoints
# ============================================================

@router.get("/assets", response_model=list[AssetResponse])
async def list_assets() -> list[AssetResponse]:
    """List all assets."""
    return [AssetResponse.from_model(a) for a in _asset_vault.list_assets()]


@router.get("/assets/{asset_id}", response_model=AssetResponse)
async def get_asset(asset_id: str) -> AssetResponse:
    """Get asset metadata by ID."""
    asset = _asset_vault.get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="资源不存在")
    return AssetResponse.from_model(asset)

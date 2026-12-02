# backend/app/world_model/m2_16/intervention_api.py
"""M2.16 Intervention API Router.

Bridges frontend Intervention Panel to backend NarrativeService + InterventionService.

Endpoints:
  GET  /api/m2_16/suggestions                      - List all suggestions
  POST /api/m2_16/interventions                     - Create intervention from suggestion
  POST /api/m2_16/interventions/{id}/preview        - Generate preview
  POST /api/m2_16/interventions/{id}/commit         - Commit intervention
  POST /api/m2_16/interventions/{id}/cancel         - Cancel intervention
  POST /api/m2_16/interventions/{id}/retry-preview  - Retry preview
  POST /api/m2_16/interventions/{id}/retry-commit   - Retry commit
"""
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.world_model.m2_16.narrative_service import NarrativeService
from app.world_model.m2_16.intervention.service import InterventionService
from app.world_model.m2_16.intervention.models import InterventionStatus
from app.world_model.m2_16.integration.contracts import SuggestionContract

router = APIRouter(prefix="/api/m2_16", tags=["m2_16"])

# Singleton services (in-memory, shared across requests)
_narrative_service = NarrativeService()
_intervention_service = InterventionService(snapshot_resolver=None)

# In-memory store for intervention API data (intervention_id -> dict)
_interventions: dict[str, dict] = {}


# ========== Request Models ==========

class CreateInterventionRequest(BaseModel):
    suggestionId: str
    targetBranchId: str


# ========== Response Models ==========

class SuggestionResponse(BaseModel):
    id: str
    type: str
    title: str
    description: str
    confidence: float
    relatedEntityIds: list[str]
    sourceSimulationId: str
    perspective: str | None = None
    tone: str | None = None
    createdAt: str


class InterventionResponse(BaseModel):
    id: str
    suggestionId: str
    targetBranchId: str
    status: str
    suggestion: dict
    preview: dict | None = None
    commitReceipt: dict | None = None
    error: str | None = None
    retryCount: int = 0
    createdAt: str
    updatedAt: str


class PreviewResponse(BaseModel):
    previewId: str
    interventionId: str
    changes: list[dict]
    createdAt: str


class CommitReceiptResponse(BaseModel):
    commitEventId: str
    branchId: str
    success: bool
    timestamp: str


# ========== Helper ==========

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ========== Endpoints ==========

@router.get("/suggestions")
async def list_suggestions(branchId: str | None = None):
    """List all pending suggestions."""
    try:
        all_suggestions = _narrative_service._suggestion_store.list_all()
        pending = [s for s in all_suggestions if s.get("status") == "pending"]
        return [
            {
                "id": s["id"],
                "type": s["type"],
                "title": s["title"],
                "description": s["description"],
                "confidence": s["confidence"],
                "relatedEntityIds": s.get("related_entity_ids", []),
                "sourceSimulationId": s.get("source_simulation_id", ""),
                "perspective": s.get("perspective"),
                "tone": s.get("tone"),
                "createdAt": s["created_at"],
            }
            for s in pending
        ]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/interventions")
async def create_intervention(request: CreateInterventionRequest):
    """Create an intervention from a suggestion (Accept step)."""
    try:
        sugg = _narrative_service._suggestion_store.get(request.suggestionId)
        if sugg is None:
            raise HTTPException(status_code=404, detail=f"Suggestion {request.suggestionId} not found")

        # Accept the suggestion in store
        _narrative_service._suggestion_store.accept(request.suggestionId, request.targetBranchId)

        # Create Intervention via InterventionService
        contract = SuggestionContract(
            suggestion_id=request.suggestionId,
            type=sugg["type"],
            title=sugg["title"],
            description=sugg["description"],
            confidence=sugg["confidence"],
            related_entity_ids=tuple(sugg.get("related_entity_ids", [])),
            source_simulation_id=sugg.get("source_simulation_id", ""),
            perspective=sugg.get("perspective"),
            tone=sugg.get("tone"),
        )
        intervention = _intervention_service.create(contract, request.targetBranchId)

        now = _now()
        intervention_data = {
            "id": intervention.id,
            "suggestionId": intervention.suggestion_id,
            "targetBranchId": intervention.target_branch_id,
            "status": "accepted",
            "suggestion": sugg,
            "preview": None,
            "commitReceipt": None,
            "error": None,
            "retryCount": 0,
            "createdAt": now,
            "updatedAt": now,
        }
        _interventions[intervention.id] = intervention_data

        return intervention_data
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/interventions/{intervention_id}/preview")
async def preview_intervention(intervention_id: str):
    """Generate preview for an intervention."""
    try:
        intervention_data = _interventions.get(intervention_id)
        if intervention_data is None:
            raise HTTPException(status_code=404, detail=f"Intervention {intervention_id} not found")

        intervention_data["status"] = "previewing"
        intervention_data["updatedAt"] = _now()

        try:
            # preview() returns Intervention with .preview populated
            updated = _intervention_service.preview(intervention_id)
            if updated.preview is None:
                raise ValueError("Preview generation returned no preview data")

            preview_data = {
                "previewId": updated.preview.preview_id,
                "interventionId": intervention_id,
                "changes": [
                    {
                        "op": "modify",
                        "entityType": "entity",
                        "entityId": str(c) if c else "",
                        "entityName": str(c) if c else "",
                        "before": {},
                        "after": {},
                    }
                    for c in updated.preview.changes
                ] if updated.preview.changes else [],
                "createdAt": updated.preview.created_at.isoformat(),
            }
            intervention_data["preview"] = preview_data
            intervention_data["status"] = "previewed"
            intervention_data["updatedAt"] = _now()
            return preview_data
        except Exception as e:
            intervention_data["status"] = "preview_failed"
            intervention_data["error"] = str(e)
            intervention_data["updatedAt"] = _now()
            raise HTTPException(status_code=500, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/interventions/{intervention_id}/commit")
async def commit_intervention(intervention_id: str):
    """Commit an intervention (apply to World Model)."""
    try:
        intervention_data = _interventions.get(intervention_id)
        if intervention_data is None:
            raise HTTPException(status_code=404, detail=f"Intervention {intervention_id} not found")

        intervention_data["status"] = "committing"
        intervention_data["updatedAt"] = _now()

        try:
            updated = _intervention_service.commit(intervention_id=intervention_id)
            if updated.commit_receipt is None:
                raise ValueError("Commit returned no receipt")

            receipt_data = {
                "commitEventId": updated.commit_receipt.commit_event_id,
                "branchId": updated.commit_receipt.branch_id,
                "success": updated.commit_receipt.success,
                "timestamp": updated.commit_receipt.timestamp.isoformat(),
            }
            intervention_data["commitReceipt"] = receipt_data
            intervention_data["status"] = "committed"
            intervention_data["updatedAt"] = _now()
            return receipt_data
        except Exception as e:
            intervention_data["status"] = "commit_failed"
            intervention_data["error"] = str(e)
            intervention_data["updatedAt"] = _now()
            raise HTTPException(status_code=500, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/interventions/{intervention_id}/cancel")
async def cancel_intervention(intervention_id: str):
    """Cancel an intervention."""
    try:
        intervention_data = _interventions.get(intervention_id)
        if intervention_data is None:
            raise HTTPException(status_code=404, detail=f"Intervention {intervention_id} not found")

        intervention_data["status"] = "cancelled"
        intervention_data["updatedAt"] = _now()
        return {"status": "cancelled"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/interventions/{intervention_id}/retry-preview")
async def retry_preview(intervention_id: str):
    """Retry preview generation."""
    try:
        intervention_data = _interventions.get(intervention_id)
        if intervention_data is None:
            raise HTTPException(status_code=404, detail=f"Intervention {intervention_id} not found")

        intervention_data["retryCount"] = intervention_data.get("retryCount", 0) + 1
        intervention_data["status"] = "previewing"
        intervention_data["updatedAt"] = _now()

        try:
            updated = _intervention_service.retry_preview(intervention_id)
            if updated.preview is None:
                raise ValueError("Retry preview returned no preview data")

            preview_data = {
                "previewId": updated.preview.preview_id,
                "interventionId": intervention_id,
                "changes": [
                    {
                        "op": "modify",
                        "entityType": "entity",
                        "entityId": str(c) if c else "",
                        "entityName": str(c) if c else "",
                        "before": {},
                        "after": {},
                    }
                    for c in updated.preview.changes
                ] if updated.preview.changes else [],
                "createdAt": updated.preview.created_at.isoformat(),
            }
            intervention_data["preview"] = preview_data
            intervention_data["status"] = "previewed"
            intervention_data["updatedAt"] = _now()
            return preview_data
        except Exception as e:
            intervention_data["status"] = "preview_failed"
            intervention_data["error"] = str(e)
            intervention_data["updatedAt"] = _now()
            raise HTTPException(status_code=500, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/interventions/{intervention_id}/retry-commit")
async def retry_commit(intervention_id: str):
    """Retry commit operation."""
    try:
        intervention_data = _interventions.get(intervention_id)
        if intervention_data is None:
            raise HTTPException(status_code=404, detail=f"Intervention {intervention_id} not found")

        intervention_data["retryCount"] = intervention_data.get("retryCount", 0) + 1
        intervention_data["status"] = "committing"
        intervention_data["updatedAt"] = _now()

        try:
            updated = _intervention_service.retry_commit(intervention_id)
            if updated.commit_receipt is None:
                raise ValueError("Retry commit returned no receipt")

            receipt_data = {
                "commitEventId": updated.commit_receipt.commit_event_id,
                "branchId": updated.commit_receipt.branch_id,
                "success": updated.commit_receipt.success,
                "timestamp": updated.commit_receipt.timestamp.isoformat(),
            }
            intervention_data["commitReceipt"] = receipt_data
            intervention_data["status"] = "committed"
            intervention_data["updatedAt"] = _now()
            return receipt_data
        except Exception as e:
            intervention_data["status"] = "commit_failed"
            intervention_data["error"] = str(e)
            intervention_data["updatedAt"] = _now()
            raise HTTPException(status_code=500, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
# backend/app/api/m2_17/enhancement.py
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional, Literal

router = APIRouter(prefix="/api/m2_17", tags=["M2.17 Narrative Enhancement"])


class EnhanceRequest(BaseModel):
    narrative_id: str
    analysis_types: List[Literal["emotion", "motivation", "conflict"]]
    generate_summary: bool = True
    target_character_ids: Optional[List[str]] = None


@router.post("/enhance")
async def enhance_narrative(request: EnhanceRequest):
    """Trigger narrative enhancement analysis."""
    # Phase 1: Return accepted status
    return {
        "enhancement_id": "enh_placeholder",
        "status": "accepted",
        "message": "Enhancement analysis initiated"
    }


@router.get("/enhancement/{enhancement_id}")
async def get_enhancement(enhancement_id: str):
    """Get enhancement result."""
    raise HTTPException(status_code=404, detail="增强分析记录不存在")


@router.get("/enhancement")
async def list_enhancements(
    narrative_id: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
):
    """List enhancement history."""
    return {"items": [], "total": 0, "limit": limit, "offset": offset}

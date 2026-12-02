# backend/app/api/m2_17/summary.py
from fastapi import APIRouter, HTTPException
from typing import Optional

router = APIRouter(prefix="/api/m2_17", tags=["M2.17 Summary"])


@router.get("/summary/{summary_id}")
async def get_summary(summary_id: str):
    """Get Summary Artifact."""
    raise HTTPException(status_code=404, detail="摘要不存在")


@router.post("/summary/{summary_id}/regenerate")
async def regenerate_summary(summary_id: str, reason: Optional[str] = None):
    """Regenerate Summary with new version."""
    raise HTTPException(status_code=404, detail="摘要不存在")

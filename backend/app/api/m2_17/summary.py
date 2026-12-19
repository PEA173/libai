# backend/app/api/m2_17/summary.py
"""M2.17 摘要（未实现）。见 enhancement.py 的 B-02 说明：整组 501 明示。"""
from fastapi import APIRouter, HTTPException
from typing import Optional

router = APIRouter(prefix="/api/m2_17", tags=["M2.17 Summary"])

_NOT_IMPLEMENTED = "叙事摘要功能尚未实现，当前不可用"


@router.get("/summary/{summary_id}")
async def get_summary(summary_id: str):
    """查询摘要（未实现，501 明示，不再恒 404）。"""
    raise HTTPException(status_code=501, detail=_NOT_IMPLEMENTED)


@router.post("/summary/{summary_id}/regenerate")
async def regenerate_summary(summary_id: str, reason: Optional[str] = None):
    """重新生成摘要（未实现，501 明示，不再恒 404）。"""
    raise HTTPException(status_code=501, detail=_NOT_IMPLEMENTED)

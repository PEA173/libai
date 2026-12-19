# backend/app/api/m2_17/enhancement.py
"""M2.17 叙事增强（未实现）。

功能漏修复批2（B-02）：此前 enhance 返回假 accepted + enh_placeholder，
查询恒 404、列表恒空，属于假成功存根。真实分析从未接入且无前端入口，
现整组明示 501 未实现，禁止再冒充已受理/空结果。路由保留不删，
避免旧调用方拿到 404 误判为「记录不存在」；接真实实现时再改回。
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional, Literal

router = APIRouter(prefix="/api/m2_17", tags=["M2.17 Narrative Enhancement"])

_NOT_IMPLEMENTED = "叙事增强功能尚未实现，当前不可用"


class EnhanceRequest(BaseModel):
    narrative_id: str
    analysis_types: List[Literal["emotion", "motivation", "conflict"]]
    generate_summary: bool = True
    target_character_ids: Optional[List[str]] = None


@router.post("/enhance")
async def enhance_narrative(request: EnhanceRequest):
    """触发叙事增强分析（未实现，501 明示，禁止假 accepted）。"""
    raise HTTPException(status_code=501, detail=_NOT_IMPLEMENTED)


@router.get("/enhancement/{enhancement_id}")
async def get_enhancement(enhancement_id: str):
    """查询增强结果（未实现，501 明示，不再恒 404 冒充记录不存在）。"""
    raise HTTPException(status_code=501, detail=_NOT_IMPLEMENTED)


@router.get("/enhancement")
async def list_enhancements(
    narrative_id: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
):
    """列出增强历史（未实现，501 明示，不再恒空列表冒充无数据）。"""
    raise HTTPException(status_code=501, detail=_NOT_IMPLEMENTED)

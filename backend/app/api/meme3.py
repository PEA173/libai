"""
MemeLibrary V3 - RESTful API 路由（/api/meme3/*）

覆盖：上传/分析、候选识别、证据查看、梗确认、变体、语义检索、
      作品匹配、剧情机会、应用生成、应用验证、孵化引用、使用追踪。

所有请求体使用 Pydantic 强校验（工作区规范第 3 条）。
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.meme3_service import meme3_service
from app.services.meme3_entity import (
    ContentAnalysisInput, ContentInputType, ContentNodeType,
    WorkContext, ReaderMigrationClass, AdoptionV3Method,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/meme3", tags=["梗库V3"])


# ─── 请求模型 ────────────────────────────────────────────────────────────────


class RawItem(BaseModel):
    content: str = ""
    content_type: str = "text"
    user: str = ""
    posted_at: Optional[str] = None
    parent_seq: Optional[int] = None
    visibility: Dict[str, Any] = {}

class IngestRequest(BaseModel):
    input_type: str = "text_paste"
    title: str = ""
    platform: str = ""
    raw_items: List[RawItem] = Field(default_factory=list)
    media_refs: List[str] = Field(default_factory=list)
    source_note: str = ""

class ConfirmRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None

class WorkContextRequest(BaseModel):
    work_id: str
    work_title: str = ""
    positioning: str = ""
    worldview: str = ""
    core_setting: str = ""
    characters: List[Dict[str, Any]] = Field(default_factory=list)
    relations: List[Dict[str, Any]] = Field(default_factory=list)
    reader_positioning: str = ""
    outline: str = ""
    storylines: List[str] = Field(default_factory=list)
    plot_nodes: List[Dict[str, Any]] = Field(default_factory=list)
    scenes: List[Dict[str, Any]] = Field(default_factory=list)
    current_chapter: str = ""
    current_text: str = ""

class ApplyRequest(WorkContextRequest):
    meme_id: str
    adoption_method: str = "inspiration_only"

class NeedRequest(BaseModel):
    need: str = ""

class LandRequest(BaseModel):
    work_id: str = ""
    chapter_id: str = ""
    plot_node_id: str = ""
    scene_id: str = ""
    character_id: str = ""
    text_segment: str = ""
    adopted_by: str = ""


# ─── 上传/分析 ───────────────────────────────────────────────────────────────


@router.post("/analyze", response_model=dict)
async def analyze_upload(req: IngestRequest):
    """统一入口：上传 → 候选识别。返回候选梗。"""
    cai = ContentAnalysisInput(
        input_type=ContentInputType(req.input_type if req.input_type else "text_paste"),
        title=req.title,
        platform=req.platform,
        raw_items=[it.dict() for it in req.raw_items],
        media_refs=req.media_refs,
        source_note=req.source_note,
    )
    candidate = await meme3_service.ingest(cai)
    if not candidate or candidate.get("status") == "rejected":
        return {"count": 0, "candidates": [], "note": "未识别出候选梗（可能仅普通内容）"}
    detail = await meme3_service.get_detail_for_candidate(candidate["id"])
    return {"count": 1, "candidates": [detail]}


@router.get("/candidates", response_model=dict)
async def list_candidates(status: Optional[str] = None, limit: int = 50, offset: int = 0):
    items = await meme3_service.list_candidates(status=status, limit=limit, offset=offset)
    return {"items": items, "total": len(items)}


@router.get("/candidates/{cand_id}", response_model=dict)
async def get_candidate(cand_id: str):
    detail = await meme3_service.get_detail_for_candidate(cand_id)
    if not detail:
        raise HTTPException(404, "候选不存在")
    return detail


@router.post("/candidates/{cand_id}/confirm", response_model=dict)
async def confirm_candidate(cand_id: str, req: ConfirmRequest):
    meme = await meme3_service.confirm_candidate(
        cand_id, name=req.name, description=req.description)
    if not meme:
        raise HTTPException(404, "候选不存在")
    return {"meme": meme}


# ─── 作品匹配 / 剧情机会 / 应用 ─────────────────────────────────────────────


@router.get("/memes", response_model=dict)
async def list_confirmed_memes(limit: int = 200, offset: int = 0):
    """列出可应用的正式梗（memes_v2，id 为正式 meme id，供 work-match/apply 使用）。"""
    items = await meme3_service.list_confirmed_memes(limit=limit, offset=offset)
    return {"items": items, "total": len(items)}


def _to_work_ctx(req: WorkContextRequest) -> WorkContext:
    return WorkContext(
        work_id=req.work_id, work_title=req.work_title, positioning=req.positioning,
        worldview=req.worldview, core_setting=req.core_setting,
        characters=req.characters, relations=req.relations,
        reader_positioning=req.reader_positioning, outline=req.outline,
        storylines=req.storylines, plot_nodes=req.plot_nodes, scenes=req.scenes,
        current_chapter=req.current_chapter, current_text=req.current_text,
    )


@router.post("/work-match", response_model=dict)
async def work_match(meme_id: str, req: WorkContextRequest):
    wf = await meme3_service.match_work(meme_id, _to_work_ctx(req))
    if not wf:
        raise HTTPException(404, "梗不存在")
    return {
        "meme_id": meme_id, "work_id": req.work_id,
        "work_fit_score": wf.work_fit_score, "work_fit_reasons": wf.work_fit_reasons,
        "opportunity_score": wf.opportunity_score, "opportunity_nodes": wf.opportunity_nodes,
        "fusion_score": wf.fusion_score, "fusion_reasons": wf.fusion_reasons,
        "creative_value_score": wf.creative_value_score,
        "creative_value_list": wf.creative_value_list, "risks": wf.risks,
    }


@router.post("/reader-migration", response_model=dict)
async def reader_migration(meme_id: str, req: WorkContextRequest):
    rm = await meme3_service.analyze_reader_migration(meme_id, req.work_id, _to_work_ctx(req))
    return {
        "migration_class": rm.migration_class.value,
        "migration_class_cn": rm.migration_class.cn(),
        "reader_preknowledge_required": rm.reader_preknowledge_required,
        "reader_preknowledge_owned": rm.reader_preknowledge_owned,
        "target_equivalent_object": rm.target_equivalent_object,
        "reason": rm.reason,
    }


@router.post("/apply", response_model=dict)
async def generate_apply(req: ApplyRequest):
    method = AdoptionV3Method(req.adoption_method if req.adoption_method else "inspiration_only")
    ctx = _to_work_ctx(req)
    result = await meme3_service.generate_application(req.meme_id, req.work_id, ctx, method)
    if not result:
        raise HTTPException(404, "梗不存在")
    return result


@router.post("/needs", response_model=dict)
async def needs_to_mecha(req: NeedRequest):
    """作品→梗：按创作需要检索可产出的机制。"""
    items = await meme3_service.mecha_for_need(req.need)
    return {"need": req.need, "count": len(items), "items": items}


# ─── M8 落地追踪：ApplicationPattern → OutlineNode → Chapter → Text ─────────


@router.post("/plans/{plan_id}/land", response_model=dict)
async def land_plan(plan_id: str, req: LandRequest):
    """把已生成的应用方案落地到大纲节点/章节/正文，并记录使用追踪。"""
    try:
        result = await meme3_service.land_plan(
            plan_id, work_id=req.work_id, chapter_id=req.chapter_id,
            plot_node_id=req.plot_node_id, scene_id=req.scene_id,
            character_id=req.character_id, text_segment=req.text_segment,
            adopted_by=req.adopted_by,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not result:
        raise HTTPException(404, "应用方案不存在")
    return result


@router.get("/plans/{plan_id}/landings", response_model=dict)
async def plan_landings(plan_id: str, work_id: Optional[str] = Query(None)):
    """回读某应用方案的全部落地正文片段（Text 可读取）。"""
    return await meme3_service.list_plan_landings(plan_id, work_id or "")


# ─── 数据迁移 / 遗留 ────────────────────────────────────────────────────────


@router.post("/audit-legacy", response_model=dict)
async def audit_legacy():
    result = await meme3_service.audit_legacy()
    return result


@router.get("/legacy-pending", response_model=dict)
async def legacy_pending(limit: int = 100):
    items = await meme3_service.get_legacy_pending(limit)
    return {"items": items, "total": len(items)}


@router.get("/health", response_model=dict)
async def health():
    return {"status": "ok", "service": "meme3"}
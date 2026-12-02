# backend/app/api/v13_features.py
"""
V13.0 特性 API 路由

V13.1 多维时空图谱与叙事分支冲突引擎:
  - POST /api/v13/spatiotemporal/timelines
  - GET  /api/v13/spatiotemporal/timelines/{novel_id}
  - POST /api/v13/spatiotemporal/nodes
  - GET  /api/v13/spatiotemporal/graph/{novel_id}
  - POST /api/v13/spatiotemporal/detect-conflicts/{novel_id}
  - POST /api/v13/spatiotemporal/resolve-conflict/{conflict_id}
  - POST /api/v13/spatiotemporal/auto-detect/{novel_id}

V13.2 Swarm 内阁辩论之作者旁听与干预协议:
  - POST /api/v13/roundtable/intervene
  - GET  /api/v13/roundtable/status/{debate_id}
"""

import logging
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from app.services.spatiotemporal_graph_engine import SpatiotemporalGraphEngine
from app.services.roundtable_interceptor import RoundtableInterceptor

logger = logging.getLogger("app")

router = APIRouter(prefix="/api/v13", tags=["V13.0 时空图谱与圆桌干预"])


# ============================================================
# V13.1 请求模型
# ============================================================

class CreateTimelineRequest(BaseModel):
    novel_id: int
    name: str
    branch_type: str = "original"
    parent_timeline_id: Optional[int] = None
    description: str = ""


class AddNodeRequest(BaseModel):
    novel_id: int
    timeline_id: int
    chapter_id: Optional[int] = None
    event_title: str
    event_description: str = ""
    time_label: str = ""
    spatial_location: str = ""
    character_ids: list[int] = []
    event_metadata: dict = {}


class AutoDetectRequest(BaseModel):
    chapter_text: str = ""


class ResolveConflictRequest(BaseModel):
    resolution: str = ""


# ============================================================
# V13.2 请求模型
# ============================================================

class AuthorInterveneRequest(BaseModel):
    debate_id: int
    intervention_type: str  # rule/silence/expel/inject/summon/adjourn
    target_agent: Optional[str] = None
    content: str = ""


# ============================================================
# V13.1 时空图谱路由
# ============================================================

@router.post("/spatiotemporal/timelines")
async def create_timeline(req: CreateTimelineRequest):
    """创建时间线分支"""
    import json
    result = await SpatiotemporalGraphEngine.create_timeline(
        novel_id=req.novel_id,
        name=req.name,
        branch_type=req.branch_type,
        parent_timeline_id=req.parent_timeline_id,
        description=req.description,
    )
    return result


@router.get("/spatiotemporal/timelines/{novel_id}")
async def list_timelines(novel_id: int):
    """获取小说的所有时间线分支"""
    timelines = await SpatiotemporalGraphEngine.list_timelines(novel_id)
    return {"success": True, "timelines": timelines}


@router.post("/spatiotemporal/nodes")
async def add_node(req: AddNodeRequest):
    """添加时空节点"""
    result = await SpatiotemporalGraphEngine.add_spatiotemporal_node(
        novel_id=req.novel_id,
        timeline_id=req.timeline_id,
        chapter_id=req.chapter_id,
        event_title=req.event_title,
        event_description=req.event_description,
        time_label=req.time_label,
        spatial_location=req.spatial_location,
        character_ids=json.dumps(req.character_ids, ensure_ascii=False) if req.character_ids else "[]",
        event_metadata=json.dumps(req.event_metadata, ensure_ascii=False) if req.event_metadata else "{}",
    )
    return result


@router.get("/spatiotemporal/graph/{novel_id}")
async def get_graph_data(novel_id: int):
    """获取完整时空图谱数据（供前端 4D 可视化）"""
    graph = await SpatiotemporalGraphEngine.get_graph_data(novel_id)
    return {"success": True, "graph": graph}


@router.post("/spatiotemporal/detect-conflicts/{novel_id}")
async def detect_conflicts(novel_id: int):
    """自动检测跨时间线冲突"""
    conflicts = await SpatiotemporalGraphEngine.detect_conflicts(novel_id)
    return {"success": True, "conflicts": conflicts, "count": len(conflicts)}


@router.post("/spatiotemporal/resolve-conflict/{conflict_id}")
async def resolve_conflict(conflict_id: int, req: ResolveConflictRequest):
    """标记冲突为已解决"""
    result = await SpatiotemporalGraphEngine.resolve_conflict(conflict_id, req.resolution)
    return result


@router.post("/spatiotemporal/auto-detect/{novel_id}")
async def auto_detect_rebirth_travel(novel_id: int, req: AutoDetectRequest):
    """LLM 自动检测重生/穿越情节"""
    result = await SpatiotemporalGraphEngine.auto_detect_rebirth_travel(
        novel_id, req.chapter_text
    )
    return {"success": True, "detection": result}


# ============================================================
# V13.2 作者干预协议路由
# ============================================================

@router.post("/roundtable/intervene")
async def author_intervene(req: AuthorInterveneRequest):
    """作者作为最高主审执行干预动作"""
    result = await RoundtableInterceptor.author_intervene(
        debate_id=req.debate_id,
        intervention_type=req.intervention_type,
        target_agent=req.target_agent,
        content=req.content,
    )
    return result


@router.get("/roundtable/status/{debate_id}")
async def get_debate_status(debate_id: int):
    """获取辩论完整状态（含 Agent 状态、干预历史、消息列表）"""
    result = await RoundtableInterceptor.get_debate_status(debate_id)
    return result

"""
API 路由 - Phase 2 长线记忆系统 + Phase 3 人类思维模拟引擎
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import List, Optional, Dict

from app.services.thread_tracker import ThreadTracker, ThreadStatus, ThreadType
from app.services.foreshadowing import ForeshadowingDetector
from app.services.creative_engine import (
    tension_analyzer, foreshadow_planner,
    cross_chapter_awakener, subversion_controller,
)

router = APIRouter(tags=["长线记忆与创作引擎"])

# 内存存储（生产环境应使用数据库）
_novel_trackers: Dict[str, ThreadTracker] = {}


# ========== 请求/响应模型 ==========

class ThreadCreateRequest(BaseModel):
    """创建线索请求"""
    novel_id: str
    name: str
    thread_type: str = Field(..., description="item/character/conflict/worldview/relationship")
    chapter: int
    evidence: str = ""
    description: str = ""
    keywords: Optional[List[str]] = None


class ThreadUpdateRequest(BaseModel):
    """更新线索请求"""
    thread_id: str
    chapter: int
    event: str
    new_status: Optional[str] = None
    evidence: str = ""
    importance: float = 0.5


class ThreadCompleteRequest(BaseModel):
    """完成线索请求"""
    thread_id: str
    chapter: int
    event: str = ""
    evidence: str = ""


class CrossChapterCheckRequest(BaseModel):
    """跨章节唤醒检查请求"""
    novel_id: str
    current_chapter: int
    current_text: str


class ForeshadowPlanRequest(BaseModel):
    """埋线规划请求"""
    novel_id: str
    current_chapter: int
    total_chapters: int


class TensionAnalyzeRequest(BaseModel):
    """张力分析请求"""
    chapter_data: List[Dict] = Field(..., description="[{chapter, content, tropes}]")


class SubversionRequest(BaseModel):
    """反套路请求"""
    trope_name: str
    strategy: str = Field(..., description="classic/subversion/mashup")
    context: str = ""
    second_trope: Optional[str] = None


# ========== Phase 2: 线索追踪 API ==========

@router.get("/threads/{novel_id}")
async def get_threads(novel_id: str, status: Optional[str] = None):
    """获取小说的所有线索"""
    tracker = _novel_trackers.get(novel_id)
    if not tracker:
        return {"novel_id": novel_id, "threads": [], "statistics": {}}

    threads = list(tracker.threads.values())
    if status:
        threads = [t for t in threads if t.status == status]

    return {
        "novel_id": novel_id,
        "threads": [t.to_dict() for t in threads],
        "statistics": tracker.get_statistics(),
    }


@router.post("/threads/create")
async def create_thread(req: ThreadCreateRequest):
    """创建新线索"""
    tracker = _get_or_create_tracker(req.novel_id)

    thread = tracker.introduce_thread(
        name=req.name,
        thread_type=req.thread_type,
        chapter=req.chapter,
        evidence=req.evidence,
        description=req.description,
        keywords=req.keywords,
    )

    return {"status": "created", "thread": thread.to_dict()}


@router.post("/threads/update")
async def update_thread(req: ThreadUpdateRequest):
    """更新线索状态"""
    # 查找线索所属的 tracker
    tracker = _find_tracker_by_thread(req.thread_id)
    if not tracker:
        raise HTTPException(status_code=404, detail="线索不存在")

    new_status = ThreadStatus(req.new_status) if req.new_status else None
    thread = tracker.update_thread(
        thread_id=req.thread_id,
        chapter=req.chapter,
        event=req.event,
        new_status=new_status,
        evidence=req.evidence,
        importance=req.importance,
    )

    if not thread:
        raise HTTPException(status_code=404, detail="线索更新失败")

    return {"status": "updated", "thread": thread.to_dict()}


@router.post("/threads/complete")
async def complete_thread(req: ThreadCompleteRequest):
    """完成线索闭环"""
    tracker = _find_tracker_by_thread(req.thread_id)
    if not tracker:
        raise HTTPException(status_code=404, detail="线索不存在")

    thread = tracker.complete_thread(
        thread_id=req.thread_id,
        chapter=req.chapter,
        event=req.event,
        evidence=req.evidence,
    )

    return {"status": "completed", "thread": thread.to_dict()}


@router.get("/threads/{novel_id}/map")
async def get_thread_map(novel_id: str):
    """获取伏笔地图数据（可视化）"""
    tracker = _novel_trackers.get(novel_id)
    if not tracker:
        return {"novel_id": novel_id, "map": []}

    return {
        "novel_id": novel_id,
        "map": tracker.get_thread_map(),
        "statistics": tracker.get_statistics(),
    }


@router.get("/threads/{novel_id}/recoverable")
async def get_recoverable_threads(
    novel_id: str,
    current_chapter: int,
    min_span: int = 5,
):
    """获取可回收的线索"""
    tracker = _novel_trackers.get(novel_id)
    if not tracker:
        return {"novel_id": novel_id, "recoverable": []}

    threads = tracker.get_recoverable_threads(current_chapter, min_span)
    return {
        "novel_id": novel_id,
        "current_chapter": current_chapter,
        "recoverable": [t.to_dict() for t in threads],
        "count": len(threads),
    }


# ========== Phase 2: 跨章节唤醒 API ==========

@router.post("/threads/cross-chapter-check")
async def cross_chapter_check(req: CrossChapterCheckRequest):
    """
    跨章节唤醒检查

    检查当前场景可回收的伏笔，生成人类化的回收建议
    """
    tracker = _novel_trackers.get(req.novel_id)
    if not tracker:
        return {
            "novel_id": req.novel_id,
            "current_chapter": req.current_chapter,
            "suggestions": [],
            "message": "该小说尚未建立线索追踪"
        }

    suggestions = cross_chapter_awakener.check_recyclable_threads(
        current_chapter=req.current_chapter,
        current_text=req.current_text,
        tracker=tracker,
    )

    return {
        "novel_id": req.novel_id,
        "current_chapter": req.current_chapter,
        "suggestions": suggestions,
        "count": len(suggestions),
    }


# ========== Phase 2: 主动埋线规划 API ==========

@router.post("/creative/foreshadow-plan")
async def generate_foreshadow_plan(req: ForeshadowPlanRequest):
    """
    生成主动埋线规划

    基于当前进度和已有线索，推荐伏笔的埋设时机和方式
    """
    tracker = _novel_trackers.get(req.novel_id)
    existing_threads = []
    tension_curve = None

    if tracker:
        existing_threads = [t.to_dict() for t in tracker.threads.values()]
        tension_curve = None  # 可从分析结果中获取

    plans = foreshadow_planner.plan_foreshadowing(
        current_chapter=req.current_chapter,
        total_chapters=req.total_chapters,
        existing_threads=existing_threads,
        tension_curve=tension_curve,
    )

    return {
        "novel_id": req.novel_id,
        "current_chapter": req.current_chapter,
        "total_chapters": req.total_chapters,
        "plans": [vars(p) for p in plans],
        "count": len(plans),
    }


# ========== Phase 2: 张力曲线 API ==========

@router.post("/creative/tension-curve")
async def generate_tension_curve(req: TensionAnalyzeRequest):
    """
    生成张力曲线

    基于章节内容和分析结果，生成整本小说的张力变化曲线
    """
    curve = tension_analyzer.generate_tension_curve(req.chapter_data)

    # 计算统计信息
    if curve:
        tensions = [p["tension"] for p in curve]
        stats = {
            "avg_tension": round(sum(tensions) / len(tensions), 1),
            "max_tension": max(tensions),
            "min_tension": min(tensions),
            "climax_chapters": [p["chapter"] for p in curve if p["tension"] >= 90],
        }
    else:
        stats = {}

    return {
        "curve": curve,
        "statistics": stats,
        "total_chapters": len(curve),
    }


@router.post("/creative/tension-eval")
async def quick_tension_eval(text: str):
    """快速评估文本张力"""
    from app.services.recognizer import default_recognizer

    tropes = default_recognizer.detect(text)
    point = tension_analyzer.analyze_chapter_tension(text, tropes)

    def tension_to_level(tension: float) -> str:
        if tension >= 90:
            return "climax"
        elif tension >= 67:
            return "high"
        elif tension >= 34:
            return "medium"
        else:
            return "low"

    return {
        "tension": point.tension,
        "level": tension_to_level(point.tension),
        "dominant_function": point.dominant_function,
        "trope_count": point.trope_count,
    }


# ========== Phase 3: 反套路控制器 API ==========

@router.post("/creative/subversion")
async def apply_subversion(req: SubversionRequest):
    """
    应用反套路策略

    三种策略:
    - classic: 经典重现（严格执行公式）
    - subversion: 反套路颠覆（篡改最后一环）
    - mashup: 梗融合（混合两个梗）
    """
    result = subversion_controller.apply_strategy(
        trope_name=req.trope_name,
        strategy=req.strategy,
        context=req.context,
        second_trope=req.second_trope,
    )

    return result


# ========== 辅助函数 ==========

def _get_or_create_tracker(novel_id: str) -> ThreadTracker:
    """获取或创建线索追踪器"""
    if novel_id not in _novel_trackers:
        _novel_trackers[novel_id] = ThreadTracker(novel_id=novel_id)
    return _novel_trackers[novel_id]


def _find_tracker_by_thread(thread_id: str) -> Optional[ThreadTracker]:
    """通过线索ID查找所属的追踪器"""
    for tracker in _novel_trackers.values():
        if thread_id in tracker.threads:
            return tracker
    return None

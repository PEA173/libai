# backend/app/services/m2_18/api/routes.py
"""
M2.18 T13 - API Routes

实现 M2.18 FastAPI 路由：
1. POST /api/v1/m2-18/novels/{novel_id}/analyze — 触发分析
2. GET /api/v1/m2-18/novels/{novel_id}/results/{task_id} — 获取结果
3. GET /api/v1/m2-18/novels/{novel_id}/cache/stats — 缓存统计
4. DELETE /api/v1/m2-18/novels/{novel_id}/cache — 清除缓存
5. WebSocket /api/v1/m2-18/novels/{novel_id}/ws — 实时进度

设计参考: docs/m2_18_llm_intelligence_layer_design.md Section 11.1
"""
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status

from app.services.m2_18.api.models import (
    AnalysisRequest,
    AnalysisResponse,
    CacheStatsResponse,
    ClearCacheResponse,
    TaskStatusResponse,
)
from app.services.m2_18.api.websocket import IntelligenceProgressManager
from app.services.m2_18.orchestrator.tasks import analyze_with_llm
from app.llm.cache.llm_cache import LLMCache

logger = logging.getLogger(__name__)

# 创建路由器
router = APIRouter(prefix="/api/v1/m2-18", tags=["M2.18 Intelligence"])

# 全局 WebSocket 连接管理器
_ws_manager = IntelligenceProgressManager()


def _get_cache_db_path(novel_id: str):
    """
    获取指定小说的缓存数据库路径

    Args:
        novel_id: 小说 ID

    Returns:
        Path: 缓存数据库文件路径
    """
    from pathlib import Path
    cache_dir = Path("./vaults") / novel_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / "m2_18_cache.db"


# ========== POST /analyze ==========

@router.post(
    "/novels/{novel_id}/analyze",
    response_model=AnalysisResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="触发 LLM 分析",
    description="异步提交 LLM 分析任务，返回任务 ID，通过 WebSocket 获取进度",
)
async def trigger_analysis(
    novel_id: str,
    request: AnalysisRequest,
) -> AnalysisResponse:
    """
    触发 LLM 分析（异步）

    返回任务 ID，通过 WebSocket 获取实时进度。

    Args:
        novel_id: 小说 ID
        request: 分析请求参数

    Returns:
        AnalysisResponse: 包含 task_id 和 status 的响应
    """
    try:
        # 构建 Celery 任务的上下文字典
        # 注意：这里构建简化的上下文，实际部署时从上游服务获取完整上下文
        context_dict = {
            "novel_id": novel_id,
            "analyzer_type": request.analyzer_type,
            "target_characters": request.target_characters,
            "analysis_focus": request.focus.value,
            "depth": request.depth.value,
            "prompt_version": request.prompt_version,
            "use_llm": request.use_llm,
            # 占位符：实际部署时通过 ContextBuilder 构建完整上下文
            "world_snapshot": {
                "characters": {},
                "locations": {},
                "events": [],
            },
            "narrative_context": {
                "recent_events": [],
                "active_arcs": [],
                "tension_level": 0.5,
            },
            "enhancement_result": {
                "emotion_scores": {},
                "motivation_chains": [],
                "conflict_predictions": [],
            },
        }

        # 提交 Celery 任务
        task = analyze_with_llm.delay(
            novel_id=novel_id,
            analyzer_type=request.analyzer_type,
            context_dict=context_dict,
            prompt_version=request.prompt_version,
        )

        logger.info(
            f"Analysis task queued: novel_id={novel_id}, "
            f"analyzer_type={request.analyzer_type}, task_id={task.id}"
        )

        return AnalysisResponse(
            task_id=task.id,
            status="queued",
            estimated_time_ms=5000,  # 默认预估 5 秒
        )

    except Exception as exc:
        logger.error(f"Failed to queue analysis task: {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"提交分析任务失败: {str(exc)}",
        )


# ========== GET /results/{task_id} ==========

@router.get(
    "/novels/{novel_id}/results/{task_id}",
    response_model=TaskStatusResponse,
    summary="获取分析结果",
    description="根据任务 ID 查询分析任务的状态和结果",
)
async def get_result(
    novel_id: str,
    task_id: str,
) -> TaskStatusResponse:
    """
    获取分析结果

    根据任务 ID 查询 Celery 任务的当前状态。
    如果任务完成，返回结果数据；否则返回当前状态。

    Args:
        novel_id: 小说 ID
        task_id: Celery 任务 ID

    Returns:
        TaskStatusResponse: 任务状态和结果
    """
    try:
        from celery.result import AsyncResult

        result = AsyncResult(task_id)

        if result.ready():
            # 任务已完成
            task_result = result.get()
            return TaskStatusResponse(
                task_id=task_id,
                status=result.status,
                result=task_result,
            )
        else:
            # 任务未完成
            return TaskStatusResponse(
                task_id=task_id,
                status=result.status,
                result=None,
            )

    except Exception as exc:
        logger.error(f"Failed to get task result: {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取任务结果失败: {str(exc)}",
        )


# ========== GET /cache/stats ==========

@router.get(
    "/novels/{novel_id}/cache/stats",
    response_model=CacheStatsResponse,
    summary="获取缓存统计",
    description="获取指定小说的 LLM 缓存统计数据",
)
async def cache_stats(
    novel_id: str,
) -> CacheStatsResponse:
    """
    获取缓存统计

    返回指定小说的 LLM 缓存统计数据，包括条目数、命中率和大小。

    Args:
        novel_id: 小说 ID

    Returns:
        CacheStatsResponse: 缓存统计数据
    """
    try:
        from pathlib import Path

        db_path = _get_cache_db_path(novel_id)
        cache = LLMCache(db_path)

        # 初始化数据库（如果不存在）
        await cache._init_db()

        # 获取缓存统计
        stats = await cache.get_stats()

        await cache.close()

        return CacheStatsResponse(
            total_entries=stats.get("total_entries", 0),
            hit_rate=stats.get("hit_rate", 0.0),
            size_bytes=stats.get("size_bytes", 0),
        )

    except Exception as exc:
        logger.error(f"Failed to get cache stats: {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取缓存统计失败: {str(exc)}",
        )


# ========== DELETE /cache ==========

@router.delete(
    "/novels/{novel_id}/cache",
    response_model=ClearCacheResponse,
    summary="清除缓存",
    description="清除指定小说的 LLM 缓存",
)
async def clear_cache(
    novel_id: str,
) -> ClearCacheResponse:
    """
    清除缓存

    清除指定小说的 LLM 缓存，释放存储空间。

    Args:
        novel_id: 小说 ID

    Returns:
        ClearCacheResponse: 操作结果
    """
    try:
        from pathlib import Path

        db_path = _get_cache_db_path(novel_id)
        cache = LLMCache(db_path)

        # 初始化数据库（如果不存在）
        await cache._init_db()

        # 清除缓存
        await cache.clear()

        await cache.close()

        logger.info(f"Cache cleared for novel: {novel_id}")

        return ClearCacheResponse(
            status="cleared",
            novel_id=novel_id,
        )

    except Exception as exc:
        logger.error(f"Failed to clear cache: {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"清除缓存失败: {str(exc)}",
        )


# ========== WebSocket /ws ==========

@router.websocket("/novels/{novel_id}/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    novel_id: str,
):
    """
    WebSocket 实时进度

    建立 WebSocket 连接，实时推送分析进度消息。

    消息格式（下行）：
    - {"type": "m2_18_progress", "novel_id": "...", "progress": 0-100, "message": "...", "timestamp": ...}

    Args:
        websocket: WebSocket 连接对象
        novel_id: 小说 ID
    """
    await _ws_manager.connect(novel_id, websocket)

    try:
        # 保持连接并处理客户端消息（心跳等）
        while True:
            data = await websocket.receive_text()

            # 处理心跳
            if data == "ping":
                await websocket.send_json({
                    "type": "pong",
                    "timestamp": __import__("time").time(),
                })
    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected for novel: {novel_id}")
    except Exception as exc:
        logger.warning(f"WebSocket error for novel {novel_id}: {exc}")
    finally:
        _ws_manager.disconnect(novel_id)

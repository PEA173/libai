"""
M2.10 Event Causality Graph API
暴露 event_causality.py 的 DAG 遍历能力为 REST API 端点。

端点：
- GET  /api/m2_10/{novel_id}/causal-chain     — 获取实体/关系的因果链
- GET  /api/m2_10/{novel_id}/event/{event_id}/traverse — DAG 遍历
- GET  /api/m2_10/{novel_id}/event/{event_id}/descendants — 获取后代事件
- POST /api/m2_10/{novel_id}/event/{event_id}/validate — 验证图完整性
- GET  /api/m2_10/{novel_id}/cache-stats — 缓存统计
"""

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.world_model.event_causality import (
    set_novel_id,
    traverse,
    get_causal_chain,
    get_descendants,
    validate_graph_integrity,
    get_cache_stats,
    invalidate_traversal_cache,
    TraversalMode,
    DomainType,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/m2_10", tags=["m2_10"])


@router.get("/{novel_id}/causal-chain")
async def api_get_causal_chain(
    novel_id: str,
    domain_type: str = Query(..., description="domain type: entity 或 relationship"),
    object_id: str = Query(..., description="entity_id 或 relationship_id"),
    branch_id: str = Query("main", description="分支 ID"),
    max_depth: int = Query(10, ge=1, le=50),
):
    """获取实体或关系的因果链（版本感知投影）"""
    set_novel_id(novel_id)
    try:
        dt = DomainType.ENTITY if domain_type == "entity" else DomainType.RELATIONSHIP
        result = get_causal_chain(dt, object_id, branch_id, max_depth=max_depth)
        return {
            "code": 0,
            "message": "success",
            "data": {
                "version": result.version,
                "trigger_event": result.trigger_event,
                "event_path": result.event_path,
                "depth": result.depth,
                "truncated": result.truncated,
                "branch_id": result.branch_id,
                "root_event_id": result.root_event_id,
            },
        }
    except Exception as e:
        logger.error(f"[M2.10] get_causal_chain failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{novel_id}/event/{event_id}/traverse")
async def api_traverse(
    novel_id: str,
    event_id: str,
    mode: str = Query("descendants", description="遍历模式: parent, children, root, path, ancestors, descendants"),
    max_depth: int = Query(10, ge=1, le=50),
    branch_id: str = Query("main"),
):
    """DAG 图遍历——向上/向下/寻根/寻路径"""
    mode_map = {
        "parent": TraversalMode.PARENT,
        "children": TraversalMode.CHILDREN,
        "root": TraversalMode.ROOT,
        "path": TraversalMode.PATH,
        "ancestors": TraversalMode.ANCESTORS,
        "descendants": TraversalMode.DESCENDANTS,
    }
    if mode not in mode_map:
        raise HTTPException(status_code=400, detail=f"Invalid mode: {mode}. Valid: {list(mode_map.keys())}")

    set_novel_id(novel_id)
    try:
        result = traverse(event_id, mode_map[mode], max_depth=max_depth)
        return {
            "code": 0,
            "message": "success",
            "data": {
                "event_id": result.event_id,
                "mode": result.mode.value,
                "events": result.events,
                "depth_reached": result.depth_reached,
                "truncated": result.truncated,
            },
        }
    except Exception as e:
        logger.error(f"[M2.10] traverse failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{novel_id}/event/{event_id}/descendants")
async def api_get_descendants(
    novel_id: str,
    event_id: str,
    branch_id: str = Query("main"),
    max_depth: int = Query(10, ge=1, le=50),
):
    """获取事件的所有后代事件（前向 BFS）"""
    set_novel_id(novel_id)
    try:
        result = get_descendants(event_id, branch_id, max_depth=max_depth)
        return {
            "code": 0,
            "message": "success",
            "data": {
                "event_id": result.event_id,
                "descendant_ids": result.descendant_ids,
                "depth_reached": result.depth_reached,
                "truncated": result.truncated,
            },
        }
    except Exception as e:
        logger.error(f"[M2.10] get_descendants failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{novel_id}/event/{event_id}/validate")
async def api_validate_graph(
    novel_id: str,
    event_id: str,
    parent_event_id: Optional[str] = Query(None),
):
    """验证因果图完整性——检测环、孤儿、自引用"""
    set_novel_id(novel_id)
    try:
        result = validate_graph_integrity(event_id, parent_event_id)
        return {
            "code": 0,
            "message": "success",
            "data": {
                "is_valid": result.is_valid,
                "error_code": result.error_code.value if result.error_code else None,
                "path": result.path,
                "message": result.message,
            },
        }
    except Exception as e:
        logger.error(f"[M2.10] validate_graph_integrity failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{novel_id}/event/{event_id}/invalidate-cache")
async def api_invalidate_cache(
    novel_id: str,
    event_id: str,
):
    """使指定事件及所有后代的遍历缓存失效"""
    set_novel_id(novel_id)
    try:
        invalidate_traversal_cache(event_id)
        return {"code": 0, "message": "success", "data": {"invalidated": event_id}}
    except Exception as e:
        logger.error(f"[M2.10] invalidate_cache failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{novel_id}/cache-stats")
async def api_cache_stats(novel_id: str):
    """获取遍历缓存统计信息"""
    set_novel_id(novel_id)
    try:
        stats = get_cache_stats()
        return {
            "code": 0,
            "message": "success",
            "data": {
                "hits": stats.hits,
                "misses": stats.misses,
                "evictions": stats.evictions,
            },
        }
    except Exception as e:
        logger.error(f"[M2.10] cache_stats failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))
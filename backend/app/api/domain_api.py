# backend/app/api/domain_api.py
"""统一领域化 API（融合架构五：/api/characters、/api/relationships、/api/factions、
/api/events、/api/timeline、/api/foreshadowings、/api/memos）。

设计原则：
- 薄路由层：只做「HTTP 端点 + 响应组装」，数据逻辑复用既有服务
  （world_engine / knowledge_engine / app.db 统一 schema），禁止第二套实现
- 统一数据源：人物/关系/势力/事件/时间线/伏笔/备忘录全部来自 app.db 与
  world_model.db（唯一权威），旧 /api/creative/* 路由保留为兼容别名
- 响应统一 {code, message, data} 结构；错误经 to_chinese_error 中文化
"""

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from app.core.database import get_standalone_db
from app.core.zh_error_translator import to_chinese_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["domain"])


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


async def _fetch_rows(sql: str, params: tuple, fields: List[str]) -> List[Dict[str, Any]]:
    """执行查询并转为 dict 列表（防御：空结果返回 []）。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(sql, params)
        rows = await cursor.fetchall()
        return [dict(zip(fields, row)) for row in rows]
    finally:
        await db.close()


# ============================================================
# 人物 /api/characters
# ============================================================

@router.get("/characters")
async def api_list_characters(
    novel_id: str = Query(..., description="小说 ID"),
    keyword: str = Query("", description="按名称/别名模糊搜索"),
):
    """人物列表（统一入口，数据源 characters 表 + entity_dictionary 别名）。"""
    try:
        sql = (
            "SELECT c.id, c.name, c.alias, c.description, c.personality, c.background, "
            "c.cognitive_state, c.stress_state, c.avatar, c.created_at, c.updated_at "
            "FROM characters c WHERE c.novel_id = ?"
        )
        params: tuple = (novel_id,)
        if keyword:
            # Also search entity_dictionary for canonical name matches
            sql += """ AND (c.name LIKE ? OR c.alias LIKE ? 
                OR c.name IN (SELECT canonical_name FROM entity_dictionary WHERE novel_id=? AND (name LIKE ? OR canonical_name LIKE ?))
                OR c.name IN (SELECT name FROM entity_dictionary WHERE novel_id=? AND canonical_name IN (SELECT canonical_name FROM entity_dictionary WHERE novel_id=? AND (name LIKE ? OR canonical_name LIKE ?)))
                )"""
            params = params + (
                f"%{keyword}%", f"%{keyword}%",
                novel_id, f"%{keyword}%", f"%{keyword}%",
                novel_id, novel_id, f"%{keyword}%", f"%{keyword}%",
            )
        sql += " ORDER BY c.id ASC"
        rows = await _fetch_rows(
            sql, params,
            ["id", "name", "alias", "description", "personality", "background",
             "cognitive_state", "stress_state", "avatar", "created_at", "updated_at"],
        )
        return _ok(rows)
    except Exception as e:
        logger.error(f"[domain] list_characters failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


@router.get("/characters/{character_id}")
async def api_get_character(novel_id: str = Query(...), character_id: int = 0):
    """人物详情。"""
    try:
        rows = await _fetch_rows(
            "SELECT id, name, alias, description, personality, background, "
            "cognitive_state, stress_state, avatar, created_at, updated_at "
            "FROM characters WHERE id = ? AND novel_id = ?",
            (character_id, novel_id),
            ["id", "name", "alias", "description", "personality", "background",
             "cognitive_state", "stress_state", "avatar", "created_at", "updated_at"],
        )
        if not rows:
            raise HTTPException(status_code=404, detail="人物不存在")
        return _ok(rows[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[domain] get_character failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


# ============================================================
# 关系 /api/relationships
# ============================================================

@router.get("/relationships")
async def api_list_relationships(
    novel_id: str = Query(..., description="小说 ID"),
    relation_type: str = Query("", description="关系类型过滤"),
):
    """人物关系列表（数据源 character_relationships 表）。"""
    try:
        sql = (
            "SELECT id, source_character_id, target_character_id, relation_type, "
            "affinity_score, description, created_at "
            "FROM character_relationships WHERE novel_id = ?"
        )
        params: tuple = (novel_id,)
        if relation_type:
            sql += " AND relation_type = ?"
            params = params + (relation_type,)
        sql += " ORDER BY id ASC"
        rows = await _fetch_rows(
            sql, params,
            ["id", "source_character_id", "target_character_id", "relation_type",
             "affinity_score", "description", "created_at"],
        )
        return _ok(rows)
    except Exception as e:
        logger.error(f"[domain] list_relationships failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


# ============================================================
# 势力 /api/factions
# ============================================================

@router.get("/factions")
async def api_list_factions(
    novel_id: str = Query(..., description="小说 ID"),
):
    """势力列表（数据源 world_entities.entity_type='faction'，统一世界观体系）。"""
    try:
        rows = await _fetch_rows(
            "SELECT id, name, canonical_name, aliases, summary, importance, "
            "source_chapters, properties FROM world_entities "
            "WHERE novel_id = ? AND entity_type = 'faction' AND entity_status = 'active' "
            "ORDER BY importance DESC, id ASC",
            (str(novel_id),),
            ["id", "name", "canonical_name", "aliases", "summary", "importance",
             "source_chapters", "properties"],
        )
        return _ok(rows)
    except Exception as e:
        logger.error(f"[domain] list_factions failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


# ============================================================
# 事件 /api/events（统一事件契约四：world_model.db events 权威 + app.db 时间线视图）
# ============================================================

@router.get("/events")
async def api_list_events(
    novel_id: str = Query(..., description="小说 ID"),
    branch_id: str = Query("main", description="分支 ID"),
    limit: int = Query(100, ge=1, le=500),
):
    """事件列表（world_model.db events，断点1 修复后的唯一事件源）。"""
    try:
        from app.world_model.event_repository import get_events

        events = get_events(novel_id, branch_id=branch_id, limit=limit)
        data = [
            {
                "event_id": ev.id,
                "event_type": ev.event_type,
                "occurred_at": ev.occurred_at,
                "description": ev.description,
                "branch_id": ev.branch_id,
                "parent_event_id": ev.parent_event_id,
                "event_sequence": ev.event_sequence,
            }
            for ev in (events or [])
        ]
        return _ok(data)
    except Exception as e:
        logger.error(f"[domain] list_events failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


# ============================================================
# 时间线 /api/timeline
# ============================================================

@router.get("/timeline")
async def api_list_timeline(
    novel_id: str = Query(..., description="小说 ID"),
    limit: int = Query(200, ge=1, le=1000),
):
    """时间线事件列表（app.db timeline_events 视图）。"""
    try:
        rows = await _fetch_rows(
            "SELECT id, novel_id, title, description, time_label, chapter, event_type, "
            "sort_order, created_at FROM timeline_events WHERE novel_id = ? "
            "ORDER BY sort_order, id ASC LIMIT ?",
            (novel_id, limit),
            ["id", "novel_id", "title", "description", "time_label", "chapter",
             "event_type", "sort_order", "created_at"],
        )
        return _ok(rows)
    except Exception as e:
        logger.error(f"[domain] list_timeline failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


# ============================================================
# 伏笔 /api/foreshadowings
# ============================================================

@router.get("/foreshadowings")
async def api_list_foreshadowings(
    novel_id: str = Query(..., description="小说 ID"),
    status: str = Query("", description="状态过滤：open/closed"),
):
    """伏笔列表（数据源 foreshadowings 表）。"""
    try:
        sql = "SELECT * FROM foreshadowings WHERE novel_id = ?"
        params: tuple = (novel_id,)
        if status:
            sql += " AND status = ?"
            params = params + (status,)
        sql += " ORDER BY id ASC"
        db = await get_standalone_db()
        try:
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            columns = [d[0] for d in cursor.description]
        finally:
            await db.close()
        return _ok([dict(zip(columns, row)) for row in rows])
    except Exception as e:
        logger.error(f"[domain] list_foreshadowings failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))


# ============================================================
# 备忘录 /api/memos
# ============================================================

@router.get("/memos")
async def api_list_memos(
    novel_id: str = Query(..., description="小说 ID"),
    tag: str = Query("", description="标签过滤"),
):
    """备忘录列表（数据源 memos 表）。"""
    try:
        sql = "SELECT * FROM memos WHERE novel_id = ?"
        params: tuple = (novel_id,)
        if tag:
            sql += " AND tags LIKE ?"
            params = params + (f"%{tag}%",)
        sql += " ORDER BY id ASC"
        db = await get_standalone_db()
        try:
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            columns = [d[0] for d in cursor.description]
        finally:
            await db.close()
        return _ok([dict(zip(columns, row)) for row in rows])
    except Exception as e:
        logger.error(f"[domain] list_memos failed: {e}")
        raise HTTPException(status_code=500, detail=to_chinese_error(str(e)))

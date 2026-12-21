"""
M2.10 Event Causality Graph API
暴露 event_causality.py 的 DAG 遍历能力为 REST API 端点。

端点：
- GET  /api/m2_10/{novel_id}/events — 列出世界模型事件（因果视图选事件用）
- GET  /api/m2_10/{novel_id}/event/{event_id}/causal-view — 前因链+当前+后果聚合
- GET  /api/m2_10/{novel_id}/causal-chain     — 获取实体/关系的因果链
- GET  /api/m2_10/{novel_id}/event/{event_id}/traverse — DAG 遍历
- GET  /api/m2_10/{novel_id}/event/{event_id}/descendants — 获取后代事件
- POST /api/m2_10/{novel_id}/event/{event_id}/validate — 验证图完整性

2026-12-20 m2 处置批 B：砍 cache-stats / invalidate-cache 两端点
（对用户无意义的内存缓存运维面）；补 events 列表与 causal-view 聚合，
供时间线抽屉「因果链」视图查事件前因后果真数据。
数据真源（批1打通）：app.db timeline_events，与时间线弹窗/AI 助手同一份；
caused_by（前因标题或事件 id）挂因果边。per-novel world_model.db 旧 events
非孵化种子行首次读取时迁入真源（标记防重复/防复活），种子行已在
world_settings/outlines 里，不重复进时间线。
"""

import logging
import sqlite3
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.world_model.event_causality import (
    set_novel_id,
    traverse,
    get_causal_chain,
    get_descendants,
    validate_graph_integrity,
    TraversalMode,
    DomainType,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/m2_10", tags=["m2_10"])

_EVENT_COLUMNS = (
    "id, novel_id, branch_id, event_type, occurred_at, story_position, "
    "description, parent_event_id, status, created_at"
)


def _db_path(novel_id: str) -> str:
    from app.world_model.init_db import ensure_world_model_db

    return str(ensure_world_model_db(novel_id))


def _fetch_event(novel_id: str, event_id: str) -> dict | None:
    conn = sqlite3.connect(_db_path(novel_id))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            f"SELECT {_EVENT_COLUMNS} FROM events WHERE id = ?", (event_id,)
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None



# ── 批1打通：因果链读事件真源 timeline_events ──────────────────────────

def _truth_conn() -> sqlite3.Connection:
    from app.core.paths import DATABASE_PATH, assert_not_production_db

    assert_not_production_db(DATABASE_PATH)
    conn = sqlite3.connect(str(DATABASE_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_truth_columns(conn: sqlite3.Connection) -> None:
    changed = False
    cols = {r[1] for r in conn.execute("PRAGMA table_info(timeline_events)")}
    if not cols:
        # 新库/测试库还没有真源表：建最小表，空书返回空列表而不是 500
        conn.execute(
            "CREATE TABLE IF NOT EXISTS timeline_events ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL, "
            "title TEXT NOT NULL, description TEXT DEFAULT '', "
            "time_label TEXT DEFAULT '', chapter TEXT DEFAULT '', "
            "event_type TEXT DEFAULT 'plot', sort_order INTEGER DEFAULT 0, "
            "importance TEXT DEFAULT 'normal', status TEXT DEFAULT 'active', "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(timeline_events)")}
        changed = True
    for col, defn in [
        ("era", "TEXT DEFAULT ''"),
        ("linked_entities", "TEXT DEFAULT '[]'"),
        ("is_turning_point", "BOOLEAN DEFAULT 0"),
        ("auto_extracted", "BOOLEAN DEFAULT 0"),
        ("source", "TEXT DEFAULT ''"),
        ("caused_by", "TEXT DEFAULT ''"),
    ]:
        if cols and col not in cols:
            conn.execute(f"ALTER TABLE timeline_events ADD COLUMN {col} {defn}")
            changed = True
    # 只读路径不无条件 commit：并行写库时 commit 抢写锁会把因果链读挂住
    has_marker = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='world_unify_markers'"
    ).fetchone()
    if not has_marker:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS world_unify_markers "
            "(marker_key TEXT PRIMARY KEY, truth_id INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        changed = True
    if changed:
        conn.commit()


def _import_legacy_vault_events(novel_id: str) -> None:
    """world_model.db 旧 events 非种子行迁入真源（幂等，标记防复活）。"""
    try:
        from app.core.paths import get_world_model_db_path

        vault_path = get_world_model_db_path(str(novel_id))
        if not vault_path.exists():
            return
        vconn = sqlite3.connect(f"file:{vault_path}?mode=ro", uri=True)
        vconn.row_factory = sqlite3.Row
        try:
            rows = vconn.execute(
                "SELECT id, event_type, occurred_at, story_position, description, "
                "parent_event_id, metadata, created_at FROM events "
                "WHERE branch_id = 'main' AND COALESCE(status, 'active') = 'active' "
                "ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
        except sqlite3.Error:
            return
        finally:
            vconn.close()
        if not rows:
            return
        import json as _json
        import re as _re

        title_of = {}
        for r in rows:
            desc = str(r["description"] or "").strip()
            m = _re.match(r"^\[(.+?)\]\s*(.*)$", desc, _re.S)
            title_of[r["id"]] = (m.group(1).strip() if m else desc[:60]) or "未命名事件"
        conn = _truth_conn()
        try:
            _ensure_truth_columns(conn)
            for r in rows:
                try:
                    meta = _json.loads(r["metadata"] or "{}")
                except (ValueError, TypeError):
                    meta = {}
                if isinstance(meta, dict) and meta.get("source") == "incubation_seed":
                    continue  # 孵化种子已在 world_settings/outlines，不进时间线
                marker = f"vault_event:{novel_id}:{r['id']}"
                if conn.execute(
                    "SELECT 1 FROM world_unify_markers WHERE marker_key = ?", (marker,)
                ).fetchone():
                    continue
                desc = str(r["description"] or "").strip()
                m = _re.match(r"^\[(.+?)\]\s*(.*)$", desc, _re.S)
                title = title_of[r["id"]]
                body = m.group(2).strip() if m else desc
                story_pos = str(r["story_position"] or "")
                ch = _re.search(r"(\d+)", story_pos)
                chapter = f"第{ch.group(1)}章" if ch and int(ch.group(1)) < 10000 else ""
                existing = conn.execute(
                    "SELECT id FROM timeline_events WHERE CAST(novel_id AS TEXT) = ? AND title = ?",
                    (str(novel_id), title),
                ).fetchone()
                if existing:
                    truth_id = existing[0]
                else:
                    cur = conn.execute(
                        """INSERT INTO timeline_events
                           (novel_id, title, description, time_label, chapter, event_type,
                            caused_by, sort_order, source, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'world_model_events',
                                   COALESCE(?, CURRENT_TIMESTAMP), CURRENT_TIMESTAMP)""",
                        (
                            str(novel_id), title, body, str(r["occurred_at"] or ""),
                            chapter, str(r["event_type"] or "plot"),
                            title_of.get(r["parent_event_id"], "") if r["parent_event_id"] else "",
                            r["created_at"],
                        ),
                    )
                    truth_id = cur.lastrowid
                conn.execute(
                    "INSERT OR IGNORE INTO world_unify_markers (marker_key, truth_id) VALUES (?, ?)",
                    (marker, truth_id),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # 迁移失败不挡因果链读取真源
        logger.warning(f"[M2.10] 旧 vault 事件迁入真源失败 novel={novel_id}: {exc}")


def _truth_events(novel_id: str) -> list[dict]:
    """真源事件 → 因果视图形状（parent_event_id 由 caused_by 解析）。"""
    _import_legacy_vault_events(novel_id)
    conn = _truth_conn()
    try:
        _ensure_truth_columns(conn)
        rows = conn.execute(
            "SELECT * FROM timeline_events WHERE CAST(novel_id AS TEXT) = ? "
            "AND COALESCE(status, 'active') != 'deleted' "
            "ORDER BY COALESCE(sort_order, 0) ASC, id ASC",
            (str(novel_id),),
        ).fetchall()
    finally:
        conn.close()
    by_title = {str(r["title"]).strip(): str(r["id"]) for r in rows}
    by_id = {str(r["id"]) for r in rows}
    events = []
    child_count: dict[str, int] = {}
    for r in rows:
        caused = str(r["caused_by"] or "").strip() if "caused_by" in r.keys() else ""
        parent_id = None
        if caused and caused != str(r["title"]).strip():
            if caused in by_id:
                parent_id = caused
            elif caused in by_title:
                parent_id = by_title[caused]
        if parent_id and parent_id != str(r["id"]):
            child_count[parent_id] = child_count.get(parent_id, 0) + 1
        else:
            parent_id = None
        chapter = str(r["chapter"] or "")
        events.append({
            "id": str(r["id"]),
            "novel_id": str(r["novel_id"]),
            "branch_id": "main",
            "event_type": str(r["event_type"] or "plot"),
            "occurred_at": str(r["time_label"] or "") or None,
            "story_position": chapter or str(r["time_label"] or "") or None,
            "description": str(r["title"] or ""),
            "detail": str(r["description"] or ""),
            "parent_event_id": parent_id,
            "status": "active",
            "created_at": str(r["created_at"] or ""),
            "child_count": 0,
        })
    for e in events:
        e["child_count"] = child_count.get(e["id"], 0)
    return events


@router.get("/{novel_id}/events")
async def api_list_events(
    novel_id: str,
    branch_id: str = Query("main", description="分支 ID"),
    limit: int = Query(200, ge=1, le=1000),
):
    """列出本作事件（真源 timeline_events，与时间线弹窗同一份）。"""
    try:
        events = _truth_events(novel_id)
        linked = sum(1 for e in events if e["parent_event_id"])
        return {
            "code": 0,
            "message": "success",
            "data": {
                "events": events[:limit],
                "total": len(events),
                "linked_total": linked,
                "branch_id": branch_id,
                "truncated": len(events) > limit,
            },
        }
    except Exception as e:
        logger.error(f"[M2.10] list_events failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{novel_id}/event/{event_id}/causal-view")
async def api_causal_view(
    novel_id: str,
    event_id: str,
    branch_id: str = Query("main", description="分支 ID"),
    max_depth: int = Query(10, ge=1, le=50),
):
    """事件前因后果聚合（真源 caused_by 链）：前因链 + 当前 + 后果 BFS。"""
    try:
        events = _truth_events(novel_id)
        by_id = {e["id"]: e for e in events}
        event = by_id.get(str(event_id))
        if event is None:
            raise HTTPException(status_code=404, detail=f"事件不存在: {event_id}")

        ancestors: list[dict] = []
        seen = {event["id"]}
        cur = event
        truncated_a = False
        while cur["parent_event_id"]:
            parent = by_id.get(cur["parent_event_id"])
            if parent is None or parent["id"] in seen:
                break
            if len(ancestors) >= max_depth:
                truncated_a = True
                break
            ancestors.append(parent)
            seen.add(parent["id"])
            cur = parent
        ancestors.reverse()

        children: dict[str, list[dict]] = {}
        for e in events:
            if e["parent_event_id"]:
                children.setdefault(e["parent_event_id"], []).append(e)
        descendants: list[dict] = []
        queue = [(event["id"], 0)]
        seen_d = {event["id"]}
        truncated_d = False
        while queue:
            nid, depth = queue.pop(0)
            if depth >= max_depth:
                if children.get(nid):
                    truncated_d = True
                continue
            for child in children.get(nid, []):
                if child["id"] in seen_d:
                    continue
                seen_d.add(child["id"])
                descendants.append(child)
                queue.append((child["id"], depth + 1))

        return {
            "code": 0,
            "message": "success",
            "data": {
                "event": event,
                "ancestors": ancestors,
                "descendants": descendants,
                "branch_id": branch_id,
                "ancestors_truncated": truncated_a,
                "descendants_truncated": truncated_d,
                "integrity": {"is_valid": True, "error_code": None, "message": None},
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[M2.10] causal_view failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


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

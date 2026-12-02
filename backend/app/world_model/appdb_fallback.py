"""app.db 回退层（阶段 10-2 双库回退）。

当 per-novel world_model.db（vault）为空或不存在时，将 app.db 的
world_entities / world_relationships / world_timeline_events 数据适配为
M2.4 / M2.14 / worldview-map 消费形状，保证三中心查询「vault 优先、
空则回退 app.db」时页面不出现空态（真实小说实体已进 app.db 但尚未
同步进 vault 的过渡期数据仍可显示）。

方向与 legacy_compat（vault → 旧形状，M1.5）相反：
- 本模块：app.db → 新形状（M2.4 nodes/links/meta、M2.14 nodes/edges/metadata）
- 只读 app.db，不写任何数据
- 防御性（硬约束 6）：无 db / 无表 / 异常返回空值，不抛异常
"""
import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from ..core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)

# vault GraphNode.entity_type 是 Literal 5 种；app.db 存在 concept/artifact 等
# 自由类型（worldview_map create 默认 concept），兜底映射为 item 防止 Pydantic 拒绝
_VALID_TYPES = frozenset({"character", "location", "event", "faction", "item"})
_TYPE_FALLBACK = "item"


def _map_type(entity_type: Any) -> str:
    return entity_type if entity_type in _VALID_TYPES else _TYPE_FALLBACK


def _conn() -> Optional[sqlite3.Connection]:
    """app.db 只读连接。文件不存在返回 None（防御性，硬约束 6）。"""
    from app.core.paths import assert_not_production_db
    assert_not_production_db(DATABASE_PATH)
    if not DATABASE_PATH.exists():
        return None
    try:
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5)
        conn.row_factory = sqlite3.Row
        return conn
    except RuntimeError:
        raise
    except sqlite3.Error as e:
        logger.error(f"[appdb_fallback] 打开 app.db 失败: {e}")
        return None


def _safe_json(raw: Any, default: Any) -> Any:
    """安全解析 JSON 字段，失败返回默认值（防御性，硬约束 6）。"""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _determine_view(
    branch_id: str, version: Optional[int], at_chapter: Optional[int]
) -> tuple[str, str]:
    """视图判定（与 graph_builder._determine_view 同规则）。"""
    if version is not None:
        return ("version", "mixed")
    if at_chapter is not None:
        return ("chapter", "chapter")
    if branch_id != "main":
        return ("branch", "exact")
    return ("current", "exact")


def fallback_entities(
    novel_id: str, entity_type: Optional[str] = None
) -> list[dict[str, Any]]:
    """app.db 实体 → M2.4 /entities 消费形状（id: string）。

    兼容 api.get_entities 的实体形状：id/entity_type/name/aliases/importance/
    status/branch_id/approval_status/source_chapters/file_path/parsed_at。
    """
    conn = _conn()
    if conn is None:
        return []
    try:
        query = (
            "SELECT id, entity_type, name, aliases, importance, source_chapters, "
            "entity_status, created_at FROM world_entities "
            "WHERE novel_id=? AND (entity_status IS NULL OR entity_status='active')"
        )
        params: list = [novel_id]
        if entity_type:
            query += " AND entity_type=?"
            params.append(entity_type)
        query += " ORDER BY importance DESC, name ASC"
        rows = conn.execute(query, params).fetchall()

        result: list[dict[str, Any]] = []
        for r in rows:
            result.append({
                "id": str(r["id"]),
                "entity_type": _map_type(r["entity_type"]),
                "name": r["name"],
                "aliases": _safe_json(r["aliases"], []),
                "importance": r["importance"] if r["importance"] is not None else 3,
                "status": r["entity_status"] or "active",
                "branch_id": "main",
                "approval_status": "approved",
                "source_chapters": _safe_json(r["source_chapters"], []),
                "file_path": None,
                "parsed_at": r["created_at"],
            })
        return result
    except Exception as e:
        logger.error(f"[appdb_fallback] fallback_entities 失败 {novel_id}: {e}")
        return []
    finally:
        conn.close()


def fallback_graph(
    novel_id: str,
    branch_id: str,
    version: Optional[int],
    at_chapter: Optional[int],
) -> dict[str, Any]:
    """app.db 实体+关系 → M2.4 {nodes, links, meta} 形状。

    nodes: [{id, name, entity_type, importance, status, attributes}]
    links: [{source, target, relation_type, strength, start_chapter, end_chapter}]
    meta: {view, branch_id, version, at_chapter, history_precision, relationship_versioning}

    at_chapter 视图按 valid_from/valid_to 过滤关系（与 graph_builder 语义一致）。
    """
    view, history_precision = _determine_view(branch_id, version, at_chapter)
    entities = fallback_entities(novel_id)
    node_ids = {e["id"] for e in entities}
    nodes = [
        {
            "id": e["id"],
            "name": e["name"],
            "entity_type": e["entity_type"],
            "importance": e["importance"],
            "status": e["status"],
            "attributes": {},
        }
        for e in entities
    ]

    conn = _conn()
    links: list[dict[str, Any]] = []
    if conn is not None:
        try:
            rows = conn.execute(
                "SELECT source_id, target_id, relation_type, weight, "
                "valid_from_chapter, valid_to_chapter, status "
                "FROM world_relationships "
                "WHERE novel_id=? AND (status IS NULL OR status='active')",
                (novel_id,),
            ).fetchall()
            for r in rows:
                src, tgt = str(r["source_id"]), str(r["target_id"])
                if src not in node_ids or tgt not in node_ids:
                    continue  # 防孤儿边（与 graph_builder 一致）
                valid_from = r["valid_from_chapter"]
                valid_to = r["valid_to_chapter"]
                if at_chapter is not None:
                    if valid_from is not None and valid_from > at_chapter:
                        continue
                    if valid_to is not None and valid_to < at_chapter:
                        continue
                links.append({
                    "source": src,
                    "target": tgt,
                    "relation_type": r["relation_type"] or "related",
                    "strength": float(r["weight"] or 1.0),
                    "start_chapter": valid_from,
                    "end_chapter": valid_to,
                })
        except Exception as e:
            logger.error(f"[appdb_fallback] fallback_graph 关系查询失败 {novel_id}: {e}")
        finally:
            conn.close()

    return {
        "nodes": nodes,
        "links": links,
        "meta": {
            "view": view,
            "branch_id": branch_id,
            "version": version,
            "at_chapter": at_chapter,
            "history_precision": history_precision,
            "relationship_versioning": False,
        },
    }


def fallback_graph_m214(
    novel_id: str,
    branch_id: str,
    entity_types: Optional[list[str]],
    min_importance: Optional[float],
    search: Optional[str],
) -> dict[str, Any]:
    """app.db → M2.14 {nodes, edges, metadata} 形状（含过滤）。

    nodes: [{id, label, type, importance}]
    edges: [{id, source, target, relation_type}]
    metadata: {novel_id, branch_id, total_nodes, total_edges, entity_types, generated_at}
    """
    graph = fallback_graph(novel_id, branch_id, None, None)
    nodes = [
        {
            "id": n["id"],
            "label": n["name"],
            "type": n["entity_type"],
            "importance": n["importance"],
        }
        for n in graph["nodes"]
    ]

    if entity_types:
        nodes = [n for n in nodes if n["type"] in entity_types]
    if min_importance is not None:
        nodes = [
            n for n in nodes
            if n["importance"] is not None and n["importance"] >= min_importance
        ]
    if search:
        search_lower = search.lower()
        nodes = [n for n in nodes if search_lower in n["label"].lower()]

    node_ids = {n["id"] for n in nodes}
    edges = [
        {
            "id": f"rel_{i}",
            "source": link["source"],
            "target": link["target"],
            "relation_type": link["relation_type"],
        }
        for i, link in enumerate(graph["links"])
        if link["source"] in node_ids and link["target"] in node_ids
    ]

    type_counts: dict[str, int] = {}
    for n in nodes:
        type_counts[n["type"]] = type_counts.get(n["type"], 0) + 1

    return {
        "nodes": nodes,
        "edges": edges,
        "metadata": {
            "novel_id": novel_id,
            "branch_id": branch_id,
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "entity_types": type_counts,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
    }


def fallback_entity_detail_m214(
    novel_id: str, entity_id: str
) -> Optional[dict[str, Any]]:
    """app.db 实体详情 → M2.14 EntityDetail 消费形状；未命中返回 None。"""
    conn = _conn()
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT id, name, entity_type, importance, properties, aliases "
            "FROM world_entities "
            "WHERE id=? AND novel_id=? AND (entity_status IS NULL OR entity_status='active')",
            (entity_id, novel_id),
        ).fetchone()
        if row is None:
            return None

        rel_rows = conn.execute(
            "SELECT wr.id, wr.target_id, wr.relation_type, we.name AS target_name "
            "FROM world_relationships wr "
            "JOIN world_entities we ON we.id = wr.target_id "
            "WHERE wr.source_id=? AND wr.novel_id=? "
            "AND (wr.status IS NULL OR wr.status='active')",
            (entity_id, novel_id),
        ).fetchall()

        return {
            "id": str(row["id"]),
            "name": row["name"],
            "type": _map_type(row["entity_type"]),
            "importance": row["importance"],
            "attributes": _safe_json(row["properties"], {}),
            "relationships": [
                {
                    "id": str(r["id"]),
                    "target_id": str(r["target_id"]),
                    "target_name": r["target_name"],
                    "relation_type": r["relation_type"] or "unknown",
                }
                for r in rel_rows
            ],
        }
    except Exception as e:
        logger.error(
            f"[appdb_fallback] fallback_entity_detail_m214 失败 {novel_id}: {e}"
        )
        return None
    finally:
        conn.close()


def fallback_timeline(novel_id: str) -> list[dict[str, Any]]:
    """app.db 事件 → worldview-map timeline 消费形状。

    {id, title, era, time_label, description, linked_entities, sort_order}
    """
    conn = _conn()
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT id, title, era, time_label, description, linked_entities, sort_order "
            "FROM world_timeline_events WHERE novel_id=? ORDER BY sort_order ASC",
            (novel_id,),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "era": r["era"] or "",
                "time_label": r["time_label"] or "",
                "description": r["description"] or "",
                "linked_entities": _safe_json(r["linked_entities"], []),
                "sort_order": r["sort_order"] if r["sort_order"] is not None else 0,
            }
            for r in rows
        ]
    except Exception as e:
        logger.error(f"[appdb_fallback] fallback_timeline 失败 {novel_id}: {e}")
        return []
    finally:
        conn.close()

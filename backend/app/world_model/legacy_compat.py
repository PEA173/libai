"""legacy 兼容层：旧 /worldview-map/* API 透明读新 world_model.db。

通过 legacy_id_map 把新 nanoid 映射回旧 INTEGER id，返回旧 WorldEntity/WorldRelationship
形状，使旧前端（CharacterGraph3D.tsx / worldviewMap.ts）零改动工作。

职责边界（SOLID 单一职责）：
- 本模块只做「读新库 + 形状转换」，不写任何数据
- 不做分支解析（始终读 main 分支）
- 不做关系抽取/索引

防御性编程（硬约束 6）：无 db 或查询失败时返回空数组/空对象，不抛异常。
"""
import hashlib
import json
import logging
import sqlite3
from typing import Any

from . import init_db

logger = logging.getLogger(__name__)


def _synthetic_legacy_id(new_id: str) -> int:
    """无 legacy_id_map 映射时生成稳定负 id（避免与真实旧 INTEGER id 冲突）。

    md5 保证跨进程稳定（Python 内置 hash 受 PYTHONHASHSEED 影响，不可用）。
    """
    h = int(hashlib.md5(new_id.encode("utf-8")).hexdigest()[:8], 16)
    return -(h % 1_000_000) - 1


def _get_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 连接，db 不存在返回 None（防御性）。"""
    db_path = init_db.get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _resolve_legacy_id(conn: sqlite3.Connection, new_id: str, old_table: str) -> int:
    """通过 legacy_id_map 反查旧 INTEGER id，无映射则生成稳定负 id。"""
    row = conn.execute(
        "SELECT old_id FROM legacy_id_map WHERE new_id=? AND old_table=?",
        (new_id, old_table),
    ).fetchone()
    if row and row["old_id"] is not None:
        old = str(row["old_id"]).strip()
        if old.lstrip("-").isdigit():
            return int(old)
    return _synthetic_legacy_id(new_id)


def legacy_get_entities(
    novel_id: str,
    entity_type: str | None = None,
    search: str | None = None,
) -> list[dict[str, Any]]:
    """返回旧 WorldEntity 形状（id: number），从新库 entities_index 读取。

    兼容 worldviewMap.ts 的 WorldEntity 接口：id/novel_id/entity_type/name/aliases/
    importance/source_chapters 等字段。新库不存的字段（summary/description/properties）
    返回合理默认值（空字符串/空对象/空数组）。

    可选过滤：
    - entity_type：按实体类型过滤（character/location/faction/item/event）
    - search：按 name/aliases 模糊搜索（新库无 summary 字段）
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        query = "SELECT * FROM entities_index WHERE branch_id='main'"
        params: list = []
        if entity_type:
            query += " AND entity_type=?"
            params.append(entity_type)
        if search:
            query += " AND (name LIKE ? OR aliases LIKE ?)"
            params.extend([f"%{search}%", f"%{search}%"])
        query += " ORDER BY importance DESC, name ASC"
        rows = conn.execute(query, params).fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            aliases_raw = r["aliases"] if "aliases" in r.keys() else None
            aliases = json.loads(aliases_raw) if aliases_raw else []
            src_raw = r["source_chapters"] if "source_chapters" in r.keys() else None
            source_chapters = json.loads(src_raw) if src_raw else []
            result.append(
                {
                    "id": _resolve_legacy_id(conn, r["id"], "world_entities"),
                    "novel_id": novel_id,
                    "entity_type": r["entity_type"],
                    "name": r["name"],
                    "aliases": aliases,
                    "summary": "",  # 新库不存 summary（在 Markdown body）
                    "description": "",
                    "properties": {},  # 新库不存 properties（已迁移到 Markdown frontmatter）
                    "image_url": "",
                    "map_layer_id": None,
                    "map_x": None,
                    "map_y": None,
                    "importance": r["importance"] if r["importance"] is not None else 3,
                    "source_chapters": source_chapters,
                    "auto_extracted": False,
                    "user_confirmed": True,
                    "status": r["status"],
                    "created_at": r["parsed_at"],
                    "updated_at": r["parsed_at"],
                }
            )
        return result
    except Exception as e:
        logger.error(f"[legacy_compat] get_entities 失败 {novel_id}: {e}")
        return []
    finally:
        conn.close()


def legacy_get_relationships(novel_id: str) -> list[dict[str, Any]]:
    """返回旧 WorldRelationship 形状（id/source_id/target_id: number）。

    兼容 worldviewMap.ts 的 WorldRelationship 接口。新模型无 label 列，
    用 relation_type 作为 label（语义等价：关系类型即显示标签）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM relationships WHERE branch_id='main'"
        ).fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            rel_type = r["relation_type"] if "relation_type" in r.keys() else None
            result.append(
                {
                    "id": _resolve_legacy_id(conn, r["id"], "world_relationships"),
                    "novel_id": novel_id,
                    "source_id": _resolve_legacy_id(
                        conn, r["source_id"], "world_entities"
                    ),
                    "target_id": _resolve_legacy_id(
                        conn, r["target_id"], "world_entities"
                    ),
                    "relation_type": rel_type or "related",
                    "label": rel_type or "关联",  # 新模型无 label，用 relation_type
                    "weight": r["strength"] if r["strength"] is not None else 1.0,
                    "description": "",
                    "source_name": None,
                    "source_type": None,
                    "target_name": None,
                    "target_type": None,
                }
            )
        return result
    except Exception as e:
        logger.error(f"[legacy_compat] get_relationships 失败 {novel_id}: {e}")
        return []
    finally:
        conn.close()


def legacy_get_graph(novel_id: str) -> dict[str, Any]:
    """返回旧 graph 形状，兼容 CharacterGraph3D.tsx 消费形状。

    返回 {nodes: [{id, name, type, importance, status}], links: [{source, target, relation_type, strength}]}
    所有 id 均为 number（经 legacy_id_map 反查）。仅返回两端实体都存在的边。
    """
    entities = legacy_get_entities(novel_id)
    rels = legacy_get_relationships(novel_id)
    id_set = {e["id"] for e in entities}
    nodes = [
        {
            "id": e["id"],
            "name": e["name"],
            "type": e["entity_type"],
            "importance": e["importance"],
            "status": e["status"],
        }
        for e in entities
    ]
    links = [
        {
            "source": r["source_id"],
            "target": r["target_id"],
            "relation_type": r["relation_type"],
            "strength": r["weight"],
        }
        for r in rels
        if r["source_id"] in id_set and r["target_id"] in id_set
    ]
    return {"nodes": nodes, "links": links}


def legacy_get_timeline(novel_id: str) -> list[dict[str, Any]]:
    """返回旧 TimelineEvent 形状（id: number），从新库 events_index 读取。

    兼容 worldviewMap.ts 的 TimelineEvent 接口：id/novel_id/title/era/
    time_label/description/linked_entities/sort_order。新库无 linked_entities
    列（事件-实体关联在事件详情页解析），返回空列表（前端可容忍）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM events_index WHERE branch_id='main' "
            "ORDER BY sort_order ASC"
        ).fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            result.append(
                {
                    "id": _resolve_legacy_id(conn, r["id"], "world_timeline_events"),
                    "novel_id": novel_id,
                    "title": r["name"],
                    "era": r["era"] or "",
                    "time_label": r["time_label"] or "",
                    "description": r["impact"] or "",
                    "linked_entities": [],
                    "sort_order": r["sort_order"] if r["sort_order"] is not None else 0,
                }
            )
        return result
    except Exception as e:
        logger.error(f"[legacy_compat] get_timeline 失败 {novel_id}: {e}")
        return []
    finally:
        conn.close()


def legacy_get_stats(novel_id: str) -> dict[str, Any]:
    """返回旧 WorldviewStats 形状，从新库 world_model.db 计算。

    返回 {entity_counts: {character: N, ...}, total_entities: N, total_relationships: N,
    total_timeline_events: 0, total_layers: 0}。

    timeline/layers 计数返回 0（新库无等价表，避免跨库查询复杂度；前端可容忍 0）。
    无 world_model.db 时返回全零默认值（防御性，硬约束 6）。
    """
    default: dict[str, Any] = {
        "entity_counts": {},
        "total_entities": 0,
        "total_relationships": 0,
        "total_timeline_events": 0,
        "total_layers": 0,
    }
    conn = _get_conn(novel_id)
    if conn is None:
        return default
    try:
        entity_counts: dict[str, int] = {}
        for row in conn.execute(
            "SELECT entity_type, COUNT(*) AS cnt FROM entities_index "
            "WHERE branch_id='main' GROUP BY entity_type"
        ).fetchall():
            entity_counts[row["entity_type"]] = row["cnt"]

        total_entities = conn.execute(
            "SELECT COUNT(*) FROM entities_index WHERE branch_id='main'"
        ).fetchone()[0]
        total_relationships = conn.execute(
            "SELECT COUNT(*) FROM relationships WHERE branch_id='main'"
        ).fetchone()[0]

        return {
            "entity_counts": entity_counts,
            "total_entities": total_entities,
            "total_relationships": total_relationships,
            "total_timeline_events": 0,  # 新库无 timeline 表
            "total_layers": 0,  # 新库无 map_layers 表
        }
    except Exception as e:
        logger.error(f"[legacy_compat] get_stats 失败 {novel_id}: {e}")
        return default
    finally:
        conn.close()

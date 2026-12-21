"""
世界观引擎核心服务（V24.0 统一数据模型）

职责：
- 获取统一图谱数据（关系网络 / 地理地图）
- 创建、编辑、删除实体和关系
- 查询指定章节时刻的有效关系
- 保存 2D / 3D 视图节点位置
- 应用或拒绝 AI 候选变更
- 不直接调用 LLM
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiosqlite

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)

# 地图仅展示的空间关系谓词
SPATIAL_PREDICATES = {"located_in", "contains", "adjacent_to", "route", "portal"}

# 关系去重语义键字段
_RELATION_DEDUP_FIELDS = ("novel_id", "source_id", "target_id", "predicate", "label", "valid_from_chapter", "status")

# v4.1 #36: 关系类型 → 6 类分类缓存（relation_utils 单一事实源）
_RELATION_CATEGORY_CACHE: Dict[str, str] = {}


def _classify_relation(relation_type: str) -> str:
    """归一化并分类关系类型（family/intimate/social/hostile/hierarchical/other）."""
    cached = _RELATION_CATEGORY_CACHE.get(relation_type)
    if cached is not None:
        return cached
    from app.services.relation_utils import classify_relation_category, normalize_relation_type
    category = classify_relation_category(normalize_relation_type(relation_type))
    _RELATION_CATEGORY_CACHE[relation_type] = category
    return category


# v4.1 #38: 空间关系补全（确定性缺口检测，无 LLM）
# 来源: AI-Reader spatial_completion_agent 的 B1/B2/B3 缺口检测 →
# 融合进梨最好食 world_change_proposals 提案机制（v4.0 决策）。
_LOCATION_HIERARCHY_SUFFIXES = (
    "城", "国", "州", "郡", "府", "县", "村", "镇", "乡",
    "山", "峰", "谷", "岭", "岛", "洲", "海", "河", "江", "湖", "宫", "殿", "寺",
)


async def detect_spatial_gaps(novel_id: str) -> List[Dict[str, Any]]:
    """
    检测空间层级缺口并生成 spatial_completion 候选提案。

    确定性规则（0 token，不调用 LLM）：
    - isolated: 地点没有任何空间关系（既非 located_in/contains 的父也非子）
    - orphan   : 地点名称带层级后缀（城/国/州/山/河…）但没有 located_in/contains 父级
      → 疑似缺失空间父级（层级不完整）

    结果以 world_change_proposals（proposal_type='spatial_completion'）落库，
    由用户经现有提案 UI 审查/拒绝（不自动写库，避免错误空间关系）。
    """
    db = await get_standalone_db()
    try:
        # 1. 全部 location 实体
        cursor = await db.execute(
            """SELECT id, name, canonical_name FROM world_entities
               WHERE novel_id = ? AND entity_type = 'location' AND entity_status = 'active'""",
            (novel_id,),
        )
        loc_rows = await cursor.fetchall()
        if not loc_rows:
            return []

        loc_ids = {r[0] for r in loc_rows}
        id_to_name = {r[0]: r[1] for r in loc_rows}

        # 2. 空间关系（located_in / contains 已足够判断层级）
        placeholders = ",".join("?" * len(SPATIAL_PREDICATES))
        cursor = await db.execute(
            f"""SELECT source_id, target_id, predicate FROM world_relationships
                WHERE novel_id = ? AND predicate IN ({placeholders}) AND status = 'active'""",
            (novel_id, *SPATIAL_PREDICATES),
        )
        rel_rows = await cursor.fetchall()

        has_spatial_relation: set = set()
        parent_of: Dict[int, int] = {}   # child_id -> parent_id
        for src, tgt, pred in rel_rows:
            if src not in loc_ids or tgt not in loc_ids:
                continue
            has_spatial_relation.update((src, tgt))
            if pred == "contains":
                parent_of[tgt] = src
            elif pred == "located_in":
                parent_of[src] = tgt

        # 3. 缺口检测
        gaps: List[Dict[str, Any]] = []
        for eid, name, canonical in loc_rows:
            if eid not in has_spatial_relation:
                gaps.append({
                    "entity_id": eid,
                    "name": name,
                    "canonical_name": canonical or name,
                    "gap_type": "isolated",
                    "reason": "该地点未参与任何空间关系（located_in/contains/adjacent_to），未纳入地图层级",
                })
                continue
            if eid not in parent_of and any(name.endswith(suf) for suf in _LOCATION_HIERARCHY_SUFFIXES):
                gaps.append({
                    "entity_id": eid,
                    "name": name,
                    "canonical_name": canonical or name,
                    "gap_type": "orphan",
                    "reason": f"地点「{name}」名称带层级后缀但缺少父级空间关系（located_in/contains）",
                })

        # 4. 已有同类型 pending 提案去重（避免重复堆积）
        if gaps:
            cursor = await db.execute(
                "SELECT id, payload_json FROM world_change_proposals WHERE novel_id = ? AND proposal_type = 'spatial_completion' AND status = 'pending'",
                (novel_id,),
            )
            existing = set()
            for pid, payload_raw in await cursor.fetchall():
                payload = _safe_json(payload_raw, {})
                for g in payload.get("gaps", []):
                    existing.add((g.get("entity_id"), g.get("gap_type")))
            new_gaps = [g for g in gaps if (g["entity_id"], g["gap_type"]) not in existing]
            if new_gaps:
                await db.execute(
                    """INSERT INTO world_change_proposals
                       (novel_id, chapter_id, proposal_type, payload_json, confidence)
                       VALUES (?, NULL, 'spatial_completion', ?, 0.5)""",
                    (novel_id, json.dumps({"gaps": new_gaps}, ensure_ascii=False)),
                )
                await db.commit()

        return gaps
    finally:
        await db.close()



async def get_world_graph(
    novel_id: str,
    at_chapter: Optional[int] = None,
    entity_types: Optional[List[str]] = None,
    relation_types: Optional[List[str]] = None,
    include_proposed: bool = False,
    view: str = "relation_3d",
) -> Dict[str, Any]:
    """
    获取统一图谱数据。

    返回 {nodes, links, meta} 格式。
    - at_chapter: 仅返回截至该章有效的实体和关系
    - entity_types: 过滤实体类型
    - relation_types: 过滤关系谓词
    - include_proposed: 是否包含 status='proposed' 的关系
    - view: relation_3d / relation_2d / map（决定返回哪些坐标）
    """
    db = await get_standalone_db()
    try:
        # 构建实体查询
        entity_sql = """
            SELECT id, novel_id, entity_type, name, canonical_name, aliases,
                   summary, description, properties, image_url, importance,
                   entity_status, provenance, confidence, last_seen_chapter,
                   source_chapters, user_confirmed, locked_by_user
            FROM world_entities
            WHERE novel_id = ? AND entity_status = 'active'
        """
        entity_params: list = [novel_id]

        if entity_types:
            placeholders = ",".join("?" * len(entity_types))
            entity_sql += f" AND entity_type IN ({placeholders})"
            entity_params.extend(entity_types)

        cursor = await db.execute(entity_sql, entity_params)
        entity_rows = await cursor.fetchall()

        # 构建节点
        nodes = []
        entity_ids = set()
        for row in entity_rows:
            eid = row[0]
            entity_ids.add(eid)
            aliases = _safe_json(row[5], [])
            source_chapters = _safe_json(row[15], [])

            # 章节过滤：实体首次出场 <= at_chapter
            if at_chapter is not None and source_chapters:
                first_chapter = min(source_chapters) if source_chapters else 0
                if first_chapter > at_chapter:
                    entity_ids.discard(eid)
                    continue

            # 获取视图坐标
            position = await _get_entity_position(db, eid, view)

            nodes.append({
                "id": f"entity:{eid}",
                "entity_id": eid,
                "name": row[3],
                "canonical_name": row[4] or row[3],
                "type": row[2],
                "role": _infer_role(row[2], row[10]),
                "importance": row[10] or 3,
                "summary": row[6] or "",
                "aliases": aliases,
                "image_url": row[9] or "",
                "provenance": row[12] or "manual",
                "confidence": row[13] if row[13] is not None else 1.0,
                "user_confirmed": bool(row[16]),
                "locked": bool(row[17]),
                "position": position,
                # v10-4a: 章节溯源三字段（source_chapters 已跨章累积）
                "appearance_count": len(source_chapters),
                "first_chapter": min(source_chapters) if source_chapters else None,
                "last_chapter": max(source_chapters) if source_chapters else None,
            })

        # 构建关系查询
        status_filter = "('active'" + (", 'proposed'" if include_proposed else "") + ")"
        rel_sql = f"""
            SELECT id, source_id, target_id, relation_type, predicate, label,
                   weight, polarity, description, confidence, provenance,
                   user_confirmed, status, valid_from_chapter, valid_to_chapter
            FROM world_relationships
            WHERE novel_id = ? AND status IN {status_filter}
        """
        rel_params: list = [novel_id]

        if relation_types:
            placeholders = ",".join("?" * len(relation_types))
            rel_sql += f" AND predicate IN ({placeholders})"
            rel_params.extend(relation_types)

        cursor = await db.execute(rel_sql, rel_params)
        rel_rows = await cursor.fetchall()

        # v10-4a: 证据批量读取（一次 IN 查询，消除逐 link COUNT 的 N+1）+
        # 批量阶段聚合（纯内存分组，graph 端点复用同一证据数据，无额外查询）
        from app.services.relation_stage_service import compute_phase_map, load_evidence_map
        rel_ids = [row[0] for row in rel_rows]
        evidence_map = await load_evidence_map(db, rel_ids)
        rel_dicts = [
            {
                "id": row[0], "source_id": row[1], "target_id": row[2],
                "predicate": row[4] or "related_to", "polarity": row[7] or "neutral",
                "valid_from_chapter": row[13], "valid_to_chapter": row[14],
            }
            for row in rel_rows
        ]
        phase_map = await compute_phase_map(novel_id, rel_dicts, at_chapter, evidence_map)

        # 构建边（过滤无效端点和章节时间窗口）
        links = []
        for row in rel_rows:
            rid, src, tgt = row[0], row[1], row[2]
            if src not in entity_ids or tgt not in entity_ids:
                continue

            valid_from = row[13]
            valid_to = row[14]
            if at_chapter is not None:
                if valid_from is not None and valid_from > at_chapter:
                    continue
                if valid_to is not None and valid_to < at_chapter:
                    continue

            ev_count = len(evidence_map.get(rid, []))
            pair_key = (min(src, tgt), max(src, tgt))

            links.append({
                "id": f"rel:{rid}",
                "relation_id": rid,
                "source": f"entity:{src}",
                "target": f"entity:{tgt}",
                "source_id": src,
                "target_id": tgt,
                "relation_type": row[3] or "related",
                "predicate": row[4] or "related_to",
                "label": row[5] or "",
                "weight": row[6] if row[6] is not None else 1.0,
                "polarity": row[7] or "neutral",
                # v4.1 #36 P5 缝合: 关系 6 类分类（relation_utils 单一事实源）,
                # 供前端 2D 关系图按类别筛选/折叠。
                "category": _classify_relation(row[3] or "related"),
                "description": row[8] or "",
                "confidence": row[9] if row[9] is not None else 1.0,
                "provenance": row[10] or "manual",
                "user_confirmed": bool(row[11]),
                "status": row[12] or "active",
                "valid_from_chapter": valid_from,
                "valid_to_chapter": valid_to,
                "evidence_count": ev_count,
                # v10-4a: 关系阶段（批量聚合，随 at_chapter 变化；无恒值占位）
                "phase": phase_map.get(pair_key),
            })

        return {
            "nodes": nodes,
            "links": links,
            "meta": {
                "at_chapter": at_chapter,
                "total_nodes": len(nodes),
                "total_links": len(links),
                "view": view,
            },
        }
    finally:
        await db.close()


async def get_world_map(
    novel_id: str,
    layer_id: Optional[int] = None,
    at_chapter: Optional[int] = None,
) -> Dict[str, Any]:
    """
    获取地理地图数据。仅返回 location 实体和空间关系。
    """
    db = await get_standalone_db()
    try:
        # 仅 location 实体
        sql = """
            SELECT id, name, canonical_name, aliases, summary, description,
                   properties, image_url, map_layer_id, map_x, map_y, importance
            FROM world_entities
            WHERE novel_id = ? AND entity_type = 'location' AND entity_status = 'active'
        """
        params: list = [novel_id]
        if layer_id is not None:
            sql += " AND map_layer_id = ?"
            params.append(layer_id)

        cursor = await db.execute(sql, params)
        rows = await cursor.fetchall()

        nodes = []
        entity_ids = set()
        for row in rows:
            eid = row[0]
            entity_ids.add(eid)
            position = await _get_entity_position(db, eid, "map")
            # 批3：坐标缺一不可——x/y 任一为 None 就算没存过位置，
            # 前端走层级布局；此前 {"x": None} 也下发，前端归一化会算出 NaN。
            if position and (position.get("x") is None or position.get("y") is None):
                position = None
            if not position and row[9] is not None and row[10] is not None:
                position = {"x": row[9], "y": row[10], "z": None, "pinned": True}
            nodes.append({
                "id": f"entity:{eid}",
                "entity_id": eid,
                "name": row[1],
                "canonical_name": row[2] or row[1],
                "type": "location",
                "summary": row[4] or "",
                "description": row[5] or row[4] or "",
                "aliases": _safe_json(row[3], []),
                "image_url": row[7] or "",
                "map_layer_id": row[8],
                "importance": row[11] or 3,
                "position": position,
            })

        # 仅空间关系
        placeholders = ",".join("?" * len(SPATIAL_PREDICATES))
        rel_sql = f"""
            SELECT id, source_id, target_id, predicate, label, weight, description
            FROM world_relationships
            WHERE novel_id = ? AND predicate IN ({placeholders}) AND status = 'active'
        """
        rel_params: list = [novel_id] + list(SPATIAL_PREDICATES)
        cursor = await db.execute(rel_sql, rel_params)
        rel_rows = await cursor.fetchall()

        links = []
        for row in rel_rows:
            src, tgt = row[1], row[2]
            if src not in entity_ids or tgt not in entity_ids:
                continue
            links.append({
                "id": f"rel:{row[0]}",
                "source": f"entity:{src}",
                "target": f"entity:{tgt}",
                "predicate": row[3],
                "label": row[4] or "",
                "weight": row[5] or 1.0,
                "description": row[6] or "",
            })

        # 图层信息
        layer_cursor = await db.execute(
            "SELECT id, name, description, background_image_url, width, height, map_style FROM world_map_layers WHERE novel_id = ?",
            (novel_id,),
        )
        layers = []
        for lr in await layer_cursor.fetchall():
            layers.append({
                "id": lr[0], "name": lr[1], "description": lr[2],
                "background_image_url": lr[3] or "", "width": lr[4], "height": lr[5],
                "map_style": lr[6] or "grid",
            })

        # v4.1 #25 P1 缝合: 地点层级拓扑健康度 (topology_metrics.compute_hierarchy_health)
        # 由 located_in / contains 空间关系构建 {child: parent} 映射。
        from app.services.topology_metrics import compute_hierarchy_health
        id_to_name = {n["id"]: n["name"] for n in nodes}
        location_parents: Dict[str, str] = {}
        for link in links:
            if link["predicate"] not in ("located_in", "contains"):
                continue
            src_name = id_to_name.get(link["source"])
            tgt_name = id_to_name.get(link["target"])
            if not src_name or not tgt_name:
                continue
            if link["predicate"] == "contains":
                parent, child = src_name, tgt_name
            else:
                parent, child = tgt_name, src_name
            location_parents[child] = parent

        return {
            "nodes": nodes,
            "links": links,
            "layers": layers,
            "topology_health": compute_hierarchy_health(location_parents),
        }
    finally:
        await db.close()


async def upsert_entity(
    novel_id: str,
    name: str,
    entity_type: str = "character",
    payload: Optional[Dict] = None,
) -> int:
    """创建或更新实体（按 novel_id + canonical_name 去重）。返回 entity_id。"""
    payload = payload or {}
    canonical = payload.get("canonical_name", name)
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT id, locked_by_user, source_chapters, last_seen_chapter, "
            "properties, summary, description, entity_type, user_confirmed "
            "FROM world_entities WHERE novel_id = ? AND canonical_name = ?",
            (novel_id, canonical),
        )
        existing = await cursor.fetchone()
        if existing:
            eid = existing[0]
            # 不覆盖用户锁定的实体
            if existing[1]:
                return eid
            # v10-4a: source_chapters 跨章累积（去重排序），修复同实体跨章溯源丢失
            existing_chapters = _safe_json(existing[2], [])
            payload_chapters = payload.get("source_chapters") or []
            if isinstance(payload_chapters, str):
                payload_chapters = _safe_json(payload_chapters, [])
            merged_chapters = sorted(set(existing_chapters) | set(payload_chapters))
            last_seen_cands = [
                v for v in (existing[3], payload.get("last_seen_chapter")) if isinstance(v, int)
            ]
            if merged_chapters:
                last_seen_cands.append(merged_chapters[-1])
            merged_last_seen = max(last_seen_cands) if last_seen_cands else None
            # 批3：properties 合并而非整包覆盖——抽取回写不许冲掉地图清单的
            # location_type / source_world_setting_id（冲掉后改名同步就断了）；
            # 用户确认过的地点类型/描述也不被抽取的空值/猜测覆盖。
            existing_props = _safe_json(existing[4], {})
            if not isinstance(existing_props, dict):
                existing_props = {}
            merged_props = {**existing_props, **(payload.get("properties") or {})}
            for keep_key in ("location_type", "source_world_setting_id", "source_category"):
                if existing_props.get(keep_key) and not merged_props.get(keep_key):
                    merged_props[keep_key] = existing_props[keep_key]
            user_confirmed = bool(existing[8])
            next_summary = payload.get("summary", "") or existing[5] or ""
            next_description = payload.get("description", "") or existing[6] or ""
            if user_confirmed and existing[6]:
                next_description = existing[6]
                next_summary = existing[5] or next_summary
            # 已确认的地点不被抽取改成别的实体类型（反之亦然）
            next_type = existing[7] if user_confirmed and existing[7] else entity_type
            await db.execute(
                """UPDATE world_entities SET
                    entity_type = ?, aliases = ?, summary = ?, description = ?,
                    properties = ?, image_url = ?, importance = ?,
                    confidence = ?, provenance = ?, last_seen_chapter = ?,
                    source_chapters = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
                (
                    next_type,
                    json.dumps(payload.get("aliases", []), ensure_ascii=False),
                    next_summary,
                    next_description,
                    json.dumps(merged_props, ensure_ascii=False),
                    payload.get("image_url", ""),
                    payload.get("importance", 3),
                    payload.get("confidence", 1.0),
                    payload.get("provenance", "manual"),
                    merged_last_seen,
                    json.dumps(merged_chapters, ensure_ascii=False),
                    eid,
                ),
            )
            await db.commit()
            return eid
        else:
            cursor = await db.execute(
                """INSERT INTO world_entities
                    (novel_id, entity_type, name, canonical_name, aliases, summary,
                     description, properties, image_url, importance, confidence,
                     provenance, entity_status, auto_extracted, user_confirmed, locked_by_user,
                     source_chapters, last_seen_chapter)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, 0, ?, ?)""",
                (
                    novel_id, entity_type, name, canonical,
                    json.dumps(payload.get("aliases", []), ensure_ascii=False),
                    payload.get("summary", ""),
                    payload.get("description", ""),
                    json.dumps(payload.get("properties", {}), ensure_ascii=False),
                    payload.get("image_url", ""),
                    payload.get("importance", 3),
                    payload.get("confidence", 1.0),
                    payload.get("provenance", "manual"),
                    1 if payload.get("provenance") == "ai" else 0,
                    payload.get("user_confirmed", 0),
                    json.dumps(payload.get("source_chapters", []), ensure_ascii=False),
                    payload.get("last_seen_chapter"),
                ),
            )
            await db.commit()
            return cursor.lastrowid
    finally:
        await db.close()


async def upsert_relationship(
    novel_id: str,
    source_id: int,
    target_id: int,
    predicate: str,
    label: str,
    payload: Optional[Dict] = None,
    evidence: Optional[List[Dict]] = None,
) -> int:
    """
    创建或更新关系。
    去重键：novel_id + source_id + target_id + predicate + label + valid_from_chapter + status
    不覆盖用户锁定的关系。返回 relationship_id。

    v4.1 #17: predicate / relation_type 经 relation_utils.normalize_relation_type
    归一化 (60+ 原始类型 → 40 归一化), 保证关系图谱谓词一致。
    """
    from app.services.relation_utils import normalize_relation_type

    payload = payload or {}
    # 归一化关系类型 (唯一写入咽喉点: 规则提取 / LLM SER / 手动 全部经过此处)
    predicate = normalize_relation_type(predicate or "related_to")
    if payload.get("relation_type"):
        payload["relation_type"] = normalize_relation_type(payload["relation_type"])
    valid_from = payload.get("valid_from_chapter")
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            """SELECT id, user_confirmed FROM world_relationships
            WHERE novel_id = ? AND source_id = ? AND target_id = ?
              AND predicate = ? AND label = ? AND COALESCE(valid_from_chapter, -1) = ?
              AND status = 'active'""",
            (novel_id, source_id, target_id, predicate, label, valid_from if valid_from is not None else -1),
        )
        existing = await cursor.fetchone()

        if existing:
            rid = existing[0]
            # 不覆盖人工确认的关系核心字段
            if existing[1]:
                # 仅更新 weight/confidence/valid_to 和追加证据
                await db.execute(
                    """UPDATE world_relationships SET
                        weight = MAX(weight, ?), confidence = ?,
                        valid_to_chapter = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?""",
                    (payload.get("weight", 1.0), payload.get("confidence", 1.0),
                     payload.get("valid_to_chapter"), rid),
                )
            else:
                await db.execute(
                    """UPDATE world_relationships SET
                        weight = ?, polarity = ?, description = ?, confidence = ?,
                        valid_from_chapter = ?, valid_to_chapter = ?,
                        provenance = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?""",
                    (
                        payload.get("weight", 1.0),
                        payload.get("polarity", "neutral"),
                        payload.get("description", ""),
                        payload.get("confidence", 1.0),
                        valid_from,
                        payload.get("valid_to_chapter"),
                        payload.get("provenance", "manual"),
                        rid,
                    ),
                )
            await db.commit()
            # 追加证据
            if evidence:
                await _add_evidence(db, rid, evidence)
            return rid
        else:
            cursor = await db.execute(
                """INSERT INTO world_relationships
                    (novel_id, source_id, target_id, relation_type, predicate, label,
                     weight, polarity, description, confidence, provenance,
                     user_confirmed, status, valid_from_chapter, valid_to_chapter,
                     auto_extracted, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, CURRENT_TIMESTAMP)""",
                (
                    novel_id, source_id, target_id,
                    payload.get("relation_type", predicate),
                    predicate, label,
                    payload.get("weight", 1.0),
                    payload.get("polarity", "neutral"),
                    payload.get("description", ""),
                    payload.get("confidence", 1.0),
                    payload.get("provenance", "manual"),
                    1 if payload.get("user_confirmed", False) else 0,
                    valid_from,
                    payload.get("valid_to_chapter"),
                    1 if payload.get("provenance") == "ai" else 0,
                ),
            )
            await db.commit()
            rid = cursor.lastrowid
            if evidence:
                await _add_evidence(db, rid, evidence)
            return rid
    finally:
        await db.close()


async def update_relationship(rel_id: int, payload: Dict) -> bool:
    """更新关系字段。返回是否成功。"""
    allowed = {"predicate", "label", "weight", "polarity", "description",
               "confidence", "valid_from_chapter", "valid_to_chapter", "status", "user_confirmed"}
    fields = {k: v for k, v in payload.items() if k in allowed}
    if not fields:
        return False
    db = await get_standalone_db()
    try:
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [rel_id]
        await db.execute(
            f"UPDATE world_relationships SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            vals,
        )
        await db.commit()
        return True
    finally:
        await db.close()


async def save_positions(view_type: str, positions: List[Dict]) -> int:
    """
    批量保存实体视图坐标。
    positions: [{entity_id, x, y, z?, pinned?}]
    返回更新数量。
    """
    db = await get_standalone_db()
    try:
        count = 0
        for pos in positions:
            await db.execute(
                """INSERT INTO world_entity_positions (entity_id, view_type, x, y, z, pinned, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'user', CURRENT_TIMESTAMP)
                ON CONFLICT(entity_id, view_type) DO UPDATE SET
                    x = excluded.x, y = excluded.y, z = excluded.z,
                    pinned = excluded.pinned, updated_by = 'user', updated_at = CURRENT_TIMESTAMP""",
                (pos["entity_id"], view_type, pos.get("x"), pos.get("y"),
                 pos.get("z"), 1 if pos.get("pinned") else 0),
            )
            count += 1
        await db.commit()
        return count
    finally:
        await db.close()


async def compute_map_layout(novel_id: str, view_type: str = "map") -> Dict[str, Any]:
    """v4.1 #37 P1 缝合: AI-Reader ConstraintSolver 替换黄金角螺旋布局。

    读取 location 类型实体 + 空间关系（located_in/contains/adjacent_to/route/portal）,
    使用 backend/app/services/constraint_solver.solve_layout 求解能量最小化布局,
    返回建议坐标。用户已 pinned 的位置作为约束保持固定。

    Args:
        novel_id: 小说ID
        view_type: 视图类型,默认 'map'

    Returns:
        {"positions": [{entity_id, name, x, y, pinned}], "energy": float, "locations": N}
    """
    from app.services.constraint_solver import solve_layout

    db = await get_standalone_db()
    try:
        # 1. location 实体
        cursor = await db.execute(
            """SELECT id, name, canonical_name
               FROM world_entities
               WHERE novel_id = ? AND entity_type = 'location' AND entity_status = 'active'""",
            (novel_id,),
        )
        loc_rows = await cursor.fetchall()
        # 以 raw_name 为 ConstraintSolver 的键（关系引用通常用 raw name 而非 canonical）
        locations = [{"name": row[1], "entity_id": row[0]} for row in loc_rows]

        # 2. 空间关系
        rel_cursor = await db.execute(
            """SELECT e1.name, e2.name, r.predicate
               FROM world_relationships r
               JOIN world_entities e1 ON r.source_id = e1.id
               JOIN world_entities e2 ON r.target_id = e2.id
               WHERE r.novel_id = ? AND r.status = 'active'
                   AND r.predicate IN ('located_in','contains','adjacent_to','route','portal')""",
            (novel_id,),
        )
        constraints = []
        for row in await rel_cursor.fetchall():
            constraints.append({
                "source": row[0], "target": row[1], "relation_type": row[2],
            })

        # 3. pinned 位置（用户已手动布局过,作为硬约束保留）
        pin_cursor = await db.execute(
            """SELECT we.name, p.x, p.y
               FROM world_entity_positions p
               JOIN world_entities we ON p.entity_id = we.id
               WHERE we.novel_id = ? AND p.view_type = ? AND p.pinned = 1""",
            (novel_id, view_type),
        )
        pinned = {row[0]: (row[1], row[2]) for row in await pin_cursor.fetchall()}

        # 4. 求解
        positions = solve_layout(locations, constraints, pinned=pinned)

        # 5. 组装输出（name 转 entity_id）
        name_to_id = {loc["name"]: loc["entity_id"] for loc in locations}
        # 地点 tier（委托 fact_validator 单一来源, v4.1 #26-#31d 融合）
        try:
            from app.services.fact_validator import classify_location_tier
        except Exception:
            classify_location_tier = None  # type: ignore
        out_positions = []
        for name, (x, y) in positions.items():
            eid = name_to_id.get(name)
            tier = classify_location_tier(name) if classify_location_tier else "unknown"
            out_positions.append({
                "entity_id": eid,
                "name": name,
                "x": round(x, 1),
                "y": round(y, 1),
                "tier": tier,  # v4.1 #26-#31d: 地点层级（供前端按层级调整大小/图标）
                "pinned": name in pinned,
            })
        return {
            "positions": out_positions,
            "locations": len(locations),
            "constraints": len(constraints),
            "pinned": len(pinned),
        }
    finally:
        await db.close()


async def get_proposals(novel_id: str, status: str = "pending") -> List[Dict]:
    """获取候选变更列表。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            """SELECT id, chapter_id, proposal_type, payload_json, confidence, status, created_at
            FROM world_change_proposals WHERE novel_id = ? AND status = ?
            ORDER BY created_at DESC""",
            (novel_id, status),
        )
        rows = await cursor.fetchall()
        return [
            {
                "id": r[0], "chapter_id": r[1], "proposal_type": r[2],
                "payload": _safe_json(r[3], {}), "confidence": r[4],
                "status": r[5], "created_at": r[6],
            }
            for r in rows
        ]
    finally:
        await db.close()


async def apply_proposal(proposal_id: int) -> Dict[str, Any]:
    """应用候选变更：将 payload 写入实体/关系表。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT novel_id, chapter_id, proposal_type, payload_json FROM world_change_proposals WHERE id = ? AND status = 'pending'",
            (proposal_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return {"success": False, "error": "proposal_not_found_or_already_reviewed"}

        novel_id, chapter_id, ptype, payload_raw = row
        payload = _safe_json(payload_raw, {})

        results = {"entities_created": 0, "relationships_created": 0}

        if ptype in ("entity", "entities"):
            entities = payload.get("entities", [payload] if "name" in payload else [])
            for ent in entities:
                await upsert_entity(
                    novel_id, ent["name"], ent.get("type", "character"),
                    {**ent, "provenance": "ai", "user_confirmed": 0},
                )
                results["entities_created"] += 1

        if ptype in ("relationship", "relationships"):
            rels = payload.get("relationships", [payload] if "source" in payload else [])
            for rel in rels:
                # 解析 source/target 名称为 ID
                src_id = await _resolve_entity_id(db, novel_id, rel.get("source", ""))
                tgt_id = await _resolve_entity_id(db, novel_id, rel.get("target", ""))
                if src_id and tgt_id:
                    evidence_list = [rel["evidence"]] if rel.get("evidence") else []
                    await upsert_relationship(
                        novel_id, src_id, tgt_id,
                        rel.get("predicate", "related_to"),
                        rel.get("label", ""),
                        {**rel, "provenance": "ai", "user_confirmed": False},
                        evidence_list,
                    )
                    results["relationships_created"] += 1

        # v4.1 #38: spatial_completion 为提示型提案——不自动写关系
        # （确定性检测只能指出缺口，无法推断正确父级，写库需用户手动确认），
        # apply 仅标记已处理，避免错误空间关系入库。
        if ptype == "spatial_completion":
            gaps = payload.get("gaps", [])
            results["gaps_acknowledged"] = len(gaps)

        # 阶段 10-5a: hierarchy_fix 为人工确认的层级边——写 user_confirmed=1
        # （确认覆盖层优先于投票管线；已存在的 located_in/contains 边直接确认，
        #   不存在则新建并标记人工确认，避免自动提取再次覆盖）
        if ptype == "hierarchy_fix":
            parent_id = payload.get("parent_id")
            child_id = payload.get("child_id")
            relation_type = payload.get("relation_type", "located_in")
            if parent_id and child_id and parent_id != child_id:
                from app.services.relation_utils import normalize_relation_type
                relation_type = normalize_relation_type(relation_type)
                if relation_type == "contains":
                    src_id, tgt_id = parent_id, child_id
                else:
                    src_id, tgt_id = child_id, parent_id
                # 已存在同对同类型关系 → 直接置人工确认
                cursor = await db.execute(
                    """SELECT id FROM world_relationships
                       WHERE novel_id = ? AND source_id = ? AND target_id = ?
                         AND relation_type = ? AND status = 'active'
                       ORDER BY id LIMIT 1""",
                    (novel_id, src_id, tgt_id, relation_type),
                )
                existing = await cursor.fetchone()
                if existing:
                    await db.execute(
                        "UPDATE world_relationships SET user_confirmed = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (existing[0],),
                    )
                    results["hierarchy_confirmed"] = 1
                else:
                    await upsert_relationship(
                        novel_id, src_id, tgt_id, relation_type,
                        payload.get("label", ""),
                        {
                            "weight": payload.get("weight", 1.0),
                            "confidence": payload.get("confidence", 1.0),
                            "user_confirmed": True,
                            "provenance": "manual",
                            "valid_from_chapter": payload.get("valid_from_chapter"),
                        },
                    )
                    results["hierarchy_confirmed"] = 1
            else:
                results["hierarchy_confirmed"] = 0

        # 标记已审核
        await db.execute(
            "UPDATE world_change_proposals SET status = 'applied', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (proposal_id,),
        )
        await db.commit()
        return {"success": True, **results}
    finally:
        await db.close()


async def reject_proposal(proposal_id: int) -> bool:
    """拒绝候选变更。"""
    db = await get_standalone_db()
    try:
        await db.execute(
            "UPDATE world_change_proposals SET status = 'rejected', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (proposal_id,),
        )
        await db.commit()
        return True
    finally:
        await db.close()


async def create_hierarchy_fix_proposal(
    novel_id: str, parent_id: int, child_id: int, relation_type: str = "located_in"
) -> Dict[str, Any]:
    """创建层级人工确认提案（阶段 10-5a，hierarchy_fix）。

    用户在前端确认某条 located_in/contains 层级边 → 落 world_change_proposals
    （status='pending'），由用户在提案 UI 批准后写 user_confirmed=1
    （apply_proposal 的 hierarchy_fix 分支）——与 10-4 提案机制同轨。

    返回: {"success": True, "proposal_id": id} 或 {"success": False, "error": ...}
    """
    db = await get_standalone_db()
    try:
        if not parent_id or not child_id or parent_id == child_id:
            return {"success": False, "error": "invalid_parent_child"}
        from app.services.relation_utils import normalize_relation_type
        relation_type = normalize_relation_type(relation_type)
        if relation_type not in ("located_in", "contains"):
            return {"success": False, "error": "invalid_relation_type"}
        cursor = await db.execute(
            "SELECT id FROM world_entities WHERE id IN (?, ?) AND novel_id = ? AND entity_status = 'active'",
            (parent_id, child_id, novel_id),
        )
        rows = await cursor.fetchall()
        if len(rows) != 2:
            return {"success": False, "error": "entity_not_found"}
        # 幂等：已存在同对同类型的 pending hierarchy_fix 提案直接返回
        cursor = await db.execute(
            """SELECT id FROM world_change_proposals
               WHERE novel_id = ? AND proposal_type = 'hierarchy_fix'
                 AND status = 'pending'
                 AND json_extract(payload_json, '$.parent_id') = ?
                 AND json_extract(payload_json, '$.child_id') = ?
               LIMIT 1""",
            (novel_id, parent_id, child_id),
        )
        existing = await cursor.fetchone()
        if existing:
            return {"success": True, "proposal_id": existing[0], "duplicate": True}
        payload = json.dumps({
            "parent_id": parent_id, "child_id": child_id,
            "relation_type": relation_type,
        }, ensure_ascii=False)
        cursor = await db.execute(
            """INSERT INTO world_change_proposals
               (novel_id, chapter_id, proposal_type, payload_json, confidence, status)
               VALUES (?, NULL, 'hierarchy_fix', ?, 1.0, 'pending')""",
            (novel_id, payload),
        )
        await db.commit()
        return {"success": True, "proposal_id": cursor.lastrowid}
    finally:
        await db.close()


async def get_entity_detail(entity_id: int) -> Optional[Dict]:
    """获取实体完整详情（含关系、证据、章节）。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            """SELECT id, novel_id, entity_type, name, canonical_name, aliases,
                      summary, description, properties, image_url, importance,
                      entity_status, provenance, confidence, last_seen_chapter,
                      source_chapters, user_confirmed, locked_by_user, map_layer_id
            FROM world_entities WHERE id = ?""",
            (entity_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return None

        entity = {
            "id": row[0], "novel_id": row[1], "entity_type": row[2],
            "name": row[3], "canonical_name": row[4] or row[3],
            "aliases": _safe_json(row[5], []), "summary": row[6],
            "description": row[7], "properties": _safe_json(row[8], {}),
            "image_url": row[9], "importance": row[10],
            "entity_status": row[11], "provenance": row[12],
            "confidence": row[13], "last_seen_chapter": row[14],
            "source_chapters": _safe_json(row[15], []),
            "user_confirmed": bool(row[16]), "locked": bool(row[17]),
            "map_layer_id": row[18],
        }

        # v4.1 #23 P1 缝合: AI-Reader Entity Card 增强（4 种卡片+面包屑+关系链折叠）.
        # 1) 别名安全标识（委托 name_authority 单一来源）: 每个 alias 附 safety level + is_canonical
        #    → 前端 EntityCardDrawer 可显示"安全/软屏蔽/硬屏蔽"标签
        # 2) 地点形态学 tier（委托 fact_validator 单一来源）: 供 LocationCard 显示层级
        # 3) canonical flag（当前 name == canonical_name 时置 true）: 供面包屑高亮
        try:
            from app.services.name_authority import alias_safety_level
            canonical_name = entity["canonical_name"]
            name = entity["name"]
            aliases_with_safety = []
            for alias in entity["aliases"]:
                aliases_with_safety.append({
                    "alias": alias,
                    "safety": alias_safety_level(alias),  # 0=硬屏蔽 1=软屏蔽 2=安全
                    "is_canonical": alias == canonical_name,
                })
            entity["aliases_with_safety"] = aliases_with_safety
            entity["is_canonical_name"] = name == canonical_name
        except Exception as _e:
            logger.warning(f"[get_entity_detail] 别名安全位计算失败 entity={entity_id}: {_e}")
            entity["aliases_with_safety"] = []
            entity["is_canonical_name"] = True

        # 地点层级 tier（仅 location 类型）
        if entity["entity_type"] == "location":
            try:
                from app.services.fact_validator import classify_location_tier
                entity["location_tier"] = classify_location_tier(name)
            except Exception as _e:
                logger.warning(f"[get_entity_detail] location_tier 计算失败 entity={entity_id}: {_e}")
                entity["location_tier"] = "unknown"

        # 关系列表（含对方名称）
        rel_cursor = await db.execute(
            """SELECT r.id, r.source_id, r.target_id, r.predicate, r.label,
                      r.weight, r.polarity, r.status, r.valid_from_chapter, r.valid_to_chapter,
                      e1.name as source_name, e2.name as target_name
            FROM world_relationships r
            LEFT JOIN world_entities e1 ON r.source_id = e1.id
            LEFT JOIN world_entities e2 ON r.target_id = e2.id
            WHERE (r.source_id = ? OR r.target_id = ?) AND r.status IN ('active', 'proposed')
            ORDER BY r.weight DESC""",
            (entity_id, entity_id),
        )
        relationships = []
        for rr in await rel_cursor.fetchall():
            direction = "out" if rr[1] == entity_id else "in"  # source==本实体 → out
            # relation target name 为"对方"（relation 另一端, 用于卡片显示）
            other_name = rr[11] if rr[1] == entity_id else rr[10]
            other_id = rr[2] if rr[1] == entity_id else rr[1]
            relationships.append({
                "id": rr[0], "source_id": rr[1], "target_id": rr[2],
                "predicate": rr[3], "label": rr[4], "weight": rr[5],
                "polarity": rr[6], "status": rr[7],
                "valid_from_chapter": rr[8], "valid_to_chapter": rr[9],
                "source_name": rr[10], "target_name": rr[11],
                "direction": direction,         # v4.1 #23 新增: 出向/入向标识
                "other_name": other_name,        # v4.1 #23 新增: 对端名称（折叠显示）
                "other_id": other_id,            # v4.1 #23 新增: 对端 id（面包屑跳转）
            })
        entity["relationships"] = relationships

        # v4.1 #23 P1 缝合: 关系按 predicate 分组（卡片折叠）.
        # 前端 EntityCardDrawer 可对"师徒×3、敌对×2"做折叠展示, 而不再一次性铺平所有边.
        from collections import defaultdict as _dd
        rel_by_predicate: Dict[str, List[Dict]] = _dd(list)
        for r in relationships:
            rel_by_predicate[r["predicate"]].append(r)
        entity["relationships_grouped"] = [
            {"predicate": k, "label": (v[0].get("label") or k), "items": v, "count": len(v)}
            for k, v in rel_by_predicate.items()
        ]

        # 百科段落
        sec_cursor = await db.execute(
            "SELECT id, section_key, title, content, sort_order FROM world_entity_sections WHERE entity_id = ? ORDER BY sort_order",
            (entity_id,),
        )
        entity["sections"] = [
            {"id": s[0], "section_key": s[1], "title": s[2], "content": s[3], "sort_order": s[4]}
            for s in await sec_cursor.fetchall()
        ]

        return entity
    finally:
        await db.close()


async def get_relationship_evidence(relationship_id: int) -> List[Dict]:
    """获取关系的所有原文证据。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            """SELECT id, chapter_id, chapter_no, quote, paragraph_index,
                      char_start, char_end, extraction_note, confidence
            FROM world_relation_evidence WHERE relationship_id = ? ORDER BY chapter_no""",
            (relationship_id,),
        )
        return [
            {
                "id": r[0], "chapter_id": r[1], "chapter_no": r[2],
                "quote": r[3], "paragraph_index": r[4],
                "char_start": r[5], "char_end": r[6],
                "extraction_note": r[7], "confidence": r[8],
            }
            for r in await cursor.fetchall()
        ]
    finally:
        await db.close()


# ========== 内部辅助 ==========

async def _get_entity_position(db, entity_id: int, view_type: str) -> Optional[Dict]:
    cursor = await db.execute(
        "SELECT x, y, z, pinned FROM world_entity_positions WHERE entity_id = ? AND view_type = ?",
        (entity_id, view_type),
    )
    row = await cursor.fetchone()
    if row:
        return {"x": row[0], "y": row[1], "z": row[2], "pinned": bool(row[3])}
    return None


async def _add_evidence(db, relationship_id: int, evidence_list: List[Dict]) -> None:
    for ev in evidence_list:
        await db.execute(
            """INSERT INTO world_relation_evidence
                (relationship_id, chapter_id, chapter_no, quote, paragraph_index,
                 char_start, char_end, extraction_note, confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                relationship_id,
                ev.get("chapter_id"),
                ev.get("chapter_no"),
                ev.get("quote", ""),
                ev.get("paragraph_index"),
                ev.get("char_start"),
                ev.get("char_end"),
                ev.get("extraction_note", ""),
                ev.get("confidence", 1.0),
            ),
        )
    await db.commit()


async def _resolve_entity_id(db, novel_id: str, name: str) -> Optional[int]:
    """按名称或别名解析实体 ID。"""
    if not name:
        return None
    cursor = await db.execute(
        "SELECT id FROM world_entities WHERE novel_id = ? AND (name = ? OR canonical_name = ?) LIMIT 1",
        (novel_id, name, name),
    )
    row = await cursor.fetchone()
    if row:
        return row[0]
    # 别名搜索
    cursor = await db.execute(
        "SELECT id, aliases FROM world_entities WHERE novel_id = ? AND entity_status = 'active'",
        (novel_id,),
    )
    for r in await cursor.fetchall():
        aliases = _safe_json(r[1], [])
        if name in aliases:
            return r[0]
    return None


def _infer_role(entity_type: str, importance: int) -> str:
    if entity_type != "character":
        return entity_type
    if importance >= 9:
        return "protagonist"
    if importance >= 6:
        return "supporting"
    return "minor"


def _safe_json(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default

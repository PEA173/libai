"""
Canonical Store API -- 统一创作上下文读取层

设计原则：
- app.db 是创作数据的唯一 Source of Truth
- reader.db 是分析结果的 Source of Truth
- Canonical Store 从两者读取，组装为编辑器所需的统一上下文
- 不创建新数据库，不修改现有表结构
- 单向数据流：Reader 分析 -> Canonical -> Editor Context
"""

import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/canonical", tags=["Canonical Store"])


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


async def _fetch_rows(sql: str, params: tuple, fields: List[str]) -> List[Dict[str, Any]]:
    db = await get_standalone_db()
    try:
        cursor = await db.execute(sql, params)
        rows = await cursor.fetchall()
        return [dict(zip(fields, row)) for row in rows]
    finally:
        await db.close()


async def _fetch_one(sql: str, params: tuple, fields: List[str]) -> Optional[Dict[str, Any]]:
    db = await get_standalone_db()
    try:
        cursor = await db.execute(sql, params)
        row = await cursor.fetchone()
        return dict(zip(fields, row)) if row else None
    finally:
        await db.close()


# ============================================================
# GET /api/canonical/{novel_id}/context
# 编辑器完整上下文 -- 一次请求获取所有创作所需数据
# ============================================================

@router.get("/{novel_id}/context")
async def get_editor_context(
    novel_id: str,
    chapter_num: Optional[int] = Query(None, description="当前章节号（用于过滤相关数据）"),
):
    """
    统一编辑器上下文 API。
    返回结构：
    {
      "characters": [...],       // 人物列表（含别名、能力、关系摘要）
      "relationships": [...],    // 人物关系
      "world_entities": [...],   // 世界实体（势力、地点、物品等）
      "world_settings": [...],   // 世界设定
      "timeline": [...],         // 时间线事件
      "conflicts": [...],        // 冲突检测结果
      "summary": {               // 统计摘要
        "character_count": N,
        "relationship_count": N,
        "world_entity_count": N,
        "timeline_count": N,
        "conflict_count": N
      }
    }
    """
    try:
        characters = await _get_characters(novel_id)
        relationships = await _get_relationships(novel_id)
        world_entities = await _get_world_entities(novel_id)
        world_settings = await _get_world_settings(novel_id)
        timeline = await _get_timeline(novel_id, chapter_num)
        conflicts = await _get_conflicts(novel_id)

        return _ok({
            "characters": characters,
            "relationships": relationships,
            "world_entities": world_entities,
            "world_settings": world_settings,
            "timeline": timeline,
            "conflicts": conflicts,
            "summary": {
                "character_count": len(characters),
                "relationship_count": len(relationships),
                "world_entity_count": len(world_entities),
                "timeline_count": len(timeline),
                "conflict_count": len(conflicts),
            }
        })
    except Exception as e:
        logger.error(f"[canonical] get_editor_context failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# GET /api/canonical/{novel_id}/characters
# 人物数据（app.db characters + reader.db 分析增强）
# ============================================================

@router.get("/{novel_id}/characters")
async def get_characters(novel_id: str):
    """人物列表（含 reader 分析增强的别名、能力等）。"""
    try:
        characters = await _get_characters(novel_id)
        return _ok(characters)
    except Exception as e:
        logger.error(f"[canonical] get_characters failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_characters(novel_id: str) -> List[Dict[str, Any]]:
    """从 app.db 读取人物，合并 entity_dictionary 别名解析结果。"""
    rows = await _fetch_rows(
        "SELECT id, name, alias, description, personality, background, "
        "cognitive_state, stress_state, avatar, faction, identity, importance, "
        "status, created_at, updated_at "
        "FROM characters WHERE novel_id = ? AND (status IS NULL OR status = 'active') "
        "ORDER BY id ASC",
        (novel_id,),
        ["id", "name", "alias", "description", "personality", "background",
         "cognitive_state", "stress_state", "avatar", "faction", "identity",
         "importance", "status", "created_at", "updated_at"],
    )

    resolved_aliases = await _get_resolved_aliases(novel_id)

    for char in rows:
        name = char.get("name", "")
        if name in resolved_aliases:
            char["analyzed_aliases"] = resolved_aliases[name]
        else:
            char["analyzed_aliases"] = []

    return rows


async def _get_resolved_aliases(novel_id: str) -> Dict[str, List[str]]:
    """从 entity_dictionary 读取解析后的别名映射 (P1-1)。
    优先使用 entity_dictionary 中的 canonical_name + aliases（别名解析回写）。
    如果 entity_dictionary 没有解析结果，回退到 reader.db 的原始别名。
    """
    rows = await _fetch_rows(
        "SELECT name, canonical_name, aliases FROM entity_dictionary "
        "WHERE novel_id = ? AND canonical_name != '' AND canonical_name IS NOT NULL",
        (novel_id,),
        ["name", "canonical_name", "aliases"],
    )

    if rows:
        result: Dict[str, List[str]] = {}
        for row in rows:
            name = row["name"]
            canonical = row["canonical_name"]
            aliases_raw = row["aliases"]
            try:
                aliases = json.loads(aliases_raw) if isinstance(aliases_raw, str) else (aliases_raw or [])
            except (json.JSONDecodeError, TypeError):
                aliases = []

            if canonical not in result:
                result[canonical] = []
            result[canonical].extend([a for a in aliases if a != canonical])
            if name != canonical:
                result[canonical].append(name)

        for k in result:
            result[k] = list(set(result[k]))

        return result

    return await _get_reader_aliases(novel_id)


async def _get_reader_aliases(novel_id: str) -> Dict[str, List[str]]:
    """从 reader.db entity_dictionary 读取别名映射。"""
    try:
        reader_novel_id = f"bridge-{novel_id}"
        rows = await _fetch_rows(
            "SELECT name, aliases FROM entity_dictionary "
            "WHERE novel_id = ? AND entity_type = 'person'",
            (reader_novel_id,),
            ["name", "aliases"],
        )
        result = {}
        for row in rows:
            name = row.get("name", "")
            aliases_raw = row.get("aliases", "[]")
            try:
                aliases = json.loads(aliases_raw) if isinstance(aliases_raw, str) else aliases_raw
            except (json.JSONDecodeError, TypeError):
                aliases = []
            if name and aliases:
                result[name] = aliases
        return result
    except Exception:
        return {}


# ============================================================
# GET /api/canonical/{novel_id}/relationships
# 人物关系（app.db character_relationships + world_relationships）
# ============================================================

@router.get("/{novel_id}/relationships")
async def get_relationships(novel_id: str):
    """人物关系列表。"""
    try:
        relationships = await _get_relationships(novel_id)
        return _ok(relationships)
    except Exception as e:
        logger.error(f"[canonical] get_relationships failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_relationships(novel_id: str) -> List[Dict[str, Any]]:
    """从 app.db 读取人物关系。"""
    rows = await _fetch_rows(
        "SELECT cr.id, cr.source_character_id, cr.target_character_id, "
        "cr.relation_type, cr.affinity_score, cr.description, "
        "c1.name as source_name, c2.name as target_name "
        "FROM character_relationships cr "
        "LEFT JOIN characters c1 ON cr.source_character_id = c1.id "
        "LEFT JOIN characters c2 ON cr.target_character_id = c2.id "
        "WHERE cr.novel_id = ? ORDER BY cr.id ASC",
        (novel_id,),
        ["id", "source_character_id", "target_character_id", "relation_type",
         "affinity_score", "description", "source_name", "target_name"],
    )

    if not rows:
        rows = await _fetch_rows(
            "SELECT wr.id, wr.source_id, wr.target_id, wr.relation_type, "
            "wr.label, wr.weight, wr.description, "
            "we1.name as source_name, we2.name as target_name "
            "FROM world_relationships wr "
            "LEFT JOIN world_entities we1 ON wr.source_id = we1.id "
            "LEFT JOIN world_entities we2 ON wr.target_id = we2.id "
            "WHERE wr.novel_id = ? AND wr.status = 'active' "
            "ORDER BY wr.id ASC",
            (novel_id,),
            ["id", "source_id", "target_id", "relation_type",
             "label", "weight", "description", "source_name", "target_name"],
        )

    return rows


# ============================================================
# GET /api/canonical/{novel_id}/world
# 世界实体 + 世界设定
# ============================================================

@router.get("/{novel_id}/world")
async def get_world(novel_id: str):
    """世界实体和设定。"""
    try:
        entities = await _get_world_entities(novel_id)
        settings = await _get_world_settings(novel_id)
        return _ok({"entities": entities, "settings": settings})
    except Exception as e:
        logger.error(f"[canonical] get_world failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_world_entities(novel_id: str) -> List[Dict[str, Any]]:
    """从 app.db 读取世界实体（势力、地点、物品等）。"""
    return await _fetch_rows(
        "SELECT id, entity_type, name, canonical_name, aliases, summary, "
        "description, properties, importance, source_chapters, "
        "auto_extracted, confidence, last_seen_chapter "
        "FROM world_entities "
        "WHERE novel_id = ? AND entity_status = 'active' "
        "ORDER BY importance DESC, id ASC",
        (novel_id,),
        ["id", "entity_type", "name", "canonical_name", "aliases", "summary",
         "description", "properties", "importance", "source_chapters",
         "auto_extracted", "confidence", "last_seen_chapter"],
    )


async def _get_world_settings(novel_id: str) -> List[Dict[str, Any]]:
    """从 app.db 读取世界设定。"""
    return await _fetch_rows(
        "SELECT id, category, name, description, rules, map_type, "
        "node_type, parent_id, status "
        "FROM world_settings "
        "WHERE novel_id = ? AND (status IS NULL OR status = 'active') "
        "ORDER BY id ASC",
        (novel_id,),
        ["id", "category", "name", "description", "rules", "map_type",
         "node_type", "parent_id", "status"],
    )


# ============================================================
# GET /api/canonical/{novel_id}/timeline
# 时间线事件
# ============================================================

@router.get("/{novel_id}/timeline")
async def get_timeline(
    novel_id: str,
    chapter_num: Optional[int] = Query(None, description="过滤此章节及之前的事件"),
):
    """时间线事件列表。"""
    try:
        timeline = await _get_timeline(novel_id, chapter_num)
        return _ok(timeline)
    except Exception as e:
        logger.error(f"[canonical] get_timeline failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_timeline(novel_id: str, chapter_num: Optional[int] = None) -> List[Dict[str, Any]]:
    """从 app.db 读取时间线事件。"""
    sql = (
        "SELECT id, title, description, time_label, chapter, event_type, "
        "sort_order, importance, caused_by, emotion_intensity, emotion_type "
        "FROM timeline_events WHERE novel_id = ? "
    )
    params: tuple = (novel_id,)
    if chapter_num is not None:
        sql += " AND (chapter IS NULL OR CAST(chapter AS INTEGER) <= ?) "
        params = params + (chapter_num,)
    sql += " ORDER BY sort_order ASC, id ASC LIMIT 200"
    return await _fetch_rows(
        sql, params,
        ["id", "title", "description", "time_label", "chapter", "event_type",
         "sort_order", "importance", "caused_by", "emotion_intensity", "emotion_type"],
    )


# ============================================================
# GET /api/canonical/{novel_id}/conflicts
# 冲突检测（来自 reader.db 分析结果）
# ============================================================

@router.get("/{novel_id}/conflicts")
async def get_conflicts(novel_id: str):
    """冲突检测结果（reader 分析）。"""
    try:
        conflicts = await _get_conflicts(novel_id)
        return _ok(conflicts)
    except Exception as e:
        logger.error(f"[canonical] get_conflicts failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_conflicts(novel_id: str) -> List[Dict[str, Any]]:
    """从 reader.db 读取冲突检测结果。"""
    try:
        reader_novel_id = f"bridge-{novel_id}"
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                "SELECT novel_id FROM novels WHERE id = ?",
                (reader_novel_id,),
            )
            if not await cursor.fetchone():
                return []
        finally:
            await db.close()

        try:
            import httpx
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    f"http://localhost:8000/api/reader/novels/{reader_novel_id}/conflicts"
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("data", {}).get("conflicts", [])
        except Exception as exc:
            logger.debug("[canonical] Suppressed: %s", exc)

        return []
    except Exception:
        return []


# ============================================================
# POST /api/canonical/{novel_id}/sync
# 手动触发 Reader 到 Canonical 同步
# ============================================================

@router.post("/{novel_id}/sync")
async def trigger_sync(novel_id: str):
    """
    触发 Reader 分析结果到 Canonical Store 同步。
    同步内容：
    - reader.db entity_dictionary -> app.db entity_dictionary
    - reader.db chapter_facts -> app.db world_entities (新实体)
    - reader.db chapter_facts -> app.db character_relationships (新关系)
    """
    try:
        from app.services.canonical_sync import sync_reader_to_canonical
        result = await sync_reader_to_canonical(novel_id)
        return _ok(result)
    except Exception as e:
        logger.error(f"[canonical] sync failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# GET /api/canonical/{novel_id}/aliases
# 别名解析结果（含 entity_id）
# ============================================================

@router.get("/{novel_id}/aliases")
async def get_aliases(novel_id: str):
    """
    返回别名解析结果。
    格式:
    {
      "萧少爷": {"canonical_name": "萧炎", "entity_id": "123"},
      "炎帝": {"canonical_name": "萧炎", "entity_id": "123"}
    }
    """
    try:
        aliases = await _get_aliases(novel_id)
        return _ok(aliases)
    except Exception as e:
        logger.error(f"[canonical] get_aliases failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_aliases(novel_id: str) -> Dict[str, Dict[str, Any]]:
    """从 entity_dictionary 读取别名解析结果。"""
    rows = await _fetch_rows(
        "SELECT id, name, canonical_name, aliases FROM entity_dictionary "
        "WHERE novel_id = ? AND canonical_name != '' AND canonical_name IS NOT NULL",
        (novel_id,),
        ["id", "name", "canonical_name", "aliases"],
    )

    result: Dict[str, Dict[str, Any]] = {}

    for row in rows:
        name = row["name"]
        canonical = row["canonical_name"]
        eid = row["id"]
        aliases_raw = row["aliases"]

        if name == canonical:
            continue

        result[name] = {
            "canonical_name": canonical,
            "entity_id": eid,
        }

        try:
            aliases = json.loads(aliases_raw) if isinstance(aliases_raw, str) else (aliases_raw or [])
        except (json.JSONDecodeError, TypeError):
            aliases = []

        for alias in aliases:
            if alias and alias != canonical and alias not in result:
                result[alias] = {
                    "canonical_name": canonical,
                    "entity_id": eid,
                }

    return result


# ============================================================
# POST /api/canonical/{novel_id}/entity-merge
# 受控实体合并（不删除行，只重定向引用）
# ============================================================


class EntityMergeRequest(BaseModel):
    source_entity_ids: list[int]
    target_entity_id: int
    reason: str = ""

@router.post("/{novel_id}/entity-merge")
async def entity_merge(novel_id: str, body: EntityMergeRequest):
    """
    受控实体合并：将多个 entity_dictionary 条目合并到一个 canonical 实体。
    P1-2 约束：
    - 不删除任何 entity row
    - 只更新 canonical_name + aliases 字段
    - 记录合并审计日志（保留原始 ID 可追溯性）
    - 合并后所有 source 的 canonical_name 指向 target
    """
    try:
        result = await _entity_merge(
            novel_id,
            body.source_entity_ids,
            body.target_entity_id,
            body.reason,
        )
        return _ok(result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[canonical] entity_merge failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _entity_merge(
    novel_id: str,
    source_entity_ids: list[int],
    target_entity_id: int,
    reason: str,
) -> Dict[str, Any]:
    """受控实体合并实现。"""
    if target_entity_id not in source_entity_ids:
        raise ValueError("target_entity_id 必须包含在 source_entity_ids 中")

    app_db = await get_standalone_db()
    try:
        placeholders = ",".join("?" * len(source_entity_ids))
        cursor = await app_db.execute(
            f"SELECT id, name, canonical_name, aliases FROM entity_dictionary "
            f"WHERE novel_id = ? AND id IN ({placeholders})",
            (novel_id, *source_entity_ids),
        )
        entities = await cursor.fetchall()

        if len(entities) != len(source_entity_ids):
            raise ValueError("部分实体不存在")

        target_row = None
        for row in entities:
            if row[0] == target_entity_id:
                target_row = row
                break

        if not target_row:
            raise ValueError(f"target entity {target_entity_id} 不存在")

        target_name = target_row[1]
        target_aliases_raw = target_row[3]
        try:
            target_aliases = json.loads(target_aliases_raw) if target_aliases_raw else []
        except (json.JSONDecodeError, TypeError):
            target_aliases = []

        merged_aliases = set(target_aliases)
        source_names = []

        for row in entities:
            eid, name, canonical, aliases_raw = row
            if eid == target_entity_id:
                continue

            source_names.append(name)

            try:
                source_aliases = json.loads(aliases_raw) if aliases_raw else []
            except (json.JSONDecodeError, TypeError):
                source_aliases = []
            merged_aliases.update(source_aliases)
            merged_aliases.add(name)

            await app_db.execute(
                "UPDATE entity_dictionary SET canonical_name = ?, aliases = '[]' "
                "WHERE id = ?",
                (target_name, eid),
            )

        merged_aliases.discard(target_name)
        merged_aliases_list = list(merged_aliases)

        await app_db.execute(
            "UPDATE entity_dictionary SET canonical_name = ?, aliases = ? "
            "WHERE id = ?",
            (target_name, json.dumps(merged_aliases_list, ensure_ascii=False), target_entity_id),
        )

        await app_db.execute(
            "INSERT INTO entity_merge_log "
            "(novel_id, source_entity_ids, target_entity_id, target_entity_name, "
            "merged_aliases, reason) VALUES (?, ?, ?, ?, ?, ?)",
            (novel_id, json.dumps(source_entity_ids), target_entity_id, target_name,
             json.dumps(merged_aliases_list, ensure_ascii=False), reason),
        )

        await app_db.commit()

        propagation_stats = {}
        try:
            from app.canonical.propagation import propagate_merge
            propagation_stats = await propagate_merge(
                novel_id, source_entity_ids, target_entity_id, target_name,
            )
        except Exception as e:
            logger.warning(f"[canonical] merge propagation failed: {e}")

        return {
            "merged": True,
            "target_entity_id": target_entity_id,
            "target_entity_name": target_name,
            "source_names_merged": source_names,
            "aliases_added": merged_aliases_list,
            "reason": reason,
            "propagation": propagation_stats,
        }

    finally:
        await app_db.close()


# ============================================================
# GET /api/canonical/{novel_id}/merge-log
# 实体合并审计日志
# ============================================================

@router.get("/{novel_id}/merge-log")
async def get_merge_log(novel_id: str):
    """实体合并审计日志（保留原始 ID 可追溯性）。"""
    try:
        log = await _get_merge_log(novel_id)
        return _ok(log)
    except Exception as e:
        logger.error(f"[canonical] get_merge_log failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_merge_log(novel_id: str) -> List[Dict[str, Any]]:
    """读取实体合并审计日志。"""
    rows = await _fetch_rows(
        "SELECT id, source_entity_ids, target_entity_id, target_entity_name, "
        "merged_aliases, reason, created_at "
        "FROM entity_merge_log WHERE novel_id = ? ORDER BY created_at DESC",
        (novel_id,),
        ["id", "source_entity_ids", "target_entity_id", "target_entity_name",
         "merged_aliases", "reason", "created_at"],
    )

    for row in rows:
        try:
            row["source_entity_ids"] = json.loads(row["source_entity_ids"])
        except (json.JSONDecodeError, TypeError):
            row["source_entity_ids"] = []
        try:
            row["merged_aliases"] = json.loads(row["merged_aliases"])
        except (json.JSONDecodeError, TypeError):
            row["merged_aliases"] = []

    return rows


# ============================================================
# GET /api/canonical/{novel_id}/encyclopedia
# 百科实体列表 (Hybrid: Canonical 提供身份, Reader 提供内容)
# ============================================================

@router.get("/{novel_id}/encyclopedia")
async def get_canonical_encyclopedia(
    novel_id: str,
    entity_type: Optional[str] = Query(None, description="按类型过滤: character,location,faction,item,concept"),
):
    """
    Canonical 百科实体列表。
    Hybrid 模式：
    - Canonical 提供: entity_id, canonical_name, aliases, type, importance
    - Reader 提供: description, profile (通过 entity aggregator 按需加载)

    前端可以：
    1. 先从本端点获取实体列表
    2. 再按需调用 Reader /entities/{name} 获取富文本 profile
    """
    try:
        result = await _get_canonical_encyclopedia(novel_id, entity_type)
        return _ok(result)
    except Exception as e:
        logger.error(f"[canonical] get_canonical_encyclopedia failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _get_canonical_encyclopedia(
    novel_id: str,
    entity_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Canonical 百科实体列表实现。"""
    app_db = await get_standalone_db()
    try:
        entries = []

        type_filter = ""
        params: list = [novel_id]
        if entity_type:
            type_filter = " AND entity_type = ?"
            params.append(entity_type)

        cursor = await app_db.execute(
            f"SELECT id, name, entity_type, canonical_name, aliases, confidence "
            f"FROM entity_dictionary WHERE novel_id = ?{type_filter} "
            f"ORDER BY name",
            params,
        )
        async for row in cursor:
            eid, name, etype, canonical, aliases_raw, conf = row
            try:
                aliases = json.loads(aliases_raw) if aliases_raw else []
            except (json.JSONDecodeError, TypeError):
                aliases = []

            entries.append({
                "entity_id": eid,
                "name": name,
                "canonical_name": canonical or name,
                "entity_type": etype or "unknown",
                "aliases": aliases,
                "confidence": conf or 1.0,
                "source": "entity_dictionary",
            })

        if not entity_type or entity_type in ("item", "faction", "concept", "location"):
            we_params: list = [novel_id]
            we_type_filter = ""
            if entity_type:
                we_type_filter = " AND entity_type = ?"
                we_params.append(entity_type)
            else:
                we_type_filter = " AND entity_type IN ('item', 'faction', 'concept', 'location')"

            cursor = await app_db.execute(
                f"SELECT id, name, entity_type, canonical_name, aliases "
                f"FROM world_entities WHERE novel_id = ?{we_type_filter} "
                f"ORDER BY name",
                we_params,
            )
            async for row in cursor:
                eid, name, etype, canonical, aliases_raw = row
                if any(e["name"] == name for e in entries):
                    continue
                try:
                    aliases = json.loads(aliases_raw) if aliases_raw else []
                except (json.JSONDecodeError, TypeError):
                    aliases = []

                entries.append({
                    "entity_id": eid,
                    "name": name,
                    "canonical_name": canonical or name,
                    "entity_type": etype or "unknown",
                    "aliases": aliases,
                    "confidence": 1.0,
                    "source": "world_entities",
                })

        type_counts = {}
        for e in entries:
            t = e["entity_type"]
            type_counts[t] = type_counts.get(t, 0) + 1

        return {
            "entries": entries,
            "total": len(entries),
            "type_counts": type_counts,
        }

    finally:
        await app_db.close()


# ============================================================
# GET /api/canonical/{novel_id}/resolve?q=
# 统一实体解析
# ============================================================

@router.get("/{novel_id}/resolve")
async def resolve_entity(
    novel_id: str,
    q: str = Query(..., description="要解析的实体名称"),
    entity_type: Optional[str] = Query(None, description="实体类型过滤"),
):
    """
    统一实体解析：输入文本名称，输出 canonical entity。
    解析优先级：
    1. canonical_name 精确匹配
    2. aliases 匹配
    3. entity_dictionary name 精确匹配
    4. world_entities name 精确匹配
    5. fuzzy 匹配
    """
    try:
        from app.canonical.resolver import resolve_entity as _resolve
        result = await _resolve(novel_id, q, entity_type)
        if result:
            return _ok(result.to_dict())
        return _ok(None)
    except Exception as e:
        logger.error(f"[canonical] resolve_entity failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# POST /api/canonical/{novel_id}/propagate
# 合并传播
# ============================================================

class PropagateRequest(BaseModel):
    source_entity_ids: list[int]
    target_entity_id: int
    target_entity_name: str


@router.post("/{novel_id}/propagate")
async def propagate_merge_endpoint(novel_id: str, body: PropagateRequest):
    """
    手动触发合并传播：将合并结果传播到所有子系统。
    通常在 entity-merge 后自动调用，此端点用于手动重试。
    """
    try:
        from app.canonical.propagation import propagate_merge
        result = await propagate_merge(
            novel_id,
            body.source_entity_ids,
            body.target_entity_id,
            body.target_entity_name,
        )
        return _ok(result)
    except Exception as e:
        logger.error(f"[canonical] propagate_merge failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))
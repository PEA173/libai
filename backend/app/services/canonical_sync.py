"""
Canonical Sync Service — Reader 分析结果 → Canonical Store 单向同步

职责：
- 从 reader.db 读取 LLM 分析结果
- 写入 app.db 的 world_* 表（Canonical Store）
- 不修改 reader.db
- 不创建新数据库

同步内容：
1. entity_dictionary → app.db entity_dictionary (新实体)
2. chapter_facts.fact_json → app.db world_entities (新世界实体)
3. chapter_facts.fact_json → app.db character_relationships (新关系)
4. chapter_facts.fact_json → app.db timeline_events (新事件)
5. alias resolution → entity_dictionary canonical_name + aliases (别名解析回写)
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiosqlite

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


async def sync_reader_to_canonical(novel_id: str) -> Dict[str, Any]:
    """
    主同步入口：Reader 分析结果 → Canonical Store。

    返回同步统计。
    """
    stats = {
        "entities_synced": 0,
        "relationships_synced": 0,
        "events_synced": 0,
        "aliases_synced": 0,
        "profiles_synced": 0,
        "items_synced": 0,
        "factions_synced": 0,
        "errors": [],
    }

    reader_novel_id = f"bridge-{novel_id}"

    # 检查 reader.db 中是否存在该小说
    if not await _reader_novel_exists(reader_novel_id):
        stats["errors"].append(f"Reader novel {reader_novel_id} not found")
        return stats

    # 1. 同步实体字典
    try:
        aliases_synced = await _sync_entity_dictionary(novel_id, reader_novel_id)
        stats["aliases_synced"] = aliases_synced
    except Exception as e:
        logger.error(f"[canonical_sync] entity_dictionary sync failed: {e}")
        stats["errors"].append(f"entity_dictionary: {str(e)}")

    # 2. 同步章节事实 → 世界实体
    try:
        entities_synced = await _sync_chapter_facts_to_entities(novel_id, reader_novel_id)
        stats["entities_synced"] = entities_synced
    except Exception as e:
        logger.error(f"[canonical_sync] chapter_facts→entities sync failed: {e}")
        stats["errors"].append(f"chapter_facts→entities: {str(e)}")

    # 3. 同步章节事实 → 关系
    try:
        relationships_synced = await _sync_chapter_facts_to_relationships(novel_id, reader_novel_id)
        stats["relationships_synced"] = relationships_synced
    except Exception as e:
        logger.error(f"[canonical_sync] chapter_facts→relationships sync failed: {e}")
        stats["errors"].append(f"chapter_facts→relationships: {str(e)}")

    # 4. 同步章节事实 → 时间线事件
    try:
        events_synced = await _sync_chapter_facts_to_timeline(novel_id, reader_novel_id)
        stats["events_synced"] = events_synced
    except Exception as e:
        logger.error(f"[canonical_sync] chapter_facts→timeline sync failed: {e}")
        stats["errors"].append(f"chapter_facts→timeline: {str(e)}")

    # 5. 别名解析回写 (P1-1): Reader alias map → entity_dictionary canonical_name + aliases
    try:
        alias_resolution = await _resolve_aliases(novel_id, reader_novel_id)
        stats["alias_resolution"] = alias_resolution
    except Exception as e:
        logger.error(f"[canonical_sync] alias resolution failed: {e}")
        stats["errors"].append(f"alias_resolution: {str(e)}")

    # 6. 同步人物档案 → characters 表 (补充 canonical_name + description)
    try:
        profiles_synced = await _sync_character_profiles(novel_id, reader_novel_id)
        stats["profiles_synced"] = profiles_synced
    except Exception as e:
        logger.error(f"[canonical_sync] character profiles sync failed: {e}")
        stats["errors"].append(f"character_profiles: {str(e)}")

    # 7. 同步物品事件 → world_entities (item 类型)
    try:
        items_synced = await _sync_item_events(novel_id, reader_novel_id)
        stats["items_synced"] = items_synced
    except Exception as e:
        logger.error(f"[canonical_sync] item events sync failed: {e}")
        stats["errors"].append(f"item_events: {str(e)}")

    # 8. 同步组织成员事件 → world_entities (faction 补充)
    try:
        factions_synced = await _sync_faction_members(novel_id, reader_novel_id)
        stats["factions_synced"] = factions_synced
    except Exception as e:
        logger.error(f"[canonical_sync] faction members sync failed: {e}")
        stats["errors"].append(f"faction_members: {str(e)}")

    logger.info(f"[canonical_sync] completed for {novel_id}: {stats}")
    return stats


async def _reader_novel_exists(reader_novel_id: str) -> bool:
    """检查 reader.db 中是否存在该小说。"""
    try:
        from app.core.paths import DATA_DIR
        reader_db_path = DATA_DIR / "reader.db"
        async with aiosqlite.connect(str(reader_db_path)) as db:
            cursor = await db.execute(
                "SELECT 1 FROM novels WHERE id = ?", (reader_novel_id,)
            )
            return await cursor.fetchone() is not None
    except Exception:
        return False


# ============================================================
# 1. 同步 entity_dictionary
# ============================================================

async def _sync_entity_dictionary(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db entity_dictionary 同步到 app.db entity_dictionary。

    只添加新实体，不覆盖已存在的。
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT name, entity_type, frequency, confidence, aliases "
            "FROM entity_dictionary WHERE novel_id = ?",
            (reader_novel_id,),
        )
        reader_entities = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        for name, entity_type, frequency, confidence, aliases_raw in reader_entities:
            if not name:
                continue

            # 检查 app.db 中是否已存在
            existing = await app_db.execute(
                "SELECT 1 FROM entity_dictionary WHERE novel_id = ? AND name = ?",
                (novel_id, name),
            )
            if await existing.fetchone():
                continue

            # 插入新实体
            try:
                await app_db.execute(
                    "INSERT INTO entity_dictionary "
                    "(novel_id, name, entity_type, frequency, confidence, aliases, source, tier) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'reader_analysis', 'auto')",
                    (novel_id, name, entity_type or 'unknown', frequency or 0,
                     confidence or 'medium', aliases_raw or '[]'),
                )
                synced += 1
            except Exception as e:
                logger.warning(f"[canonical_sync] failed to insert entity {name}: {e}")

        await app_db.commit()
    finally:
        await app_db.close()

    return synced


# ============================================================
# 2. 同步 chapter_facts → world_entities
# ============================================================

async def _sync_chapter_facts_to_entities(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db chapter_facts 提取新实体，写入 app.db world_entities。

    提取类型：location, org, item, concept
    人物不写入 world_entities（人物在 characters 表中管理）
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT fact_json FROM chapter_facts WHERE novel_id = ? "
            "ORDER BY chapter_id ASC",
            (reader_novel_id,),
        )
        facts_rows = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        for (fact_json_raw,) in facts_rows:
            try:
                fact = json.loads(fact_json_raw) if isinstance(fact_json_raw, str) else fact_json_raw
            except (json.JSONDecodeError, TypeError):
                continue

            # 提取地点
            for loc in fact.get("locations", []):
                name = loc.get("name", "")
                if not name:
                    continue
                if await _entity_exists(app_db, novel_id, name):
                    continue
                await app_db.execute(
                    "INSERT INTO world_entities "
                    "(novel_id, entity_type, name, summary, description, "
                    "auto_extracted, confidence, provenance) "
                    "VALUES (?, 'location', ?, ?, ?, 1, 0.8, 'reader_analysis')",
                    (novel_id, name, loc.get("description", ""),
                     json.dumps(loc, ensure_ascii=False)),
                )
                synced += 1

            # 提取组织
            for org_event in fact.get("org_events", []):
                name = org_event.get("org_name", "")
                if not name:
                    continue
                if await _entity_exists(app_db, novel_id, name):
                    continue
                await app_db.execute(
                    "INSERT INTO world_entities "
                    "(novel_id, entity_type, name, summary, "
                    "auto_extracted, confidence, provenance) "
                    "VALUES (?, 'faction', ?, ?, 1, 0.7, 'reader_analysis')",
                    (novel_id, name, org_event.get("description", "")),
                )
                synced += 1

            # 提取概念
            for concept in fact.get("new_concepts", []):
                name = concept.get("name", "")
                if not name:
                    continue
                if await _entity_exists(app_db, novel_id, name):
                    continue
                await app_db.execute(
                    "INSERT INTO world_entities "
                    "(novel_id, entity_type, name, summary, "
                    "auto_extracted, confidence, provenance) "
                    "VALUES (?, 'concept', ?, ?, 1, 0.7, 'reader_analysis')",
                    (novel_id, name, concept.get("definition", "")),
                )
                synced += 1

        await app_db.commit()
    finally:
        await app_db.close()

    return synced


async def _entity_exists(db: aiosqlite.Connection, novel_id: str, name: str) -> bool:
    """检查 world_entities 中是否已存在同名实体。"""
    cursor = await db.execute(
        "SELECT 1 FROM world_entities WHERE novel_id = ? AND name = ?",
        (novel_id, name),
    )
    return await cursor.fetchone() is not None


# ============================================================
# 3. 同步 chapter_facts → character_relationships
# ============================================================

async def _sync_chapter_facts_to_relationships(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db chapter_facts 提取关系，写入 app.db character_relationships。

    只处理两个 person 之间的关系。
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT fact_json FROM chapter_facts WHERE novel_id = ? "
            "ORDER BY chapter_id ASC",
            (reader_novel_id,),
        )
        facts_rows = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        # 获取人物名称 → ID 映射
        char_cursor = await app_db.execute(
            "SELECT id, name FROM characters WHERE novel_id = ?",
            (novel_id,),
        )
        char_rows = await char_cursor.fetchall()
        char_name_to_id = {name: cid for cid, name in char_rows}

        for (fact_json_raw,) in facts_rows:
            try:
                fact = json.loads(fact_json_raw) if isinstance(fact_json_raw, str) else fact_json_raw
            except (json.JSONDecodeError, TypeError):
                continue

            for rel in fact.get("relationships", []):
                person_a = rel.get("person_a", "")
                person_b = rel.get("person_b", "")
                relation_type = rel.get("relation_type", "related")

                if not person_a or not person_b:
                    continue

                # 查找两个人物的 ID
                id_a = char_name_to_id.get(person_a)
                id_b = char_name_to_id.get(person_b)

                # 如果人物不存在，尝试从 alias 匹配
                if not id_a:
                    id_a = await _find_character_by_alias(app_db, novel_id, person_a)
                if not id_b:
                    id_b = await _find_character_by_alias(app_db, novel_id, person_b)

                if not id_a or not id_b:
                    continue
                if id_a == id_b:
                    continue

                # 检查是否已存在
                existing = await app_db.execute(
                    "SELECT 1 FROM character_relationships "
                    "WHERE novel_id = ? AND source_character_id = ? AND target_character_id = ?",
                    (novel_id, id_a, id_b),
                )
                if await existing.fetchone():
                    continue

                # 插入新关系
                await app_db.execute(
                    "INSERT INTO character_relationships "
                    "(novel_id, source_character_id, target_character_id, "
                    "relation_type, description) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (novel_id, id_a, id_b, relation_type,
                     rel.get("evidence", "")),
                )
                synced += 1

        await app_db.commit()
    finally:
        await app_db.close()

    return synced


async def _find_character_by_alias(
    db: aiosqlite.Connection, novel_id: str, alias: str
) -> Optional[int]:
    """通过别名查找人物 ID。"""
    cursor = await db.execute(
        "SELECT id FROM characters WHERE novel_id = ? AND alias LIKE ?",
        (novel_id, f"%{alias}%"),
    )
    row = await cursor.fetchone()
    return row[0] if row else None


# ============================================================
# 5. 别名解析回写 (P1-1)
# ============================================================

async def _resolve_aliases(novel_id: str, reader_novel_id: str) -> Dict[str, Any]:
    """
    别名解析回写：Reader alias map → entity_dictionary canonical_name + aliases。

    复用 Reader 的 alias_resolver.build_alias_map() 作为解析来源，
    但结果持久化到 Canonical Store (app.db entity_dictionary)，
    不让 Reader alias map 成为永久真相源。

    P1-1 约束：
    - 不删除任何 entity row
    - 不合并任何 entity row
    - 只回写 canonical_name + aliases 字段
    """
    result = {
        "entities_updated": 0,
        "alias_groups_found": 0,
        "total_aliases_resolved": 0,
    }

    # 1. 获取 Reader alias map (解析来源)
    try:
        from app.reader_v2.services.alias_resolver import build_alias_map
        alias_map = await build_alias_map(novel_id)
    except Exception as e:
        logger.warning(f"[alias_resolution] Failed to build alias map: {e}")
        alias_map = {}

    if not alias_map:
        logger.info(f"[alias_resolution] No alias map for novel {novel_id}")
        return result

    # 构建反向映射: canonical → [alias1, alias2, ...]
    canonical_to_aliases: Dict[str, List[str]] = {}
    for alias, canonical in alias_map.items():
        canonical_to_aliases.setdefault(canonical, []).append(alias)

    result["alias_groups_found"] = len(canonical_to_aliases)

    # 2. 回写 entity_dictionary (不删除、不合并)
    app_db = await get_standalone_db()
    try:
        # 读取当前 entity_dictionary
        cursor = await app_db.execute(
            "SELECT id, name, canonical_name, aliases FROM entity_dictionary "
            "WHERE novel_id = ?",
            (novel_id,),
        )
        entities = await cursor.fetchall()

        for eid, name, current_canonical, current_aliases_raw in entities:
            # 查找此 name 在 alias map 中的 canonical
            canonical = alias_map.get(name)

            if canonical and canonical != name:
                # 此 entity 是某个 canonical 的 alias
                new_canonical = canonical
                # 合并 aliases: 现有 + 新解析的
                existing_aliases = json.loads(current_aliases_raw) if current_aliases_raw else []
                # 获取同一 canonical group 的所有 aliases
                group_aliases = canonical_to_aliases.get(canonical, [])
                merged_aliases = list(set(existing_aliases + group_aliases + [name]))
                # 移除 canonical 自身
                if new_canonical in merged_aliases:
                    merged_aliases.remove(new_canonical)
            elif name in canonical_to_aliases:
                # 此 entity 是 canonical (有其他 alias 指向它)
                new_canonical = name
                existing_aliases = json.loads(current_aliases_raw) if current_aliases_raw else []
                group_aliases = canonical_to_aliases.get(name, [])
                merged_aliases = list(set(existing_aliases + group_aliases))
                # 移除自身
                if name in merged_aliases:
                    merged_aliases.remove(name)
            else:
                # 此 entity 不在 alias map 中，保持不变
                continue

            # 回写 (只更新 canonical_name 和 aliases，不删除行)
            try:
                await app_db.execute(
                    "UPDATE entity_dictionary SET canonical_name = ?, aliases = ? "
                    "WHERE id = ?",
                    (new_canonical, json.dumps(merged_aliases, ensure_ascii=False), eid),
                )
                result["entities_updated"] += 1
                result["total_aliases_resolved"] += len(merged_aliases)
            except Exception as e:
                logger.warning(f"[alias_resolution] Failed to update entity {name}: {e}")

        await app_db.commit()
    finally:
        await app_db.close()

    logger.info(
        f"[alias_resolution] novel={novel_id}: updated {result['entities_updated']} entities, "
        f"found {result['alias_groups_found']} groups, resolved {result['total_aliases_resolved']} aliases"
    )
    return result


# ============================================================
# 4. 同步 chapter_facts → timeline_events
# ============================================================

async def _sync_chapter_facts_to_timeline(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db chapter_facts 提取事件，写入 app.db timeline_events。
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT cf.fact_json, c.chapter_num "
            "FROM chapter_facts cf "
            "JOIN chapters c ON cf.chapter_id = c.id "
            "WHERE cf.novel_id = ? ORDER BY c.chapter_num ASC",
            (reader_novel_id,),
        )
        facts_rows = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        # 获取当前最大 sort_order
        max_order_cursor = await app_db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM timeline_events WHERE novel_id = ?",
            (novel_id,),
        )
        max_order_row = await max_order_cursor.fetchone()
        current_sort_order = max_order_row[0] if max_order_row else 0

        for (fact_json_raw, chapter_num) in facts_rows:
            try:
                fact = json.loads(fact_json_raw) if isinstance(fact_json_raw, str) else fact_json_raw
            except (json.JSONDecodeError, TypeError):
                continue

            for event in fact.get("events", []):
                summary = event.get("summary", "")
                if not summary:
                    continue

                # 检查是否已存在（按标题+章节去重）
                existing = await app_db.execute(
                    "SELECT 1 FROM timeline_events "
                    "WHERE novel_id = ? AND title = ? AND chapter = ?",
                    (novel_id, summary, str(chapter_num)),
                )
                if await existing.fetchone():
                    continue

                current_sort_order += 1
                importance = "high" if event.get("importance") == "high" else "normal"

                await app_db.execute(
                    "INSERT INTO timeline_events "
                    "(novel_id, title, description, chapter, event_type, "
                    "sort_order, importance) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (novel_id, summary, event.get("summary", ""),
                     str(chapter_num), event.get("type", "plot"),
                     current_sort_order, importance),
                )
                synced += 1

        await app_db.commit()
    finally:
        await app_db.close()

    return synced


# ============================================================
# 6. 同步人物档案 → characters (补充 canonical_name + description)
# ============================================================

async def _sync_character_profiles(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db chapter_facts 提取人物档案，补充到 app.db characters。

    更新：canonical_name, description (如果为空), personality, background
    不删除已有数据，只补充空字段。
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT fact_json FROM chapter_facts WHERE novel_id = ? "
            "ORDER BY chapter_id ASC",
            (reader_novel_id,),
        )
        facts_rows = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        # 获取 alias map 用于 canonical name 解析
        try:
            from app.reader_v2.services.alias_resolver import build_alias_map
            alias_map = await build_alias_map(novel_id)
        except Exception:
            alias_map = {}

        # 获取人物名称 → ID 映射
        char_cursor = await app_db.execute(
            "SELECT id, name, description, personality, background "
            "FROM characters WHERE novel_id = ?",
            (novel_id,),
        )
        char_rows = await char_cursor.fetchall()
        char_map = {}
        for cid, name, desc, personality, background in char_rows:
            char_map[name] = {
                "id": cid, "name": name,
                "description": desc or "",
                "personality": personality or "",
                "background": background or "",
            }

        for (fact_json_raw,) in facts_rows:
            try:
                fact = json.loads(fact_json_raw) if isinstance(fact_json_raw, str) else fact_json_raw
            except (json.JSONDecodeError, TypeError):
                continue

            for char in fact.get("characters", []):
                name = char.get("name", "")
                if not name:
                    continue

                # 解析 canonical name
                canonical = alias_map.get(name, name)

                # 查找对应 character
                char_info = char_map.get(canonical) or char_map.get(name)
                if not char_info:
                    continue

                updates = []
                params = []

                # 补充 description
                if not char_info["description"] and char.get("appearance"):
                    updates.append("description = ?")
                    params.append(char["appearance"][:500])

                # 补充 personality
                if not char_info["personality"] and char.get("appearance"):
                    updates.append("personality = ?")
                    params.append(char["appearance"][:200])

                if updates:
                    params.append(char_info["id"])
                    await app_db.execute(
                        f"UPDATE characters SET {', '.join(updates)} WHERE id = ?",
                        params,
                    )
                    synced += 1

        await app_db.commit()
    finally:
        await app_db.close()

    return synced


# ============================================================
# 7. 同步物品事件 → world_entities (item 类型)
# ============================================================

async def _sync_item_events(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db chapter_facts 提取物品，写入 app.db world_entities。
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT fact_json FROM chapter_facts WHERE novel_id = ? "
            "ORDER BY chapter_id ASC",
            (reader_novel_id,),
        )
        facts_rows = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        for (fact_json_raw,) in facts_rows:
            try:
                fact = json.loads(fact_json_raw) if isinstance(fact_json_raw, str) else fact_json_raw
            except (json.JSONDecodeError, TypeError):
                continue

            for item_event in fact.get("item_events", []):
                name = item_event.get("item_name", "")
                if not name:
                    continue
                if await _entity_exists(app_db, novel_id, name):
                    continue

                await app_db.execute(
                    "INSERT INTO world_entities "
                    "(novel_id, entity_type, name, summary, "
                    "auto_extracted, confidence, provenance) "
                    "VALUES (?, 'item', ?, ?, 1, 0.7, 'reader_analysis')",
                    (novel_id, name, item_event.get("description", "")),
                )
                synced += 1

        await app_db.commit()
    finally:
        await app_db.close()

    return synced


# ============================================================
# 8. 同步组织成员事件 → world_entities (faction 补充)
# ============================================================

async def _sync_faction_members(novel_id: str, reader_novel_id: str) -> int:
    """
    从 reader.db chapter_facts 提取组织成员信息，补充到 world_entities summary。
    """
    from app.core.paths import DATA_DIR
    reader_db_path = DATA_DIR / "reader.db"

    synced = 0
    async with aiosqlite.connect(str(reader_db_path)) as reader_db:
        cursor = await reader_db.execute(
            "SELECT fact_json FROM chapter_facts WHERE novel_id = ? "
            "ORDER BY chapter_id ASC",
            (reader_novel_id,),
        )
        facts_rows = await cursor.fetchall()

    app_db = await get_standalone_db()
    try:
        for (fact_json_raw,) in facts_rows:
            try:
                fact = json.loads(fact_json_raw) if isinstance(fact_json_raw, str) else fact_json_raw
            except (json.JSONDecodeError, TypeError):
                continue

            for org_event in fact.get("org_events", []):
                name = org_event.get("org_name", "")
                member = org_event.get("member", "")
                action = org_event.get("action", "")
                if not name or not member:
                    continue

                # 查找已有的 faction entity
                cursor = await app_db.execute(
                    "SELECT id, summary FROM world_entities "
                    "WHERE novel_id = ? AND name = ? AND entity_type = 'faction'",
                    (novel_id, name),
                )
                row = await cursor.fetchone()
                if not row:
                    continue

                eid, current_summary = row
                # 补充 summary 中的成员信息
                member_info = f"{member}{action}" if action else member
                if member_info not in (current_summary or ""):
                    new_summary = f"{(current_summary or '').rstrip('; ')}; {member_info}".strip("; ")
                    await app_db.execute(
                        "UPDATE world_entities SET summary = ? WHERE id = ?",
                        (new_summary[:500], eid),
                    )
                    synced += 1

        await app_db.commit()
    finally:
        await app_db.close()

    return synced

"""世界观地图 + 时间线数据打通（批1：统一真源）。

以前断在哪：
- 地点两张表：地理空间页签 / 抽取设定确认回写 / 同步推演 / 孵化落地
  把地点写进 ``world_settings``（category=地理据点/地理/geography…），
  世界观地图却只读 ``world_entities`` 里 entity_type='location' 的行，
  两边从不互通 —— 地理空间建 3 个地点，地图返回 0。
- 事件三套：时间线弹窗读写 ``world_timeline_events``（最孤立的一套），
  导入分析 / AI 助手工具 / 因果条目读写 ``timeline_events``，
  因果链页签读 per-novel world_model.db 的 ``events`` —— 手动记的
  AI 看不见，AI 记的弹窗看不见。

统一口径（本模块是唯一同步/迁移实现，幂等，可反复跑）：
- 地点真源 = ``world_entities``（entity_type='location'）。
  地理类 ``world_settings`` 行同步进真源（按 书+规范名 去重合并，
  properties.source_world_setting_id 记来源）；来源行被删/改出地理类
  后，镜像实体置 entity_status='deleted'，地图不再显示。
  模板占位行（name=地理环境 这类分类名本身）不是地点，不进图。
- 事件真源 = ``timeline_events``（导入/AI/因果条目本来就在这）。
  ``world_timeline_events`` 存量迁入真源（同书+同标题+同章节判重，
  unified_event_id 标记已迁，删掉迁入事件重启不会复活）；
  弹窗端点与因果链端点改读真源，不再写旧表。

调用点：启动迁移（run_schema_migrations）全量跑一遍；地图概览 /
时间线列表端点按书懒同步（任何写入路径的新数据下次打开即通）；
world_settings 主 CRUD 写后即时同步。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 与前端 worldAspects.classifyWorldTab 地理口径对齐（category 命中），
# 另认抽取回写的 category=地理 / node_type=location 与英文 geography。
GEOGRAPHY_CATEGORY_KEYWORDS = ("地理", "据点", "城池", "秘境", "地点", "geography", "location")
# 模板/框架占位行：名字就是分类名本身，不是具体地点，进图只会多一个假节点。
GENERIC_LOCATION_NAMES = {
    "地理", "地理环境", "地理据点", "地理空间", "地点", "重要地点",
    "主要地理环境与重要地点", "geography", "location", "世界观", "其他",
}

_CHAPTER_RE = re.compile(r"第\s*(\d+)\s*章")


def is_geography_setting(category: Any, name: Any, node_type: Any = "") -> bool:
    """一条 world_settings 是不是具体地点（地理空间页签同口径）。"""
    cat = str(category or "").strip().lower()
    nm = str(name or "").strip()
    if not nm or nm in GENERIC_LOCATION_NAMES:
        return False
    if str(node_type or "").strip().lower() == "location":
        return True
    return any(kw in cat for kw in GEOGRAPHY_CATEGORY_KEYWORDS)


def chapter_no_from(*texts: Any) -> Optional[int]:
    """从 chapter/time_label/linked_entities 文本里抽章节号。"""
    for text in texts:
        if text is None:
            continue
        if isinstance(text, (list, tuple)):
            found = chapter_no_from(*text)
            if found:
                return found
            continue
        s = str(text).strip()
        m = _CHAPTER_RE.search(s)
        if m:
            return int(m.group(1))
        if s.isdigit():
            return int(s)
    return None


async def _table_columns(db, table: str) -> List[str]:
    async with db.execute(f"PRAGMA table_info({table})") as cur:
        return [row[1] for row in await cur.fetchall()]


async def _rows_as_dicts(db, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    async with db.execute(sql, params) as cur:
        cols = [c[0] for c in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in await cur.fetchall()]


async def ensure_unify_columns(db) -> None:
    """真源补列（幂等）：timeline_events 承接弹窗字段，旧表加迁移标记。"""
    tl_cols = await _table_columns(db, "timeline_events")
    if tl_cols:
        for col, defn in [
            ("era", "TEXT DEFAULT ''"),
            ("linked_entities", "TEXT DEFAULT '[]'"),
            ("is_turning_point", "BOOLEAN DEFAULT 0"),
            ("auto_extracted", "BOOLEAN DEFAULT 0"),
            ("source", "TEXT DEFAULT ''"),
            # 批2：卡片挂轴上/轴下（''=自动交错）与故事年份（年单位刻度）
            ("side", "TEXT DEFAULT ''"),
            ("story_year", "REAL"),
        ]:
            if col not in tl_cols:
                await db.execute(f"ALTER TABLE timeline_events ADD COLUMN {col} {defn}")
    # 批2：分支（主线/暗线…）独立成表，空分支也能留住；事件 era 列存所属分支名
    await db.execute(
        "CREATE TABLE IF NOT EXISTS timeline_event_branches ("
        "novel_id TEXT NOT NULL, name TEXT NOT NULL, "
        "sort_order INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "PRIMARY KEY (novel_id, name))"
    )
    wtl_cols = await _table_columns(db, "world_timeline_events")
    if wtl_cols and "unified_event_id" not in wtl_cols:
        await db.execute(
            "ALTER TABLE world_timeline_events ADD COLUMN unified_event_id INTEGER"
        )


async def sync_geography_to_map(db, novel_id: Optional[str] = None) -> Dict[str, int]:
    """地理类 world_settings → world_entities(location) 真源。幂等。

    novel_id=None 时全量（启动迁移）；给定时只同步该书（端点懒同步）。
    调用方负责 commit 前后的事务语义：本函数内部 commit。
    """
    stats = {"created": 0, "updated": 0, "pruned": 0, "skipped": 0}
    ws_cols = await _table_columns(db, "world_settings")
    we_cols = await _table_columns(db, "world_entities")
    if not ws_cols or not we_cols:
        return stats
    has_node_type = "node_type" in ws_cols
    has_status = "status" in ws_cols

    where = "WHERE CAST(novel_id AS TEXT) = ?" if novel_id is not None else ""
    params: tuple = (str(novel_id),) if novel_id is not None else ()
    settings = await _rows_as_dicts(
        db,
        f"SELECT id, novel_id, category, name, description"
        f"{', node_type' if has_node_type else ''}"
        f"{', status' if has_status else ''} FROM world_settings {where}",
        params,
    )
    geo_settings = [
        s for s in settings
        if is_geography_setting(s.get("category"), s.get("name"), s.get("node_type"))
        and str(s.get("status") or "active") != "deleted"
    ]
    geo_ids = {int(s["id"]) for s in geo_settings}
    geo_name_by_id = {int(s["id"]): str(s["name"]).strip() for s in geo_settings}

    entities = await _rows_as_dicts(
        db,
        "SELECT id, novel_id, name, canonical_name, summary, description, "
        "properties, entity_status FROM world_entities "
        f"WHERE entity_type = 'location'{' AND CAST(novel_id AS TEXT) = ?' if novel_id is not None else ''}",
        params,
    )
    by_key: Dict[tuple, Dict[str, Any]] = {}
    for e in entities:
        key = (str(e["novel_id"]), str(e.get("canonical_name") or e["name"]).strip())
        by_key.setdefault(key, e)

    for s in geo_settings:
        nid = str(s["novel_id"])
        name = str(s["name"]).strip()
        desc = str(s.get("description") or "").strip()
        existing = by_key.get((nid, name))
        if existing is not None:
            props = _safe_json_obj(existing.get("properties"))
            changed = False
            if props.get("source_world_setting_id") != int(s["id"]):
                props["source_world_setting_id"] = int(s["id"])
                props["source_category"] = str(s.get("category") or "")
                changed = True
            sets, vals = [], []
            if changed:
                sets.append("properties = ?")
                vals.append(json.dumps(props, ensure_ascii=False))
            if desc and not str(existing.get("description") or "").strip():
                sets.append("description = ?")
                vals.append(desc)
                if not str(existing.get("summary") or "").strip():
                    sets.append("summary = ?")
                    vals.append(desc[:200])
            if str(existing.get("entity_status") or "active") != "active":
                # 来源设定还在（或已恢复）：镜像实体跟着恢复显示
                sets.append("entity_status = 'active'")
            if sets:
                sets.append("updated_at = CURRENT_TIMESTAMP")
                await db.execute(
                    f"UPDATE world_entities SET {', '.join(sets)} WHERE id = ?",
                    (*vals, existing["id"]),
                )
                stats["updated"] += 1
            else:
                stats["skipped"] += 1
            continue
        props = {
            "source_world_setting_id": int(s["id"]),
            "source_category": str(s.get("category") or ""),
        }
        cur = await db.execute(
            """INSERT INTO world_entities
               (novel_id, entity_type, name, canonical_name, aliases, summary,
                description, properties, importance, confidence, provenance,
                entity_status, auto_extracted, user_confirmed, source_chapters)
               VALUES (?, 'location', ?, ?, '[]', ?, ?, ?, 3, 1.0,
                       'world_setting', 'active', 0, 1, '[]')""",
            (nid, name, name, desc[:200], desc, json.dumps(props, ensure_ascii=False)),
        )
        by_key[(nid, name)] = {"id": cur.lastrowid, "novel_id": nid, "name": name}
        stats["created"] += 1

    # 来源已删/已改出地理类：镜像实体下图（只动带来源标记的，不碰手工/抽取实体）
    for e in entities:
        props = _safe_json_obj(e.get("properties"))
        src = props.get("source_world_setting_id")
        if src is None:
            continue
        # 来源还在且名字没改 → 保留；来源删了/改出地理类/已改名 → 旧镜像下图
        if int(src) in geo_ids and geo_name_by_id.get(int(src)) == str(e["name"]).strip():
            continue
        if str(e.get("entity_status") or "active") == "active":
            await db.execute(
                "UPDATE world_entities SET entity_status = 'deleted', "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (e["id"],),
            )
            stats["pruned"] += 1

    await db.commit()
    if stats["created"] or stats["pruned"]:
        logger.info("[world_data_unify] 地点同步 novel=%s %s", novel_id or "ALL", stats)
    return stats


async def migrate_world_timeline_events(
    db, novel_id: Optional[str] = None
) -> Dict[str, int]:
    """world_timeline_events 存量 → timeline_events 真源。幂等。

    判重：同书 + 同标题 + 同章节号（章节从 linked_entities/time_label 抽，
    与真源 chapter 列抽出的章节号比）。已迁行 unified_event_id 标记，
    重跑跳过；迁入事件被用户删掉后也不会复活。
    """
    stats = {"migrated": 0, "deduped": 0, "skipped": 0}
    if not await _table_columns(db, "world_timeline_events"):
        return stats
    if not await _table_columns(db, "timeline_events"):
        return stats
    await ensure_unify_columns(db)

    where = "WHERE CAST(novel_id AS TEXT) = ?" if novel_id is not None else ""
    params: tuple = (str(novel_id),) if novel_id is not None else ()
    legacy = await _rows_as_dicts(
        db, f"SELECT * FROM world_timeline_events {where} ORDER BY id ASC", params
    )
    if not legacy:
        await db.commit()
        return stats

    truth = await _rows_as_dicts(
        db,
        "SELECT id, novel_id, title, chapter, time_label FROM timeline_events "
        f"{where}",
        params,
    )
    truth_keys: Dict[tuple, int] = {}
    for t in truth:
        key = (
            str(t["novel_id"]),
            str(t["title"] or "").strip(),
            chapter_no_from(t.get("chapter"), t.get("time_label")),
        )
        truth_keys.setdefault(key, int(t["id"]))

    for row in legacy:
        if row.get("unified_event_id"):
            stats["skipped"] += 1
            continue
        nid = str(row["novel_id"])
        title = str(row.get("title") or "").strip()
        if not title:
            stats["skipped"] += 1
            continue
        linked = _safe_json_list(row.get("linked_entities"))
        ch_no = chapter_no_from(linked, row.get("time_label"))
        key = (nid, title, ch_no)
        existing_id = truth_keys.get(key)
        if existing_id is not None:
            await db.execute(
                "UPDATE world_timeline_events SET unified_event_id = ? WHERE id = ?",
                (existing_id, row["id"]),
            )
            stats["deduped"] += 1
            continue
        cur = await db.execute(
            """INSERT INTO timeline_events
               (novel_id, title, description, time_label, chapter, event_type,
                sort_order, importance, era, linked_entities, is_turning_point,
                auto_extracted, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'plot', ?, 'normal', ?, ?, ?, ?, 'world_timeline_events',
                       COALESCE(?, CURRENT_TIMESTAMP), CURRENT_TIMESTAMP)""",
            (
                nid,
                title,
                str(row.get("description") or ""),
                str(row.get("time_label") or ""),
                f"第{ch_no}章" if ch_no else "",
                int(row.get("sort_order") or 0),
                str(row.get("era") or ""),
                json.dumps(linked, ensure_ascii=False),
                1 if row.get("is_turning_point") else 0,
                1 if row.get("auto_extracted") else 0,
                row.get("created_at"),
            ),
        )
        new_id = int(cur.lastrowid)
        truth_keys[key] = new_id
        await db.execute(
            "UPDATE world_timeline_events SET unified_event_id = ? WHERE id = ?",
            (new_id, row["id"]),
        )
        stats["migrated"] += 1

    await db.commit()
    if stats["migrated"] or stats["deduped"]:
        logger.info("[world_data_unify] 时间线迁移 novel=%s %s", novel_id or "ALL", stats)
    return stats


async def unify_world_data(db, novel_id: Optional[str] = None) -> Dict[str, Any]:
    """地点 + 事件两路统一（启动迁移与端点懒同步共用）。"""
    await ensure_unify_columns(db)
    await db.commit()
    locations = await sync_geography_to_map(db, novel_id)
    events = await migrate_world_timeline_events(db, novel_id)
    return {"locations": locations, "events": events}


def _safe_json_obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        val = json.loads(raw) if raw else {}
    except (json.JSONDecodeError, TypeError):
        return {}
    return val if isinstance(val, dict) else {}


def _safe_json_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw]
    try:
        val = json.loads(raw) if raw else []
    except (json.JSONDecodeError, TypeError):
        return []
    return [str(x) for x in val] if isinstance(val, list) else []

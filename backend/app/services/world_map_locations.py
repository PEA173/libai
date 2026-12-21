"""世界观地图地点清单（批3：清单先行，图只是视图）。

地点真源 = world_entities(entity_type='location')（批1 口径不变）。
本模块承接地图页的地点增删改、图钉位置保存、变更记录与点钉详情
关联（人物/事件/章节），供 novel.py 端点薄接线调用。

与地理空间卡片的双向一致：地理类 world_settings 会被
world_data_unify.sync_geography_to_map 同步进真源（按名匹配镜像）。
所以这里新建地点同时建一条地理据点设定、改名/改描述同步改来源
设定、删除同步删来源设定 —— 否则下一次打开地图，同步会把改名
前的旧镜像下图、新建一个丢了关系与位置的新实体。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

LOCATION_TYPES = [
    "大陆", "国家", "州郡", "城市", "村镇", "宗门", "山川",
    "水域", "秘境", "建筑", "势力据点", "其他",
]
DEFAULT_LOCATION_TYPE = "其他"
GEOGRAPHY_CATEGORY = "地理据点"


class LocationError(ValueError):
    """给人看的地点操作错误（端点转 400/404）。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _json_obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _json_list(raw: Any) -> List[Any]:
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw or "[]")
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


async def _rows(db, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    async with db.execute(sql, params) as cur:
        cols = [c[0] for c in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in await cur.fetchall()]


async def _table_columns(db, table: str) -> List[str]:
    async with db.execute(f"PRAGMA table_info({table})") as cur:
        return [row[1] for row in await cur.fetchall()]


async def ensure_map_tables(db) -> None:
    """变更记录表（幂等懒建，旧库打开地图即补，不等重启迁移）。"""
    await db.execute(
        "CREATE TABLE IF NOT EXISTS world_map_change_log ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL, "
        "entity_id INTEGER, action TEXT NOT NULL, summary TEXT NOT NULL, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    rel_cols = await _table_columns(db, "world_relationships")
    for col, defn in [("predicate", "TEXT DEFAULT 'related_to'"),
                      ("user_confirmed", "INTEGER DEFAULT 1"),
                      ("status", "TEXT DEFAULT 'active'"),
                      ("provenance", "TEXT DEFAULT 'manual'"),
                      ("updated_at", "TIMESTAMP")]:
        if rel_cols and col not in rel_cols:
            await db.execute(f"ALTER TABLE world_relationships ADD COLUMN {col} {defn}")
    await db.execute(
        "CREATE TABLE IF NOT EXISTS world_entity_positions ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, entity_id INTEGER NOT NULL, "
        "view_type TEXT NOT NULL, x REAL, y REAL, z REAL, "
        "pinned INTEGER DEFAULT 0, updated_by TEXT DEFAULT 'layout_engine', "
        "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE(entity_id, view_type))"
    )


async def log_change(db, novel_id: str, entity_id: Optional[int],
                     action: str, summary: str) -> None:
    await ensure_map_tables(db)
    await db.execute(
        "INSERT INTO world_map_change_log (novel_id, entity_id, action, summary) "
        "VALUES (?, ?, ?, ?)",
        (str(novel_id), entity_id, action, summary),
    )


async def list_changes(db, novel_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    await ensure_map_tables(db)
    rows = await _rows(
        db,
        "SELECT id, entity_id, action, summary, created_at "
        "FROM world_map_change_log WHERE CAST(novel_id AS TEXT) = ? "
        "ORDER BY id DESC LIMIT ?",
        (str(novel_id), max(1, min(100, int(limit)))),
    )
    return [
        {
            "id": int(r["id"]),
            "entity_id": r["entity_id"],
            "action": str(r["action"] or ""),
            "summary": str(r["summary"] or ""),
            "created_at": str(r["created_at"] or ""),
        }
        for r in rows
    ]


async def _location_row(db, novel_id: str, entity_id: int) -> Optional[Dict[str, Any]]:
    rows = await _rows(
        db,
        "SELECT * FROM world_entities WHERE id = ? AND CAST(novel_id AS TEXT) = ? "
        "AND entity_type = 'location' AND COALESCE(entity_status, 'active') = 'active'",
        (int(entity_id), str(novel_id)),
    )
    return rows[0] if rows else None


async def _parent_map(db, novel_id: str) -> Dict[int, int]:
    """child_id -> parent_id（located_in/contains 空间关系）。"""
    rows = await _rows(
        db,
        "SELECT source_id, target_id, predicate FROM world_relationships "
        "WHERE CAST(novel_id AS TEXT) = ? AND predicate IN ('located_in', 'contains') "
        "AND COALESCE(status, 'active') = 'active'",
        (str(novel_id),),
    )
    parent: Dict[int, int] = {}
    for r in rows:
        if r["predicate"] == "contains":
            parent[int(r["target_id"])] = int(r["source_id"])
        else:
            parent[int(r["source_id"])] = int(r["target_id"])
    return parent


async def _set_parent(db, novel_id: str, child_id: int,
                      parent_id: Optional[int]) -> None:
    """改父级：清掉旧的父级边（两种方向都清），再写 located_in 新边。"""
    await db.execute(
        "UPDATE world_relationships SET status = 'inactive', "
        "updated_at = CURRENT_TIMESTAMP WHERE CAST(novel_id AS TEXT) = ? "
        "AND predicate IN ('located_in', 'contains') "
        "AND COALESCE(status, 'active') = 'active' "
        "AND ((predicate = 'located_in' AND source_id = ?) "
        "     OR (predicate = 'contains' AND target_id = ?))",
        (str(novel_id), int(child_id), int(child_id)),
    )
    if parent_id:
        await db.execute(
            "INSERT INTO world_relationships "
            "(novel_id, source_id, target_id, relation_type, predicate, label, "
            " weight, description, auto_extracted, user_confirmed, status, "
            " provenance, updated_at) "
            "VALUES (?, ?, ?, 'located_in', 'located_in', '', 1.0, '', 0, 1, "
            "        'active', 'manual', CURRENT_TIMESTAMP)",
            (str(novel_id), int(child_id), int(parent_id)),
        )


def _check_no_cycle(parent: Dict[int, int], child_id: int, parent_id: int) -> None:
    seen = set()
    cur: Optional[int] = parent_id
    while cur is not None and cur not in seen:
        if cur == child_id:
            raise LocationError("不能把地点挂到它自己的下级下面，会成环")
        seen.add(cur)
        cur = parent.get(cur)


async def create_location(db, novel_id: str, *, name: str,
                          location_type: str = "", parent_id: Optional[int] = None,
                          description: str = "", source: str = "manual") -> Dict[str, Any]:
    await ensure_map_tables(db)
    name = (name or "").strip()
    if not name:
        raise LocationError("地点名称不能为空")
    loc_type = (location_type or "").strip() or DEFAULT_LOCATION_TYPE
    desc = (description or "").strip()
    dup = await _rows(
        db,
        "SELECT id FROM world_entities WHERE CAST(novel_id AS TEXT) = ? "
        "AND entity_type = 'location' AND COALESCE(entity_status, 'active') = 'active' "
        "AND (name = ? OR canonical_name = ?)",
        (str(novel_id), name, name),
    )
    if dup:
        raise LocationError(f"已有同名地点「{name}」，不用重复建")
    parent_row = None
    if parent_id:
        parent_row = await _location_row(db, novel_id, int(parent_id))
        if parent_row is None:
            raise LocationError("所选父级地点不存在", status=404)

    # 先建地理空间设定卡，再建真源实体并记来源（双向一致，见模块头）
    setting_id = None
    ws_cols = await _table_columns(db, "world_settings")
    if ws_cols:
        cur = await db.execute(
            "INSERT INTO world_settings (novel_id, category, name, description) "
            "VALUES (?, ?, ?, ?)",
            (str(novel_id), GEOGRAPHY_CATEGORY, name, desc),
        )
        setting_id = int(cur.lastrowid)
    props: Dict[str, Any] = {"location_type": loc_type}
    if setting_id is not None:
        props["source_world_setting_id"] = setting_id
        props["source_category"] = GEOGRAPHY_CATEGORY
    cur = await db.execute(
        "INSERT INTO world_entities "
        "(novel_id, entity_type, name, canonical_name, aliases, summary, "
        " description, properties, importance, confidence, provenance, "
        " entity_status, auto_extracted, user_confirmed, source_chapters) "
        "VALUES (?, 'location', ?, ?, '[]', ?, ?, ?, 3, 1.0, ?, 'active', 0, 1, '[]')",
        (str(novel_id), name, name, desc[:200], desc,
         json.dumps(props, ensure_ascii=False),
         "ai" if source == "ai" else "manual"),
    )
    entity_id = int(cur.lastrowid)
    if parent_row is not None:
        await _set_parent(db, novel_id, entity_id, int(parent_row["id"]))
    await log_change(
        db, novel_id, entity_id, "create",
        f"新增地点「{name}」（{loc_type}）"
        + (f"，位于「{parent_row['name']}」" if parent_row else "")
        + ("，AI 补全确认入库" if source == "ai" else ""),
    )
    await db.commit()
    return {"entity_id": entity_id, "name": name, "location_type": loc_type,
            "parent_id": int(parent_row["id"]) if parent_row else None}


async def update_location(db, novel_id: str, entity_id: int, *,
                          name: Optional[str] = None,
                          location_type: Optional[str] = None,
                          parent_id: Any = ...,
                          description: Optional[str] = None) -> Dict[str, Any]:
    """parent_id 用 ... 表示没改，None 表示改成顶级。"""
    await ensure_map_tables(db)
    row = await _location_row(db, novel_id, entity_id)
    if row is None:
        raise LocationError("地点不存在或已删除", status=404)
    props = _json_obj(row.get("properties"))
    old_name = str(row["name"] or "")
    next_name = old_name if name is None else name.strip()
    if not next_name:
        raise LocationError("地点名称不能为空")
    if next_name != old_name:
        dup = await _rows(
            db,
            "SELECT id FROM world_entities WHERE CAST(novel_id AS TEXT) = ? "
            "AND entity_type = 'location' AND id != ? "
            "AND COALESCE(entity_status, 'active') = 'active' "
            "AND (name = ? OR canonical_name = ?)",
            (str(novel_id), int(entity_id), next_name, next_name),
        )
        if dup:
            raise LocationError(f"已有同名地点「{next_name}」，不能改成这个名字")
    next_type = (
        str(props.get("location_type") or DEFAULT_LOCATION_TYPE)
        if location_type is None else (location_type.strip() or DEFAULT_LOCATION_TYPE)
    )
    next_desc = str(row.get("description") or "") if description is None else description.strip()

    parent_changed = parent_id is not ...
    parent_row = None
    if parent_changed and parent_id:
        if int(parent_id) == int(entity_id):
            raise LocationError("地点不能把自己当父级")
        parent_row = await _location_row(db, novel_id, int(parent_id))
        if parent_row is None:
            raise LocationError("所选父级地点不存在", status=404)
        _check_no_cycle(await _parent_map(db, novel_id), int(entity_id), int(parent_id))

    old_type = str(props.get("location_type") or DEFAULT_LOCATION_TYPE)
    props["location_type"] = next_type
    await db.execute(
        "UPDATE world_entities SET name = ?, canonical_name = ?, summary = ?, "
        "description = ?, properties = ?, user_confirmed = 1, "
        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (next_name, next_name, next_desc[:200], next_desc,
         json.dumps(props, ensure_ascii=False), int(entity_id)),
    )
    # 来源设定卡同步改名/改描述，否则下次同步旧镜像会被下图重建
    setting_id = props.get("source_world_setting_id")
    if setting_id:
        await db.execute(
            "UPDATE world_settings SET name = ?, description = ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ? "
            "AND CAST(novel_id AS TEXT) = ?",
            (next_name, next_desc, int(setting_id), str(novel_id)),
        )
    changes: List[str] = []
    if next_name != old_name:
        changes.append(f"改名「{old_name}」→「{next_name}」")
    if location_type is not None and next_type != old_type:
        changes.append(f"类型改为{next_type}")
    if description is not None and next_desc != str(row.get("description") or ""):
        changes.append("改了描述")
    if parent_changed:
        old_parent = (await _parent_map(db, novel_id)).get(int(entity_id))
        await _set_parent(db, novel_id, int(entity_id),
                          int(parent_id) if parent_id else None)
        if old_parent != (int(parent_id) if parent_id else None):
            changes.append(
                f"父级改为「{parent_row['name']}」" if parent_row else "改为顶级地点"
            )
    await log_change(
        db, novel_id, int(entity_id), "update",
        f"编辑地点「{next_name}」" + (f"：{'，'.join(changes)}" if changes else ""),
    )
    await db.commit()
    return {"entity_id": int(entity_id), "name": next_name,
            "location_type": next_type,
            "parent_id": int(parent_id) if parent_changed and parent_id else None}


async def delete_location(db, novel_id: str, entity_id: int) -> Dict[str, Any]:
    await ensure_map_tables(db)
    row = await _location_row(db, novel_id, entity_id)
    if row is None:
        raise LocationError("地点不存在或已删除", status=404)
    name = str(row["name"] or "")
    parent = await _parent_map(db, novel_id)
    grandparent = parent.get(int(entity_id))
    children = [cid for cid, pid in parent.items() if pid == int(entity_id)]
    # 子地点不跟着删：挂到被删地点的父级下（没有父级就变顶级）
    for cid in children:
        await _set_parent(db, novel_id, cid, grandparent)
    await db.execute(
        "UPDATE world_relationships SET status = 'inactive', "
        "updated_at = CURRENT_TIMESTAMP WHERE CAST(novel_id AS TEXT) = ? "
        "AND (source_id = ? OR target_id = ?) "
        "AND COALESCE(status, 'active') = 'active'",
        (str(novel_id), int(entity_id), int(entity_id)),
    )
    await db.execute(
        "UPDATE world_entities SET entity_status = 'deleted', "
        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (int(entity_id),),
    )
    props = _json_obj(row.get("properties"))
    setting_id = props.get("source_world_setting_id")
    if setting_id:
        await db.execute(
            "DELETE FROM world_settings WHERE id = ? AND CAST(novel_id AS TEXT) = ?",
            (int(setting_id), str(novel_id)),
        )
    await log_change(
        db, novel_id, int(entity_id), "delete",
        f"删除地点「{name}」"
        + (f"，{len(children)} 个下级地点已上移一层" if children else ""),
    )
    await db.commit()
    return {"entity_id": int(entity_id), "name": name,
            "children_reparented": len(children)}


async def save_positions(db, novel_id: str,
                         positions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """保存图钉位置（固定虚拟画布坐标，刷新/增删节点都不漂移）。"""
    await ensure_map_tables(db)
    saved = 0
    names: List[str] = []
    for pos in positions or []:
        try:
            entity_id = int(pos.get("entity_id"))
            x = float(pos.get("x"))
            y = float(pos.get("y"))
        except (TypeError, ValueError):
            continue
        row = await _location_row(db, novel_id, entity_id)
        if row is None:
            continue
        x = max(0.0, min(4000.0, x))
        y = max(0.0, min(4000.0, y))
        await db.execute(
            "INSERT INTO world_entity_positions "
            "(entity_id, view_type, x, y, z, pinned, updated_by, updated_at) "
            "VALUES (?, 'map', ?, ?, NULL, 1, 'user', CURRENT_TIMESTAMP) "
            "ON CONFLICT(entity_id, view_type) DO UPDATE SET "
            "x = excluded.x, y = excluded.y, pinned = 1, "
            "updated_by = 'user', updated_at = CURRENT_TIMESTAMP",
            (entity_id, x, y),
        )
        we_cols = await _table_columns(db, "world_entities")
        if "map_x" in we_cols and "map_y" in we_cols:
            await db.execute(
                "UPDATE world_entities SET map_x = ?, map_y = ? WHERE id = ?",
                (x, y, entity_id),
            )
        saved += 1
        names.append(str(row["name"] or ""))
    if saved == 1:
        await log_change(db, novel_id, None, "move", f"移动图钉「{names[0]}」")
    elif saved > 1:
        await log_change(db, novel_id, None, "relayout",
                         f"重新布局，保存了 {saved} 个图钉位置")
    await db.commit()
    return {"saved": saved}


async def location_extras(db, novel_id: str) -> Dict[int, Dict[str, Any]]:
    """点钉详情关联：类型/父级/描述/出现章节/关联人物/发生事件。

    人物来源两路合并去重：① world_relationships 里人物实体与地点的
    关系；② 时间线事件同时关联了该地点与角色。事件来自时间线真源
    timeline_events 的 linked_entities（地点:名称）。
    """
    from app.services.world_data_unify import chapter_no_from

    locations = await _rows(
        db,
        "SELECT id, name, description, summary, properties, source_chapters "
        "FROM world_entities WHERE CAST(novel_id AS TEXT) = ? "
        "AND entity_type = 'location' "
        "AND COALESCE(entity_status, 'active') = 'active'",
        (str(novel_id),),
    )
    parent = await _parent_map(db, novel_id)
    extras: Dict[int, Dict[str, Any]] = {}
    name_to_id: Dict[str, int] = {}
    for loc in locations:
        eid = int(loc["id"])
        props = _json_obj(loc.get("properties"))
        chapters = sorted({
            int(c) for c in _json_list(loc.get("source_chapters"))
            if str(c).isdigit() and int(c) > 0
        })
        extras[eid] = {
            "location_type": str(props.get("location_type") or DEFAULT_LOCATION_TYPE),
            "parent_id": parent.get(eid),
            "description": str(loc.get("description") or loc.get("summary") or ""),
            "chapters": chapters,
            "characters": [],
            "events": [],
        }
        name_to_id[str(loc["name"] or "").strip()] = eid

    # ① 人物实体关系
    rel_rows = await _rows(
        db,
        "SELECT r.source_id, r.target_id, r.predicate, r.label, "
        "       e1.name AS source_name, e1.entity_type AS source_type, "
        "       e2.name AS target_name, e2.entity_type AS target_type "
        "FROM world_relationships r "
        "JOIN world_entities e1 ON e1.id = r.source_id "
        "JOIN world_entities e2 ON e2.id = r.target_id "
        "WHERE CAST(r.novel_id AS TEXT) = ? "
        "AND COALESCE(r.status, 'active') = 'active'",
        (str(novel_id),),
    )
    for r in rel_rows:
        for loc_id, other_name, other_type in (
            (r["source_id"], r["target_name"], r["target_type"]),
            (r["target_id"], r["source_name"], r["source_type"]),
        ):
            if int(loc_id) in extras and other_type == "character":
                entry = {"name": str(other_name or ""),
                         "relation": str(r.get("label") or r.get("predicate") or "")}
                if entry["name"] and entry not in extras[int(loc_id)]["characters"]:
                    extras[int(loc_id)]["characters"].append(entry)

    # ② 时间线事件（发生事件 + 章节 + 同事件人物）
    tl_cols = await _table_columns(db, "timeline_events")
    if tl_cols:
        has_linked = "linked_entities" in tl_cols
        has_status = "status" in tl_cols
        events = await _rows(
            db,
            "SELECT id, title, chapter, time_label"
            + (", linked_entities" if has_linked else "")
            + " FROM timeline_events WHERE CAST(novel_id AS TEXT) = ?"
            + (" AND COALESCE(status, 'active') != 'deleted'" if has_status else "")
            + " ORDER BY id ASC",
            (str(novel_id),),
        )
        for ev in events:
            linked = [str(x) for x in _json_list(ev.get("linked_entities"))]
            loc_names = []
            char_names = []
            for item in linked:
                s = item.strip()
                if s.startswith("地点:"):
                    loc_names.append(s[3:].strip())
                elif s.startswith("角色:"):
                    char_names.append(s[3:].strip())
                elif s in name_to_id:
                    loc_names.append(s)
            chapter_no = chapter_no_from(linked, ev.get("chapter"), ev.get("time_label"))
            for loc_name in loc_names:
                eid = name_to_id.get(loc_name)
                if eid is None:
                    continue
                extras[eid]["events"].append({
                    "id": int(ev["id"]),
                    "title": str(ev.get("title") or ""),
                    "chapter_no": chapter_no,
                })
                if chapter_no and chapter_no not in extras[eid]["chapters"]:
                    extras[eid]["chapters"].append(chapter_no)
                for char_name in char_names:
                    entry = {"name": char_name, "relation": "在此发生事件"}
                    if char_name and not any(
                        c["name"] == char_name for c in extras[eid]["characters"]
                    ):
                        extras[eid]["characters"].append(entry)
    for extra in extras.values():
        extra["chapters"] = sorted(set(extra["chapters"]))
        extra["events"].sort(key=lambda e: (e["chapter_no"] is None,
                                            e["chapter_no"] or 0, e["id"]))
    return extras


def build_ai_suggest_prompt(novel_title: str, genre: str,
                            existing: List[Dict[str, Any]],
                            world_notes: List[str]) -> List[Dict[str, str]]:
    """AI 补地点提示词：只用地点清单与世界观设定，不读章节正文。"""
    existing_lines = "\n".join(
        f"- {e['name']}（{e.get('location_type') or DEFAULT_LOCATION_TYPE}）"
        + (f"，位于{e['parent_name']}" if e.get("parent_name") else "")
        + (f"：{e['description'][:60]}" if e.get("description") else "")
        for e in existing
    ) or "（暂无地点）"
    notes = "\n".join(f"- {n[:120]}" for n in world_notes[:12]) or "（无）"
    system = (
        "你是小说世界观地理编辑。根据已有地点清单补齐缺失的层级与地点，"
        "先给结构化清单供作者审，不要编造与设定冲突的地名。"
        "只输出 JSON 数组，不要解释文字。"
    )
    user = (
        f"书名：{novel_title or '未命名'}，题材：{genre or '未注明'}\n"
        f"已有地点清单：\n{existing_lines}\n"
        f"世界观设定摘录：\n{notes}\n"
        "请补 4-8 个缺失地点（补层级中间层、人物活动场所、冲突发生地优先），"
        "每项字段：name（地名）、location_type（大陆/国家/州郡/城市/村镇/宗门/"
        "山川/水域/秘境/建筑/势力据点/其他 之一）、parent_name（父级地名，"
        "必须是已有地点或本次补的地点，没有就填空字符串）、"
        "description（一句话描述）、reason（一句话为什么补）。"
        "不要与已有地点重名。只输出 JSON 数组。"
    )
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def parse_ai_suggestions(text: str, existing_names: set) -> List[Dict[str, Any]]:
    """解析模型返回的地点建议：容忍代码围栏/前后废话，去重去空。"""
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE)
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        items = json.loads(raw[start:end + 1])
    except Exception:
        # 模型偶尔在数组里夹注释/尾逗号：逐个对象抢救，能救几个算几个
        items = []
        for obj_text in re.findall(r"\{[^{}]*\}", raw[start:end + 1]):
            try:
                items.append(json.loads(obj_text))
            except Exception:
                continue
        if not items:
            return []
    if not isinstance(items, list):
        return []
    out: List[Dict[str, Any]] = []
    seen = set(existing_names)
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        loc_type = str(item.get("location_type") or item.get("type") or "").strip()
        out.append({
            "name": name,
            "location_type": loc_type if loc_type in LOCATION_TYPES else DEFAULT_LOCATION_TYPE,
            "parent_name": str(item.get("parent_name") or "").strip(),
            "description": str(item.get("description") or "").strip(),
            "reason": str(item.get("reason") or "").strip(),
        })
        if len(out) >= 12:
            break
    return out

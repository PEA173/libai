"""设定完整度检查（批5：织网思路，只借完成度/健康检查想法不抄实现）。

以前缺在哪：九方面清单只在世界观页签里看覆盖数，地点未定位、事件未关联、
伏笔未收、人物无关系散在地图/时间线/图谱/资料树各处，没有一处能一眼看全
「这本书设定还缺什么」，设定集 Wiki 导出后端有、前端没入口且不含地点/事件。

口径（不虚高也不虚低，界面逐项明示）：
- 这是「设定库」完整度，不是作品完成度：导入的成书正文再全，设定库没登记
  就低；界面必须把已有条数摆出来，不拿 6% 吓人。
- 总分 = 已登记方面的平均；一条数据都没有的方面标「未登记」不计入总分
  （没登记 ≠ 0 分），单独列出并给一键产生入口。空书无已登记方面，总分 0。
- 已登记方面给基础分：有条目本身算一半，质量（档案全/已定位/已关联/
  有回收计划/有内容）算另一半。有 12 个人物却因档案薄、没关系判 0 分是虚低。
- 人物先去重（「马修（第二次提及）」并入「马修」）、占位名（待命名主角等）
  不算人物、不进待修清单，只在摘要里报个数。
- 世界设定九方面：已覆盖方面数 / 9（分类映射与前端 worldAspects.ts 同表，
  改一处必须改另一处）。
- 人物：档案较全（简介/性格/背景/势力/身份五项至少填三项）占一半，
  有人物关系占一半。
- 地点：已定位 / 总地点。未定位 = 无父级、无下级、地图上也没有保存坐标
  （孤立地点）；有下级的顶级地点（如大陆）不算未定位。
- 事件：已关联人物或地点 / 总事件（linked_entities 的「角色:」「地点:」
  前缀，或裸名正好对上已知人物/地点名）。
- 伏笔：已回收、或未回收但写了回收章节（有回收计划）/ 总伏笔；
  未回收且没回收计划的逐条列出。
- 大纲：有正文内容的大纲 / 总大纲。

每条问题带 fix 落点（地图/时间线/图谱/对应页签/伏笔速览/九方面新建），
前端点「去修」直达并定位，不让用户自己找。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

# 与前端 ui-frontend/src/views/editor/worldAspects.ts 的 WORLD_ASPECTS 同表。
WORLD_ASPECTS: List[Dict[str, Any]] = [
    {"key": "geography", "label": "地理", "hint": "大陆、城池、秘境、地形气候与疆域分布",
     "keywords": ["地理", "据点", "城池", "秘境", "地点", "山川", "大陆", "疆域", "地形", "气候", "关卡", "区域"]},
    {"key": "history", "label": "历史", "hint": "纪元、起源、古史与重大往事",
     "keywords": ["历史", "纪元", "编年", "起源", "古史", "往事", "年代", "史事"]},
    {"key": "factions", "label": "势力", "hint": "宗门、家族、王朝、阵营与组织",
     "keywords": ["势力", "宗门", "门派", "阵营", "家族", "王朝", "组织", "帮派", "冲突", "敌对"]},
    {"key": "power", "label": "力量体系", "hint": "修炼境界、功法、等级与超凡力量来源",
     "keywords": ["力量", "修炼", "境界", "功法", "体系", "等级", "魔法", "灵力", "法则体系", "神兵", "法宝", "至宝", "异能"]},
    {"key": "species", "label": "种族生物", "hint": "种族、妖兽灵兽、血脉与生物谱系",
     "keywords": ["种族", "生物", "妖兽", "魔兽", "灵兽", "种群", "血脉", "族群", "物种"]},
    {"key": "culture", "label": "文化习俗", "hint": "风俗礼仪、节日、语言、服饰饮食",
     "keywords": ["文化", "习俗", "风俗", "礼仪", "节日", "语言", "服饰", "饮食", "传说", "民俗"]},
    {"key": "economy", "label": "经济技术", "hint": "货币贸易、商会与炼器炼丹等技术",
     "keywords": ["经济", "货币", "商会", "贸易", "技术", "科技", "炼器", "炼丹", "灵石", "产业", "工坊"]},
    {"key": "religion", "label": "宗教信仰", "hint": "神明、祭祀、教会与信仰体系",
     "keywords": ["宗教", "信仰", "神明", "神祇", "祭祀", "教会", "神殿", "神灵", "供奉"]},
    {"key": "rules", "label": "规则禁忌", "hint": "世界规则、禁忌、律法与力量代价",
     "keywords": ["规则", "禁忌", "禁令", "律法", "天规", "限制", "代价", "天道规则", "法则"]},
]

PROFILE_FIELDS = [
    ("description", "简介"), ("personality", "性格"), ("background", "背景"),
    ("faction", "势力"), ("identity", "身份"),
]
RESOLVED_FORESHADOW_STATUSES = {"resolved", "paid", "abandoned", "completed", "discarded"}
ISSUE_NAME_CAP = 100

_MENTION_SUFFIX = re.compile(r"[（(]\s*第?[一二三四五六七八九十\d]*次提及\s*[）)]\s*$")
_PLACEHOLDER_NAME = re.compile(r"待命名|未命名(主角|对手|配角|反派|角色)?$|^（待")


def canonical_character_name(name: str) -> str:
    """「马修（第二次提及）」→「马修」：抽取重复提及不是两个人。"""
    return _MENTION_SUFFIX.sub("", _s(name)).strip()


def is_placeholder_character(name: str) -> bool:
    return bool(_PLACEHOLDER_NAME.search(_s(name)))


def classify_world_aspect(category: str, tags: str, title: str, panel_kind: str = "") -> Optional[str]:
    """单条设定归入哪一方面：与前端 classifyWorldAspect 同口径。"""
    best_key: Optional[str] = None
    best_score = 0
    for aspect in WORLD_ASPECTS:
        score = 0
        for kw in aspect["keywords"]:
            if category == kw:
                score = max(score, 100)
            elif kw in category:
                score = max(score, 60)
            if kw in tags:
                score = max(score, 40)
            if kw in title:
                score = max(score, 20)
        if panel_kind == "item" and aspect["key"] == "power":
            score = max(score, 30)
        if score > best_score:
            best_score = score
            best_key = aspect["key"]
    return best_key if best_score > 0 else None


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _json_list(raw: Any) -> List[Any]:
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


async def _rows(db, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    async with db.execute(sql, params) as cur:
        cols = [c[0] for c in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in await cur.fetchall()]


async def _table_exists(db, table: str) -> bool:
    rows = await _rows(
        db, "SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (table,))
    return bool(rows)


async def _columns(db, table: str) -> List[str]:
    if not await _table_exists(db, table):
        return []
    return [r["name"] for r in await _rows(db, f"PRAGMA table_info({table})")]


def _domain(key: str, label: str, score: float, total: int, ok: int,
            formula: str, summary: str, issues: List[Dict[str, Any]],
            empty_hint: str = "", applicable: bool = True) -> Dict[str, Any]:
    return {
        "key": key, "label": label, "score": int(round(score)),
        "total": total, "ok": ok, "formula": formula, "summary": summary,
        "empty_hint": empty_hint, "issues": issues[:ISSUE_NAME_CAP],
        "issue_count": len(issues), "applicable": applicable,
    }


async def compute_setting_completeness(db, novel_id: str) -> Dict[str, Any]:
    """算一本书的设定完整度。读前调用方先做地理同步（地点真源与地理卡一致）。"""
    nid = str(novel_id)
    novel_rows = await _rows(db, "SELECT id, title FROM novels WHERE CAST(id AS TEXT) = ?", (nid,))
    if not novel_rows:
        raise ValueError(f"未找到作品（id={novel_id}）")

    # ── 原始数据（各真源，只读） ──
    world_settings = await _rows(
        db,
        "SELECT id, category, name, description FROM world_settings "
        "WHERE CAST(novel_id AS TEXT) = ? AND deleted_at IS NULL "
        "AND COALESCE(status, 'active') != 'deleted' ORDER BY id ASC", (nid,))
    items = []
    if await _table_exists(db, "items"):
        items = await _rows(
            db,
            "SELECT id, name, category FROM items WHERE CAST(novel_id AS TEXT) = ? ORDER BY id ASC",
            (nid,))
    characters = await _rows(
        db,
        "SELECT id, name, description, personality, background, faction, identity "
        "FROM characters WHERE CAST(novel_id AS TEXT) = ? AND deleted_at IS NULL "
        "AND COALESCE(status, 'active') != 'deleted' ORDER BY id ASC", (nid,))
    relations = []
    if await _table_exists(db, "character_relationships"):
        relations = await _rows(
            db,
            "SELECT id, source_character_id, target_character_id FROM character_relationships "
            "WHERE CAST(novel_id AS TEXT) = ?", (nid,))
    locations = []
    if await _table_exists(db, "world_entities"):
        locations = await _rows(
            db,
            "SELECT id, name, description, summary, map_x, map_y FROM world_entities "
            "WHERE CAST(novel_id AS TEXT) = ? AND entity_type = 'location' "
            "AND COALESCE(entity_status, 'active') = 'active' ORDER BY id ASC", (nid,))
    parent_of: Dict[int, int] = {}
    has_child: set = set()
    if locations and await _table_exists(db, "world_relationships"):
        for r in await _rows(
            db,
            "SELECT source_id, target_id, predicate FROM world_relationships "
            "WHERE CAST(novel_id AS TEXT) = ? AND predicate IN ('located_in', 'contains') "
            "AND COALESCE(status, 'active') = 'active'", (nid,)):
            if r["predicate"] == "contains":
                parent_of[int(r["target_id"])] = int(r["source_id"])
                has_child.add(int(r["source_id"]))
            else:
                parent_of[int(r["source_id"])] = int(r["target_id"])
                has_child.add(int(r["target_id"]))
    positioned_ids: set = set()
    if locations and await _table_exists(db, "world_entity_positions"):
        for r in await _rows(db, "SELECT DISTINCT entity_id FROM world_entity_positions"):
            positioned_ids.add(int(r["entity_id"]))
    events = []
    if await _table_exists(db, "timeline_events"):
        tl_cols = await _columns(db, "timeline_events")
        events = await _rows(
            db,
            "SELECT id, title, chapter, time_label"
            + (", linked_entities" if "linked_entities" in tl_cols else "")
            + " FROM timeline_events WHERE CAST(novel_id AS TEXT) = ?"
            + (" AND COALESCE(status, 'active') != 'deleted'" if "status" in tl_cols else "")
            + (" AND deleted_at IS NULL" if "deleted_at" in tl_cols else "")
            + " ORDER BY id ASC", (nid,))
    foreshadowings = []
    if await _table_exists(db, "foreshadowings"):
        foreshadowings = await _rows(
            db,
            "SELECT id, title, description, status, plant_chapter, resolve_chapter, importance "
            "FROM foreshadowings WHERE CAST(novel_id AS TEXT) = ? AND deleted_at IS NULL "
            "ORDER BY id ASC", (nid,))
    outlines = []
    if await _table_exists(db, "outlines"):
        outlines = await _rows(
            db,
            "SELECT id, title, content FROM outlines WHERE CAST(novel_id AS TEXT) = ? "
            "AND deleted_at IS NULL AND COALESCE(status, 'active') != 'deleted' ORDER BY id ASC",
            (nid,))

    domains: List[Dict[str, Any]] = []

    # ── 1 九方面 ──
    aspect_counts: Dict[str, int] = {a["key"]: 0 for a in WORLD_ASPECTS}
    unclassified: List[str] = []
    for ws in world_settings:
        key = classify_world_aspect(_s(ws.get("category")), "", _s(ws.get("name")))
        if key:
            aspect_counts[key] += 1
        else:
            unclassified.append(_s(ws.get("name")) or "未命名设定")
    for it in items:
        key = classify_world_aspect(_s(it.get("category")), "", _s(it.get("name")), "item")
        if key:
            aspect_counts[key] += 1
        else:
            unclassified.append(_s(it.get("name")) or "未命名物品")
    filled = sum(1 for v in aspect_counts.values() if v > 0)
    aspect_issues: List[Dict[str, Any]] = []
    for aspect in (WORLD_ASPECTS if (world_settings or items) else []):
        if aspect_counts[aspect["key"]] == 0:
            aspect_issues.append({
                "kind": "empty_aspect", "id": aspect["key"], "name": aspect["label"],
                "detail": f"还没有{aspect['label']}设定（{aspect['hint']}）",
                "fix": {"type": "aspect_create", "aspect_key": aspect["key"],
                        "label": f"新建{aspect['label']}设定"},
            })
    if unclassified:
        aspect_issues.append({
            "kind": "unclassified_settings", "id": "unclassified",
            "name": f"未归类设定 {len(unclassified)} 条",
            "detail": "分类没对上九方面：" + "、".join(unclassified[:8])
                      + ("…" if len(unclassified) > 8 else "")
                      + "。给它们改个分类（如「力量体系」「地理」）就能归入。",
            "fix": {"type": "outline_tab", "tab": "world", "keyword": unclassified[0],
                    "label": "去世界观百科改分类"},
        })
    domains.append(_domain(
        "aspects", "世界设定九方面", filled / 9 * 100, 9, filled,
        "已覆盖方面数 ÷ 9",
        f"已覆盖 {filled}/9 方面（世界观设定 {len(world_settings)} 条 + 物品 {len(items)} 件按分类映射）",
        aspect_issues,
        empty_hint=("还没有任何世界观设定：先新建一条，或从已有正文抽取设定。"
                    if not world_settings and not items else ""),
        applicable=bool(world_settings or items),
    ))

    # ── 2 人物（先去重、占位不算） ──
    placeholder_count = 0
    merged_dupes = 0
    canon_chars: Dict[str, Dict[str, Any]] = {}
    id_remap: Dict[int, int] = {}
    for c in characters:
        raw_name = _s(c.get("name"))
        if is_placeholder_character(raw_name):
            placeholder_count += 1
            continue
        name = canonical_character_name(raw_name) or "未命名人物"
        if name in canon_chars:
            merged_dupes += 1
            id_remap[int(c["id"])] = int(canon_chars[name]["id"])
            # 合并档案：哪份填了用哪份
            keep = canon_chars[name]
            for field, _label in PROFILE_FIELDS:
                if not _s(keep.get(field)) and _s(c.get(field)):
                    keep[field] = c.get(field)
            continue
        row = dict(c); row["name"] = name
        canon_chars[name] = row
    real_characters = list(canon_chars.values())
    char_ids = {int(c["id"]) for c in real_characters}
    related_ids: set = set()
    for r in relations:
        for side in ("source_character_id", "target_character_id"):
            try:
                cid = int(r[side])
            except (TypeError, ValueError):
                continue
            cid = id_remap.get(cid, cid)
            if cid in char_ids:
                related_ids.add(cid)
    char_issues: List[Dict[str, Any]] = []
    profile_ok = 0
    no_relation_names: List[str] = []
    for c in real_characters:
        name = _s(c.get("name"))
        missing = [label for field, label in PROFILE_FIELDS if not _s(c.get(field))]
        thin = len(PROFILE_FIELDS) - len(missing) < 3
        if not thin:
            profile_ok += 1
        no_rel = int(c["id"]) not in related_ids
        if no_rel:
            no_relation_names.append(name)
        if thin:
            # 同一人只出一条待修（档案薄 + 无关系合并说），不刷屏凑数
            detail = f"档案太薄：简介/性格/背景/势力/身份只填了 {len(PROFILE_FIELDS) - len(missing)}/5，缺{'、'.join(missing)}"
            if no_rel:
                detail += "；也没有任何人物关系"
            char_issues.append({
                "kind": "thin_profile", "id": int(c["id"]), "name": name,
                "detail": detail,
                "fix": {"type": "outline_tab", "tab": "character", "keyword": name,
                        "label": "去人物角色补档案"},
            })
    if no_relation_names and not relations:
        # 全员无关系只出一条汇总 + 一键抽关系，不逐人刷 12 条
        char_issues.append({
            "kind": "no_relations_at_all", "id": "all",
            "name": f"{len(no_relation_names)} 人还没有人物关系",
            "detail": "关系一条都没登记，图谱里全是孤点。点右边去图谱一键 AI 抽关系，预览确认才入库。",
            "fix": {"type": "graph", "keyword": "", "label": "去图谱抽关系"},
        })
    elif no_relation_names:
        thin_names = {i["name"] for i in char_issues}
        for c in real_characters:
            name = _s(c.get("name"))
            if int(c["id"]) not in related_ids and name not in thin_names:
                char_issues.append({
                    "kind": "no_relation", "id": int(c["id"]), "name": name,
                    "detail": "没有任何人物关系，在图谱里是孤点",
                    "fix": {"type": "graph", "keyword": name, "label": "去人物图谱加关系"},
                })
    char_total = len(real_characters)
    char_score = 0.0
    if char_total:
        char_score = 40 + profile_ok / char_total * 30 + len(related_ids) / char_total * 30
    extra_note = ""
    if merged_dupes:
        extra_note += f"；重复提及已合并 {merged_dupes} 条"
    if placeholder_count:
        extra_note += f"；待命名占位 {placeholder_count} 个不算人物"
    domains.append(_domain(
        "characters", "人物", char_score, char_total, len(related_ids),
        "有档案 40 分 + 档案较全 30 分 + 有关系 30 分（档案较全=五项至少填三项；重复提及合并、占位不算）",
        f"共 {char_total} 人，档案较全 {profile_ok} 人，有关系 {len(related_ids)} 人{extra_note}",
        char_issues,
        empty_hint="还没有人物档案：先新建人物，或从已有正文抽取设定。",
        applicable=char_total > 0,
    ))

    # ── 3 地点 ──
    loc_issues: List[Dict[str, Any]] = []
    located = 0
    for loc in locations:
        eid = int(loc["id"])
        has_parent = eid in parent_of
        has_coords = (loc.get("map_x") is not None and loc.get("map_y") is not None) \
            or eid in positioned_ids
        if has_parent or eid in has_child or has_coords:
            located += 1
        else:
            loc_issues.append({
                "kind": "unlocated_location", "id": eid,
                "name": _s(loc.get("name")) or "未命名地点",
                "detail": "未定位：无父级、无下级，地图上也没保存坐标",
                "fix": {"type": "map", "entity_id": eid, "label": "去地图定位"},
            })
    loc_total = len(locations)
    domains.append(_domain(
        "locations", "地点", 50 + located / loc_total * 50 if loc_total else 0,
        loc_total, located,
        "有地点 50 分 + 已定位占比 50 分（未定位=无父级、无下级、无坐标；有下级的顶级地点不算未定位）",
        f"共 {loc_total} 个地点，已定位 {located} 个，未定位 {loc_total - located} 个",
        loc_issues,
        empty_hint="还没有地点：去地图清单新增、让 AI 补一批，或从已有正文抽取设定。",
        applicable=loc_total > 0,
    ))

    # ── 4 事件 ──
    char_names = {_s(c.get("name")) for c in real_characters if _s(c.get("name"))}
    loc_names = {_s(l.get("name")) for l in locations if _s(l.get("name"))}
    event_issues: List[Dict[str, Any]] = []
    linked_events = 0
    for ev in events:
        linked = [str(x).strip() for x in _json_list(ev.get("linked_entities"))]
        has_char = any(x.startswith("角色:") and x[3:].strip() for x in linked) \
            or any(x in char_names for x in linked)
        has_loc = any(x.startswith("地点:") and x[3:].strip() for x in linked) \
            or any(x in loc_names for x in linked)
        if has_char or has_loc:
            linked_events += 1
        else:
            event_issues.append({
                "kind": "unlinked_event", "id": int(ev["id"]),
                "name": _s(ev.get("title")) or "未命名事件",
                "detail": "未关联：没挂人物、也没挂地点",
                "fix": {"type": "timeline", "event_id": int(ev["id"]),
                        "label": "去时间线关联"},
            })
    ev_total = len(events)
    domains.append(_domain(
        "events", "时间线事件", 50 + linked_events / ev_total * 50 if ev_total else 0,
        ev_total, linked_events,
        "有事件 50 分 + 已关联占比 50 分",
        f"共 {ev_total} 个事件，已关联 {linked_events} 个，未关联 {ev_total - linked_events} 个",
        event_issues,
        empty_hint="还没有时间线事件：去时间线新增，或从大纲/正文提取。",
        applicable=ev_total > 0,
    ))

    # ── 5 伏笔 ──
    fore_issues: List[Dict[str, Any]] = []
    fore_ok = 0
    unresolved = 0
    for f in foreshadowings:
        status = _s(f.get("status")).lower() or "planted"
        if status in RESOLVED_FORESHADOW_STATUSES:
            fore_ok += 1
            continue
        unresolved += 1
        if _s(f.get("resolve_chapter")):
            fore_ok += 1
        else:
            fore_issues.append({
                "kind": "unresolved_foreshadow", "id": int(f["id"]),
                "name": _s(f.get("title")) or "未命名伏笔",
                "detail": "未回收，也没写回收章节（没有回收计划）"
                          + (f"；埋设于{_s(f.get('plant_chapter'))}" if _s(f.get("plant_chapter")) else ""),
                "fix": {"type": "foreshadow", "foreshadow_id": int(f["id"]),
                        "name": _s(f.get("title")), "description": _s(f.get("description")),
                        "status": _s(f.get("status")), "importance": _s(f.get("importance")),
                        "label": "打开这条伏笔"},
            })
    fore_total = len(foreshadowings)
    domains.append(_domain(
        "foreshadowings", "伏笔", 50 + fore_ok / fore_total * 50 if fore_total else 0,
        fore_total, fore_ok,
        "有伏笔 50 分 +（已回收/有回收计划）占比 50 分",
        f"共 {fore_total} 条伏笔，未回收 {unresolved} 条，其中没回收计划 {len(fore_issues)} 条",
        fore_issues,
        empty_hint="还没有登记伏笔：新增一条，或从已有正文抽取设定。",
        applicable=fore_total > 0,
    ))

    # ── 6 大纲 ──
    outline_issues: List[Dict[str, Any]] = []
    outline_ok = 0
    for o in outlines:
        if _s(o.get("content")):
            outline_ok += 1
        else:
            outline_issues.append({
                "kind": "empty_outline", "id": int(o["id"]),
                "name": _s(o.get("title")) or "未命名大纲",
                "detail": "只有标题，没有大纲内容",
                "fix": {"type": "outline_tab", "tab": "outline",
                        "keyword": _s(o.get("title")), "label": "去大纲剧情补内容"},
            })
    out_total = len(outlines)
    domains.append(_domain(
        "outlines", "大纲", 50 + outline_ok / out_total * 50 if out_total else 0,
        out_total, outline_ok,
        "有大纲 50 分 + 有内容占比 50 分",
        f"共 {out_total} 条大纲，有内容 {outline_ok} 条",
        outline_issues,
        empty_hint="还没有大纲：让 AI 先列一份确认，或手动新增。",
        applicable=out_total > 0,
    ))

    applicable_domains = [d for d in domains if d["applicable"]]
    overall = (int(round(sum(d["score"] for d in applicable_domains)
                          / len(applicable_domains)))
               if applicable_domains else 0)
    # 待修总数 = 逐项问题；未登记方面不逐项刷屏，只在摘要/空态里报（九方面
    # 已登记时缺的方面逐项列，未登记时整方面一条空态入口）
    empty_domains = 0
    return {
        "novel_id": nid,
        "title": _s(novel_rows[0].get("title")),
        "overall_score": overall,
        "formula": "设定库完整度（不是作品完成度）= 已登记方面平均分；未登记方面不计入、单独列出给一键入口",
        "domains": domains,
        "issue_total": sum(d["issue_count"] for d in domains) + empty_domains,
        "counts": {
            "world_settings": len(world_settings), "items": len(items),
            "characters": char_total, "placeholders": placeholder_count, "locations": loc_total,
            "events": ev_total, "foreshadowings": fore_total,
            "outlines": out_total,
        },
    }

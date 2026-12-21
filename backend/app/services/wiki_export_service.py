"""单文件离线交互式设定集 Wiki（.html）导出服务。

直接从主库读取作品的全部设定真源：novels / characters / character_relationships /
world_settings / world_entities(location 地点) / timeline_events / foreshadowings /
outlines / items + item_trajectories / causality_chains / chapters，生成零外部
依赖、双击即开、自带 VVD 黑曜石暗色与宣纸浅色切换、即时搜索与分类筛选的
单文件 HTML 设定集。已删行（deleted_at / status=deleted）不进导出。
入口在编辑器大纲管理面板头「设定完整度」按钮（批5 接通，此前后端有、前端无入口，
且不含地点/事件/关系/大纲，汇编不全）。
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from typing import Any, Dict, List


def _safe_str(val: Any) -> str:
    return "" if val is None else str(val).strip()


def _parse_rules(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, list):
        return "\n".join(str(x) for x in raw if x)
    text = str(raw).strip()
    if text.startswith("["):
        try:
            arr = json.loads(text)
            if isinstance(arr, list):
                return "\n".join(str(x) for x in arr if x)
        except (ValueError, TypeError):
            return text
    return text


async def collect_novel_wiki_data(db, novel_id: str) -> Dict[str, Any]:
    """从 SQLite 连接收集作品完整设定集数据（只读）。"""
    async with db.execute(
        "SELECT id, title, author, genre, description, status FROM novels WHERE id = ?",
        (novel_id,),
    ) as cur:
        novel_row = await cur.fetchone()
    if not novel_row:
        raise ValueError(f"未找到作品（id={novel_id}）")

    async def _fetch_all(sql: str, params: tuple) -> List[Dict[str, Any]]:
        try:
            async with db.execute(sql, params) as c:
                rows = await c.fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []

    # 老库/测试库表可能缺可选列（faction/deleted_at 等）：按实际列拼查询，
    # 缺列给 NULL、缺 deleted_at 不加过滤，不能整表吞成空（假缺数据）。
    _col_cache: Dict[str, set] = {}

    async def _cols(table: str) -> set:
        if table not in _col_cache:
            rows = await _fetch_all(f"PRAGMA table_info({table})", ())
            _col_cache[table] = {str(r.get("name")) for r in rows}
        return _col_cache[table]

    async def _sel(table: str, wanted: List[str]) -> str:
        cols = await _cols(table)
        return ", ".join(c if c in cols else f"NULL AS {c}" for c in wanted)

    async def _alive(table: str) -> str:
        cols = await _cols(table)
        parts = []
        if "deleted_at" in cols:
            parts.append("deleted_at IS NULL")
        if "status" in cols:
            parts.append("COALESCE(status, 'active') != 'deleted'")
        return (" AND " + " AND ".join(parts)) if parts else ""

    nid = str(novel_id)
    characters = await _fetch_all(
        f"SELECT {await _sel('characters', ['id', 'name', 'alias', 'description', 'personality', 'background', 'faction', 'identity'])} "
        f"FROM characters WHERE CAST(novel_id AS TEXT) = ?{await _alive('characters')} ORDER BY id ASC",
        (nid,),
    )
    relationships = await _fetch_all(
        "SELECT r.id, r.relation_type, r.description, "
        "c1.name AS source_name, c2.name AS target_name "
        "FROM character_relationships r "
        "JOIN characters c1 ON c1.id = r.source_character_id "
        "JOIN characters c2 ON c2.id = r.target_character_id "
        "WHERE CAST(r.novel_id AS TEXT) = ? ORDER BY r.id ASC",
        (nid,),
    )
    world_settings = await _fetch_all(
        f"SELECT {await _sel('world_settings', ['id', 'category', 'name', 'description', 'rules'])} "
        f"FROM world_settings WHERE CAST(novel_id AS TEXT) = ?{await _alive('world_settings')} "
        "ORDER BY category ASC, id ASC",
        (nid,),
    )
    loc_status = (" AND COALESCE(entity_status, 'active') = 'active'"
                  if "entity_status" in await _cols("world_entities") else "")
    locations = await _fetch_all(
        f"SELECT {await _sel('world_entities', ['id', 'name', 'summary', 'description', 'properties'])} "
        "FROM world_entities WHERE CAST(novel_id AS TEXT) = ? AND entity_type = 'location'"
        f"{loc_status} ORDER BY id ASC",
        (nid,),
    )
    # 地点父级（located_in/contains 空间关系），导出里写明「位于 X」
    parent_names: Dict[int, str] = {}
    loc_name_by_id = {int(l["id"]): _safe_str(l.get("name")) for l in locations}
    for rel in await _fetch_all(
        "SELECT source_id, target_id, predicate FROM world_relationships "
        "WHERE CAST(novel_id AS TEXT) = ? AND predicate IN ('located_in', 'contains') "
        "AND COALESCE(status, 'active') = 'active'",
        (nid,),
    ):
        if rel.get("predicate") == "contains":
            child, parent = rel.get("target_id"), rel.get("source_id")
        else:
            child, parent = rel.get("source_id"), rel.get("target_id")
        if child is not None and parent is not None and int(parent) in loc_name_by_id:
            parent_names[int(child)] = loc_name_by_id[int(parent)]
    for loc in locations:
        loc["parent_name"] = parent_names.get(int(loc["id"]), "")
    ev_order = ("COALESCE(sort_order, 0) ASC, id ASC"
                if "sort_order" in await _cols("timeline_events") else "id ASC")
    events = await _fetch_all(
        f"SELECT {await _sel('timeline_events', ['id', 'title', 'description', 'time_label', 'chapter', 'era', 'linked_entities'])} "
        f"FROM timeline_events WHERE CAST(novel_id AS TEXT) = ?{await _alive('timeline_events')} "
        f"ORDER BY {ev_order}",
        (nid,),
    )
    foreshadowings = await _fetch_all(
        f"SELECT {await _sel('foreshadowings', ['id', 'title', 'description', 'category', 'status', 'plant_chapter', 'resolve_chapter'])} "
        f"FROM foreshadowings WHERE CAST(novel_id AS TEXT) = ?{await _alive('foreshadowings')} ORDER BY id ASC",
        (nid,),
    )
    ol_order = ("COALESCE(sort_order, 0) ASC, id ASC"
                if "sort_order" in await _cols("outlines") else "id ASC")
    outlines = await _fetch_all(
        f"SELECT {await _sel('outlines', ['id', 'title', 'content', 'chapter_range'])} "
        f"FROM outlines WHERE CAST(novel_id AS TEXT) = ?{await _alive('outlines')} ORDER BY {ol_order}",
        (nid,),
    )
    causalities = await _fetch_all(
        "SELECT id, cause, effect, description, chapter FROM causality_chains "
        "WHERE CAST(novel_id AS TEXT) = ? ORDER BY sort_order ASC, id ASC",
        (nid,),
    )
    # 物品两处真源合并：items 档案 + item_trajectories 轨迹（同名以轨迹流水补充）
    item_rows = await _fetch_all(
        "SELECT id, name, category, rarity, effect, acquisition, status FROM items "
        "WHERE CAST(novel_id AS TEXT) = ? ORDER BY id ASC",
        (nid,),
    )
    trajectories = await _fetch_all(
        "SELECT id, item_name, description, current_holder, current_location, status "
        "FROM item_trajectories WHERE CAST(novel_id AS TEXT) = ? ORDER BY id ASC",
        (nid,),
    )
    items: List[Dict[str, Any]] = []
    traj_by_name = {_safe_str(t.get("item_name")): t for t in trajectories}
    seen_item_names = set()
    for it in item_rows:
        name = _safe_str(it.get("name"))
        seen_item_names.add(name)
        traj = traj_by_name.get(name) or {}
        desc_parts = [
            _safe_str(it.get("effect")),
            f"来历：{_safe_str(it.get('acquisition'))}" if _safe_str(it.get("acquisition")) else "",
            _safe_str(traj.get("description")),
        ]
        items.append({
            "item_name": name or "未命名物品",
            "description": "\n".join(p for p in desc_parts if p),
            "current_holder": _safe_str(traj.get("current_holder")),
            "current_location": _safe_str(traj.get("current_location")),
            "status": _safe_str(it.get("category")) or _safe_str(it.get("status")) or "物品",
        })
    for traj in trajectories:
        if _safe_str(traj.get("item_name")) in seen_item_names:
            continue
        items.append({
            "item_name": _safe_str(traj.get("item_name")) or "未命名道具",
            "description": _safe_str(traj.get("description")),
            "current_holder": _safe_str(traj.get("current_holder")),
            "current_location": _safe_str(traj.get("current_location")),
            "status": _safe_str(traj.get("status")) or "道具",
        })
    chapters = await _fetch_all(
        "SELECT id, chapter_number, title, word_count FROM chapters "
        "WHERE CAST(novel_id AS TEXT) = ? ORDER BY COALESCE(chapter_number, 0) ASC, id ASC",
        (nid,),
    )

    return {
        "novel": dict(novel_row),
        "characters": characters,
        "relationships": relationships,
        "world_settings": world_settings,
        "locations": locations,
        "events": events,
        "foreshadowings": foreshadowings,
        "outlines": outlines,
        "causalities": causalities,
        "items": items,
        "chapters": chapters,
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def render_wiki_html(data: Dict[str, Any]) -> str:
    """将结构化设定集数据渲染为单文件离线交互式 HTML。"""
    novel = data.get("novel") or {}
    title = _safe_str(novel.get("title")) or "未命名作品"
    author = _safe_str(novel.get("author")) or "佚名"
    genre = _safe_str(novel.get("genre")) or "原创"
    synopsis = _safe_str(novel.get("description")) or "暂无作品简介"
    exported_at = _safe_str(data.get("exported_at"))

    cards: List[Dict[str, Any]] = []

    for ch in data.get("characters") or []:
        parts = []
        if _safe_str(ch.get("alias")):
            parts.append(f"别名：{_safe_str(ch.get('alias'))}")
        if _safe_str(ch.get("description")):
            parts.append(_safe_str(ch.get("description")))
        if _safe_str(ch.get("personality")):
            parts.append(f"性格特点：{_safe_str(ch.get('personality'))}")
        if _safe_str(ch.get("background")):
            parts.append(f"背景经历：{_safe_str(ch.get('background'))}")
        if _safe_str(ch.get("faction")):
            parts.append(f"势力：{_safe_str(ch.get('faction'))}")
        if _safe_str(ch.get("identity")):
            parts.append(f"身份：{_safe_str(ch.get('identity'))}")
        cards.append({
            "kind": "character",
            "kindLabel": "角色档案",
            "title": _safe_str(ch.get("name")) or "未命名角色",
            "tag": _safe_str(ch.get("alias")) or "角色",
            "body": "\n".join(parts) or "暂无详细设定",
        })

    for rel in data.get("relationships") or []:
        source = _safe_str(rel.get("source_name"))
        target = _safe_str(rel.get("target_name"))
        relation = _safe_str(rel.get("relation_type")) or "关系"
        cards.append({
            "kind": "relationship",
            "kindLabel": "人物关系",
            "title": f"{source} — {relation} — {target}",
            "tag": relation,
            "body": _safe_str(rel.get("description")) or f"{source} 与 {target}：{relation}",
        })

    for loc in data.get("locations") or []:
        props: Dict[str, Any] = {}
        try:
            parsed = json.loads(loc.get("properties") or "{}")
            if isinstance(parsed, dict):
                props = parsed
        except (ValueError, TypeError):
            props = {}
        loc_type = _safe_str(props.get("location_type")) or "地点"
        parts = []
        if _safe_str(loc.get("parent_name")):
            parts.append(f"位于：{_safe_str(loc.get('parent_name'))}")
        desc = _safe_str(loc.get("description")) or _safe_str(loc.get("summary"))
        if desc:
            parts.append(desc)
        cards.append({
            "kind": "location",
            "kindLabel": "地点",
            "title": _safe_str(loc.get("name")) or "未命名地点",
            "tag": loc_type,
            "body": "\n".join(parts) or "暂无地点描述",
        })

    for ev in data.get("events") or []:
        linked_raw = ev.get("linked_entities")
        try:
            linked = json.loads(linked_raw) if isinstance(linked_raw, str) else (linked_raw or [])
        except (ValueError, TypeError):
            linked = []
        linked_text = "、".join(str(x) for x in linked if str(x).strip()) if isinstance(linked, list) else ""
        meta = []
        if _safe_str(ev.get("era")):
            meta.append(f"分支：{_safe_str(ev.get('era'))}")
        if _safe_str(ev.get("time_label")):
            meta.append(f"时间：{_safe_str(ev.get('time_label'))}")
        if _safe_str(ev.get("chapter")):
            meta.append(f"章节：{_safe_str(ev.get('chapter'))}")
        if linked_text:
            meta.append(f"关联：{linked_text}")
        body = "\n".join([p for p in [_safe_str(ev.get("description")), " · ".join(meta)] if p])
        cards.append({
            "kind": "event",
            "kindLabel": "时间线事件",
            "title": _safe_str(ev.get("title")) or "未命名事件",
            "tag": _safe_str(ev.get("time_label")) or _safe_str(ev.get("chapter")) or "事件",
            "body": body or "暂无事件说明",
        })

    for ol in data.get("outlines") or []:
        cards.append({
            "kind": "outline",
            "kindLabel": "大纲",
            "title": _safe_str(ol.get("title")) or "未命名大纲",
            "tag": _safe_str(ol.get("chapter_range")) or "大纲",
            "body": _safe_str(ol.get("content")) or "暂无大纲内容",
        })

    for ws in data.get("world_settings") or []:
        rules_text = _parse_rules(ws.get("rules"))
        desc = _safe_str(ws.get("description"))
        body_parts = [p for p in [desc, f"规则细则：\n{rules_text}" if rules_text and rules_text != desc else ""] if p]
        cards.append({
            "kind": "world",
            "kindLabel": "世界观设定",
            "title": _safe_str(ws.get("name")) or "未命名设定",
            "tag": _safe_str(ws.get("category")) or "世界观",
            "body": "\n\n".join(body_parts) or "暂无详细说明",
        })

    for fs in data.get("foreshadowings") or []:
        meta = []
        if _safe_str(fs.get("plant_chapter")):
            meta.append(f"埋设：{_safe_str(fs.get('plant_chapter'))}")
        if _safe_str(fs.get("resolve_chapter")):
            meta.append(f"回收：{_safe_str(fs.get('resolve_chapter'))}")
        status_map = {"planted": "已埋设", "resolved": "已回收", "abandoned": "已弃置"}
        st_label = status_map.get(_safe_str(fs.get("status")), _safe_str(fs.get("status")) or "伏笔")
        body = "\n".join([p for p in [_safe_str(fs.get("description")), " · ".join(meta)] if p])
        cards.append({
            "kind": "foreshadow",
            "kindLabel": "剧情伏笔",
            "title": _safe_str(fs.get("title")) or "未命名伏笔",
            "tag": st_label,
            "body": body or "暂无伏笔说明",
        })

    for ca in data.get("causalities") or []:
        cause = _safe_str(ca.get("cause"))
        effect = _safe_str(ca.get("effect"))
        desc = _safe_str(ca.get("description"))
        ch_ref = _safe_str(ca.get("chapter"))
        body_lines = [p for p in [f"因：{cause}" if cause else "", f"果：{effect}" if effect else "", desc, f"关联章节：{ch_ref}" if ch_ref else ""] if p]
        cards.append({
            "kind": "causality",
            "kindLabel": "因果脉络",
            "title": cause[:32] or "因果节点",
            "tag": ch_ref or "因果链",
            "body": "\n".join(body_lines) or "暂无说明",
        })

    for it in data.get("items") or []:
        meta = []
        if _safe_str(it.get("current_holder")):
            meta.append(f"当前持有：{_safe_str(it.get('current_holder'))}")
        if _safe_str(it.get("current_location")):
            meta.append(f"所在位置：{_safe_str(it.get('current_location'))}")
        body = "\n".join([p for p in [_safe_str(it.get("description")), " · ".join(meta)] if p])
        cards.append({
            "kind": "item",
            "kindLabel": "道具法宝",
            "title": _safe_str(it.get("item_name")) or "未命名道具",
            "tag": _safe_str(it.get("status")) or "道具",
            "body": body or "暂无说明",
        })

    chapters = data.get("chapters") or []
    total_words = sum(int(c.get("word_count") or 0) for c in chapters)

    # 仅渲染转义后的静态 HTML + 安全 JSON 数据（避免 </script> 闭合注入）
    safe_cards_json = json.dumps(cards, ensure_ascii=False).replace("</", "<\\/")
    cards_html_parts: List[str] = []
    for idx, c in enumerate(cards):
        cards_html_parts.append(
            f'<article class="card" data-kind="{html.escape(c["kind"])}" data-idx="{idx}">'
            f'<div class="card-head">'
            f'<span class="badge badge-{html.escape(c["kind"])}">{html.escape(c["kindLabel"])}</span>'
            f'<span class="subtag">{html.escape(c["tag"])}</span>'
            f'</div>'
            f'<h3 class="card-title">{html.escape(c["title"])}</h3>'
            f'<p class="card-body">{html.escape(c["body"])}</p>'
            f'</article>'
        )
    cards_markup = "\n".join(cards_html_parts) if cards_html_parts else '<div class="empty">当前作品尚未录入设定条目。</div>'

    chapters_markup = "\n".join(
        f'<li><span class="ch-num">第 {int(c.get("chapter_number") or (i + 1))} 章</span>'
        f'<span class="ch-title">{html.escape(_safe_str(c.get("title")) or f"第{i + 1}章")}</span>'
        f'<span class="ch-words">{int(c.get("word_count") or 0):,} 字</span></li>'
        for i, c in enumerate(chapters)
    )

    return f"""<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title)} · 离线设定集 Wiki</title>
  <style>
    :root {{
      --bg: #f8f7f4; --bg-side: #f1efe9; --card: #ffffff; --elevated: #fffdf9;
      --text: #141413; --muted: #65625d; --subtle: #96918a;
      --border: rgba(20, 20, 19, 0.08); --hover: rgba(20, 20, 19, 0.04);
      --accent: #18181b; --accent-fg: #ffffff; --edge: inset 0 1px 0 rgba(255,255,255,0.9);
      --shadow: 0 4px 12px -4px rgba(0,0,0,0.06);
    }}
    [data-theme="dark"] {{
      --bg: #09090b; --bg-side: #111113; --card: #18181b; --elevated: #26262a;
      --text: #fafafa; --muted: #a1a1aa; --subtle: #71717a;
      --border: rgba(250, 250, 250, 0.07); --hover: rgba(250, 250, 250, 0.06);
      --accent: #f4f4f5; --accent-fg: #09090b; --edge: inset 0 1px 0 rgba(255,255,255,0.045);
      --shadow: 0 4px 12px -8px rgba(0,0,0,0.65);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
      line-height: 1.6;
    }}
    .shell {{ display: grid; grid-template-columns: 260px 1fr; min-height: 100vh; }}
    @media (max-width: 820px) {{ .shell {{ grid-template-columns: 1fr; }} aside {{ border-right: none; border-bottom: 1px solid var(--border); }} }}
    aside {{
      background: var(--bg-side); border-right: 1px solid var(--border);
      padding: 24px 18px; display: flex; flex-direction: column; gap: 18px;
    }}
    .book-title {{ margin: 0; font-size: 20px; font-weight: 700; letter-spacing: -0.01em; }}
    .book-meta {{ font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }}
    .synopsis {{ font-size: 13px; color: var(--muted); margin: 0; white-space: pre-wrap; }}
    .nav-btn {{
      width: 100%; text-align: left; padding: 8px 12px; border-radius: 8px;
      border: 1px solid transparent; background: transparent; color: var(--muted);
      cursor: pointer; font-size: 13px; display: flex; justify-content: space-between;
    }}
    .nav-btn:hover {{ background: var(--hover); color: var(--text); }}
    .nav-btn.active {{ background: var(--card); color: var(--text); border-color: var(--border); box-shadow: var(--edge); font-weight: 600; }}
    main {{ padding: 28px 36px; max-width: 1120px; width: 100%; }}
    .topbar {{ display: flex; gap: 12px; align-items: center; justify-content: space-between; margin-bottom: 22px; flex-wrap: wrap; }}
    .search {{
      flex: 1; min-width: 220px; padding: 9px 14px; border-radius: 10px;
      border: 1px solid var(--border); background: var(--card); color: var(--text);
      font-size: 14px; outline: none;
    }}
    .search:focus {{ border-color: rgba(138, 150, 216, 0.6); box-shadow: 0 0 0 2px rgba(138, 150, 216, 0.25); }}
    .theme-btn {{
      padding: 8px 14px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--card); color: var(--text); cursor: pointer; font-size: 13px;
    }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 14px; }}
    .card {{
      background: var(--card); border: 1px solid var(--border); border-radius: 12px;
      padding: 16px; box-shadow: var(--edge), var(--shadow); display: flex; flex-direction: column; gap: 8px;
    }}
    .card-head {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
    .badge {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 600; }}
    .badge-character {{ background: rgba(138, 150, 216, 0.16); color: #8a96d8; }}
    .badge-relationship {{ background: rgba(244, 114, 182, 0.14); color: #f472b6; }}
    .badge-location {{ background: rgba(45, 212, 191, 0.14); color: #2dd4bf; }}
    .badge-event {{ background: rgba(96, 165, 250, 0.14); color: #60a5fa; }}
    .badge-outline {{ background: rgba(192, 132, 252, 0.14); color: #c084fc; }}
    .badge-world {{ background: rgba(52, 211, 153, 0.14); color: #34d399; }}
    .badge-foreshadow {{ background: rgba(251, 191, 36, 0.14); color: #fbbf24; }}
    .badge-causality {{ background: rgba(248, 113, 113, 0.14); color: #f87171; }}
    .badge-item {{ background: rgba(161, 161, 170, 0.16); color: var(--muted); }}
    .subtag {{ font-size: 11px; color: var(--subtle); }}
    .card-title {{ margin: 0; font-size: 15px; font-weight: 600; }}
    .card-body {{ margin: 0; font-size: 13px; color: var(--muted); white-space: pre-wrap; word-break: break-word; }}
    .empty {{ padding: 48px 16px; text-align: center; color: var(--subtle); font-size: 14px; }}
    .chapters {{ margin-top: 32px; padding-top: 20px; border-top: 1px solid var(--border); }}
    .chapters h2 {{ font-size: 15px; margin: 0 0 12px; }}
    .chapters ul {{ list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 8px; }}
    .chapters li {{
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      padding: 8px 12px; border-radius: 8px; background: var(--card); border: 1px solid var(--border); font-size: 12px;
    }}
    .ch-num {{ color: var(--subtle); flex-shrink: 0; }}
    .ch-title {{ flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .ch-words {{ color: var(--subtle); flex-shrink: 0; }}
    .foot {{ margin-top: auto; font-size: 11px; color: var(--subtle); }}
  </style>
</head>
<body>
  <div class="shell">
    <aside>
      <div>
        <h1 class="book-title">{html.escape(title)}</h1>
        <div class="book-meta">
          <span>作者：{html.escape(author)}</span>
          <span>题材：{html.escape(genre)}</span>
          <span>{len(chapters)} 章 · {total_words:,} 字</span>
        </div>
      </div>
      <p class="synopsis">{html.escape(synopsis)}</p>
      <nav id="wiki-nav">
        <button class="nav-btn active" data-filter="all"><span>全部设定</span><span>{len(cards)}</span></button>
        <button class="nav-btn" data-filter="character"><span>角色档案</span><span>{len(data.get("characters") or [])}</span></button>
        <button class="nav-btn" data-filter="relationship"><span>人物关系</span><span>{len(data.get("relationships") or [])}</span></button>
        <button class="nav-btn" data-filter="location"><span>地点</span><span>{len(data.get("locations") or [])}</span></button>
        <button class="nav-btn" data-filter="event"><span>时间线事件</span><span>{len(data.get("events") or [])}</span></button>
        <button class="nav-btn" data-filter="outline"><span>大纲</span><span>{len(data.get("outlines") or [])}</span></button>
        <button class="nav-btn" data-filter="world"><span>世界观设定</span><span>{len(data.get("world_settings") or [])}</span></button>
        <button class="nav-btn" data-filter="foreshadow"><span>剧情伏笔</span><span>{len(data.get("foreshadowings") or [])}</span></button>
        <button class="nav-btn" data-filter="causality"><span>因果脉络</span><span>{len(data.get("causalities") or [])}</span></button>
        <button class="nav-btn" data-filter="item"><span>道具法宝</span><span>{len(data.get("items") or [])}</span></button>
      </nav>
      <div class="foot">离线设定集导出于 {html.escape(exported_at)}</div>
    </aside>
    <main>
      <div class="topbar">
        <input id="wiki-search" class="search" type="search" placeholder="搜索人物、世界观、伏笔、道具关键词…" />
        <button id="theme-toggle" class="theme-btn" type="button">切换浅色 / 深色</button>
      </div>
      <section id="wiki-grid" class="grid">{cards_markup}</section>
      <section class="chapters">
        <h2>章节目录（共 {len(chapters)} 章）</h2>
        <ul>{chapters_markup}</ul>
      </section>
    </main>
  </div>
  <script>
    (function () {{
      var CARDS = {safe_cards_json};
      var activeKind = 'all';
      var qInput = document.getElementById('wiki-search');
      var cardsEls = Array.prototype.slice.call(document.querySelectorAll('#wiki-grid .card'));
      var navBtns = Array.prototype.slice.call(document.querySelectorAll('#wiki-nav .nav-btn'));
      function applyFilter() {{
        var q = (qInput.value || '').trim().toLowerCase();
        cardsEls.forEach(function (el) {{
          var idx = Number(el.getAttribute('data-idx'));
          var item = CARDS[idx];
          var kindOk = activeKind === 'all' || el.getAttribute('data-kind') === activeKind;
          var textOk = !q || (item && ((item.title + ' ' + item.tag + ' ' + item.body).toLowerCase().indexOf(q) !== -1));
          el.style.display = (kindOk && textOk) ? '' : 'none';
        }});
      }}
      navBtns.forEach(function (btn) {{
        btn.addEventListener('click', function () {{
          activeKind = btn.getAttribute('data-filter') || 'all';
          navBtns.forEach(function (b) {{ b.classList.toggle('active', b === btn); }});
          applyFilter();
        }});
      }});
      qInput.addEventListener('input', applyFilter);
      document.getElementById('theme-toggle').addEventListener('click', function () {{
        var root = document.documentElement;
        root.setAttribute('data-theme', root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
      }});
    }})();
  </script>
</body>
</html>
"""

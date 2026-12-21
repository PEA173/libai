"""
大纲管理与推演分析一体化同步服务
实现推演分析数据 (reader.db) ↔ 创作大纲中枢 (app.db: characters, world_settings, outlines, character_relationships)
的双向深度消融与统一呈现。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _reader_id(novel_id: str | int) -> str:
    nid = str(novel_id)
    return nid if nid.startswith("bridge-") else f"bridge-{nid}"


def _creative_id(reader_or_creative_id: str | int) -> str:
    s = str(reader_or_creative_id)
    return s[7:] if s.startswith("bridge-") else s


def _extract_name_list(raw_list: Any) -> List[str]:
    if not raw_list:
        return []
    res: List[str] = []
    for item in raw_list:
        if isinstance(item, str):
            res.append(item)
        elif isinstance(item, dict):
            val = item.get("alias") or item.get("name") or item.get("title") or ""
            if val:
                res.append(str(val))
        else:
            res.append(str(item))
    return res


async def sync_analysis_to_creative_outline(novel_id: str | int) -> Dict[str, Any]:
    """
    自底向上同步：将 reader.db 中 AI 逆向推演提取的人物、势力、世界观地理与道具、冲突时间线，
    格式化为标准 Markdown 结构，增量回填/合并到创作库 (app.db) 的大纲管理各表中。
    """
    from app.core.database import get_standalone_db
    from app.reader_v2.services.series_bible_service import collect_data

    reader_nid = _reader_id(novel_id)
    c_nid = _creative_id(novel_id)

    try:
        bible = await collect_data(reader_nid, export_all=True)
    except Exception as e:
        # 内部异常（如 reader 侧查无此书）只进日志，不甩给用户；
        # 对用户明说：没有可同步的成果、同步了 0 条、为什么、下一步做什么。
        logger.warning(f"[outline_analysis_sync] 收集 reader 推演数据失败 (可能尚未分析): {e}")
        return {
            "characters_synced": 0,
            "world_synced": 0,
            "outlines_synced": 0,
            "relationships_synced": 0,
            "total_synced": 0,
            "status": "no_data",
            "message": (
                "没有可同步的推演成果，同步了 0 条。"
                "这本书还没有推演分析结果（没跑过推演分析，或分析还没产出人物/设定），"
                "先跑一次推演分析，再回来同步。"
            ),
        }

    app_db = await get_standalone_db("app")
    chars_synced = 0
    world_synced = 0
    outlines_synced = 0
    rels_synced = 0

    try:
        # 1. 人物档案同步到 characters 表
        async with app_db.execute(
            "SELECT id, name FROM characters WHERE CAST(novel_id AS TEXT) = ?",
            (c_nid,),
        ) as cur:
            existing_chars = {row["name"]: row["id"] for row in await cur.fetchall()}

        for p in bible.characters:
            name = (p.get("name") or "").strip()
            if not name:
                continue

            org = p.get("org") or ""
            alias_list = _extract_name_list(p.get("aliases"))
            aliases = ", ".join(alias_list)
            personality = p.get("personality") or "暂无明确性格特征记录"
            background = p.get("background") or "随剧情推进逐渐揭晓"
            ch_count = p.get("chapter_count") or 0
            first_ch = p.get("first_chapter") or 1

            # 生成规范的 Markdown 人设卡
            md_desc = (
                f"### 【人设档案】{name}\n"
                f"- **所属势力/宗门**：{org or '散修/未知'}\n"
                f"- **登场范围**：首登于第 {first_ch} 章（共出场 {ch_count} 章）\n"
                f"- **已知别名**：{aliases or '无'}\n\n"
                f"#### 性格特征\n{personality}\n\n"
                f"#### 生平与故事背景\n{background}\n"
            )

            if name in existing_chars:
                # 增量补充已有角色
                char_id = existing_chars[name]
                await app_db.execute(
                    """
                    UPDATE characters
                    SET alias = CASE WHEN alias IS NULL OR alias = '' THEN ? ELSE alias END,
                        personality = CASE WHEN personality IS NULL OR personality = '' THEN ? ELSE personality END,
                        background = CASE WHEN background IS NULL OR background = '' THEN ? ELSE background END,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (aliases, personality, background, char_id),
                )
            else:
                # 插入新角色
                async with app_db.execute(
                    """
                    INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                    """,
                    (c_nid, name, aliases, md_desc, personality, background),
                ) as ins_cur:
                    existing_chars[name] = ins_cur.lastrowid
                chars_synced += 1

        # 2. 关系网络同步到 character_relationships 表
        if bible.relations:
            edges = bible.relations.get("edges") or []
            for e in edges:
                src_name = e.get("source") if isinstance(e.get("source"), str) else (e.get("source") or {}).get("name")
                tgt_name = e.get("target") if isinstance(e.get("target"), str) else (e.get("target") or {}).get("name")
                if not src_name or not tgt_name:
                    continue

                src_id = existing_chars.get(src_name)
                tgt_id = existing_chars.get(tgt_name)
                if not src_id or not tgt_id or src_id == tgt_id:
                    continue

                all_t = e.get("all_types") or []
                rel_type = e.get("relation_type") or (all_t[0] if all_t else "认识")
                weight = e.get("weight") or 1
                desc = f"共同出场章节：{e.get('chapters', [])[:5]}"

                async with app_db.execute(
                    """
                    SELECT id FROM character_relationships
                    WHERE novel_id = ? AND source_character_id = ? AND target_character_id = ?
                    """,
                    (c_nid, src_id, tgt_id),
                ) as cur:
                    row = await cur.fetchone()

                if not row:
                    await app_db.execute(
                        """
                        INSERT INTO character_relationships
                        (novel_id, source_character_id, target_character_id, relation_type, affinity_score, description, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                        """,
                        (c_nid, src_id, tgt_id, rel_type, weight, desc),
                    )
                    rels_synced += 1

        # 3. 组织势力、地点据点、物品神兵同步到 world_settings 表
        async with app_db.execute(
            "SELECT name, category FROM world_settings WHERE CAST(novel_id AS TEXT) = ?",
            (c_nid,),
        ) as cur:
            existing_world = {(row["name"], row["category"]) for row in await cur.fetchall()}

        # 3.1 组织势力
        for org in bible.orgs:
            org_name = (org.get("name") or "").strip()
            if not org_name or (org_name, "宗门势力") in existing_world:
                continue
            leader = org.get("leader") or "未知"
            desc = org.get("description") or "核心宗门或道统势力"
            members_list = _extract_name_list(org.get("members"))
            members = ", ".join(members_list)
            content_md = (
                f"### 【宗门势力】{org_name}\n"
                f"- **领袖/宗主**：{leader}\n"
                f"- **已知门人/核心修士**：{members or '暂无'}\n\n"
                f"#### 势力纲领与背景\n{desc}\n"
            )
            await app_db.execute(
                """
                INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                (c_nid, "宗门势力", org_name, content_md, "[]"),
            )
            existing_world.add((org_name, "宗门势力"))
            world_synced += 1

        # 3.2 地点地理据点
        for loc in bible.locations:
            loc_name = (loc.get("name") or "").strip()
            if not loc_name or (loc_name, "地理据点") in existing_world:
                continue
            desc = loc.get("description") or "重要剧情发生地或宗门秘境"
            ch_refs = loc.get("chapters") or []
            content_md = (
                f"### 【地理据点】{loc_name}\n"
                f"- **关联章节**：第 {ch_refs[:5]} 章等\n\n"
                f"#### 空间地理描述\n{desc}\n"
            )
            await app_db.execute(
                """
                INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                (c_nid, "地理据点", loc_name, content_md, "[]"),
            )
            existing_world.add((loc_name, "地理据点"))
            world_synced += 1

        # 3.3 物品道具
        for item in bible.items:
            item_name = (item.get("name") or "").strip()
            if not item_name or (item_name, "神兵道具") in existing_world:
                continue
            desc = item.get("description") or "关键法宝道具"
            holder = item.get("holder") or "暂无持有者"
            content_md = (
                f"### 【神兵道具】{item_name}\n"
                f"- **当前持有者**：{holder}\n\n"
                f"#### 道具特征与功效\n{desc}\n"
            )
            await app_db.execute(
                """
                INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                (c_nid, "神兵道具", item_name, content_md, "[]"),
            )
            existing_world.add((item_name, "神兵道具"))
            world_synced += 1

        # 4a. 推演事件同步到时间线真源 timeline_events（批1打通：
        # 此前只聚合进 outlines，时间线弹窗看不见推演事件）。
        # 判重同书+同标题+同章节，重复同步不重复进。
        timeline_synced = 0
        if bible.timeline:
            try:
                from app.services.world_data_unify import ensure_unify_columns

                await ensure_unify_columns(app_db)
                async with app_db.execute(
                    "SELECT title, chapter FROM timeline_events WHERE CAST(novel_id AS TEXT) = ?",
                    (c_nid,),
                ) as cur:
                    existing_events = {
                        (str(r["title"]).strip(), str(r["chapter"] or ""))
                        for r in await cur.fetchall()
                    }
                async with app_db.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) AS m FROM timeline_events WHERE CAST(novel_id AS TEXT) = ?",
                    (c_nid,),
                ) as cur:
                    _row = await cur.fetchone()
                    next_sort = int(_row["m"] or 0) + 10
                for ev in bible.timeline:
                    ch = ev.get("chapter") or 1
                    summary = str(ev.get("summary") or ev.get("title") or "").strip()
                    if not summary:
                        continue
                    chapter_label = f"第{ch}章"
                    if (summary, chapter_label) in existing_events:
                        continue
                    chars_list = _extract_name_list(ev.get("characters"))
                    linked = [f"角色:{c}" for c in chars_list] + [f"章节:{chapter_label}"]
                    await app_db.execute(
                        """INSERT INTO timeline_events
                           (novel_id, title, description, time_label, chapter, event_type,
                            sort_order, importance, era, linked_entities, auto_extracted,
                            source, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, 'plot', ?, 'normal', '主线', ?, 1,
                                   'outline_analysis_sync', datetime('now'), datetime('now'))""",
                        (c_nid, summary, summary, chapter_label, chapter_label,
                         next_sort, json.dumps(linked, ensure_ascii=False)),
                    )
                    existing_events.add((summary, chapter_label))
                    next_sort += 10
                    timeline_synced += 1
            except Exception as _tl_err:
                logger.warning(f"[outline_analysis_sync] 推演事件进时间线失败: {_tl_err}")

        # 4. 时间线与核心冲突同步到 outlines 表
        if bible.timeline:
            async with app_db.execute(
                "SELECT title FROM outlines WHERE CAST(novel_id AS TEXT) = ?",
                (c_nid,),
            ) as cur:
                existing_outlines = {row["title"] for row in await cur.fetchall()}

            # 按 10 章为一个大纲区间进行归集
            events_by_bucket: Dict[str, List[Dict[str, Any]]] = {}
            for ev in bible.timeline:
                ch = ev.get("chapter") or 1
                bucket_start = ((ch - 1) // 10) * 10 + 1
                bucket_end = bucket_start + 9
                bucket_key = f"第 {bucket_start} ~ {bucket_end} 章"
                events_by_bucket.setdefault(bucket_key, []).append(ev)

            sort_idx = 100
            for bucket_key, ev_list in sorted(events_by_bucket.items()):
                title = f"{bucket_key} 剧情主线与冲突"
                if title in existing_outlines:
                    continue

                lines = [f"## {title}\n", f"> 聚合推演时序事件共 {len(ev_list)} 处\n"]
                for e in ev_list[:8]:
                    ch = e.get("chapter", 1)
                    summary = e.get("summary") or e.get("title") or "核心剧情推进"
                    chars_list = _extract_name_list(e.get("characters"))
                    chars = ", ".join(chars_list)
                    lines.append(f"- **第 {ch} 章**：{summary}" + (f"（参与角色：{chars}）" if chars else ""))

                content_md = "\n".join(lines)
                await app_db.execute(
                    """
                    INSERT INTO outlines (novel_id, title, content, chapter_range, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                    """,
                    (c_nid, title, content_md, bucket_key, sort_idx),
                )
                existing_outlines.add(title)
                outlines_synced += 1
                sort_idx += 10

        await app_db.commit()

        # 批1打通：同步进来的地理据点立刻进地图真源（不等打开地图懒同步）
        try:
            from app.services.world_data_unify import sync_geography_to_map

            await sync_geography_to_map(app_db, c_nid)
        except Exception as _geo_err:
            logger.warning(f"[outline_analysis_sync] 地理据点进地图失败: {_geo_err}")

        logger.info(
            f"[outline_analysis_sync] 作品 {c_nid} 成功同步: 人物={chars_synced}, "
            f"关系={rels_synced}, 世界观设定={world_synced}, 大纲冲突={outlines_synced}"
        )
        total_synced = chars_synced + rels_synced + world_synced + outlines_synced + timeline_synced
        if total_synced == 0:
            # 有推演数据但全是已同步过的旧条目：明说 0 条，不报假成功
            return {
                "characters_synced": 0,
                "relationships_synced": 0,
                "world_synced": 0,
                "outlines_synced": 0,
                "timeline_synced": 0,
                "total_synced": 0,
                "status": "nothing_new",
                "message": (
                    "没有新的可同步推演成果，同步了 0 条。"
                    "推演分析里的人物/设定/大纲此前都已同步过，没有新增内容。"
                ),
            }
        return {
            "characters_synced": chars_synced,
            "relationships_synced": rels_synced,
            "world_synced": world_synced,
            "outlines_synced": outlines_synced,
            "timeline_synced": timeline_synced,
            "total_synced": total_synced,
            "status": "synced",
            "message": (
                f"推演成果已同步到大纲设定：新增人物 {chars_synced}、关系 {rels_synced}、"
                f"世界观设定 {world_synced}、大纲 {outlines_synced}、时间线事件 {timeline_synced}，共 {total_synced} 条。"
            ),
        }
    finally:
        await app_db.close()


async def get_unified_3d_graph_data(novel_id: str | int) -> Dict[str, Any]:
    """
    获取统一的 3D 人物关系图谱数据：
    优先融合 app.db (作者设定的角色与关系) + reader.db (推演分析出的真实剧情拓扑)，
    输出规范的 { nodes, links, factions, entities, relationships }（严格兼容 Rule E）。
    """
    from app.core.database import get_standalone_db
    from app.reader_v2.services.visualization_service import get_graph_data, get_analyzed_range

    c_nid = _creative_id(novel_id)
    reader_nid = _reader_id(novel_id)

    nodes_map: Dict[str, Dict[str, Any]] = {}
    links_list: List[Dict[str, Any]] = []
    factions_set = set()

    # 1. 读取 app.db 中已有的角色与人设（真源；faction/identity/importance 是真列，
    #    此前不读导致势力恒「未知」、首人假主角、出场假 5 章 —— 批4 打通）
    from app.services import character_graph as _cg

    app_db = await get_standalone_db("app")
    hidden = {"person": set(), "relation": set()}
    alias_to_name: Dict[str, str] = {}
    try:
        try:
            await _cg.ensure_graph_tables(app_db)
            await app_db.commit()
            hidden = await _cg.hidden_keys(app_db, c_nid)
        except Exception as exc:  # 抑制表不可用时图谱照常显示，改错端点会明示失败
            logger.warning(f"[outline_analysis_sync] 图谱抑制表不可用: {exc}")
        async with app_db.execute(
            "SELECT id, name, alias, description, personality, background, "
            "faction, identity, importance, status FROM characters "
            "WHERE CAST(novel_id AS TEXT) = ? ORDER BY id ASC",
            (c_nid,),
        ) as cur:
            char_rows = await cur.fetchall()

        # 老书没标定位时首位人物按主角兜底（孵化/抽取/手动标过主角的以标记为准）
        _dict_rows = [dict(r) if not isinstance(r, dict) else r for r in char_rows]
        _any_main = any(
            str(r.get("importance") or "").lower() in ("main", "protagonist")
            or str(r.get("identity") or "") == "主角" or r.get("alias") == "主角"
            for r in _dict_rows if str(r.get("status") or "active") != "deleted"
        )
        char_id_to_name: Dict[int, str] = {}
        for _raw_r in char_rows:
            r = dict(_raw_r) if not isinstance(_raw_r, dict) else _raw_r
            if str(r.get("status") or "active") == "deleted":
                continue
            cid = r["id"]
            name = r["name"]
            char_id_to_name[cid] = name
            if r.get("alias"):
                alias_to_name[_cg.person_key(r.get("alias"))] = name
            identity = str(r.get("identity") or "").strip()
            importance = str(r.get("importance") or "").strip().lower()
            if importance in ("main", "protagonist") or identity == "主角" or r.get("alias") == "主角":
                role = "主角"
            elif importance == "rival" or "反派" in identity or "对手" in identity:
                role = "反派"
            elif identity:
                role = identity
            elif not _any_main and not nodes_map:
                role = "主角"
            else:
                role = "配角"
            faction = str(r.get("faction") or "").strip() or "未分势力"
            factions_set.add(faction)
            nodes_map[name] = {
                "id": name,
                "name": name,
                "type": "person",
                "character_id": cid,
                "source": "library",
                "role": role,
                "identity": identity,
                "org": faction,
                "faction": faction,
                "chapter_count": 0,
                "description": r.get("description") or r.get("personality") or "",
                "val": 12,
                "aliases": [r.get("alias")] if r.get("alias") and r.get("alias") != "主角" else [],
            }

        # 读取 app.db 关系
        async with app_db.execute(
            """
            SELECT id, source_character_id, target_character_id, relation_type, affinity_score, description
            FROM character_relationships
            WHERE CAST(novel_id AS TEXT) = ?
            """,
            (c_nid,),
        ) as cur:
            rel_rows = await cur.fetchall()

        for _raw_rel in rel_rows:
            rel = dict(_raw_rel) if not isinstance(_raw_rel, dict) else _raw_rel
            src = char_id_to_name.get(rel.get("source_character_id"))
            tgt = char_id_to_name.get(rel.get("target_character_id"))
            if src and tgt and src != tgt:
                links_list.append({
                    "source": src,
                    "target": tgt,
                    "relation": rel.get("relation_type") or "关联",
                    "category": _infer_category(rel.get("relation_type") or ""),
                    "weight": max(1, int(rel.get("affinity_score") or 1)),
                    "description": rel.get("description") or "",
                    "relation_id": rel.get("id"),
                    "source_kind": "library",
                })
    finally:
        await app_db.close()

    # 2. 融合 reader.db 中的推演成果
    try:
        first, last = await get_analyzed_range(reader_nid)
        if first > 0:
            reader_graph = await get_graph_data(reader_nid, first, last)
            r_nodes = reader_graph.get("nodes") or []
            r_edges = reader_graph.get("edges") or []

            for rn in r_nodes:
                name = rn.get("name")
                if not name:
                    continue
                # 别名归一到库内本名；作者移除/删掉的人不许推演层复活
                name = alias_to_name.get(_cg.person_key(name), name)
                if name not in nodes_map and _cg.person_key(name) in hidden["person"]:
                    continue
                org = rn.get("org") or "未分势力"
                factions_set.add(org)

                ch_cnt = rn.get("chapter_count") or 1
                if name in nodes_map:
                    # 补充推演事实
                    nodes_map[name]["chapter_count"] = max(nodes_map[name]["chapter_count"], ch_cnt)
                    if org and org != "未知势力":
                        nodes_map[name]["org"] = org
                        nodes_map[name]["faction"] = org
                    nodes_map[name]["val"] = max(8, min(30, ch_cnt * 3))
                else:
                    nodes_map[name] = {
                        "id": name,
                        "name": name,
                        "type": "person",
                        "character_id": None,
                        "source": "reader",
                        "role": "配角",
                        "org": org,
                        "faction": org,
                        "chapter_count": ch_cnt,
                        "description": f"推演识别 · 出场 {ch_cnt} 章（未入库）",
                        "val": max(6, min(26, ch_cnt * 3)),
                        "aliases": rn.get("aliases") or [],
                    }

            # 融合边
            existing_pairs = {(l["source"], l["target"]) for l in links_list}
            for re in r_edges:
                src = re.get("source") if isinstance(re.get("source"), str) else (re.get("source") or {}).get("name")
                tgt = re.get("target") if isinstance(re.get("target"), str) else (re.get("target") or {}).get("name")
                if not src or not tgt or src == tgt:
                    continue
                src = alias_to_name.get(_cg.person_key(src), src)
                tgt = alias_to_name.get(_cg.person_key(tgt), tgt)
                if src not in nodes_map or tgt not in nodes_map:
                    continue
                if (src, tgt) in existing_pairs or (tgt, src) in existing_pairs:
                    continue
                rel_type = re.get("relation_type") or "关联"
                if _cg.relation_key(src, tgt, rel_type) in hidden["relation"]:
                    continue
                existing_pairs.add((src, tgt))
                cat = _infer_category(rel_type, re.get("category") or "")
                links_list.append({
                    "source": src,
                    "target": tgt,
                    "relation": rel_type,
                    "category": cat,
                    "weight": max(1, int(re.get("weight") or 1)),
                    "chapters": re.get("chapters") or [],
                    "relation_id": None,
                    "source_kind": "reader",
                })
    except Exception as e:
        logger.warning(f"[outline_analysis_sync] 融合 reader 拓扑异常: {e}")

    # 3. 【G-04 角色图谱联动闭环】融合状态增量版本机的最新物理镜像 (战力境界/法宝道具/身体伤势)
    try:
        from app.services.state_delta_service import StateDeltaService
        accumulated = StateDeltaService.get_accumulated_state(c_nid)
        acc_realms = accumulated.get("accumulated_realms") or {}
        inventory_ledger = accumulated.get("inventory_ledger") or {}
        health_injuries = accumulated.get("current_health_injuries") or []

        # 提取持有物品与当前伤势摘要
        held_items = [name for name, info in inventory_ledger.items() if info.get("status") == "held"]
        injury_texts = [inj.get("injury", "") for inj in health_injuries if inj.get("injury")]

        for node_name, node_data in nodes_map.items():
            # 匹配角色名或主角
            is_main = node_data.get("role") in ("protagonist", "主角")
            matched_realm = acc_realms.get(node_name) or (acc_realms.get("主角") if is_main else None)
            if matched_realm:
                node_data["realm"] = matched_realm
                # 动态提权
                node_data["val"] = max(node_data.get("val", 12), 20)
                if matched_realm not in node_data.get("description", ""):
                    node_data["description"] = f"[{matched_realm}] {node_data.get('description', '')}".strip()

            if is_main:
                if held_items:
                    node_data["inventory"] = held_items
                if injury_texts:
                    node_data["health_status"] = injury_texts[0]
    except Exception as delta_e:
        logger.warning(f"[outline_analysis_sync] 融合 state delta 状态镜像异常: {delta_e}")

    # 规范化输出
    nodes = list(nodes_map.values())
    factions = sorted({n.get("faction") or "未分势力" for n in nodes})

    # 严格兼容 Rule E: 同时提供 {nodes, links} 与 {entities, relationships}
    entities = [
        {
            "name": n["name"],
            "type": n["type"],
            "aliases": n.get("aliases", []),
            "description": n.get("description", ""),
            "role": n.get("role", "supporting"),
            "faction": n.get("faction", ""),
            "character_id": n.get("character_id"),
            "source": n.get("source", "library"),
            "realm": n.get("realm", ""),
            "inventory": n.get("inventory", []),
            "health_status": n.get("health_status", ""),
        }
        for n in nodes
    ]
    relationships = [
        {
            "source": l["source"],
            "target": l["target"],
            "relation": l["relation"],
            "type": l["category"],
            "weight": l["weight"],
        }
        for l in links_list
    ]

    return {
        "nodes": nodes,
        "links": links_list,
        "factions": factions,
        "entities": entities,
        "relationships": relationships,
    }


def _infer_category(rel: str, explicit: str = "") -> str:
    from app.services.character_graph import infer_category

    return infer_category(rel, explicit)

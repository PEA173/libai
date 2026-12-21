"""批5 设定完整度单测：算分口径/逐项清单/空书不虚高/设定书导出汇编全。"""
from __future__ import annotations

import aiosqlite
import pytest

from app.services.setting_completeness import (
    classify_world_aspect,
    compute_setting_completeness,
)
from app.services.wiki_export_service import collect_novel_wiki_data, render_wiki_html

SCHEMA = """
CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, author TEXT, genre TEXT,
    description TEXT, status TEXT);
CREATE TABLE characters (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    name TEXT, alias TEXT DEFAULT '', description TEXT DEFAULT '',
    personality TEXT DEFAULT '', background TEXT DEFAULT '',
    faction TEXT DEFAULT '', identity TEXT DEFAULT '',
    status TEXT DEFAULT 'active', deleted_at TIMESTAMP);
CREATE TABLE character_relationships (id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT, source_character_id INTEGER, target_character_id INTEGER,
    relation_type TEXT DEFAULT '', description TEXT DEFAULT '');
CREATE TABLE world_settings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    category TEXT DEFAULT '', name TEXT, description TEXT DEFAULT '',
    rules TEXT DEFAULT '', status TEXT DEFAULT 'active', deleted_at TIMESTAMP);
CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    name TEXT, category TEXT DEFAULT '', rarity TEXT DEFAULT '',
    effect TEXT DEFAULT '', acquisition TEXT DEFAULT '', status TEXT DEFAULT '');
CREATE TABLE world_entities (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    entity_type TEXT, name TEXT, summary TEXT DEFAULT '', description TEXT DEFAULT '',
    properties TEXT DEFAULT '{}', map_x REAL, map_y REAL,
    entity_status TEXT DEFAULT 'active');
CREATE TABLE world_relationships (id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT, source_id INTEGER, target_id INTEGER, predicate TEXT,
    status TEXT DEFAULT 'active');
CREATE TABLE world_entity_positions (id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER, view_type TEXT, x REAL, y REAL);
CREATE TABLE timeline_events (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    title TEXT, description TEXT DEFAULT '', time_label TEXT DEFAULT '',
    chapter TEXT DEFAULT '', era TEXT DEFAULT '', linked_entities TEXT DEFAULT '[]',
    sort_order INTEGER DEFAULT 0, status TEXT DEFAULT 'active', deleted_at TIMESTAMP);
CREATE TABLE foreshadowings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    title TEXT, description TEXT DEFAULT '', category TEXT DEFAULT '',
    status TEXT DEFAULT 'planted', plant_chapter TEXT DEFAULT '',
    resolve_chapter TEXT DEFAULT '', importance TEXT DEFAULT '',
    deleted_at TIMESTAMP);
CREATE TABLE outlines (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    title TEXT, content TEXT DEFAULT '', chapter_range TEXT DEFAULT '',
    sort_order INTEGER DEFAULT 0, status TEXT DEFAULT 'active', deleted_at TIMESTAMP);
CREATE TABLE item_trajectories (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    item_name TEXT, description TEXT DEFAULT '', current_holder TEXT DEFAULT '',
    current_location TEXT DEFAULT '', status TEXT DEFAULT '');
CREATE TABLE chapters (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
    chapter_number INTEGER, title TEXT, word_count INTEGER DEFAULT 0);
"""


async def _make_db(tmp_path):
    db = await aiosqlite.connect(str(tmp_path / "complete.db"))
    db.row_factory = aiosqlite.Row
    await db.executescript(SCHEMA)
    await db.execute(
        "INSERT INTO novels (id, title, author, genre, description, status) "
        "VALUES ('n1', '验收书', '作者', '仙侠', '简介', 'draft')")
    await db.commit()
    return db


def _domain(data, key):
    return next(d for d in data["domains"] if d["key"] == key)


def test_classify_aspect_matches_frontend_rules():
    assert classify_world_aspect("力量体系", "", "境界划分") == "power"
    assert classify_world_aspect("地理据点", "", "青云宗") == "geography"
    assert classify_world_aspect("", "", "随便什么") is None
    assert classify_world_aspect("", "", "青锋剑", "item") == "power"  # 物品默认力量体系


@pytest.mark.asyncio
async def test_empty_book_scores_zero_not_inflated(tmp_path):
    db = await _make_db(tmp_path)
    data = await compute_setting_completeness(db, "n1")
    assert data["overall_score"] == 0
    assert all(d["score"] == 0 and not d["applicable"] for d in data["domains"])
    # 未登记方面不逐项刷屏，整方面空态给一键入口
    aspects = _domain(data, "aspects")
    assert aspects["issue_count"] == 0 and aspects["empty_hint"]
    assert _domain(data, "characters")["empty_hint"]
    await db.close()


@pytest.mark.asyncio
async def test_seeded_gaps_are_listed_with_fix_targets(tmp_path):
    db = await _make_db(tmp_path)
    # 人物：林渊/苏晚有关系且档案全；孤行客无关系档案薄
    await db.executemany(
        "INSERT INTO characters (novel_id, name, description, personality, background, faction, identity) "
        "VALUES ('n1', ?, ?, ?, ?, ?, ?)",
        [("林渊", "剑修", "果决", "林家遗孤", "青云宗", "弟子"),
         ("苏晚", "医修", "温柔", "药王谷出身", "青云宗", "医师"),
         ("孤行客", "", "", "", "", "")])
    await db.execute(
        "INSERT INTO character_relationships (novel_id, source_character_id, target_character_id, relation_type) "
        "VALUES ('n1', 1, 2, '道侣')")
    # 地点：大陆(顶级有下级) > 青云宗(有父级)；孤岛/无名谷未定位；有坐标的孤点算已定位
    await db.executemany(
        "INSERT INTO world_entities (novel_id, entity_type, name, map_x, map_y) VALUES ('n1', 'location', ?, ?, ?)",
        [("沧澜大陆", None, None), ("青云宗", None, None),
         ("孤岛", None, None), ("无名谷", None, None), ("坐标亭", 10.0, 20.0)])
    await db.execute(
        "INSERT INTO world_relationships (novel_id, source_id, target_id, predicate) "
        "VALUES ('n1', 2, 1, 'located_in')")
    # 事件：1 已关联，2 未关联
    await db.executemany(
        "INSERT INTO timeline_events (novel_id, title, linked_entities) VALUES ('n1', ?, ?)",
        [("拜师", '["角色:林渊", "地点:青云宗"]'),
         ("无名之夜", '[]'),
         ("神秘来信", '["章节:第3章"]')])
    # 伏笔：已回收1、有计划1、未收无计划1
    await db.executemany(
        "INSERT INTO foreshadowings (novel_id, title, status, plant_chapter, resolve_chapter) "
        "VALUES ('n1', ?, ?, ?, ?)",
        [("旧剑来历", "resolved", "第1章", "第9章"),
         ("玉佩之谜", "planted", "第2章", "第30章"),
         ("黑袍人身份", "planted", "第3章", "")])
    # 世界观：力量+地理两方面 + 一条未归类
    await db.executemany(
        "INSERT INTO world_settings (novel_id, category, name, description) VALUES ('n1', ?, ?, '说明')",
        [("力量体系", "境界划分"), ("地理", "沧澜大陆地貌"), ("随笔", "碎碎念")])
    await db.execute(
        "INSERT INTO outlines (novel_id, title, content) VALUES ('n1', '第一卷', '拜师学艺')")
    await db.execute(
        "INSERT INTO outlines (novel_id, title, content) VALUES ('n1', '第二卷', '')")
    await db.commit()

    data = await compute_setting_completeness(db, "n1")

    loc = _domain(data, "locations")
    assert (loc["total"], loc["ok"]) == (5, 3)
    assert [i["name"] for i in loc["issues"]] == ["孤岛", "无名谷"]
    assert all(i["fix"]["type"] == "map" for i in loc["issues"])

    ev = _domain(data, "events")
    assert (ev["total"], ev["ok"]) == (3, 1)
    assert [i["name"] for i in ev["issues"]] == ["无名之夜", "神秘来信"]
    assert all(i["fix"]["type"] == "timeline" for i in ev["issues"])

    fore = _domain(data, "foreshadowings")
    assert (fore["total"], fore["ok"]) == (3, 2)
    assert [i["name"] for i in fore["issues"]] == ["黑袍人身份"]
    assert fore["issues"][0]["fix"]["type"] == "foreshadow"

    chars = _domain(data, "characters")
    kinds = {(i["kind"], i["name"]) for i in chars["issues"]}
    assert ("thin_profile", "孤行客") in kinds
    assert ("no_relation", "孤行客") not in kinds  # 同一人只一条待修
    assert chars["score"] == round(40 + 2 / 3 * 30 + 2 / 3 * 30)

    aspects = _domain(data, "aspects")
    assert (aspects["total"], aspects["ok"]) == (9, 2)
    assert any(i["kind"] == "unclassified_settings" for i in aspects["issues"])

    outlines = _domain(data, "outlines")
    assert (outlines["total"], outlines["ok"]) == (2, 1)

    # 总分 = 已登记方面平均（六方面都有数据）
    assert data["overall_score"] == round(
        sum(d["score"] for d in data["domains"] if d["applicable"])
        / len([d for d in data["domains"] if d["applicable"]]))
    await db.close()


@pytest.mark.asyncio
async def test_missing_novel_raises(tmp_path):
    db = await _make_db(tmp_path)
    with pytest.raises(ValueError):
        await compute_setting_completeness(db, "nope")
    await db.close()


@pytest.mark.asyncio
async def test_wiki_export_contains_all_setting_kinds(tmp_path):
    db = await _make_db(tmp_path)
    await db.execute(
        "INSERT INTO characters (novel_id, name, description, faction) VALUES ('n1', '林渊', '剑修', '青云宗')")
    await db.execute(
        "INSERT INTO characters (novel_id, name, description) VALUES ('n1', '苏晚', '医修')")
    await db.execute(
        "INSERT INTO character_relationships (novel_id, source_character_id, target_character_id, relation_type) "
        "VALUES ('n1', 1, 2, '道侣')")
    await db.execute(
        "INSERT INTO world_entities (novel_id, entity_type, name, description) "
        "VALUES ('n1', 'location', '青云宗', '剑修宗门')")
    await db.execute(
        "INSERT INTO timeline_events (novel_id, title, description, linked_entities) "
        "VALUES ('n1', '拜师大典', '林渊拜师', '[\"角色:林渊\"]')")
    await db.execute(
        "INSERT INTO foreshadowings (novel_id, title, status) VALUES ('n1', '黑袍人身份', 'planted')")
    await db.execute(
        "INSERT INTO outlines (novel_id, title, content) VALUES ('n1', '第一卷', '拜师学艺')")
    await db.execute(
        "INSERT INTO items (novel_id, name, category, effect) VALUES ('n1', '青锋剑', '神兵', '削铁如泥')")
    # 已删行不进导出
    await db.execute(
        "INSERT INTO characters (novel_id, name, deleted_at) VALUES ('n1', '已删人物', CURRENT_TIMESTAMP)")
    await db.commit()

    data = await collect_novel_wiki_data(db, "n1")
    html = render_wiki_html(data)
    for needle in ["林渊", "苏晚", "道侣", "青云宗", "拜师大典", "黑袍人身份",
                   "第一卷", "青锋剑"]:
        assert needle in html, needle
    assert "已删人物" not in html
    await db.close()


@pytest.mark.asyncio
async def test_imported_book_not_judged_six_percent(tmp_path):
    """导入成书：13条设定/12人(含重复+占位)/1地点，其余未登记。
    旧口径 6% 待修35；新口径已有数据给基础分、未登记不计入、去重占位不算。"""
    db = await _make_db(tmp_path)
    await db.executemany(
        "INSERT INTO world_settings (novel_id, category, name, description) VALUES ('n1', ?, ?, 'x')",
        [("地理", f"地点{i}") for i in range(5)]
        + [("力量体系", f"技能{i}") for i in range(5)]
        + [("势力", f"组织{i}") for i in range(3)])
    names = ["马修", "马修（第二次提及）", "女子", "李强", "大妈", "马面",
             "牛头", "负责登记的大汉", "陈然", "（待命名主角）", "（待命名对手）", "（待命名配角）"]
    await db.executemany(
        "INSERT INTO characters (novel_id, name, description) VALUES ('n1', ?, '简介')",
        [(n,) for n in names])
    await db.execute(
        "INSERT INTO world_entities (novel_id, entity_type, name) VALUES ('n1', 'location', '黄泉路')")
    await db.commit()
    data = await compute_setting_completeness(db, "n1")
    chars = _domain(data, "characters")
    assert chars["total"] == 8  # 12 - 1重复 - 3占位
    assert chars["score"] == 40  # 有档案基础分，档案薄/无关系扣质量分
    assert _domain(data, "locations")["score"] == 50
    assert _domain(data, "aspects")["score"] == 33
    for key in ("events", "foreshadowings", "outlines"):
        assert not _domain(data, key)["applicable"]
    assert data["overall_score"] == round((33 + 40 + 50) / 3)
    # 待修不刷屏：九方面缺6 + 档案薄8 + 无关系汇总1 + 未定位1 = 16
    assert data["issue_total"] == 16
    await db.close()

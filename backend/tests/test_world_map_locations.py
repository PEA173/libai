"""批3 世界观地图地点清单单测：增删改/父级/存位/关联/变更记录/AI 解析。"""
from __future__ import annotations

import json

import aiosqlite
import pytest

from app.services import world_map_locations as wml
from app.services.world_data_unify import sync_geography_to_map


async def _make_db(tmp_path):
    db = await aiosqlite.connect(str(tmp_path / "map.db"))
    db.row_factory = aiosqlite.Row
    await db.executescript(
        """
        CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, genre TEXT DEFAULT '');
        CREATE TABLE world_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, category TEXT,
            name TEXT, description TEXT DEFAULT '', rules TEXT DEFAULT '[]',
            node_type TEXT DEFAULT '', status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE world_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, entity_type TEXT,
            name TEXT, canonical_name TEXT DEFAULT '', aliases TEXT DEFAULT '[]',
            summary TEXT DEFAULT '', description TEXT DEFAULT '',
            properties TEXT DEFAULT '{}', importance INTEGER DEFAULT 3,
            map_layer_id INTEGER, map_x REAL, map_y REAL,
            confidence REAL DEFAULT 1.0, provenance TEXT DEFAULT 'manual',
            entity_status TEXT DEFAULT 'active', auto_extracted BOOLEAN DEFAULT 0,
            user_confirmed BOOLEAN DEFAULT 0, source_chapters TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE world_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
            source_id INTEGER, target_id INTEGER,
            relation_type TEXT DEFAULT 'related', predicate TEXT DEFAULT 'related_to',
            label TEXT DEFAULT '', weight REAL DEFAULT 1.0,
            description TEXT DEFAULT '', auto_extracted BOOLEAN DEFAULT 0,
            user_confirmed INTEGER DEFAULT 1, status TEXT DEFAULT 'active',
            provenance TEXT DEFAULT 'manual', updated_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT,
            description TEXT DEFAULT '', time_label TEXT DEFAULT '',
            chapter TEXT DEFAULT '', event_type TEXT DEFAULT 'plot',
            sort_order INTEGER DEFAULT 0, importance TEXT DEFAULT 'normal',
            linked_entities TEXT DEFAULT '[]', status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO novels (id, title, genre) VALUES ('n1', '青云剑歌', '仙侠');
        """
    )
    await db.commit()
    return db


async def _names(db):
    async with db.execute(
        "SELECT name FROM world_entities WHERE novel_id='n1' "
        "AND entity_type='location' AND entity_status='active' ORDER BY id"
    ) as cur:
        return [r[0] for r in await cur.fetchall()]


@pytest.mark.asyncio
async def test_create_with_parent_syncs_setting_card(tmp_path):
    db = await _make_db(tmp_path)
    try:
        root = await wml.create_location(
            db, "n1", name="九州大陆", location_type="大陆", description="主大陆")
        city = await wml.create_location(
            db, "n1", name="青云城", location_type="城市",
            parent_id=root["entity_id"], description="剑修之城")
        assert await _names(db) == ["九州大陆", "青云城"]
        # 地理空间设定卡同步建了，且同步进图不会重复建/下图
        async with db.execute(
            "SELECT category, name FROM world_settings ORDER BY id") as cur:
            assert [(r[0], r[1]) for r in await cur.fetchall()] == [
                ("地理据点", "九州大陆"), ("地理据点", "青云城")]
        stats = await sync_geography_to_map(db, "n1")
        assert stats["created"] == 0 and stats["pruned"] == 0
        extras = await wml.location_extras(db, "n1")
        assert extras[city["entity_id"]]["parent_id"] == root["entity_id"]
        assert extras[city["entity_id"]]["location_type"] == "城市"
        with pytest.raises(wml.LocationError):
            await wml.create_location(db, "n1", name="青云城")
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_update_rename_reparent_and_cycle_guard(tmp_path):
    db = await _make_db(tmp_path)
    try:
        root = await wml.create_location(db, "n1", name="九州大陆", location_type="大陆")
        city = await wml.create_location(
            db, "n1", name="青云城", parent_id=root["entity_id"])
        hall = await wml.create_location(
            db, "n1", name="剑阁", location_type="建筑", parent_id=city["entity_id"])
        # 改名+类型+描述：来源设定卡同步改，同步不下图不重建
        await wml.update_location(
            db, "n1", city["entity_id"], name="青云州", location_type="州郡",
            description="州城")
        async with db.execute(
            "SELECT name, description FROM world_settings WHERE name='青云州'") as cur:
            assert (await cur.fetchone()) is not None
        stats = await sync_geography_to_map(db, "n1")
        assert stats["created"] == 0 and stats["pruned"] == 0
        assert await _names(db) == ["九州大陆", "青云州", "剑阁"]
        # 改父级到顶级
        await wml.update_location(db, "n1", hall["entity_id"], parent_id=None)
        extras = await wml.location_extras(db, "n1")
        assert extras[hall["entity_id"]]["parent_id"] is None
        # 成环拦截：大陆挂到自己下级下面
        with pytest.raises(wml.LocationError):
            await wml.update_location(
                db, "n1", root["entity_id"], parent_id=city["entity_id"])
        # 变更记录可看
        changes = await wml.list_changes(db, "n1")
        summaries = " ".join(c["summary"] for c in changes)
        assert "改名" in summaries and "新增地点" in summaries
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_delete_reparents_children_and_removes_card(tmp_path):
    db = await _make_db(tmp_path)
    try:
        root = await wml.create_location(db, "n1", name="九州大陆")
        city = await wml.create_location(db, "n1", name="青云城", parent_id=root["entity_id"])
        hall = await wml.create_location(db, "n1", name="剑阁", parent_id=city["entity_id"])
        result = await wml.delete_location(db, "n1", city["entity_id"])
        assert result["children_reparented"] == 1
        assert await _names(db) == ["九州大陆", "剑阁"]
        extras = await wml.location_extras(db, "n1")
        assert extras[hall["entity_id"]]["parent_id"] == root["entity_id"]
        async with db.execute(
            "SELECT COUNT(*) FROM world_settings WHERE name='青云城'") as cur:
            assert (await cur.fetchone())[0] == 0
        # 同步后被删地点不复活
        await sync_geography_to_map(db, "n1")
        assert await _names(db) == ["九州大陆", "剑阁"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_save_positions_persists(tmp_path):
    db = await _make_db(tmp_path)
    try:
        a = await wml.create_location(db, "n1", name="青云城")
        b = await wml.create_location(db, "n1", name="黑风岭")
        res = await wml.save_positions(db, "n1", [
            {"entity_id": a["entity_id"], "x": 321.5, "y": 210},
            {"entity_id": b["entity_id"], "x": 900, "y": 640},
            {"entity_id": 99999, "x": 1, "y": 1},
        ])
        assert res["saved"] == 2
        async with db.execute(
            "SELECT entity_id, x, y, pinned FROM world_entity_positions "
            "WHERE view_type='map' ORDER BY entity_id") as cur:
            rows = [(r[0], r[1], r[2], r[3]) for r in await cur.fetchall()]
        assert rows == [(a["entity_id"], 321.5, 210.0, 1),
                        (b["entity_id"], 900.0, 640.0, 1)]
        # 再拖一次覆盖旧位置
        await wml.save_positions(db, "n1", [{"entity_id": a["entity_id"], "x": 100, "y": 120}])
        async with db.execute(
            "SELECT x, y FROM world_entity_positions WHERE entity_id=?",
            (a["entity_id"],)) as cur:
            assert tuple(await cur.fetchone()) == (100.0, 120.0)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_extras_characters_events_chapters(tmp_path):
    db = await _make_db(tmp_path)
    try:
        city = await wml.create_location(db, "n1", name="青云城", location_type="城市")
        await db.execute(
            "UPDATE world_entities SET source_chapters='[1, 3]' WHERE id=?",
            (city["entity_id"],))
        cur = await db.execute(
            "INSERT INTO world_entities (novel_id, entity_type, name, canonical_name) "
            "VALUES ('n1', 'character', '林渊', '林渊')")
        char_id = cur.lastrowid
        await db.execute(
            "INSERT INTO world_relationships (novel_id, source_id, target_id, "
            "relation_type, predicate, label, status) "
            "VALUES ('n1', ?, ?, 'resides', 'resides', '常驻', 'active')",
            (char_id, city["entity_id"]))
        await db.execute(
            "INSERT INTO timeline_events (novel_id, title, chapter, linked_entities) "
            "VALUES ('n1', '青云城夜战', '第5章', ?)",
            (json.dumps(["角色:苏晚", "地点:青云城", "章节:第5章"],
                        ensure_ascii=False),))
        await db.commit()
        extras = await wml.location_extras(db, "n1")
        extra = extras[city["entity_id"]]
        assert {c["name"] for c in extra["characters"]} == {"林渊", "苏晚"}
        assert extra["events"] == [
            {"id": 1, "title": "青云城夜战", "chapter_no": 5}]
        assert extra["chapters"] == [1, 3, 5]
    finally:
        await db.close()


def test_parse_ai_suggestions_dedup_and_fence():
    text = """好的，这是建议：
```json
[{"name": "黑风岭", "location_type": "山川", "parent_name": "九州大陆",
  "description": "匪患之地", "reason": "冲突发生地"},
 {"name": "青云城", "location_type": "城市"},
 {"name": "黑风岭", "location_type": "山川"},
 {"name": "无名地", "location_type": "乱写类型"}]
```"""
    out = wml.parse_ai_suggestions(text, {"青云城"})
    assert [o["name"] for o in out] == ["黑风岭", "无名地"]
    assert out[0]["parent_name"] == "九州大陆"
    assert out[1]["location_type"] == "其他"
    assert wml.parse_ai_suggestions("模型胡说八道", set()) == []


def test_ai_prompt_excludes_chapter_text():
    messages = wml.build_ai_suggest_prompt(
        "青云剑歌", "仙侠",
        [{"name": "青云城", "location_type": "城市", "parent_name": "九州大陆",
          "description": "剑修之城"}],
        ["灵气复苏（力量体系）：境界九层"])
    joined = "\n".join(m["content"] for m in messages)
    assert "青云城" in joined and "JSON" in joined

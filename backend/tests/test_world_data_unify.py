"""批1 地图/时间线数据打通单测：统一真源同步与迁移幂等。"""
from __future__ import annotations

import json

import aiosqlite
import pytest

from app.services.world_data_unify import (
    is_geography_setting,
    migrate_world_timeline_events,
    sync_geography_to_map,
    unify_world_data,
)


async def _make_db(tmp_path):
    db = await aiosqlite.connect(str(tmp_path / "unify.db"))
    db.row_factory = aiosqlite.Row
    await db.executescript(
        """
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
            confidence REAL DEFAULT 1.0, provenance TEXT DEFAULT 'manual',
            entity_status TEXT DEFAULT 'active', auto_extracted BOOLEAN DEFAULT 0,
            user_confirmed BOOLEAN DEFAULT 0, source_chapters TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT,
            description TEXT DEFAULT '', time_label TEXT DEFAULT '',
            chapter TEXT DEFAULT '', event_type TEXT DEFAULT 'plot',
            sort_order INTEGER DEFAULT 0, importance TEXT DEFAULT 'normal',
            caused_by TEXT DEFAULT '', status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE world_timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT,
            era TEXT DEFAULT '', time_label TEXT DEFAULT '',
            description TEXT DEFAULT '', linked_entities TEXT DEFAULT '[]',
            sort_order REAL DEFAULT 0, auto_extracted BOOLEAN DEFAULT 0,
            is_turning_point BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        """
    )
    await db.commit()
    return db


def test_is_geography_setting():
    assert is_geography_setting("地理据点", "青云城")
    assert is_geography_setting("地理", "鬼门关")  # 抽取回写默认分类
    assert is_geography_setting("geography", "雨夜车站")
    assert is_geography_setting("其他", "密室", node_type="location")
    assert not is_geography_setting("地理环境", "地理环境")  # 模板占位不是地点
    assert not is_geography_setting("力量体系", "筑基期")
    assert not is_geography_setting("宗门势力", "青云宗")


@pytest.mark.asyncio
async def test_geography_settings_sync_into_map_idempotent(tmp_path):
    db = await _make_db(tmp_path)
    try:
        for cat, name in [("地理据点", "青云城"), ("地理据点", "黑风岭"),
                          ("地理", "东域"), ("地理环境", "地理环境"),
                          ("力量体系", "筑基期")]:
            await db.execute(
                "INSERT INTO world_settings (novel_id, category, name, description) VALUES ('n1', ?, ?, '描述')",
                (cat, name),
            )
        # 已有同名地点实体（抽取/手工）：合并去重，不重复建
        await db.execute(
            "INSERT INTO world_entities (novel_id, entity_type, name, canonical_name) "
            "VALUES ('n1', 'location', '青云城', '青云城')"
        )
        await db.commit()

        stats = await sync_geography_to_map(db, "n1")
        assert stats["created"] == 2  # 黑风岭 + 东域；青云城合并，占位/力量不进
        async with db.execute(
            "SELECT name FROM world_entities WHERE novel_id='n1' AND entity_type='location' "
            "AND entity_status='active' ORDER BY name"
        ) as cur:
            names = [r[0] for r in await cur.fetchall()]
        assert set(names) == {"东域", "黑风岭", "青云城"}

        # 幂等：再跑不重复建
        stats2 = await sync_geography_to_map(db, "n1")
        assert stats2["created"] == 0 and stats2["pruned"] == 0

        # 来源删掉 → 镜像下图；手工实体（青云城合并后带来源标记）同样跟随来源
        await db.execute("DELETE FROM world_settings WHERE name='黑风岭'")
        await db.commit()
        stats3 = await sync_geography_to_map(db, "n1")
        assert stats3["pruned"] == 1
        async with db.execute(
            "SELECT entity_status FROM world_entities WHERE name='黑风岭'"
        ) as cur:
            assert (await cur.fetchone())[0] == "deleted"

        # 改名 → 旧名下图、新名进图，不留双份
        await db.execute("UPDATE world_settings SET name='东域新城' WHERE name='东域'")
        await db.commit()
        await sync_geography_to_map(db, "n1")
        async with db.execute(
            "SELECT name FROM world_entities WHERE novel_id='n1' AND entity_status='active' ORDER BY name"
        ) as cur:
            assert {r[0] for r in await cur.fetchall()} == {"东域新城", "青云城"}
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_world_timeline_migrates_to_truth_idempotent(tmp_path):
    db = await _make_db(tmp_path)
    try:
        # 真源已有导入事件；旧弹窗表有同标题同章节一条（判重）+ 独有两条
        await db.execute(
            "INSERT INTO timeline_events (novel_id, title, chapter) VALUES ('n1', '初入鬼门关', '第1章')"
        )
        rows = [
            ("初入鬼门关", "主线", "第1章", '["章节:第1章"]', 0),
            ("密室识破", "主线", "第2章", '["角色:陈然", "章节:第2章"]', 1),
            ("黑袍人布局", "暗线", "第2章", '["章节:第2章"]', 0),
        ]
        for title, era, tl, linked, turning in rows:
            await db.execute(
                "INSERT INTO world_timeline_events (novel_id, title, era, time_label, linked_entities, is_turning_point) "
                "VALUES ('n1', ?, ?, ?, ?, ?)",
                (title, era, tl, linked, turning),
            )
        await db.commit()

        stats = await migrate_world_timeline_events(db, "n1")
        assert stats == {"migrated": 2, "deduped": 1, "skipped": 0}
        async with db.execute(
            "SELECT title, era, chapter, is_turning_point FROM timeline_events ORDER BY id"
        ) as cur:
            got = [tuple(r) for r in await cur.fetchall()]
        assert got[1][0] == "密室识破" and got[1][2] == "第2章" and got[1][3] == 1

        # 幂等：再跑全跳过；删掉迁入事件后重跑不复活
        stats2 = await migrate_world_timeline_events(db, "n1")
        assert stats2["migrated"] == 0 and stats2["skipped"] == 3
        await db.execute("DELETE FROM timeline_events WHERE title='密室识破'")
        await db.commit()
        stats3 = await migrate_world_timeline_events(db, "n1")
        assert stats3["migrated"] == 0
        async with db.execute("SELECT COUNT(*) FROM timeline_events") as cur:
            assert (await cur.fetchone())[0] == 2
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_unify_all_novels(tmp_path):
    db = await _make_db(tmp_path)
    try:
        await db.execute(
            "INSERT INTO world_settings (novel_id, category, name) VALUES ('n9', '地理据点', '临渊塔')"
        )
        await db.execute(
            "INSERT INTO world_timeline_events (novel_id, title, time_label) VALUES ('n9', '登塔', '第3章')"
        )
        await db.commit()
        stats = await unify_world_data(db)
        assert stats["locations"]["created"] == 1
        assert stats["events"]["migrated"] == 1
        stats2 = await unify_world_data(db)
        assert stats2["locations"]["created"] == 0
        assert stats2["events"]["migrated"] == 0
    finally:
        await db.close()

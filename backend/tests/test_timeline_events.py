"""时间线 CRUD 端点隔离单测（批1：写真源 timeline_events，旧表存量迁入）。"""

from __future__ import annotations

import tempfile
from pathlib import Path

import aiosqlite
import pytest
from fastapi import HTTPException

from app.api import novel as novel_api


async def _make_timeline_db(dir_path: Path) -> Path:
    db_path = dir_path / "timeline_test.db"
    db = await aiosqlite.connect(str(db_path))
    db.row_factory = aiosqlite.Row
    await db.execute(
        """
        CREATE TABLE timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            time_label TEXT DEFAULT '',
            chapter TEXT DEFAULT '',
            event_type TEXT DEFAULT 'plot',
            sort_order INTEGER DEFAULT 0,
            importance TEXT DEFAULT 'normal',
            caused_by TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE world_timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            era TEXT DEFAULT '',
            time_label TEXT DEFAULT '',
            description TEXT DEFAULT '',
            linked_entities TEXT DEFAULT '[]',
            sort_order REAL DEFAULT 0,
            auto_extracted BOOLEAN DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()
    await db.close()
    return db_path


@pytest.mark.asyncio
async def test_timeline_events_crud_and_isolation(monkeypatch):
    with tempfile.TemporaryDirectory() as td:
        db_path = await _make_timeline_db(Path(td))

        async def _fake_get_db():
            conn = await aiosqlite.connect(str(db_path))
            conn.row_factory = aiosqlite.Row
            return conn

        monkeypatch.setattr(novel_api, "get_db", _fake_get_db)

        # Create
        created = await novel_api.create_timeline_event(
            "n1",
            novel_api.TimelineEventPayload(
                title="青云剑冢开启",
                era="天元历",
                time_label="天元三年·秋",
                description="外门大比前夜，剑碑鸣响。",
                linked_entities=["林渊", "青云宗"],
            ),
        )
        assert created["code"] == 0
        ev_id = created["data"]["id"]
        assert created["data"]["era"] == "天元历"
        # 真源无 is_turning_point 列：端点自动补列，默认未标转折
        assert created["data"]["is_turning_point"] is False

        # List (n1 vs n2 isolation)
        listed = await novel_api.list_timeline_events("n1")
        assert len(listed["data"]) == 1
        assert listed["data"][0]["linked_entities"] == ["林渊", "青云宗"]
        assert (await novel_api.list_timeline_events("n2"))["data"] == []

        # Update
        updated = await novel_api.update_timeline_event(
            "n1",
            ev_id,
            novel_api.TimelineEventUpdatePayload(time_label="天元四年·春", description="已修订"),
        )
        assert updated["data"]["time_label"] == "天元四年·春"
        assert updated["data"]["description"] == "已修订"

        # 关键转折标/取消落后端字段并可读回
        marked = await novel_api.update_timeline_event(
            "n1", ev_id, novel_api.TimelineEventUpdatePayload(is_turning_point=True)
        )
        assert marked["data"]["is_turning_point"] is True
        assert (await novel_api.list_timeline_events("n1"))["data"][0]["is_turning_point"] is True
        unmarked = await novel_api.update_timeline_event(
            "n1", ev_id, novel_api.TimelineEventUpdatePayload(is_turning_point=False)
        )
        assert unmarked["data"]["is_turning_point"] is False
        # 只改标题不误清转折标记
        await novel_api.update_timeline_event(
            "n1", ev_id, novel_api.TimelineEventUpdatePayload(is_turning_point=True)
        )
        renamed = await novel_api.update_timeline_event(
            "n1", ev_id, novel_api.TimelineEventUpdatePayload(title="青云剑冢再开")
        )
        assert renamed["data"]["is_turning_point"] is True

        # Delete
        deleted = await novel_api.delete_timeline_event("n1", ev_id)
        assert deleted["data"]["id"] == ev_id
        assert (await novel_api.list_timeline_events("n1"))["data"] == []

        # 批1：手动记的事件写真源 timeline_events（AI 助手 query_timeline 同表可读），
        # 不再写孤立的 world_timeline_events
        async with aiosqlite.connect(str(db_path)) as check_db:
            async with check_db.execute(
                "SELECT COUNT(*) FROM world_timeline_events"
            ) as cur:
                assert (await cur.fetchone())[0] == 0

        # Blank title rejected
        with pytest.raises(HTTPException) as exc:
            await novel_api.create_timeline_event("n1", novel_api.TimelineEventPayload(title="   "))
        assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_timeline_chapter_axis_order_and_branches(monkeypatch):
    """批2：章节序优先、补旧章落正确位置、拖拽小数位、分支、伏笔埋收。"""
    with tempfile.TemporaryDirectory() as td:
        db_path = await _make_timeline_db(Path(td))
        db = await aiosqlite.connect(str(db_path))
        await db.execute(
            """CREATE TABLE foreshadowings (
                id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT,
                description TEXT DEFAULT '', plant_chapter TEXT DEFAULT '',
                resolve_chapter TEXT DEFAULT '', status TEXT DEFAULT 'planted')"""
        )
        await db.execute(
            "INSERT INTO foreshadowings (novel_id, title, plant_chapter, resolve_chapter, status) "
            "VALUES ('n1', '铜镜来历', '第2章', '第9章', 'resolved'), "
            "('n1', '黑袍人身份', '第3章', '', 'planted')"
        )
        await db.commit()
        await db.close()

        async def _fake_get_db():
            conn = await aiosqlite.connect(str(db_path))
            conn.row_factory = aiosqlite.Row
            return conn

        monkeypatch.setattr(novel_api, "get_db", _fake_get_db)

        async def _add(title, chapter, **kw):
            r = await novel_api.create_timeline_event(
                "n1",
                novel_api.TimelineEventPayload(
                    title=title, era=kw.get("era", "主线"),
                    time_label=f"第{chapter}章",
                    linked_entities=[f"章节:第{chapter}章"],
                    side=kw.get("side", ""), story_year=kw.get("story_year"),
                    is_turning_point=kw.get("turning", False),
                ),
            )
            return r["data"]

        await _add("第十章决战", 10)
        await _add("第一章入城", 1)
        await _add("第五章夜探", 5, side="down", story_year=3, turning=True)
        # 补提取旧章：后加的第2章事件必须排到第1、5章之间，不排最后
        await _add("第二章补记", 2)
        listed = (await novel_api.list_timeline_events("n1"))["data"]
        assert [e["title"] for e in listed] == [
            "第一章入城", "第二章补记", "第五章夜探", "第十章决战",
        ]
        night = next(e for e in listed if e["title"] == "第五章夜探")
        assert night["side"] == "down" and night["story_year"] == 3
        assert night["is_turning_point"] is True

        # 拖拽微调小数位保存（不再被 int 截断）
        moved = await novel_api.update_timeline_event(
            "n1", night["id"],
            novel_api.TimelineEventUpdatePayload(sort_order=5002.5),
        )
        assert moved["data"]["sort_order"] == 5002.5

        # 改章节自动落新章段：把第十章事件改到第3章，排位进 3xxx 段
        last = listed[-1]
        changed = await novel_api.update_timeline_event(
            "n1", last["id"],
            novel_api.TimelineEventUpdatePayload(
                time_label="第3章", linked_entities=["章节:第3章"],
            ),
        )
        assert 3000 <= changed["data"]["sort_order"] < 4000
        titles = [e["title"] for e in (await novel_api.list_timeline_events("n1"))["data"]]
        assert titles.index("第十章决战") == 2

        # 分支：新建空分支留得住；有事件的分支删不掉；空分支可删
        await novel_api.create_timeline_branch(
            "n1", novel_api.TimelineBranchPayload(name="暗线")
        )
        branches = (await novel_api.list_timeline_branches("n1"))["data"]["branches"]
        assert "主线" in branches and "暗线" in branches
        with pytest.raises(HTTPException):
            await novel_api.delete_timeline_branch("n1", "主线")
        await novel_api.delete_timeline_branch("n1", "暗线")
        assert "暗线" not in (await novel_api.list_timeline_branches("n1"))["data"]["branches"]

        # 伏笔埋收：已收/未收分明
        fs = (await novel_api.list_timeline_foreshadows("n1"))["data"]["items"]
        by_title = {f["title"]: f for f in fs}
        assert by_title["铜镜来历"]["plant_chapter"] == 2
        assert by_title["铜镜来历"]["resolve_chapter"] == 9
        assert by_title["铜镜来历"]["resolved"] is True
        assert by_title["黑袍人身份"]["resolved"] is False

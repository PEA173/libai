"""架空历法时间线 CRUD 端点隔离单测。"""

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

        # Delete
        deleted = await novel_api.delete_timeline_event("n1", ev_id)
        assert deleted["data"]["id"] == ev_id
        assert (await novel_api.list_timeline_events("n1"))["data"] == []

        # Blank title rejected
        with pytest.raises(HTTPException) as exc:
            await novel_api.create_timeline_event("n1", novel_api.TimelineEventPayload(title="   "))
        assert exc.value.status_code == 400

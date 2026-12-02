"""实体反向出场索引端点（GET /api/novel/{novel_id}/entity-backlinks）隔离单测。"""

from __future__ import annotations

import tempfile
from pathlib import Path

import aiosqlite
import pytest

from app.api import novel as novel_api


async def _make_temp_db(dir_path: Path) -> Path:
    db_path = dir_path / "backlinks_test.db"
    db = await aiosqlite.connect(str(db_path))
    db.row_factory = aiosqlite.Row
    await db.execute(
        """
        CREATE TABLE chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            chapter_number INTEGER,
            title TEXT,
            content TEXT
        )
        """
    )
    await db.executemany(
        "INSERT INTO chapters (id, novel_id, chapter_number, title, content) VALUES (?, ?, ?, ?, ?)",
        [
            ("c1", "n1", 1, "第一章 初入青云", "<p>林渊推开青云宗山门，远远望见剑碑矗立。</p><p>林渊深吸一口气。</p>"),
            ("c2", "n1", 2, "第二章 外门考核", "<p>外门广场人山人海，无人提及那位少年。</p>"),
            ("c3", "n1", 3, "第三章 剑碑异动", "<p>午夜时分，林渊独自来到青云宗后山试剑。</p>"),
            ("c4", "n2", 1, "他书第一章", "<p>林渊在另一部作品里不该被串库查到。</p>"),
        ],
    )
    await db.commit()
    await db.close()
    return db_path


@pytest.mark.asyncio
async def test_entity_backlinks_counts_snippets_and_isolation(monkeypatch):
    with tempfile.TemporaryDirectory() as td:
        db_path = await _make_temp_db(Path(td))

        async def _fake_get_db():
            conn = await aiosqlite.connect(str(db_path))
            conn.row_factory = aiosqlite.Row
            return conn

        monkeypatch.setattr(novel_api, "get_db", _fake_get_db)

        res = await novel_api.get_entity_backlinks(novel_id="n1", keyword="林渊", limit=30)
        assert res["code"] == 0
        data = res["data"]
        assert data["keyword"] == "林渊"
        assert data["total_chapters"] == 2
        assert data["total_mentions"] == 3
        assert [it["chapter_number"] for it in data["items"]] == [1, 3]
        assert data["items"][0]["count"] == 2
        assert len(data["items"][0]["snippets"]) == 2
        assert "<p>" not in data["items"][0]["snippets"][0]
        assert "林渊" in data["items"][0]["snippets"][0]


@pytest.mark.asyncio
async def test_entity_backlinks_short_keyword_and_empty_result(monkeypatch):
    with tempfile.TemporaryDirectory() as td:
        db_path = await _make_temp_db(Path(td))

        async def _fake_get_db():
            conn = await aiosqlite.connect(str(db_path))
            conn.row_factory = aiosqlite.Row
            return conn

        monkeypatch.setattr(novel_api, "get_db", _fake_get_db)

        short_res = await novel_api.get_entity_backlinks(novel_id="n1", keyword="林", limit=30)
        assert short_res["data"]["total_chapters"] == 0
        assert short_res["data"]["items"] == []

        miss_res = await novel_api.get_entity_backlinks(novel_id="n1", keyword="不存在的角色", limit=30)
        assert miss_res["data"]["total_chapters"] == 0
        assert miss_res["data"]["total_mentions"] == 0
        assert miss_res["data"]["items"] == []

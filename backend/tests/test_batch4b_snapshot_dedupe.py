"""批4B 类别1/4：手动快照同内容不再重复建版，备注标到最新版本。

保存时已自动留版本（update_chapter -> append_version）；手动标记若正文未变，
原实现 skip_if_same=False 每次堆一版相同内容。现改为 deduped + 备注覆盖。
"""
from __future__ import annotations

import asyncio
import sqlite3

import aiosqlite
import pytest

from app.api import novel as novel_api
from app.api.novel import CreateSnapshotRequest, create_chapter_snapshot

DDL = [
    "CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, word_count INTEGER)",
    """CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT,
       content TEXT, chapter_number INTEGER, word_count INTEGER)""",
    """CREATE TABLE pf_chapter_versions (id INTEGER PRIMARY KEY AUTOINCREMENT,
       novel_id TEXT, chapter_no INTEGER, version_no INTEGER DEFAULT 1,
       content TEXT, created_at TEXT)""",
]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    con = sqlite3.connect(str(path))
    for ddl in DDL:
        con.execute(ddl)
    con.execute("INSERT INTO novels VALUES ('n1', '测试书', 0)")
    con.execute("INSERT INTO chapters VALUES ('c1', 'n1', '第一章', '正文甲', 1, 3)")
    con.commit()
    con.close()

    async def _get_db():
        db = await aiosqlite.connect(str(path), timeout=30.0, isolation_level=None)
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr(novel_api, "get_db", _get_db)
    return path


def _versions(path):
    con = sqlite3.connect(str(path))
    rows = con.execute(
        "SELECT version_no, content, source FROM pf_chapter_versions ORDER BY version_no"
    ).fetchall()
    con.close()
    return rows


def test_same_content_snapshot_dedupes_and_annotates(env):
    async def run():
        r1 = await create_chapter_snapshot("n1", "c1", CreateSnapshotRequest(note="大修前", content="正文甲"))
        r2 = await create_chapter_snapshot("n1", "c1", CreateSnapshotRequest(note="大修前备份", content="正文甲"))
        r3 = await create_chapter_snapshot("n1", "c1", CreateSnapshotRequest(note="改后", content="正文乙"))
        return r1, r2, r3

    r1, r2, r3 = asyncio.run(run())
    assert r1["data"] == {"version": 1, "deduped": False}
    assert r2["data"] == {"version": 1, "deduped": True}
    assert r3["data"] == {"version": 2, "deduped": False}
    rows = _versions(env)
    assert len(rows) == 2
    assert rows[0][2] == "大修前备份"  # 备注标到最新版本，不堆重复版

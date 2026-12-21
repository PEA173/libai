"""批3：删章/回收站恢复回归。

- 删章与回收站写入同一事务；恢复后回收站那份消失，重复恢复 404 不出重复章。
- 并发写 chapters 时删章不再 500（BEGIN IMMEDIATE 先拿写锁；旧延迟事务
  升级写锁撞 BUSY_SNAPSHOT，busy_timeout 不重试）。
"""
import asyncio
import sqlite3

import aiosqlite
import pytest
from fastapi import HTTPException

import app.api.novel as novel_api


def _make_db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, word_count INTEGER, updated_at TEXT)"
    )
    conn.execute(
        """CREATE TABLE chapters (
            id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT,
            chapter_number INTEGER, word_count INTEGER, status TEXT,
            created_at TEXT, updated_at TEXT)"""
    )
    conn.execute("INSERT INTO novels VALUES ('n1','测试书',0,'')")
    for i in (1, 2, 3):
        conn.execute(
            "INSERT INTO chapters VALUES (?,?,?,?,?,?,?,'','')",
            (f"c{i}", "n1", f"第{i}章", f"正文{i}", i, 100 * i, "draft"),
        )
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    path = _make_db(tmp_path)

    async def fake_get_db():
        db = await aiosqlite.connect(str(path), timeout=30.0, isolation_level=None)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA busy_timeout=30000")
        return db

    monkeypatch.setattr(novel_api, "get_db", fake_get_db)
    return path


def _rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_delete_then_restore_consumes_recycle_no_duplicate(db_path):
    res = asyncio.run(novel_api.delete_chapter("n1", "c2"))
    recycle_id = res["data"]["recycle_id"]
    assert _rows(db_path, "SELECT id FROM chapters ORDER BY chapter_number") == [("c1",), ("c3",)]
    assert _rows(db_path, "SELECT chapter_id FROM recycle_bin") == [("c2",)]

    asyncio.run(novel_api.restore_recycle_item("n1", recycle_id))
    # 章回来（原 id），回收站那份消失
    assert _rows(db_path, "SELECT id FROM chapters ORDER BY chapter_number") == [
        ("c1",), ("c2",), ("c3",)]
    assert _rows(db_path, "SELECT id FROM recycle_bin") == []

    # 重复恢复：404 明示，不多出一章
    with pytest.raises(HTTPException) as ei:
        asyncio.run(novel_api.restore_recycle_item("n1", recycle_id))
    assert ei.value.status_code == 404
    assert _rows(db_path, "SELECT COUNT(*) FROM chapters") == [(3,)]


def test_delete_missing_chapter_404_not_fake_success(db_path):
    with pytest.raises(HTTPException) as ei:
        asyncio.run(novel_api.delete_chapter("n1", "nope"))
    assert ei.value.status_code == 404
    assert _rows(db_path, "SELECT COUNT(*) FROM chapters") == [(3,)]


def test_delete_under_concurrent_writer_no_500(db_path):
    """另一连接持续写 chapters 时删章：要么成功，要么 503 明示重试，绝不 500/删一半。"""
    stop = False

    async def writer():
        conn = await aiosqlite.connect(str(db_path), timeout=30.0, isolation_level=None)
        await conn.execute("PRAGMA busy_timeout=30000")
        try:
            while not stop:
                await conn.execute("BEGIN IMMEDIATE")
                await conn.execute(
                    "UPDATE chapters SET updated_at='x' WHERE novel_id='n1'")
                await conn.execute("COMMIT")
                await asyncio.sleep(0.001)
        finally:
            await conn.close()

    async def run():
        nonlocal stop
        task = asyncio.create_task(writer())
        await asyncio.sleep(0.05)
        try:
            return await novel_api.delete_chapter("n1", "c2")
        finally:
            stop = True
            await task

    try:
        res = asyncio.run(run())
        assert res["code"] == 0
        assert _rows(db_path, "SELECT id FROM chapters ORDER BY chapter_number") == [
            ("c1",), ("c3",)]
        assert _rows(db_path, "SELECT chapter_id FROM recycle_bin") == [("c2",)]
    except HTTPException as e:
        assert e.status_code == 503  # 明示重试，且章节未删、回收站无半份
        assert _rows(db_path, "SELECT COUNT(*) FROM chapters") == [(3,)]


def test_reorder_chapters_single_transaction(db_path):
    req = novel_api.ReorderChaptersRequest(chapter_ids=["c3", "c1", "c2"])
    res = asyncio.run(novel_api.reorder_chapters("n1", req))
    assert res["data"]["reordered"] == 3
    assert _rows(
        db_path,
        "SELECT id, chapter_number FROM chapters ORDER BY chapter_number",
    ) == [("c3", 1), ("c1", 2), ("c2", 3)]
    # 不存在的 id：整批不写，顺序保持原样
    bad = novel_api.ReorderChaptersRequest(chapter_ids=["c1", "nope"])
    with pytest.raises(HTTPException) as ei:
        asyncio.run(novel_api.reorder_chapters("n1", bad))
    assert ei.value.status_code == 404
    assert _rows(
        db_path,
        "SELECT id, chapter_number FROM chapters ORDER BY chapter_number",
    ) == [("c3", 1), ("c1", 2), ("c2", 3)]

"""批1D 假成功止血定向测试"""
import asyncio
import sqlite3

import pytest


def test_drama_rights_record(tmp_path, monkeypatch):
    from app.services.drama import projects as drama_projects
    db = tmp_path / "drama.db"
    monkeypatch.setattr(drama_projects, "DATABASE_PATH", db)
    conn = sqlite3.connect(db)
    conn.executescript("""
    CREATE TABLE drama_projects (id TEXT PRIMARY KEY, rights_status TEXT DEFAULT '', updated_at INTEGER DEFAULT 0);
    CREATE TABLE drama_rights (id TEXT PRIMARY KEY, project_id TEXT, rights_holder TEXT,
      authorization_type TEXT, evidence_path TEXT, scope TEXT, territory TEXT, media_type TEXT,
      start_at INTEGER, end_at INTEGER, verification_status TEXT, created_at INTEGER);
    INSERT INTO drama_projects VALUES ('p1','',0);
    """)
    conn.commit(); conn.close()
    out = asyncio.run(drama_projects.add_rights_record("p1", {"rights_holder": "张三"}, rights_status="licensed"))
    assert out["id"]
    with pytest.raises(ValueError):
        asyncio.run(drama_projects.add_rights_record("p1", {}))
    with pytest.raises(ValueError):
        asyncio.run(drama_projects.add_rights_record("nope", {"rights_holder": "x"}))


def test_meme_land_writes_chapter(tmp_path, monkeypatch):
    from app.services import meme3_service
    import aiosqlite

    app_db_path = tmp_path / "app.db"
    conn = sqlite3.connect(app_db_path)
    conn.execute("CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT, word_count INTEGER, updated_at TEXT)")
    conn.execute("INSERT INTO chapters VALUES ('c1','n1','第一章','原文。',3,'')")
    conn.commit(); conn.close()

    crawler_path = tmp_path / "crawler.db"
    conn = sqlite3.connect(crawler_path)
    conn.execute("CREATE TABLE v3_application_plans (id TEXT PRIMARY KEY, meme_id TEXT, work_id TEXT)")
    conn.execute("INSERT INTO v3_application_plans VALUES ('plan1','m1','n1')")
    conn.commit(); conn.close()

    async def fake_db(name):
        assert name == "app"
        db = await aiosqlite.connect(app_db_path)
        db.row_factory = aiosqlite.Row
        return db
    monkeypatch.setattr(meme3_service, "get_standalone_db", fake_db)

    svc = meme3_service.meme3_service
    async def fake_self_db():
        db = await aiosqlite.connect(crawler_path)
        db.row_factory = aiosqlite.Row
        return db
    monkeypatch.setattr(svc, "_db", fake_self_db)

    class FakeV2:
        async def trace_usage(self, trace):
            class S:
                def to_dict(self): return {"id": "t1"}
            return S()
    monkeypatch.setattr("app.services.meme2_service.MemeLibraryV2Service", lambda: FakeV2())

    out = asyncio.run(svc.land_plan("plan1", work_id="n1", chapter_id="c1", text_segment="新片段。"))
    assert out["chapter_written"] is True
    conn = sqlite3.connect(app_db_path)
    content = conn.execute("SELECT content FROM chapters WHERE id='c1'").fetchone()[0]
    assert "新片段" in content
    asyncio.run(svc.land_plan("plan1", work_id="n1", chapter_id="c1", text_segment="新片段。"))
    content2 = conn.execute("SELECT content FROM chapters WHERE id='c1'").fetchone()[0]
    assert content2.count("新片段") == 1
    with pytest.raises(ValueError):
        asyncio.run(svc.land_plan("plan1", work_id="n1", chapter_id="nope", text_segment="x"))
    conn.close()


def test_memo_merge_failure_not_marked(tmp_path, monkeypatch):
    from app.services import mobile_memo_service as mms
    db = tmp_path / "memo.db"
    monkeypatch.setattr(mms._paths, "DATABASE_PATH", str(db))
    mms.init_mobile_memo_db()
    mms.MobileMemoService.batch_sync_from_mobile([
        {"memo_id": "mm1", "title": "t", "content": "c", "category": "plot", "tags": []}])

    async def boom(**kwargs):
        raise RuntimeError("inspiration down")
    monkeypatch.setattr("app.services.inspiration_box_service.create_inspiration", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(mms.MobileMemoService.merge_to_novel_inspiration("mm1", "n1"))
    memos = mms.MobileMemoService.list_memos()
    assert memos[0]["merged_to_novel"] is False


def test_auto_scroll_sync_removed():
    from app.core import remote_access
    cfg = remote_access.default_config()
    assert "auto_scroll_sync" not in cfg
    migrated, _ = remote_access._migrate({"auto_scroll_sync": True, "remote_access_v": 2})
    assert "auto_scroll_sync" not in migrated

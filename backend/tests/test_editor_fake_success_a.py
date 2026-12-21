"""编辑器假成功串 A 线回归：伏笔生命周期/三层细纲/章节备忘/测试插件过滤/投稿包目录。"""
import asyncio
import sqlite3

import pytest


def _db_path():
    from app.core.paths import DATABASE_PATH
    return str(DATABASE_PATH)


def _exec(sql, params=()):
    con = sqlite3.connect(_db_path())
    try:
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


@pytest.fixture(scope="module", autouse=True)
def _tables():
    _exec("""CREATE TABLE IF NOT EXISTS novels (id TEXT PRIMARY KEY, title TEXT, genre TEXT, description TEXT, cover_url TEXT)""")
    _exec("""CREATE TABLE IF NOT EXISTS chapters (id TEXT PRIMARY KEY, novel_id TEXT, chapter_number INTEGER, title TEXT, content TEXT, word_count INTEGER)""")
    _exec("""CREATE TABLE IF NOT EXISTS foreshadowings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT, description TEXT DEFAULT '',
        category TEXT DEFAULT 'mainline', recovery_level TEXT DEFAULT 'B',
        plant_chapter TEXT DEFAULT '', resolve_chapter TEXT DEFAULT '',
        status TEXT DEFAULT 'planted', priority INTEGER DEFAULT 0,
        created_at TIMESTAMP, updated_at TIMESTAMP)""")
    # 既有库的旧结构：outline_id 主键 + NOT NULL 列，无 book_title/data_json
    _exec("""CREATE TABLE IF NOT EXISTS three_tier_outlines (
        outline_id TEXT PRIMARY KEY, novel_id TEXT NOT NULL, chapter_number INTEGER NOT NULL,
        surface_events TEXT NOT NULL, inner_intents TEXT NOT NULL, core_causality TEXT NOT NULL,
        emotional_shift TEXT, created_at TEXT, plan_data TEXT DEFAULT '')""")
    _exec("""CREATE TABLE IF NOT EXISTS memos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL, title TEXT NOT NULL,
        content TEXT DEFAULT '', category TEXT DEFAULT 'general', is_pinned INTEGER DEFAULT 0,
        created_at TIMESTAMP, updated_at TIMESTAMP)""")
    _exec("INSERT OR REPLACE INTO novels (id,title) VALUES ('novel-abc','测试书')")
    _exec("INSERT OR REPLACE INTO chapters (id,novel_id,chapter_number,title,content,word_count) VALUES ('c1','novel-abc',3,'第三章','正文',2)")
    _exec("DELETE FROM foreshadowings WHERE novel_id='novel-abc'")
    _exec("""INSERT INTO foreshadowings (novel_id,title,description,plant_chapter,resolve_chapter,status)
             VALUES ('novel-abc','铜钥匙','钥匙来历','第1章','','planted')""")
    _exec("""INSERT INTO foreshadowings (novel_id,title,description,plant_chapter,resolve_chapter,status)
             VALUES ('novel-abc','钟声','十三下','2','3','resolved')""")


def test_foreshadowing_lifecycle_no_500():
    from app.services.foreshadowing_lifecycle_service import ForeshadowingLifecycleService
    r = asyncio.run(ForeshadowingLifecycleService.check_lifecycle("novel-abc"))
    assert r["total_count"] == 2
    assert r["items"][0]["planted_chapter"] == 1
    assert r["items"][0]["content"] == "钥匙来历"


def test_three_tier_outline_saves_into_legacy_table():
    from app.services.three_tier_outline_service import (
        ThreeTierOutline, get_three_tier_outline, save_three_tier_outline)
    plan = ThreeTierOutline(novel_id="novel-abc", book_title="测试书",
                            core_conflict="c", narrative_arc="a", master_causal_statement="m")
    assert save_three_tier_outline(plan) is True
    got = get_three_tier_outline("novel-abc")
    assert got.book_title == "测试书"
    # 再存一次（upsert 同一行）仍成功
    plan.book_title = "测试书2"
    assert save_three_tier_outline(plan) is True
    assert get_three_tier_outline("novel-abc").book_title == "测试书2"


def test_chapter_memo_roundtrip_non_numeric_novel():
    from app.api.creative import CreateMemoRequest
    from app.services.domain_services import CreativeService
    req = CreateMemoRequest(novel_id="novel-abc", title="记得回收钥匙", content="记得回收钥匙",
                            category="待办", chapter_key="c1")
    created = asyncio.run(CreativeService.create_memo(req.model_dump()))
    assert created["id"]
    rows = asyncio.run(CreativeService.list_memos("novel-abc"))
    mine = [r for r in rows if r["id"] == created["id"]]
    assert mine and mine[0]["chapter_key"] == "c1" and mine[0]["category"] == "待办"
    asyncio.run(CreativeService.update_memo(created["id"], {"is_pinned": 1}))
    rows = asyncio.run(CreativeService.list_memos("novel-abc"))
    assert [r for r in rows if r["id"] == created["id"]][0]["is_pinned"] == 1


def test_test_plugin_hidden_from_production(monkeypatch):
    from app.services.micro_plugin_workbench import _is_test_plugin
    monkeypatch.delenv("LIBAI_ALLOW_TEST_PLUGINS", raising=False)
    assert _is_test_plugin("slot-probe", {"category": "测试"}) is True
    assert _is_test_plugin("word-goal", {"category": "创作"}) is False
    monkeypatch.setenv("LIBAI_ALLOW_TEST_PLUGINS", "1")
    assert _is_test_plugin("slot-probe", {}) is False


def test_submission_zip_writes_to_download_dir():
    # 下载端点读 settings.data_path/exports，投稿包必须写同一目录（此前写 backend/exports 必 404）
    import inspect
    from app.api import book
    src = inspect.getsource(book.export_submission_zip_endpoint)
    assert 'settings.data_path / "exports"' in src
    assert 'parents[2] / "exports"' not in src

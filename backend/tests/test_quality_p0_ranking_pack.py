"""质量环 P0 线 B：榜单读路径 + 包装链回归。

- 番茄库里有过期快照 → 返回书 + stale_snapshot，不藏成 no_snapshot 空榜
- platform-timestamps 读 crawler.db
- board-stats 回退 ranking_books / 空榜明示已采什么
- book-pack 章节列名 chapter_number（真库结构）+ 模型失败明示 generation_error
- novels.cover_url 自愈补列（generate-local-cover 500 根因）
- 红果 0 快照明示 has_snapshot=False
"""
import asyncio
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.api.ranking as ranking_api
import app.api.book as book
import app.core.database as database
import app.core.llm_helper as llm_helper
from app.api.ranking import get_fanqie_ranking


class _FakeBook:
    def __init__(self, updated_at):
        self.book_id = "fanqie_1"
        self.id = 1
        self.rank = 1
        self.name = "测试书"
        self.author = "测试作者"
        self.category = "玄幻脑洞"
        self.sub_category = None
        self.last_chapter_title = None
        self.words = 1000
        self.status = "连载中"
        self.platform = "fanqie"
        self.heat = 123
        self.heat_trend = "up"
        self.rank_pos_diff = 0
        self.collection_count = 0
        self.rating = 0.0
        self.tags = "[]"
        self.description = ""
        self.cover_url = ""
        self.updated_at = updated_at


@pytest.fixture
def quiet_sync_state(monkeypatch):
    monkeypatch.setattr(
        ranking_api, "_sync_state",
        lambda: {"last_sync_error": None, "last_sync_attempt_at": None},
    )


@pytest.mark.asyncio
async def test_fanqie_stale_snapshot_returned_not_hidden(monkeypatch, quiet_sync_state):
    old = (datetime.now() - timedelta(hours=30)).isoformat()

    async def _books(**kwargs):
        return [_FakeBook(old)]

    async def _count(**kwargs):
        return 553

    async def _boom(**kwargs):
        raise AssertionError("库里有书时读接口不许现抓")

    monkeypatch.setattr(ranking_api.RankingService, "get_books_global", _books)
    monkeypatch.setattr(ranking_api.RankingService, "get_books_global_count", _count)
    monkeypatch.setattr(ranking_api.RankingService, "sync_with_playwright", _boom)
    resp = await get_fanqie_ranking(
        rank_type="阅读榜", gender="male", category=None, limit=30, offset=0,
        background_tasks=None)
    assert len(resp.books) == 1
    assert resp.total == 553
    assert resp.stale is True
    assert resp.stale_reason == "stale_snapshot"
    assert resp.snapshot_at == old
    assert resp.source == "sqlite"


@pytest.mark.asyncio
async def test_fanqie_category_offset_passthrough(monkeypatch, quiet_sync_state):
    seen = {}

    async def _books(**kwargs):
        seen.update(kwargs)
        return [_FakeBook(datetime.now().isoformat())]

    async def _count(**kwargs):
        return 30

    monkeypatch.setattr(ranking_api.RankingService, "get_books", _books)
    monkeypatch.setattr(ranking_api.RankingService, "get_books_global_count", _count)
    resp = await get_fanqie_ranking(
        rank_type="新书榜", gender="male", category="玄幻脑洞", limit=30, offset=30,
        background_tasks=None)
    assert seen["offset"] == 30
    assert len(resp.books) == 1 and resp.total == 30


def _make_crawler_db(path: Path):
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE ranking_books (id INTEGER PRIMARY KEY, book_id TEXT, rank INT,"
        " name TEXT, author TEXT, category TEXT, sub_category TEXT, words INT,"
        " status TEXT, platform TEXT, heat INT, heat_trend TEXT, weekly_clicks INT,"
        " collection_count INT, rating REAL, tags TEXT, description TEXT,"
        " cover_url TEXT, rank_type TEXT, gender TEXT, created_at TEXT, updated_at TEXT)")
    con.execute(
        "INSERT INTO ranking_books VALUES (1,'b1',1,'书一','作者','玄幻脑洞','',1000,"
        "'连载中','fanqie',999,'up',0,10,0,'[]','简介','', '新书榜','male',"
        "'2026-12-19 04:00:00','2026-12-19 04:01:00')")
    con.commit()
    con.close()


def test_platform_timestamps_reads_crawler_db(tmp_path, monkeypatch):
    db = tmp_path / "crawler.db"
    _make_crawler_db(db)
    import app.core.paths as paths
    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", db)
    ts = ranking_api._get_platforms_latest_timestamps()
    assert ts["fanqie"] == "2026-12-19 04:01:00"
    assert ts["qidian"] is None


def test_board_fallback_and_hint(tmp_path, monkeypatch):
    db = tmp_path / "crawler.db"
    _make_crawler_db(db)
    monkeypatch.setattr(ranking_api, "_connect_snapshot_db",
                        lambda: sqlite3.connect(f"file:{db}?mode=ro", uri=True))
    books, cached = ranking_api._board_books_from_ranking_books(
        "fanqie", "新书榜", "male", "玄幻脑洞")
    assert len(books) == 1 and books[0]["name"] == "书一"
    assert cached == "2026-12-19 04:01:00"
    hint = ranking_api._board_availability_hint("fanqie", "阅读榜", "male", "玄幻脑洞")
    assert "未采集" in hint and "新书榜 1本" in hint


def test_book_pack_rows_real_schema_and_generation_error(tmp_path, monkeypatch):
    """真 sqlite 结构（chapter_number）跑 _book_pack_rows + 模型失败明示。"""
    import aiosqlite

    db_path = tmp_path / "app.db"
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, genre TEXT, description TEXT)")
    con.execute("CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT,"
                " content TEXT, chapter_number INTEGER)")
    con.execute("INSERT INTO novels VALUES ('n1','雾','都市异能','主角觉醒逆袭')")
    con.execute("INSERT INTO chapters VALUES ('c2','n1','第二章','第二章正文',2)")
    con.execute("INSERT INTO chapters VALUES ('c1','n1','第一章','第一章正文',1)")
    con.commit()
    con.close()

    async def _fake_db(name="app"):
        return await aiosqlite.connect(str(db_path))

    async def _fail_llm(messages, **kw):
        raise RuntimeError("模型不可用")

    monkeypatch.setattr(database, "get_standalone_db", _fake_db)
    monkeypatch.setattr(llm_helper, "call_llm", _fail_llm)
    preview = asyncio.run(book.book_pack_excerpt_preview_endpoint("n1"))["data"]
    assert preview["excerpt"].index("第一章正文") < preview["excerpt"].index("第二章正文")
    data = asyncio.run(book.generate_book_pack_endpoint("n1", book.BookPackRequest()))["data"]
    assert data["source"] == "fallback"
    assert "模型生成失败" in data["generation_error"]
    assert len(data["titles"]) == 5 and len(data["synopses"]) == 3


def test_extract_book_pack_json_tolerates_reasoning_leak():
    raw = '先想想 {格式} 应该这样。\n```json\n{"titles":["书名一"],"synopses":["简介一"]}\n```\n以上 {完}'
    parsed = book._extract_book_pack_json(raw)
    assert parsed["titles"] == ["书名一"]
    assert book._extract_book_pack_json("没有 JSON") is None
    assert book._extract_book_pack_json('{"other":1}') is None


@pytest.mark.asyncio
async def test_ensure_cover_url_column_heals_old_db():
    import aiosqlite
    from app.api.novel import _ensure_cover_url_column

    async with aiosqlite.connect(":memory:") as db:
        await db.execute("CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)")
        await db.execute("INSERT INTO novels VALUES ('n1','雾','2026-12-20')")
        await _ensure_cover_url_column(db)
        await _ensure_cover_url_column(db)  # 幂等
        await db.execute("UPDATE novels SET cover_url=?, updated_at=? WHERE id=?",
                         ("/api/uploads/cover_n1.png", "2026-12-20", "n1"))
        cur = await db.execute("SELECT cover_url FROM novels WHERE id='n1'")
        assert (await cur.fetchone())[0] == "/api/uploads/cover_n1.png"


def test_hongguo_zero_snapshot_explicit(tmp_path):
    from app.services.ranking_sources import hongguo_signal

    db = tmp_path / "crawler.db"
    boards = hongguo_signal.list_boards(db_path=db)
    assert boards and all(b["latest_date"] is None and b["snapshot_days"] == 0 for b in boards)
    board = hongguo_signal.get_board("manju_hot", db_path=db)
    assert board["items"] == [] and board["total"] == 0
    assert "尚无快照" in board["note"]

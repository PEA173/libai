"""全软件严查分域5（扫榜拆书）防回潮：假成功/静默/重复/路由遮蔽。"""
import asyncio
import sqlite3

import pytest
from fastapi import HTTPException


def test_hongguo_basket_cards_route_not_shadowed():
    """GET basket-cards 必须排在 {board_key} 之前，否则被当未知信号榜 404，
    前端静默 catch 后已存选题卡永远看不到。"""
    from app.api.ranking import router

    paths = [r.path for r in router.routes]
    assert paths.index("/ranking/hongguo-signal/basket-cards") < paths.index(
        "/ranking/hongguo-signal/{board_key}"
    )


def test_fanqie_offset_beyond_total_is_empty_page_not_no_snapshot(monkeypatch):
    from app.api import ranking as rk

    async def fake_get_books(**kw):
        return []

    async def fake_count(**kw):
        return 30

    monkeypatch.setattr(rk.RankingService, "get_books", staticmethod(fake_get_books))
    monkeypatch.setattr(
        rk.RankingService, "get_books_global_count", staticmethod(fake_count)
    )
    resp = asyncio.run(
        rk.get_fanqie_ranking(
            rank_type="阅读榜", gender="male", category="玄幻脑洞",
            limit=5, offset=55,
        )
    )
    assert resp.books == []
    assert resp.total == 30
    assert not resp.errorHint


def test_external_unknown_rank_type_says_so():
    from app.api import ranking as rk

    resp = asyncio.run(
        rk.get_ranking(
            platform="qimao", rank_type="不存在的榜XYZ", gender="male",
            category=None, limit=5, offset=0,
        )
    )
    assert resp.books == [] and resp.total == 0
    assert resp.errorHint and "不存在的榜XYZ" in resp.errorHint


def test_search_like_wildcards_are_literal(tmp_path, monkeypatch):
    from app.api.v1 import ranking_search as rs

    db = tmp_path / "crawler.db"
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE ranking_books (
            book_id TEXT, name TEXT, author TEXT, category TEXT,
            sub_category TEXT, words INTEGER, status TEXT, platform TEXT,
            heat INTEGER, cover_url TEXT, description TEXT, rank INTEGER,
            rank_type TEXT, gender TEXT, weekly_clicks INTEGER,
            collection_count INTEGER, updated_at TEXT, last_chapter_title TEXT)"""
    )
    conn.executemany(
        "INSERT INTO ranking_books VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("fanqie_1", "100%爽文", "甲", "都市", "", 1, "连载中", "fanqie",
             10, "", "", 1, "阅读榜", "male", 0, 0, "", ""),
            ("fanqie_2", "普通书", "乙", "都市", "", 1, "连载中", "fanqie",
             9, "", "", 2, "阅读榜", "male", 0, 0, "", ""),
        ],
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(rs, "CRAWLER_DB_PATH", db)
    out = asyncio.run(rs._search_local_db("%", "fanqie"))
    assert [b["title"] for b in out] == ["100%爽文"]


def test_deconstruct_batch_all_failed_not_success_and_dedup(monkeypatch):
    from app.api.v1 import inspiration as ins
    from app.models.inspiration import BatchDeconstructRequest, CartBookItem

    calls = []

    class BoomEngine:
        async def deconstruct(self, **kw):
            calls.append(kw["book_name"])
            raise RuntimeError("模型不可用")

    monkeypatch.setattr(ins, "get_deconstruct_engine", lambda: BoomEngine())
    book = CartBookItem(book_id="b1", name="甲书")
    payload = BatchDeconstructRequest(books=[book, book])  # 重复提交只拆一次
    resp = asyncio.run(ins.deconstruct_batch(payload))
    assert resp.status == "failed"
    assert resp.failed == ["b1"]
    assert "模型不可用" in resp.errors["b1"]
    assert calls == ["甲书"]


def test_deconstruct_batch_empty_books_rejected():
    from app.api.v1 import inspiration as ins
    from app.models.inspiration import BatchDeconstructRequest

    with pytest.raises(HTTPException) as ei:
        asyncio.run(ins.deconstruct_batch(BatchDeconstructRequest(books=[])))
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException) as ei2:
        asyncio.run(ins.deconstruct_full_async(BatchDeconstructRequest(books=[])))
    assert ei2.value.status_code == 400

# -*- coding: utf-8 -*-
"""扫榜搜书拼音：本地榜单书名/作者全拼、首字母、多音字、中文不回退。"""
import sqlite3

import pytest

from app.api.v1 import ranking_search


@pytest.fixture()
def ranking_db(tmp_path, monkeypatch):
    db_path = tmp_path / "crawler.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE ranking_books (
            book_id TEXT, name TEXT, author TEXT, category TEXT, sub_category TEXT,
            words INTEGER, status TEXT, platform TEXT, heat INTEGER, cover_url TEXT,
            description TEXT, rank INTEGER, rank_type TEXT, gender TEXT,
            weekly_clicks INTEGER, collection_count INTEGER, updated_at TEXT,
            last_chapter_title TEXT)"""
    )
    rows = [
        ("1", "十日终焉", "杀虫队队员", 1659474),
        ("2", "骇夜：我在恐怖游戏里暴富", "阿一不是阿二", 3697755),
        ("3", "重庆银行大劫案", "乐天", 100),
        ("4", "English Title", "John", 50),
    ]
    for bid, name, author, heat in rows:
        conn.execute(
            "INSERT INTO ranking_books VALUES (?,?,?,'都市','',1000,'连载中','fanqie',?,'','简介',1,'阅读榜','male',0,0,'','')",
            (bid, name, author, heat),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(ranking_search, "CRAWLER_DB_PATH", db_path)
    ranking_search._PINYIN_INDEX.clear()
    return db_path


@pytest.mark.asyncio
async def test_pinyin_full_and_initials(ranking_db):
    r = await ranking_search._search_local_db("shirizhongyan", "fanqie")
    assert [b["title"] for b in r] == ["十日终焉"]
    r = await ranking_search._search_local_db("srzy", "fanqie")
    assert "十日终焉" in [b["title"] for b in r]


@pytest.mark.asyncio
async def test_pinyin_author_and_resolve(ranking_db):
    r = await ranking_search._search_local_db("ayibushi", "fanqie")
    assert [b["author"] for b in r] == ["阿一不是阿二"]
    assert await ranking_search._resolve_pinyin_author("ayibushi", "fanqie") == "阿一不是阿二"
    assert await ranking_search._resolve_pinyin_author("zzzzqq", "fanqie") is None


@pytest.mark.asyncio
async def test_polyphone_and_chinese_and_english(ranking_db):
    # 多音字：重=chong、行=hang、乐=yue 任一读音可搜
    assert (await ranking_search._search_local_db("chongqing", "fanqie"))[0]["title"] == "重庆银行大劫案"
    assert (await ranking_search._search_local_db("yinhang", "fanqie"))[0]["title"] == "重庆银行大劫案"
    assert (await ranking_search._search_local_db("yuetian", "fanqie"))[0]["author"] == "乐天"
    # 中文/英文原样不回退
    assert (await ranking_search._search_local_db("十日终焉", "fanqie"))[0]["title"] == "十日终焉"
    assert (await ranking_search._search_local_db("English", "fanqie"))[0]["title"] == "English Title"
    assert await ranking_search._search_local_db("zzzzqqqq", "fanqie") == []

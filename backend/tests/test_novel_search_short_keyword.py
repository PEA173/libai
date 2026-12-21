"""全文搜索短词回归：第4批。

chapters_fts 是 trigram 分词，1-2 字搜不到（不报错回 0 条）：
搜「谎」0 条、搜「你说谎」20 条。短词须走 LIKE 子串匹配，
长词 FTS 无命中也要 LIKE 复核，total 是真命中章数。
"""
import asyncio
import sqlite3

import aiosqlite
import pytest

from app.api import novel as novel_api


@pytest.fixture()
def search_db(tmp_path, monkeypatch):
    db_path = tmp_path / "search.db"
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE chapters(id TEXT, novel_id TEXT, title TEXT, content TEXT,"
        " chapter_number INT, word_count INT, status TEXT, created_at TEXT, updated_at TEXT)"
    )
    con.execute(
        "CREATE VIRTUAL TABLE chapters_fts USING fts5(title, content,"
        " content='chapters', content_rowid='rowid', tokenize='trigram')"
    )
    base = "夜色压下来，他站在桥头看着江水。" * 40
    for i in range(1, 107):
        body = base
        if i <= 20:
            body = base + "她盯着他说：你说谎的时候，左手总会攥紧。" + base
        elif i <= 35:
            body = base + "这一句谎话说出口，连他自己都不信。" + base
        con.execute(
            "INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?,?)",
            (f"c{i}", "n1", f"第{i}章", body, i, len(body), "draft", "2026-01-01", "2026-01-01"),
        )
    con.execute(
        "INSERT INTO chapters VALUES('c107','n1','谎言之章','正文没有那个字。',107,8,'draft','2026-01-01','2026-01-01')"
    )
    con.execute(
        "INSERT INTO chapters VALUES('c108','n1','第108章','完成度100%了，下划_线。',108,12,'draft','2026-01-01','2026-01-01')"
    )
    con.execute("INSERT INTO chapters_fts(rowid,title,content) SELECT rowid,title,content FROM chapters")
    con.commit()
    con.close()

    async def fake_get_db():
        return await aiosqlite.connect(str(db_path))

    monkeypatch.setattr(novel_api, "get_db", fake_get_db)
    return db_path


def search(q, limit=20):
    return asyncio.run(novel_api.search_novel_chapters("n1", q=q, limit=limit))["data"]


def test_one_char_keyword_found(search_db):
    data = search("谎", limit=100)
    assert data["total"] == 36  # 20 章你说谎 + 15 章谎话 + 1 章标题命中
    assert len(data["results"]) == 36
    assert "<mark>谎</mark>" in data["results"][0]["snippet"]


def test_two_char_keyword_found(search_db):
    assert search("说谎")["total"] == 20


def test_three_char_keyword_still_found(search_db):
    assert search("你说谎")["total"] == 20


def test_total_not_capped_by_limit(search_db):
    data = search("谎", limit=5)
    assert data["total"] == 36
    assert len(data["results"]) == 5


def test_like_wildcards_are_literal(search_db):
    assert search("%")["total"] == 1
    assert search("_")["total"] == 1


def test_title_only_hit_snippet_is_title(search_db):
    data = search("谎", limit=100)
    hit = [r for r in data["results"] if r["id"] == "c107"]
    assert hit and hit[0]["snippet"] == "<mark>谎</mark>言之章"


def test_no_hit_is_zero(search_db):
    assert search("不存在词")["total"] == 0

# -*- coding: utf-8 -*-
"""后端正文拼音 5 处：灵感箱/熔炼库/学习源/记忆中心/全书搜词。

全拼+首字母+多音字命中正文，中文/英文不回退，无结果为空。
"""
import sqlite3
import time

import aiosqlite
import pytest

from app.services.pinyin_search import pinyin_find_spans, pinyin_text_match

BODY = "他在重庆银行门口看见十日终焉的海报，乐天派的他笑了，空气仿佛凝固。"


def test_spans_full_initials_polyphone():
    assert pinyin_find_spans(BODY, "chongqing")[0] == (2, 4)   # 重=chong
    assert pinyin_find_spans(BODY, "yinhang")[0] == (4, 6)     # 行=hang
    assert pinyin_find_spans(BODY, "yuetian")                  # 乐=yue
    assert pinyin_find_spans(BODY, "srzy")[0] == (10, 14)      # 首字母
    assert pinyin_find_spans(BODY, "chongq")                   # 末音节打一半
    assert pinyin_find_spans(BODY, "zzzzqq") == []
    assert pinyin_find_spans(BODY, "c") == []                  # 单字母不爆量
    assert pinyin_text_match(BODY, "十日终焉")                 # 中文字面
    assert pinyin_text_match("English Title", "english")       # 英文字面


def test_book_scale_perf():
    chapter = "林风走进大殿，目光扫过众人，空气仿佛凝固。" * 90
    book = [chapter] * 107
    t0 = time.time()
    assert sum(pinyin_text_match(c, "kongqifangfuninggu") for c in book) == 107
    assert sum(pinyin_text_match(c, "bufeng") for c in book) == 0
    assert time.time() - t0 < 5  # 107 章量级亚秒级，留足余量防 CI 抖动


@pytest.mark.asyncio
async def test_inspiration_pinyin(tmp_path):
    from app.services.inspiration_box_service import _fts_keyword_ids
    db = await aiosqlite.connect(str(tmp_path / "i.db"))
    db.row_factory = aiosqlite.Row
    await db.executescript(
        "CREATE TABLE inspiration_objects (id TEXT, title TEXT, user_note TEXT);"
        "CREATE TABLE inspiration_evidence (id INTEGER, inspiration_id TEXT, raw_text TEXT);"
        "INSERT INTO inspiration_objects VALUES ('a','古剑设定','备注');"
        "INSERT INTO inspiration_objects VALUES ('b','无关','');"
        "INSERT INTO inspiration_evidence VALUES (1,'a','" + BODY + "');"
    )
    await db.commit()
    assert await _fts_keyword_ids(db, "shirizhongyan") == {"a"}
    assert await _fts_keyword_ids(db, "gj") == {"a"}       # 标题首字母
    assert await _fts_keyword_ids(db, "古剑") == {"a"}     # 中文不回退
    assert await _fts_keyword_ids(db, "zzzzqq") == set()
    await db.close()


@pytest.mark.asyncio
async def test_melt_cards_pinyin(tmp_path, monkeypatch):
    from app.api import melt
    monkeypatch.setattr(melt, "MELT_DB_PATH", tmp_path / "melt.db")
    melt._init_db()
    with melt._conn() as conn:
        conn.execute(
            "INSERT INTO melt_cards (id, task_id, type, title, content, category,"
            " tags_json, rarity, favorite, description, source_title, created_at, updated_at)"
            " VALUES ('1','','setting','重庆银行','正文','', '[]','common',0,'','',1,1)")
        conn.execute(
            "INSERT INTO melt_cards (id, task_id, type, title, content, category,"
            " tags_json, rarity, favorite, description, source_title, created_at, updated_at)"
            " VALUES ('2','','setting','无关卡','别的','', '[]','common',0,'','',1,1)")
        conn.commit()
    r = await melt.list_cards(q="chongqingyinhang")
    assert [i["id"] for i in r["data"]["items"]] == ["1"] and r["data"]["total"] == 1
    r = await melt.list_cards(q="cqyh")
    assert [i["id"] for i in r["data"]["items"]] == ["1"]
    r = await melt.list_cards(q="重庆")
    assert [i["id"] for i in r["data"]["items"]] == ["1"]
    r = await melt.list_cards(q="zzzzqq")
    assert r["data"]["items"] == [] and r["data"]["total"] == 0


@pytest.mark.asyncio
async def test_learning_sources_pinyin(tmp_path, monkeypatch):
    import app.core.database as database
    from app.api import learning_sources
    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE learning_sources (id INTEGER PRIMARY KEY, title TEXT, author TEXT,"
        " category TEXT, source_type TEXT, char_count INTEGER, tags TEXT, notes TEXT,"
        " content TEXT, deleted_at TEXT DEFAULT '', created_at TEXT, updated_at TEXT)")
    conn.execute(
        "INSERT INTO learning_sources VALUES (1,'叙事学','乐天','classic','paste',10,'[]','',?, '', '','2026-01-01')",
        (BODY,))
    conn.execute(
        "INSERT INTO learning_sources VALUES (2,'无关','某人','classic','paste',10,'[]','','别的', '', '','2026-01-02')")
    conn.commit(); conn.close()

    async def fake_db(_name):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db
    monkeypatch.setattr(database, "get_standalone_db", fake_db)
    r = await learning_sources.list_sources(keyword="shirizhongyan")
    assert [i["id"] for i in r["data"]["items"]] == [1]
    assert "_full_content" not in r["data"]["items"][0]
    r = await learning_sources.list_sources(keyword="yuetian")
    assert [i["id"] for i in r["data"]["items"]] == [1]
    r = await learning_sources.list_sources(keyword="叙事")
    assert [i["id"] for i in r["data"]["items"]] == [1]
    r = await learning_sources.list_sources(keyword="zzzzqq")
    assert r["data"]["items"] == []


def test_memory_registry_pinyin(tmp_path):
    from app.core import memory_registry as reg
    db_path = tmp_path / "m.db"
    reg.register(kind="preference", scope_key="global", topic_key="t1",
                 title="重庆银行偏好", excerpt=BODY, status="active",
                 source_type="test", source_ref="1", db_path=db_path)
    reg.register(kind="preference", scope_key="global", topic_key="t2",
                 title="无关", excerpt="别的", status="active",
                 source_type="test", source_ref="2", db_path=db_path)
    assert [r["title"] for r in reg.list_records(query="chongqing", db_path=db_path)] == ["重庆银行偏好"]
    assert [r["title"] for r in reg.list_records(query="srzy", db_path=db_path)] == ["重庆银行偏好"]
    assert [r["title"] for r in reg.list_records(query="重庆", db_path=db_path)] == ["重庆银行偏好"]
    assert reg.list_records(query="zzzzqq", db_path=db_path) == []


@pytest.mark.asyncio
async def test_novel_search_pinyin(tmp_path, monkeypatch):
    from app.api import novel
    db_path = tmp_path / "n.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE chapters (id TEXT, novel_id TEXT, title TEXT, chapter_number INTEGER,"
        " word_count INTEGER, status TEXT, created_at TEXT, updated_at TEXT, content TEXT)")
    conn.execute("INSERT INTO chapters VALUES ('c1','n1','第一章',1,100,'draft','','',?)",
                 (f"<p>{BODY}</p>",))
    conn.execute("INSERT INTO chapters VALUES ('c2','n1','第二章',2,100,'draft','','','<p>无关内容</p>')")
    conn.commit(); conn.close()

    async def fake_get_db():
        return await aiosqlite.connect(str(db_path))
    monkeypatch.setattr(novel, "get_db", fake_get_db)
    r = await novel.search_novel_chapters("n1", limit=20, q="shirizhongyan")
    assert r["data"]["total"] == 1
    assert "<mark>十日终焉</mark>" in r["data"]["results"][0]["snippet"]
    r = await novel.search_novel_chapters("n1", limit=20, q="cqyh")
    assert r["data"]["total"] == 1
    assert "<mark>重庆银行</mark>" in r["data"]["results"][0]["snippet"]
    r = await novel.search_novel_chapters("n1", limit=20, q="zzzzqq")
    assert r["data"]["total"] == 0 and r["data"]["results"] == []

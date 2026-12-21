"""T-065：POST /api/novel/from-incubation 的字段映射回归（孵化成果 → 作品四张表）。

为什么要它：这段映射此前无任何测试，而它恰恰是「孵化做的设定到底进不进正式作品」的唯一落点。
T-061 审计实测出它丢过三类东西（金手指压成一条、人设五项、大纲三项），修完必须有测试钉住，
否则下次重构又会静默丢。

做法：临时库 + monkeypatch get_db，直接调端点函数（不启服务、不碰生产 app.db）。
"""
from __future__ import annotations

import sqlite3

import aiosqlite
import pytest

from app.api import novel as novel_api
from app.api.novel import FromIncubationRequest, create_novel_from_incubation

SCHEMA = [
    """CREATE TABLE novels (
        id TEXT PRIMARY KEY, title TEXT, description TEXT, genre TEXT, tags TEXT,
        status TEXT, word_count INTEGER, created_at TEXT, updated_at TEXT, author TEXT,
        selling_point TEXT, target_reader TEXT, positioning TEXT,
        source_incubation_id TEXT, source_incubation_final_id TEXT)""",
    """CREATE TABLE world_settings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, category TEXT, name TEXT,
        description TEXT, rules TEXT, created_at TEXT, updated_at TEXT)""",
    """CREATE TABLE characters (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, name TEXT, alias TEXT,
        description TEXT, personality TEXT, background TEXT, created_at TEXT, updated_at TEXT)""",
    """CREATE TABLE outlines (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT, content TEXT,
        chapter_range TEXT, sort_order INTEGER, created_at TEXT, updated_at TEXT)""",
    """CREATE TABLE chapters (
        id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT, chapter_number INTEGER,
        word_count INTEGER, status TEXT, created_at TEXT, updated_at TEXT)""",
]


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    con = sqlite3.connect(str(path))
    try:
        for ddl in SCHEMA:
            con.execute(ddl)
        con.commit()
    finally:
        con.close()

    async def _get_db():
        db = await aiosqlite.connect(str(path), timeout=30.0)
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr(novel_api, "get_db", _get_db)
    return path


def _rows(path, sql, args=()):
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


@pytest.mark.asyncio
async def test_金手指逐项落行而不是压成一条(tmp_db):
    req = FromIncubationRequest(
        title="测试书", description="测试简介：主角在青云城讨生活。",
        gold_finger_fields={
            "mechanism": "灵石即寿命",
            "external_form": "左手掌纹会发光",
            "inner_core": "不可逆天改命",
        },
    )
    res = await create_novel_from_incubation(req)
    novel_id = res["data"]["id"]
    rows = _rows(tmp_db, "SELECT category, name, description FROM world_settings WHERE novel_id=? AND category='金手指'", (novel_id,))
    names = {r["name"] for r in rows}
    assert "金手指机制" in names and "外在形态" in names and "内核与限制" in names, names
    assert "灵石即寿命" in {r["description"] for r in rows}


@pytest.mark.asyncio
async def test_人设五项补充字段不再丢失(tmp_db):
    req = FromIncubationRequest(
        title="测试书", description="测试简介：主角在青云城讨生活。",
        characters_fields={
            "protagonist": "「陈默」，冷面毒舌",
            "relationship_dynamics": "与师妹互相利用",
            "immersion_anchor": "开局被退婚",
            "romance_lines": "师妹线 / 师姐线",
            "ecosystem": "宗门-商盟-皇族三角",
            "evidence_chain": "三次救命铺垫",
        },
    )
    res = await create_novel_from_incubation(req)
    novel_id = res["data"]["id"]
    rows = _rows(tmp_db, "SELECT name, description FROM world_settings WHERE novel_id=? AND category='人物设定'", (novel_id,))
    names = {r["name"] for r in rows}
    for expect in ("人物关系网", "代入感锚点", "感情线", "人物生态", "人设证据链"):
        assert expect in names, f"缺 {expect}，实际 {names}"


@pytest.mark.asyncio
async def test_大纲三项补充字段进outlines(tmp_db):
    req = FromIncubationRequest(
        title="测试书", description="测试简介：主角在青云城讨生活。",
        outline_fields={
            "core_conflict": "主角与宗门的三次对决",
            "payoff_rhythm": "每 3 章一次爽点",
            "toxicity_list": "不要写圣母",
            "foreshadow_ledger": "第 1 章玉佩第 40 章回收",
        },
    )
    res = await create_novel_from_incubation(req)
    novel_id = res["data"]["id"]
    rows = _rows(tmp_db, "SELECT content FROM outlines WHERE novel_id=?", (novel_id,))
    assert rows, "应当写入一条主线大纲"
    text = rows[0]["content"]
    for kw in ("每 3 章一次爽点", "不要写圣母", "第 1 章玉佩第 40 章回收"):
        assert kw in text, f"大纲里缺：{kw}"


@pytest.mark.asyncio
async def test_基础字段与第一章(tmp_db):
    req = FromIncubationRequest(title="测试书", description="简介", genre="男频-科幻",
                                tags=["无限流"], selling_point="开局杀",
                                source_incubation_id="proj-1")
    res = await create_novel_from_incubation(req)
    data = res["data"]
    novel = _rows(tmp_db, "SELECT * FROM novels WHERE id=?", (data["id"],))[0]
    assert novel["title"] == "测试书"
    assert novel["source_incubation_id"] == "proj-1"
    assert "核心卖点：开局杀" in (novel["positioning"] or "")
    chapters = _rows(tmp_db, "SELECT * FROM chapters WHERE novel_id=?", (data["id"],))
    assert len(chapters) == 1 and chapters[0]["title"] == "第一章"


@pytest.mark.asyncio
async def test_空白孵化项目转正式作品被拦截(tmp_db):
    """批次 S / P0-3：默认名 + 全空成果 ⇒ 422，不再落空壳书。"""
    from fastapi import HTTPException

    req = FromIncubationRequest(
        title="新建孵化项目", description="", genre="男频-西方奇幻",
        tags=[], source_incubation_id="ip_empty_project",
    )
    with pytest.raises(HTTPException) as exc:
        await create_novel_from_incubation(req)
    assert exc.value.status_code == 422
    assert "不能创建正式作品" in str(exc.value.detail)
    assert _rows(tmp_db, "SELECT * FROM novels") == [], "拦截时不应写任何书"


@pytest.mark.asyncio
async def test_填了简介的默认名项目仍可创建(tmp_db):
    """不误伤先建后写：默认名但填了简介 ⇒ 正常创建。"""
    req = FromIncubationRequest(
        title="新建孵化项目", description="一个关于海边的故事",
        source_incubation_id="ip_with_intro",
    )
    res = await create_novel_from_incubation(req)
    assert res["data"]["id"]
    assert len(_rows(tmp_db, "SELECT * FROM novels")) == 1


@pytest.mark.asyncio
async def test_同一孵化项目重复转换只返回已有作品(tmp_db):
    """批次 S / P0-3：旧前端不传 idempotency_key，仅凭 source_incubation_id 也不能落第二本。"""
    req = FromIncubationRequest(title="正式书名", description="简介", source_incubation_id="ip_same")
    first = await create_novel_from_incubation(req)
    second = await create_novel_from_incubation(req)
    assert second["data"]["id"] == first["data"]["id"]
    assert second["data"].get("idempotent_reused") is True
    assert len(_rows(tmp_db, "SELECT * FROM novels")) == 1
    assert len(_rows(tmp_db, "SELECT * FROM chapters")) == 1

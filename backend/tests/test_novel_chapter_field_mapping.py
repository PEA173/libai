"""T-086：get_single_chapter 必须按**列名**取字段，不能按物理列序取。

缺陷背景（T-045A 实测，静默错值，不抛异常）：
    该端点原写法是 `SELECT * FROM chapters WHERE ...` + `row[7] / row[8] / row[9]`。
    但 chapters 的物理列序带 ALTER 历史 —— `content_hash` 排在 `created_at` 之前
    （见 app/core/database.py 的 CREATE TABLE chapters），`summary` 由 ALTER 追加在最后。
    于是 created_at 实际拿到 content_hash 的值、summary 实际拿到 updated_at 的值：
    编辑器/导出/AI 工具读单章时看到的"创建时间"和"摘要"其实是别人的值。

本文件的 DDL 刻意复刻真实库的物理列序，并额外用一份「老库列序」
（content_hash 由 ALTER 追加在最后）复证：修好后的实现与物理列序完全无关。
"""
from __future__ import annotations

import inspect
import json
import re
import sqlite3

import aiosqlite
import pytest
from fastapi import HTTPException

from app.api import novel as novel_api
from app.api.novel import get_novel_detail, get_single_chapter

NOVEL_ID = "novel-t086"
CHAPTER_ID = "chapter-t086-1"

TITLE = "第一章 会说话的梨"
CONTENT = "正文第一段：梨子开口了。\n\n正文第二段：他决定先吃一口。"
CREATED_AT = "2026-10-20T09:00:00"
UPDATED_AT = "2026-10-21T10:30:00"
SUMMARY = "第一章真实摘要：主角捡到会说话的梨。"
CONTENT_HASH = "9f2c0a1b4d5e6f708192a3b4c5d6e7f8"  # 长度与形态都不同，串位必被发现
WORD_COUNT = 1234

NOVEL_TITLE = "测试小说"
NOVEL_AUTHOR = "测试作者"
NOVEL_TAGS = json.dumps(["梨", "轻喜剧"], ensure_ascii=False)


def _novels_ddl() -> str:
    # 与 app/core/database.py 一致：基础列 + 三中心血缘迁移追加的 5 列
    return """
    CREATE TABLE novels (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT DEFAULT '',
        genre TEXT DEFAULT '',
        tags TEXT DEFAULT '[]',
        status TEXT DEFAULT 'draft',
        word_count INTEGER DEFAULT 0,
        author TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT,
        selling_point TEXT DEFAULT '',
        target_reader TEXT DEFAULT '',
        positioning TEXT DEFAULT '',
        source_incubation_id TEXT DEFAULT '',
        source_incubation_final_id TEXT DEFAULT ''
    )"""


def _chapters_ddl(legacy_order: bool) -> str:
    if legacy_order:
        # 更老的库：content_hash 由 ALTER 追加在 summary 之后
        return """
        CREATE TABLE chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            chapter_number INTEGER NOT NULL,
            word_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'draft',
            created_at TEXT,
            updated_at TEXT,
            summary TEXT DEFAULT '',
            content_hash TEXT DEFAULT ''
        )"""
    # 真实库列序：content_hash 在 created_at 之前，summary 在末尾（ALTER 追加）
    return """
    CREATE TABLE chapters (
        id TEXT PRIMARY KEY,
        novel_id TEXT NOT NULL,
        title TEXT NOT NULL,
        content TEXT DEFAULT '',
        chapter_number INTEGER NOT NULL,
        word_count INTEGER DEFAULT 0,
        status TEXT DEFAULT 'draft',
        content_hash TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT,
        summary TEXT DEFAULT ''
    )"""


def _seed(path, legacy_order: bool) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute(_novels_ddl())
        con.execute(_chapters_ddl(legacy_order))
        # 显式列名插入：两种物理列序下都能写进同一份逻辑数据
        con.execute(
            "INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count,"
            " status, summary, content_hash, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                CHAPTER_ID, NOVEL_ID, TITLE, CONTENT, 1, WORD_COUNT,
                "published", SUMMARY, CONTENT_HASH, CREATED_AT, UPDATED_AT,
            ),
        )
        con.execute(
            "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
            " author, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                NOVEL_ID, NOVEL_TITLE, "简介", "仙侠", NOVEL_TAGS, "writing",
                WORD_COUNT, NOVEL_AUTHOR, CREATED_AT, UPDATED_AT,
            ),
        )
        con.commit()
    finally:
        con.close()


@pytest.fixture(params=[False, True], ids=["real_column_order", "legacy_alter_order"])
def tmp_db(request, tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    _seed(path, request.param)

    async def _get_db():
        db = await aiosqlite.connect(str(path), timeout=30.0)
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr(novel_api, "get_db", _get_db)
    return path


async def _fetch_chapter() -> dict:
    resp = await get_single_chapter(NOVEL_ID, CHAPTER_ID)
    assert resp["code"] == 0
    return resp["data"]


# ---------- 断言 1：created_at 是真时间，不是 content_hash ----------

async def test_created_at_is_timestamp_not_content_hash(tmp_db):
    data = await _fetch_chapter()
    assert data["created_at"] == CREATED_AT
    # 缺陷原貌：串位实现会把 content_hash 当 created_at 返回
    assert data["created_at"] != CONTENT_HASH
    assert isinstance(data["created_at"], str) and data["created_at"][:4] == "2026"


# ---------- 断言 2：summary 是真实摘要，不是 updated_at ----------

async def test_summary_is_summary_not_updated_at(tmp_db):
    data = await _fetch_chapter()
    assert data["summary"] == SUMMARY
    assert data["summary"] != UPDATED_AT
    assert data["updated_at"] == UPDATED_AT
    assert data["updated_at"] != data["summary"]


# ---------- 断言 3：其余字段全部正确 ----------

async def test_core_fields_are_correct(tmp_db):
    data = await _fetch_chapter()
    assert data["id"] == CHAPTER_ID
    assert data["novel_id"] == NOVEL_ID
    assert data["title"] == TITLE
    assert data["content"] == CONTENT
    assert data["chapter_number"] == 1
    assert data["word_count"] == WORD_COUNT
    assert data["status"] == "published"


async def test_missing_chapter_raises_404(tmp_db):
    with pytest.raises(HTTPException) as excinfo:
        await get_single_chapter("another-novel", CHAPTER_ID)
    assert excinfo.value.status_code == 404


# ---------- 结构棘轮：不允许退回 SELECT * + 位置取值 ----------

def test_source_has_no_select_star_and_no_positional_row_read():
    src = inspect.getsource(get_single_chapter)
    assert "SELECT *" not in src.upper()
    assert not re.search(r"\brow\[\s*\d+\s*\]", src), "禁止按位置取列（row[N]）"
    assert not re.search(r"\brow\[\s*\d+\s*:\s*\d*\s*\]", src), "禁止切片按位取列（row[a:b]）"
    for col in ("created_at", "updated_at", "summary", "content", "chapter_number", "word_count"):
        assert f'"{col}"' in src or f"'{col}'" in src


# ---------- 同文件同模式的另一处：get_novel_detail 的小说元数据 ----------

async def test_get_novel_detail_maps_novel_fields_by_name(tmp_db):
    resp = await get_novel_detail(NOVEL_ID)
    data = resp["data"]
    assert data["title"] == NOVEL_TITLE
    assert data["author"] == NOVEL_AUTHOR
    assert data["tags"] == ["梨", "轻喜剧"]
    assert data["word_count"] == WORD_COUNT
    assert data["status"] == "writing"
    # 章节列表仍可用（该子查询本来就是显式列名）
    assert data["chapter_count"] == 1
    assert data["chapters"][0]["title"] == TITLE

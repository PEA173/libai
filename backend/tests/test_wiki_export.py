"""单文件离线设定集 Wiki 导出服务与端点隔离单测。"""

from __future__ import annotations

import tempfile
from pathlib import Path

import aiosqlite
import pytest

from app.api import novel as novel_api
from app.services.wiki_export_service import collect_novel_wiki_data, render_wiki_html


async def _make_wiki_db(dir_path: Path) -> Path:
    db_path = dir_path / "wiki_test.db"
    db = await aiosqlite.connect(str(db_path))
    db.row_factory = aiosqlite.Row
    await db.executescript(
        """
        CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, author TEXT, genre TEXT, description TEXT, status TEXT);
        CREATE TABLE characters (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, name TEXT, alias TEXT, description TEXT, personality TEXT, background TEXT);
        CREATE TABLE world_settings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, category TEXT, name TEXT, description TEXT, rules TEXT);
        CREATE TABLE foreshadowings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT, description TEXT, category TEXT, status TEXT, plant_chapter TEXT, resolve_chapter TEXT);
        CREATE TABLE causality_chains (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, cause TEXT, effect TEXT, description TEXT, chapter TEXT, sort_order INTEGER DEFAULT 0);
        CREATE TABLE item_trajectories (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, item_name TEXT, description TEXT, current_holder TEXT, current_location TEXT, status TEXT);
        CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, chapter_number INTEGER, title TEXT, word_count INTEGER);
        """
    )
    await db.execute(
        "INSERT INTO novels VALUES (?, ?, ?, ?, ?, ?)",
        ("n1", "青云问道", "梨子", "玄幻修仙", "少年执剑问长生<script>alert(1)</script>", "ongoing"),
    )
    await db.execute(
        "INSERT INTO characters (novel_id, name, alias, description, personality, background) VALUES (?, ?, ?, ?, ?, ?)",
        ("n1", "林渊", "青衫客", "青云宗外门弟子", "沉稳隐忍", "寒门出身"),
    )
    await db.execute(
        "INSERT INTO world_settings (novel_id, category, name, description, rules) VALUES (?, ?, ?, ?, ?)",
        ("n1", "境界体系", "九重炼气", "炼气期分为九重", '["引气入体", "周天圆满"]'),
    )
    await db.execute(
        "INSERT INTO foreshadowings (novel_id, title, description, category, status, plant_chapter, resolve_chapter) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("n1", "断剑残纹", "剑身刻有上古秘纹", "mainline", "planted", "第1章", ""),
    )
    await db.execute(
        "INSERT INTO causality_chains (novel_id, cause, effect, description, chapter, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
        ("n1", "误闯剑冢", "得残剑认主", "引发宗门关注", "第3章", 1),
    )
    await db.execute(
        "INSERT INTO item_trajectories (novel_id, item_name, description, current_holder, current_location, status) VALUES (?, ?, ?, ?, ?, ?)",
        ("n1", "青冥残剑", "蕴含剑意", "林渊", "青云宗", "active"),
    )
    await db.execute(
        "INSERT INTO chapters VALUES (?, ?, ?, ?, ?)",
        ("c1", "n1", 1, "第一章 初入山门", 3200),
    )
    await db.commit()
    await db.close()
    return db_path


@pytest.mark.asyncio
async def test_wiki_export_renders_all_sections_and_escapes_xss():
    with tempfile.TemporaryDirectory() as td:
        db_path = await _make_wiki_db(Path(td))
        conn = await aiosqlite.connect(str(db_path))
        conn.row_factory = aiosqlite.Row
        try:
            data = await collect_novel_wiki_data(conn, "n1")
        finally:
            await conn.close()

        html_doc = render_wiki_html(data)
        assert "青云问道" in html_doc
        assert "林渊" in html_doc
        assert "九重炼气" in html_doc
        assert "断剑残纹" in html_doc
        assert "误闯剑冢" in html_doc
        assert "青冥残剑" in html_doc
        assert "第一章 初入山门" in html_doc
        # XSS 防护：原始 <script>alert(1)</script> 必须被转义
        assert "<script>alert(1)</script>" not in html_doc
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_doc
        # 含离线搜索与主题切换脚本
        assert "wiki-search" in html_doc
        assert "theme-toggle" in html_doc


@pytest.mark.asyncio
async def test_export_wiki_endpoint_returns_html_attachment(monkeypatch):
    with tempfile.TemporaryDirectory() as td:
        db_path = await _make_wiki_db(Path(td))

        async def _fake_get_db():
            conn = await aiosqlite.connect(str(db_path))
            conn.row_factory = aiosqlite.Row
            return conn

        monkeypatch.setattr(novel_api, "get_db", _fake_get_db)

        resp = await novel_api.export_novel_wiki_html("n1")
        assert resp.status_code == 200
        assert "text/html" in resp.media_type
        assert "attachment" in resp.headers.get("Content-Disposition", "")
        assert "林渊" in resp.body.decode("utf-8")

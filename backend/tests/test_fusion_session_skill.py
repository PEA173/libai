"""百书熔炉：挂载的创作 Skill 必须随会话持久化并贯穿后续复用入口。

根因回顾：此前 Skill 只在「选书→开始熔炼」的事件 detail 里夹带一次，
工作台「开始 AI 熔炼 / 原创检查」等复用入口只发 sessionId，AI 对话里拿不到 Skill。
现在把 skill_id / skill_title 落在 fusion_sessions 上，任何入口都能重新取回。
"""
from __future__ import annotations

import asyncio
import uuid

import aiosqlite

from app.services import fusion_workspace_service as svc


def _ensure_db() -> None:
    from app.core.database import init_db

    asyncio.run(init_db())


def test_session_persists_skill_and_update_is_visible():
    _ensure_db()

    async def scenario():
        session = await svc.create_session(
            name=f"T-skill-{uuid.uuid4().hex[:6]}",
            skill_id="deconstruct",
            skill_title="拆书（商业判断 · 逐章拆解）",
        )
        sid = session["id"]
        try:
            assert session["skill_id"] == "deconstruct"
            assert session["skill_title"] == "拆书（商业判断 · 逐章拆解）"

            fetched = await svc.get_session(sid)
            assert fetched["skill_id"] == "deconstruct"
            assert fetched["skill_title"] == "拆书（商业判断 · 逐章拆解）"

            listed = await svc.list_sessions(limit=100)
            hit = [s for s in listed if s["id"] == sid]
            assert hit and hit[0]["skill_id"] == "deconstruct"

            updated = await svc.update_session(sid, {"skill_id": "melt_fuse_cards", "skill_title": "熔书库熔合专家"})
            assert updated["skill_id"] == "melt_fuse_cards"
            assert updated["skill_title"] == "熔书库熔合专家"

            # 未挂载 Skill 的普通会话保持空值（不误伤）
            plain = await svc.create_session(name=f"T-noskill-{uuid.uuid4().hex[:6]}")
            try:
                assert plain["skill_id"] == ""
                assert plain["skill_title"] == ""
            finally:
                await svc.delete_session(plain["id"])
        finally:
            await svc.delete_session(sid)

    asyncio.run(scenario())


def test_old_fusion_sessions_table_self_heals_skill_columns(tmp_path):
    """旧库 fusion_sessions 缺 skill_id / skill_title 列时，连接初始化必须自动补列。"""

    async def scenario():
        db_path = tmp_path / "legacy_fusion.db"
        async with aiosqlite.connect(str(db_path)) as db:
            await db.execute(
                """CREATE TABLE fusion_sessions (
                       id TEXT PRIMARY KEY,
                       name TEXT NOT NULL DEFAULT '',
                       status TEXT NOT NULL DEFAULT 'draft',
                       current_draft TEXT DEFAULT '',
                       current_version TEXT DEFAULT '',
                       current_blueprint_id TEXT DEFAULT '',
                       created_at TEXT,
                       updated_at TEXT,
                       saved_at TEXT,
                       decisions TEXT DEFAULT '[]'
                   )"""
            )
            await db.commit()
            prev = svc._DECISIONS_COLUMN_READY
            svc._DECISIONS_COLUMN_READY = False
            try:
                await svc._ensure_decisions_column(db)
                cur = await db.execute("PRAGMA table_info(fusion_sessions)")
                cols = {row[1] for row in await cur.fetchall()}
                assert {"skill_id", "skill_title"} <= cols
            finally:
                svc._DECISIONS_COLUMN_READY = prev

    asyncio.run(scenario())

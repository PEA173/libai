"""P1-4 分层策展记忆。

长期记忆条目带来源、时间、状态（active / superseded / expired）：
同 key 新事实写入时旧条目标 superseded 而非并存召回；召回只取 active。
注入块带条目 id 与字数账本（沿用 _memory_recall_for_turn 现有账本格式），
与情节记忆、偏好记忆共用同一注入通道，不新起第五套。

群聊跨会话记忆与主记忆的关系：**明确隔离**。群聊记忆只服务群聊场景，
不读、不写本策展层；策展层只服务主对话（全局助手/编辑器/非流式）。

写入纪律：显式「记住」必写（remember）；自动提取写入须过现有 gate，
不在本模块旁路写入。写了什么用户可查、可删（list_entries / delete_entry，
HTTP 入口见 ai.py /ai/curated-memory）。
"""
from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app.core.memory_scope import normalize_scope, reassign_scope as _reassign, scope_sql

logger = logging.getLogger(__name__)


def _connect(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    if db_path is None:
        from app.core.paths import DATABASE_PATH

        db_path = DATABASE_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    ensure_tables(conn)
    return conn


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS curated_memory (
            id TEXT PRIMARY KEY,
            key TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'explicit',
            status TEXT NOT NULL DEFAULT 'active',
            created_at REAL NOT NULL,
            expires_at REAL,
            scope_key TEXT NOT NULL DEFAULT 'global'
        )
        """
    )
    # 幂等迁移：旧库加归属列，存量一律 global（只在通用对话召回，不丢弃）
    cols = {r[1] for r in conn.execute("PRAGMA table_info(curated_memory)")}
    if "scope_key" not in cols:
        conn.execute(
            "ALTER TABLE curated_memory ADD COLUMN scope_key TEXT NOT NULL DEFAULT 'global'"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_curated_key_status ON curated_memory(key, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_curated_scope ON curated_memory(scope_key, status)"
    )
    conn.commit()


def remember(
    key: str,
    content: str,
    *,
    source: str = "explicit",
    expires_at: Optional[float] = None,
    db_path: Optional[str | Path] = None,
    scope_key: str = "global",
) -> str:
    """写入一条长期事实；同 scope 同 key 的旧 active 标 superseded。返回 id。"""
    scope = normalize_scope(scope_key)
    entry_id = f"cm-{uuid.uuid4().hex[:12]}"
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE curated_memory SET status = 'superseded' "
            "WHERE key = ? AND status = 'active' AND scope_key = ?",
            (key, scope),
        )
        conn.execute(
            "INSERT INTO curated_memory (id, key, content, source, status, created_at, expires_at, scope_key) "
            "VALUES (?, ?, ?, ?, 'active', ?, ?, ?)",
            (entry_id, key, content, source, time.time(), expires_at, scope),
        )
        conn.commit()
    return entry_id


def recall_active(
    *, limit: int = 20, db_path: Optional[str | Path] = None,
    scope_key: Optional[str] = "global",
) -> list[dict[str, Any]]:
    """召回 active 且未过期条目，只看当前归属+global；scope_key=None 仅管理面。"""
    now = time.time()
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE curated_memory SET status = 'expired' "
            "WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at < ?",
            (now,),
        )
        conn.commit()
        clause, params = ("1=1", []) if scope_key is None else scope_sql(scope_key)
        rows = conn.execute(
            f"SELECT * FROM curated_memory WHERE status = 'active' AND {clause} "
            "ORDER BY created_at DESC LIMIT ?",
            (*params, max(1, min(limit, 100))),
        ).fetchall()
    return [dict(r) for r in rows]


def build_injection_block(entries: list[dict[str, Any]]) -> str:
    if not entries:
        return ""
    lines = ["[长期记忆·策展层]（仅 active；作者亲口与自动学到已标注，"
             "自动学到的与当前指令冲突时以当前指令为准）"]
    for e in entries:
        src = "作者亲口" if e.get("source") == "explicit" else "自动学到"
        lines.append(f"- ({e['id']}) [{src}] {e['key']}：{e['content']}")
    return "\n".join(lines)


def list_entries(
    *, include_inactive: bool = False, db_path: Optional[str | Path] = None,
    scope_key: Optional[str] = None,
) -> list[dict[str, Any]]:
    """管理面清单：scope_key=None 看全部（作者控制权），传归属则按可见集过滤。"""
    clause, params = ("1=1", []) if scope_key is None else scope_sql(scope_key)
    with _connect(db_path) as conn:
        if include_inactive:
            rows = conn.execute(
                f"SELECT * FROM curated_memory WHERE {clause} "
                "ORDER BY created_at DESC LIMIT 200", params,
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM curated_memory WHERE status = 'active' AND {clause} "
                "ORDER BY created_at DESC LIMIT 200", params,
            ).fetchall()
    return [dict(r) for r in rows]


def reassign_scope(
    from_scope: str, to_scope: str, *, db_path: Optional[str | Path] = None
) -> int:
    """转化继承：整批改挂归属（project->novel / fusion->project）。"""
    with _connect(db_path) as conn:
        n = _reassign(conn, "curated_memory", from_scope, to_scope)
        conn.commit()
        return n


def delete_entry(entry_id: str, *, db_path: Optional[str | Path] = None) -> bool:
    with _connect(db_path) as conn:
        cur = conn.execute("DELETE FROM curated_memory WHERE id = ?", (entry_id,))
        conn.commit()
        return cur.rowcount > 0

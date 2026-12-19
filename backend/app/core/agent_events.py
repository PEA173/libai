"""P1-2 审计贯通：统一事件流（落库表为真源）。

此前四套并存：tool_audit_log 表、session_ledger.db、sessions/events.jsonl、
agent_audit 内存环形缓冲（重启即丢），没有一条以 task/turn 为主键贯通
「请求→工具→授权→写验→结果」的事件流。本模块是统一落点：
每条事件带 task_id（P0-2）+ turn_id + session_id + type + engine + result。
旧三套定位为投影/导出；内存缓冲只作热缓存，同步镜像到这里，
不再作为任何结论的唯一依据。回落臂事件进同一流，标注 engine=fallback。
写入失败静默（审计不得反噬主流程），但不伪造成功。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
        CREATE TABLE IF NOT EXISTS agent_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL DEFAULT '',
            turn_id TEXT NOT NULL DEFAULT '',
            session_id TEXT NOT NULL DEFAULT '',
            type TEXT NOT NULL,
            engine TEXT NOT NULL DEFAULT 'dsh',
            result TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_events_task ON agent_events(task_id, id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_events_session ON agent_events(session_id, id)"
    )
    conn.commit()


def record(
    event_type: str,
    *,
    session_id: str = "",
    task_id: str = "",
    turn_id: str = "",
    engine: str = "dsh",
    result: Any = None,
    db_path: Optional[str | Path] = None,
) -> bool:
    """写一条统一事件。task_id 缺省时按 session 查当前未完成任务补齐。"""
    try:
        if not task_id and session_id:
            try:
                from app.core import agent_tasks

                snap = agent_tasks.get_snapshot(session_id, db_path=db_path)
                if not snap:
                    snap = agent_tasks.ensure_running_task(session_id, db_path=db_path)
                if snap:
                    task_id = str(snap.get("task_id") or "")
            except Exception:  # noqa: BLE001 - 补齐失败照常落事件
                pass
        payload = ""
        if result is not None:
            payload = (
                result if isinstance(result, str)
                else json.dumps(result, ensure_ascii=False, default=str)
            )[:1000]
        with _connect(db_path) as conn:
            conn.execute(
                "INSERT INTO agent_events (task_id, turn_id, session_id, type, engine, result, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_id, turn_id, session_id, event_type, engine or "dsh", payload, _now()),
            )
            conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001 - 审计失败不得反噬主流程
        logger.warning("[agent_events] 写入失败 type=%s: %s", event_type, exc)
        return False


def query(
    *,
    task_id: str = "",
    session_id: str = "",
    limit: int = 200,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """按 task_id（优先）或 session_id 拉完整事件链，时间序。"""
    if not task_id and not session_id:
        return []
    with _connect(db_path) as conn:
        if task_id:
            rows = conn.execute(
                "SELECT * FROM agent_events WHERE task_id = ? ORDER BY id ASC LIMIT ?",
                (task_id, max(1, min(limit, 1000))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_events WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                (session_id, max(1, min(limit, 1000))),
            ).fetchall()
    out = []
    for row in rows:
        try:
            result = json.loads(row["result"]) if row["result"] else None
        except (TypeError, ValueError):
            result = row["result"]
        out.append({
            "id": row["id"],
            "task_id": row["task_id"],
            "turn_id": row["turn_id"],
            "session_id": row["session_id"],
            "type": row["type"],
            "engine": row["engine"],
            "result": result,
            "created_at": row["created_at"],
        })
    return out

"""P0-5 卡片协议 + P0-3 确认耐久：卡片真源。

卡片不是模型在正文里写按钮，也不是前端解析 Markdown 猜的：结构化事件经
运行时校验后落表渲染。五种 type：choice/question/confirm/progress/result。
动作走 POST /ai/cards/{id}/actions，带幂等键去重；过期落 expired 并明示，
点击过期卡返回明确错误。confirm 卡是 P0-3 统一确认通道的呈现面，门禁裁决
本身不动（decide_write/authorize 不在本模块）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

CARD_TYPES = ("choice", "question", "confirm", "progress", "result")
CARD_STATUSES = ("pending", "resolved", "expired", "cancelled")
DEFAULT_TTL_SECONDS = 600


def _now() -> datetime:
    return datetime.now(timezone.utc)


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
        CREATE TABLE IF NOT EXISTS agent_cards (
            card_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL DEFAULT '',
            session_id TEXT NOT NULL DEFAULT '',
            type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            payload TEXT NOT NULL DEFAULT '{}',
            result TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_cards_session "
        "ON agent_cards(session_id, status, created_at)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_card_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            card_id TEXT NOT NULL,
            action_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_card_actions_idem "
        "ON agent_card_actions(card_id, idempotency_key) WHERE idempotency_key != ''"
    )
    _ensure_dedupe_key(conn)
    conn.commit()


def _dedupe_key_of(payload: Any) -> str:
    """卡幂等键：提问认 call_id，确认认 tool_call_id（同源双发只建一张）。"""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("call_id") or payload.get("tool_call_id") or "").strip()


def _ensure_dedupe_key(conn: sqlite3.Connection) -> None:
    """dedupe_key 提列 + (session_id,type,dedupe_key) 唯一索引（批2幂等真约束）。

    旧库迁移：补列、按 payload 回填；同键重复行先收敛（保留最新一张，
    其余 pending 标 cancelled）再建唯一索引，否则索引建不起来。
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_cards)").fetchall()}
    if "dedupe_key" not in cols:
        conn.execute(
            "ALTER TABLE agent_cards ADD COLUMN dedupe_key TEXT NOT NULL DEFAULT ''")
    has_index = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' "
        "AND name='idx_agent_cards_dedupe'").fetchone()
    if has_index:
        return
    rows = conn.execute(
        "SELECT card_id, session_id, type, status, payload, dedupe_key "
        "FROM agent_cards ORDER BY rowid").fetchall()
    seen: dict[tuple[str, str, str], str] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        key = str(row["dedupe_key"] or "") or _dedupe_key_of(payload)
        if not key:
            continue
        if not row["dedupe_key"]:
            conn.execute("UPDATE agent_cards SET dedupe_key = ? WHERE card_id = ?",
                         (key, row["card_id"]))
        ident = (row["session_id"], row["type"], key)
        if ident in seen:
            # 重复旧卡作废并释放键（键只留最新一张），不删行留审计
            conn.execute(
                "UPDATE agent_cards SET dedupe_key = '', "
                "status = CASE WHEN status = 'pending' THEN 'cancelled' ELSE status END, "
                "updated_at = ? WHERE card_id = ?",
                (_now().isoformat(timespec="seconds"), seen[ident]))
        seen[ident] = row["card_id"]
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_cards_dedupe "
        "ON agent_cards(session_id, type, dedupe_key) WHERE dedupe_key != ''")


def _row_to_card(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(text: str) -> Any:
        try:
            return json.loads(text) if text else None
        except (TypeError, ValueError):
            return None

    return {
        "card_id": row["card_id"],
        "task_id": row["task_id"],
        "session_id": row["session_id"],
        "type": row["type"],
        "status": row["status"],
        "payload": _loads(row["payload"]) or {},
        "result": _loads(row["result"]),
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_card(
    session_id: str,
    card_type: str,
    payload: Optional[dict[str, Any]] = None,
    *,
    task_id: str = "",
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    db_path: Optional[str | Path] = None,
) -> Optional[dict[str, Any]]:
    """运行时校验后建卡。choice 纪律钳制：选项 2 个为默认上限，超限拒绝建卡
    （调用方降级纯文本并明示），不靠提示词自觉。"""
    if card_type not in CARD_TYPES or not session_id:
        return None
    payload = payload or {}
    if card_type == "choice":
        options = payload.get("options")
        if not isinstance(options, list) or not (1 <= len(options) <= 2):
            logger.warning("[agent_cards] choice 卡选项数不合规，拒绝建卡: %s", options)
            return None
    card_id = f"card-{uuid.uuid4().hex[:16]}"
    now = _now()
    expires = now + timedelta(seconds=max(30, ttl_seconds))
    dedupe_key = _dedupe_key_of(payload)
    with _connect(db_path) as conn:
        # 卡幂等真约束：(session_id,type,dedupe_key) 唯一索引 + INSERT OR IGNORE，
        # 并发/续轮/快轨重发同 call_id 或 tool_call_id 只落一张，返回既有卡。
        conn.execute(
            "INSERT OR IGNORE INTO agent_cards (card_id, task_id, session_id, type, status, "
            "payload, dedupe_key, expires_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
            (card_id, task_id, session_id, card_type,
             json.dumps(payload, ensure_ascii=False), dedupe_key,
             expires.isoformat(timespec="seconds"),
             now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM agent_cards WHERE card_id = ?", (card_id,)).fetchone()
        if row is None and dedupe_key:
            row = conn.execute(
                "SELECT * FROM agent_cards WHERE session_id = ? AND type = ? AND dedupe_key = ?",
                (session_id, card_type, dedupe_key)).fetchone()
        return _row_to_card(row) if row is not None else None


def _expire_stale(conn: sqlite3.Connection) -> None:
    conn.execute(
        "UPDATE agent_cards SET status = 'expired', updated_at = ? "
        "WHERE status = 'pending' AND expires_at != '' AND expires_at < ?",
        (_now().isoformat(timespec="seconds"), _now().isoformat(timespec="seconds")),
    )
    conn.commit()


def list_cards(session_id: str, *, limit: int = 20,
               db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """刷新/重启恢复：按会话拉最近卡片，过期先落 expired 再返回。"""
    if not session_id:
        return []
    with _connect(db_path) as conn:
        _expire_stale(conn)
        rows = conn.execute(
            "SELECT * FROM agent_cards WHERE session_id = ? ORDER BY rowid DESC LIMIT ?",
            (session_id, max(1, min(limit, 100))),
        ).fetchall()
        return [_row_to_card(r) for r in reversed(rows)]


def act_on_card(
    card_id: str,
    action_id: str,
    *,
    idempotency_key: str = "",
    result: Optional[dict[str, Any]] = None,
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """类型化动作：幂等去重、过期明确报错、已解决不重复执行。

    返回 {ok, card?, error?, deduplicated?}。
    """
    with _connect(db_path) as conn:
        _expire_stale(conn)
        row = conn.execute("SELECT * FROM agent_cards WHERE card_id = ?", (card_id,)).fetchone()
        if row is None:
            return {"ok": False, "error": "卡片不存在"}
        if idempotency_key:
            seen = conn.execute(
                "SELECT id FROM agent_card_actions WHERE card_id = ? AND idempotency_key = ?",
                (card_id, idempotency_key),
            ).fetchone()
            if seen is not None:
                return {"ok": True, "deduplicated": True, "card": _row_to_card(row)}
        if row["status"] == "expired":
            return {"ok": False, "error": "卡片已过期", "card": _row_to_card(row)}
        if row["status"] != "pending":
            return {"ok": False, "error": f"卡片已处理（{row['status']}）", "card": _row_to_card(row)}
        now = _now().isoformat(timespec="seconds")
        merged = {"action_id": action_id, **(result or {})}
        cur = conn.execute(
            "UPDATE agent_cards SET status = 'resolved', result = ?, updated_at = ? "
            "WHERE card_id = ? AND status = 'pending'",
            (json.dumps(merged, ensure_ascii=False), now, card_id),
        )
        if cur.rowcount == 0:
            row = conn.execute("SELECT * FROM agent_cards WHERE card_id = ?", (card_id,)).fetchone()
            return {"ok": False, "error": f"卡片已处理（{row['status']}）",
                    "card": _row_to_card(row)}
        conn.execute(
            "INSERT OR IGNORE INTO agent_card_actions (card_id, action_id, idempotency_key, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (card_id, action_id, idempotency_key,
             json.dumps(merged, ensure_ascii=False)[:500], now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM agent_cards WHERE card_id = ?", (card_id,)).fetchone()
        return {"ok": True, "card": _row_to_card(row)}


def resolve_by_payload_match(
    session_id: str,
    card_type: str,
    match_key: str,
    match_value: str,
    result: dict[str, Any],
    db_path: Optional[str | Path] = None,
) -> Optional[dict[str, Any]]:
    """执行结果回写：按 payload 里的关联键（如 confirm_token 指纹/ticket_id）
    找到待处理卡并落 result。找不到返回 None，不报错（旧路径兼容）。"""
    if not session_id or not match_value:
        return None
    with _connect(db_path) as conn:
        _expire_stale(conn)
        if match_key in ("call_id", "tool_call_id"):
            rows = conn.execute(
                "SELECT * FROM agent_cards WHERE session_id = ? AND type = ? "
                "AND status = 'pending' AND dedupe_key = ?",
                (session_id, card_type, match_value)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_cards WHERE session_id = ? AND type = ? AND status = 'pending' "
                "ORDER BY created_at DESC LIMIT 20",
                (session_id, card_type),
            ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["payload"] or "{}")
            except (TypeError, ValueError):
                continue
            if str(payload.get(match_key) or "") == match_value:
                now = _now().isoformat(timespec="seconds")
                conn.execute(
                    "UPDATE agent_cards SET status = 'resolved', result = ?, updated_at = ? "
                    "WHERE card_id = ?",
                    (json.dumps(result, ensure_ascii=False), now, row["card_id"]),
                )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM agent_cards WHERE card_id = ?", (row["card_id"],)).fetchone()
                return _row_to_card(updated)
    return None


def find_card_by_payload(session_id: str, card_type: str, match_key: str,
                         match_value: str,
                         db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """按 payload 关联键找卡（任意状态）：answer 接口幂等判定用——
    卡已 resolved 说明作者答过，重复 answer 应返回已答而不是「不存在」。"""
    if not session_id or not match_value:
        return None
    with _connect(db_path) as conn:
        _expire_stale(conn)
        if match_key in ("call_id", "tool_call_id"):
            rows = conn.execute(
                "SELECT * FROM agent_cards WHERE session_id = ? AND type = ? AND dedupe_key = ?",
                (session_id, card_type, match_value)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_cards WHERE session_id = ? AND type = ?"
                " ORDER BY rowid DESC LIMIT 50", (session_id, card_type),
            ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["payload"] or "{}")
            except (TypeError, ValueError):
                continue
            if str(payload.get(match_key) or "") == match_value:
                return _row_to_card(row)
    return None


def resolve_all_pending(session_id: str, card_type: str, result: dict[str, Any],
                        db_path: Optional[str | Path] = None) -> int:
    """续轮撤回正文时同步收掉旧提问卡，避免作者看到两张同类卡。"""
    if not session_id:
        return 0
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE agent_cards SET status = 'resolved', result = ?, updated_at = ?"
            " WHERE session_id = ? AND type = ? AND status = 'pending'",
            (json.dumps(result, ensure_ascii=False),
             _now().isoformat(timespec="seconds"), session_id, card_type),
        )
        conn.commit()
        return cur.rowcount

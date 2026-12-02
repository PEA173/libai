from __future__ import annotations
import time
from typing import Dict, Any

# 用户控制开关：独立设置存储，非 Preference 状态机。
# OFF 只停止未来主动行为，不删除 Memory，不恢复 revoked，不确认 candidate。


def init_control_db():
    from .store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS preference_control (
            user_id TEXT PRIMARY KEY,
            proactive_enabled INTEGER NOT NULL DEFAULT 1,
            ask_enabled INTEGER NOT NULL DEFAULT 1,
            updated_at INTEGER NOT NULL
        )
        """)
        conn.commit()
    finally:
        conn.close()


init_control_db()


def get_control(user_id: str = "default") -> Dict[str, Any]:
    from .store import _get_conn
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT proactive_enabled, ask_enabled, updated_at FROM preference_control WHERE user_id=?", (user_id,))
        row = cur.fetchone()
        if not row:
            return {"proactive_enabled": True, "ask_enabled": True, "updated_at": None}
        return {"proactive_enabled": bool(row["proactive_enabled"]), "ask_enabled": bool(row["ask_enabled"]), "updated_at": row["updated_at"]}
    finally:
        conn.close()


def set_control(user_id: str = "default", proactive_enabled: bool | None = None, ask_enabled: bool | None = None) -> Dict[str, Any]:
    from .store import _get_conn
    now = int(time.time())
    current = get_control(user_id)
    new_pro = current["proactive_enabled"] if proactive_enabled is None else bool(proactive_enabled)
    new_ask = current["ask_enabled"] if ask_enabled is None else bool(ask_enabled)
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT INTO preference_control (user_id, proactive_enabled, ask_enabled, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(user_id) DO UPDATE SET proactive_enabled=excluded.proactive_enabled, ask_enabled=excluded.ask_enabled, updated_at=excluded.updated_at",
            (user_id, 1 if new_pro else 0, 1 if new_ask else 0, now),
        )
        conn.commit()
    finally:
        conn.close()
    return {"proactive_enabled": new_pro, "ask_enabled": new_ask, "updated_at": now}


def clear_control(user_id: str):
    from .store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM preference_control WHERE user_id=?", (user_id,))
        conn.commit()
    finally:
        conn.close()

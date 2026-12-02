from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import sqlite3
import json
import time
from pathlib import Path
from typing import Dict, Any, List, Optional

# 复用项目路径
try:
    from app.core.paths import DATA_DIR
    DB_PATH = DATA_DIR / "preference_memory.db"
except Exception:
    DB_PATH = Path(__file__).resolve().parents[3] / "data" / "preference_memory.db"

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

def _get_conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
    except Exception as exc:
        logger.debug("[PreferenceStore] Suppressed: %s", exc)
    return conn

def init_db():
    conn = _get_conn()
    try:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS preference_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            source TEXT NOT NULL,
            confidence REAL NOT NULL,
            confirmed INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at INTEGER NOT NULL,
            expires_at INTEGER,
            raw_query TEXT,
            UNIQUE(user_id, key, value)
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_user_key ON preference_memory(user_id, key)")
        # V2质量层：最后确认/使用时间（不存在则迁移，不重建表）
        cols = [r[1] for r in conn.execute("PRAGMA table_info(preference_memory)").fetchall()]
        if "last_confirmed_at" not in cols:
            conn.execute("ALTER TABLE preference_memory ADD COLUMN last_confirmed_at INTEGER")
        if "last_used_at" not in cols:
            conn.execute("ALTER TABLE preference_memory ADD COLUMN last_used_at INTEGER")
        conn.commit()
    finally:
        conn.close()

# 初始化
init_db()

def upsert_preference(user_id: str, key: str, value: str, source: str, confidence: float, confirmed: bool, expires_at: Optional[int] = None, raw_query: str = "") -> int:
    """插入或更新偏好，返回 id。 confirmed=true 才持久化为长期，否则 candidate。
    V2闭环：revoked 墓碑不可被 upsert 覆盖（防止 feedback/confirm/consolidation 绕过）。"""
    now = int(time.time())
    status = "active" if confirmed else "candidate"
    # candidate 默认 TTL 24h，若无 expires_at 则设 24h
    if not confirmed and expires_at is None:
        expires_at = now + 86400
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT id, confirmed, status FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, key, value))
        row = cur.fetchone()
        if row:
            # 撤销墓碑保护：任何 upsert 不得覆盖 revoked
            if row["status"] == "revoked":
                return row["id"]
            # 更新（确认时记录 last_confirmed_at）
            if confirmed:
                conn.execute("""
                UPDATE preference_memory SET source=?, confidence=?, confirmed=?, status=?, expires_at=?, raw_query=?, last_confirmed_at=? WHERE id=?
                """, (source, confidence, 1, status, expires_at, raw_query, now, row["id"]))
            else:
                conn.execute("""
                UPDATE preference_memory SET source=?, confidence=?, confirmed=?, status=?, expires_at=?, raw_query=? WHERE id=?
                """, (source, confidence, 0, status, expires_at, raw_query, row["id"]))
            conn.commit()
            return row["id"]
        else:
            try:
                cur = conn.execute("""
                INSERT INTO preference_memory (user_id, key, value, source, confidence, confirmed, status, created_at, expires_at, raw_query, last_confirmed_at, last_used_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (user_id, key, value, source, confidence, 1 if confirmed else 0, status, now, expires_at, raw_query, now if confirmed else None, None))
                conn.commit()
                return cur.lastrowid
            except sqlite3.IntegrityError:
                # 并发竞态：另一线程已插入 → 回退为更新路径（墓碑仍不可覆盖）
                conn.rollback()
                cur = conn.execute("SELECT id, confirmed, status FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, key, value))
                row = cur.fetchone()
                if row and dict(row)["status"] == "revoked":
                    return row["id"]
                if confirmed:
                    conn.execute("""
                    UPDATE preference_memory SET source=?, confidence=?, confirmed=?, status=?, expires_at=?, raw_query=?, last_confirmed_at=? WHERE id=?
                    """, (source, confidence, 1, status, expires_at, raw_query, now, row["id"]))
                else:
                    conn.execute("""
                    UPDATE preference_memory SET source=?, confidence=?, confirmed=?, status=?, expires_at=?, raw_query=? WHERE id=?
                    """, (source, confidence, 0, status, expires_at, raw_query, row["id"]))
                conn.commit()
                return row["id"]
    finally:
        conn.close()

def get_preferences(user_id: str, only_confirmed: bool = True, include_expired: bool = False, include_revoked: bool = False, include_rejected: bool = False) -> List[Dict[str, Any]]:
    conn = _get_conn()
    try:
        now = int(time.time())
        query = "SELECT * FROM preference_memory WHERE user_id=?"
        params = [user_id]
        if only_confirmed:
            query += " AND confirmed=1 AND status='active'"
        else:
            # 非仅已确认时，默认排除 revoked/rejected，除非显式包含
            if not include_revoked:
                query += " AND status != 'revoked'"
            if not include_rejected:
                query += " AND status != 'rejected'"
        if not include_expired:
            query += " AND (expires_at IS NULL OR expires_at > ?)"
            params.append(now)
        else:
            # 包含过期但标记状态
            pass
        cur = conn.execute(query, params)
        rows = cur.fetchall()
        result = []
        for r in rows:
            d = dict(r)
            # 过滤过期（双保险）
            if not include_expired and d["expires_at"] and d["expires_at"] <= now:
                continue
            result.append(d)
        return result
    finally:
        conn.close()

def get_active_preferences(user_id: str) -> List[Dict[str, Any]]:
    """Ranking 读取：仅 confirmed 且 active 且未过期"""
    return get_preferences(user_id, only_confirmed=True, include_expired=False)

def delete_preference(user_id: str, key: str, value: str) -> bool:
    """V2: 逻辑删除 → status=revoked，保留审计，不物理删除。
    幂等：已 revoked 重复调用仍返回 True（状态一致，无重复记账）。"""
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT status FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, key, value))
        row = cur.fetchone()
        if not row:
            return False
        prev = dict(row)["status"]
        if prev == "revoked":
            return True
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS preference_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            pkey TEXT NOT NULL,
            pvalue TEXT NOT NULL,
            from_status TEXT,
            to_status TEXT,
            action TEXT NOT NULL,
            ts INTEGER NOT NULL,
            reason TEXT
        )
        """)
        conn.execute("UPDATE preference_memory SET status='revoked' WHERE user_id=? AND key=? AND value=?", (user_id, key, value))
        conn.execute(
            "INSERT INTO preference_audit (user_id, pkey, pvalue, from_status, to_status, action, ts, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, key, value, prev, "revoked", "revoke", int(__import__('time').time()), "用户撤销"),
        )
        conn.commit()
        return True
    except Exception:
        try:
            conn.rollback()
        except Exception as exc:
            logger.debug("[PreferenceStore] Suppressed: %s", exc)
        # 回退为非原子路径（审计失败不掩盖业务结果，由 verify 检出）
        try:
            from .audit import log_event
            log_event(user_id, key, value, None, "revoked", "revoke", "用户撤销")
        except Exception as exc:
            logger.debug("[PreferenceStore] Suppressed: %s", exc)
        return True
    finally:
        conn.close()

def hard_delete_preference(user_id: str, key: str, value: str) -> bool:
    """
    受控维护：禁止删除 revoked 撤销墓碑
    若记录为 revoked，则拒绝物理删除，保留墓碑以永久阻断自动恢复
    仅允许删除 candidate/active 等非 revoked 状态
    """
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT status FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, key, value))
        row = cur.fetchone()
        if row and row["status"] == "revoked":
            # 拒绝删除墓碑，保留阻断能力
            return False
        cur = conn.execute("DELETE FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, key, value))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

def is_revoked(user_id: str, key: str, value: str) -> bool:
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT 1 FROM preference_memory WHERE user_id=? AND key=? AND value=? AND status='revoked'", (user_id, key, value))
        return cur.fetchone() is not None
    finally:
        conn.close()

def clear_user(user_id: str):
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM preference_memory WHERE user_id=?", (user_id,))
        conn.commit()
    finally:
        conn.close()

def count_preferences(user_id: str, **kwargs) -> int:
    return len(get_preferences(user_id, **kwargs))

def touch_used(user_id: str, key: str, value: str) -> bool:
    """记录使用时间（仅用于 freshness，不改变 Ranking/状态）。"""
    import time as _time
    now = int(_time.time())
    conn = _get_conn()
    try:
        cur = conn.execute(
            "UPDATE preference_memory SET last_used_at=? WHERE user_id=? AND key=? AND value=? AND status='active'",
            (now, user_id, key, value),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import time
from typing import Dict, Any, List, Optional

# 禁止确认的来源：行为信号与任务约束永不进入确认流程
_BLOCKED_SOURCES = {"behavior_signal", "explicit_constraint", "session_only", "none"}

def _reason_for(source: str, status: str) -> str:
    mapping = {
        "explicit_preference": "用户明确偏好",
        "preference_hint": "用户反馈提示",
        "feedback_candidate": "用户反馈形成的候选",
        "inferred_preference": "系统推断",
        "active_memory": "已确认长期偏好",
        "explicit_constraint": "本次任务约束",
    }
    base = mapping.get(source, source or "未知来源")
    return f"{base} / 状态={status}"

def get_candidate_display(user_id: str) -> List[Dict[str, Any]]:
    """candidate 展示：preference/source/confidence/raw_query/reason/status"""
    from .store import get_preferences
    rows = get_preferences(user_id, only_confirmed=False, include_expired=True, include_revoked=False)
    out = []
    for r in rows:
        if r["status"] not in ("candidate", "active", "rejected", "expired"):
            continue
        out.append({
            "preference": f"{r['key']}={r['value']}",
            "key": r["key"],
            "value": r["value"],
            "source": r["source"],
            "confidence": r["confidence"],
            "raw_query": r.get("raw_query", ""),
            "reason": _reason_for(r["source"], r["status"]),
            "status": r["status"],
            "confirmed": bool(r["confirmed"]),
        })
    return out

def confirm_candidate(user_id: str, key: str, value: str) -> Dict[str, Any]:
    """Confirmation：confirm 前置守卫（单事务：检查+状态+审计原子提交）。
    - 幂等：已 active 重复确认返回 ok，不重复记账
    - conflict/expired/revoked/rejected/blocked 来源禁止直接确认
    - 审计写入失败则整体回滚，不留半成功状态
    """
    from .store import _get_conn
    import time as _time
    now = int(_time.time())
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "SELECT * FROM preference_memory WHERE user_id=? AND key=? AND value=?",
            (user_id, key, value),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return {"ok": False, "action": "blocked", "reason": "candidate 不存在，禁止确认"}
        d = dict(row)
        # 幂等：已 active 直接成功，不重复记账
        if d["status"] == "active" and d["confirmed"]:
            conn.rollback()
            return {"ok": True, "action": "already_confirmed", "key": key, "value": value, "reason": _reason_for(d["source"], "active")}
        # revoked 永久禁止（墓碑表内联检查，不依赖外部连接）
        if d["status"] == "revoked":
            conn.rollback()
            return {"ok": False, "action": "revoked_blocked", "reason": "已撤销，永久禁止恢复"}
        # expired 不得直接确认
        if d["expires_at"] and d["expires_at"] <= now:
            conn.rollback()
            return {"ok": False, "action": "expired_blocked", "reason": "已过期，需重新生成 candidate 后确认"}
        if d["status"] == "expired":
            conn.rollback()
            return {"ok": False, "action": "expired_blocked", "reason": "已过期，需重新生成 candidate 后确认"}
        # rejected 不得直接确认（需重新显式表达）
        if d["status"] == "rejected":
            conn.rollback()
            return {"ok": False, "action": "rejected_blocked", "reason": "已拒绝，需重新显式表达后确认"}
        # behavior / constraint 来源禁止
        if d["source"] in _BLOCKED_SOURCES:
            conn.rollback()
            return {"ok": False, "action": "source_blocked", "reason": f"来源 {d['source']} 禁止进入确认流程"}
        # conflict 禁止直接确认（同事务内检查，防并发竞态）
        cur = conn.execute(
            "SELECT value FROM preference_memory WHERE user_id=? AND key=? AND confirmed=1 AND status='active' AND value != ?"
            " AND (expires_at IS NULL OR expires_at > ?)",
            (user_id, key, value, now),
        )
        conflict_row = cur.fetchone()
        if conflict_row:
            conn.rollback()
            return {"ok": False, "action": "conflict_blocked", "reason": f"已有偏好 {key}={conflict_row['value']} 与新值 {value} 冲突，需确认覆盖"}
        # 原子提交：状态 + 审计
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
        conn.execute(
            "UPDATE preference_memory SET source=?, confidence=?, confirmed=1, status='active', expires_at=NULL, raw_query=?, last_confirmed_at=? WHERE user_id=? AND key=? AND value=?",
            (d["source"], d["confidence"], d.get("raw_query", ""), now, user_id, key, value),
        )
        conn.execute(
            "INSERT INTO preference_audit (user_id, pkey, pvalue, from_status, to_status, action, ts, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, key, value, "candidate", "active", "confirm", now, _reason_for(d["source"], "active")),
        )
        conn.commit()
        return {"ok": True, "action": "confirmed", "key": key, "value": value, "reason": _reason_for(d["source"], "active")}
    except Exception as e:
        try:
            conn.rollback()
        except Exception as exc:
            logger.debug("[confirmation] Suppressed: %s", exc)
        return {"ok": False, "action": "error", "reason": f"确认失败已回滚: {e}"}
    finally:
        conn.close()

def reject_candidate(user_id: str, key: str, value: str) -> Dict[str, Any]:
    """reject：candidate -> rejected（幂等：已 rejected 重复返回 ok；revoked 保持墓碑）。
    单事务提交状态+审计，失败回滚。"""
    from .store import _get_conn, is_revoked
    import time as _time
    conn = _get_conn()
    try:
        cur = conn.execute(
            "SELECT * FROM preference_memory WHERE user_id=? AND key=? AND value=?",
            (user_id, key, value),
        )
        row = cur.fetchone()
        if not row:
            return {"ok": False, "action": "blocked", "reason": "candidate 不存在"}
        d = dict(row)
        if d["status"] == "revoked" or is_revoked(user_id, key, value):
            return {"ok": False, "action": "revoked_blocked", "reason": "已撤销，保持墓碑"}
        if d["status"] == "rejected":
            return {"ok": True, "action": "already_rejected", "key": key, "value": value}
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE preference_memory SET status='rejected', confirmed=0 WHERE user_id=? AND key=? AND value=?",
                (user_id, key, value),
            )
            conn.execute(
                "INSERT INTO preference_audit (user_id, pkey, pvalue, from_status, to_status, action, ts, reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, key, value, d["status"], "rejected", "reject", int(_time.time()), "用户拒绝候选"),
            )
            conn.commit()
        except Exception as e:
            try:
                conn.rollback()
            except Exception as exc:
                logger.debug("[confirmation] Suppressed: %s", exc)
            return {"ok": False, "action": "error", "reason": f"拒绝失败已回滚: {e}"}
        return {"ok": True, "action": "rejected", "key": key, "value": value}
    finally:
        conn.close()

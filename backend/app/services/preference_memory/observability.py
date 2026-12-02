from __future__ import annotations
import hashlib
import time
from typing import Dict, Any, List

# 只读观测层：仅记录/验证，不得修改 rank/final_score/order/source_label，
# 不得驱动 lifecycle 状态转移（状态机仍唯一归属 confirmation/store）。


def init_trace_db():
    from .store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS preference_trace (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_hash TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL,
            pkey TEXT NOT NULL,
            pvalue TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL,
            quality TEXT NOT NULL DEFAULT '',
            matched INTEGER NOT NULL DEFAULT 0,
            conflict INTEGER NOT NULL DEFAULT 0,
            applied INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            ts INTEGER NOT NULL
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_trace_user ON preference_trace(user_id)")
        conn.commit()
    finally:
        conn.close()


init_trace_db()


def _now() -> int:
    return int(time.time())


def _event_hash(user_id: str, key: str, value: str, scope: str) -> str:
    """同一应用事件去重：相同 user/key/value/scope 只计一次。"""
    raw = f"{user_id}|{key}|{value}|{scope}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def trace_application(user_id: str, applied: List[Dict[str, Any]], ranked_titles: List[str] | None = None) -> Dict[str, Any]:
    """记录每次实际应用 active preference：id/source/status/quality/matched/conflict。
    幂等：重复调用不重复计数。只读业务状态，仅写追踪表。"""
    from .store import _get_conn
    from .quality import quality_label
    scope = "|".join(ranked_titles or [])
    recorded = 0
    skipped = 0
    conn = _get_conn()
    try:
        for p in applied:
            h = _event_hash(user_id, p["key"], p["value"], scope)
            cur = conn.execute("SELECT 1 FROM preference_trace WHERE event_hash=?", (h,))
            if cur.fetchone():
                skipped += 1
                continue
            conn.execute(
                "INSERT INTO preference_trace (event_hash, user_id, pkey, pvalue, source, status, quality, matched, conflict, applied, reason, ts)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (h, user_id, p["key"], p["value"], p.get("source", ""), p.get("status", "active"),
                 quality_label(p), 1, 0, 1, "active+confirmed 实际应用", _now()),
            )
            recorded += 1
        conn.commit()
    finally:
        conn.close()
    return {"recorded": recorded, "skipped": skipped}


def trace_exclusion(user_id: str, key: str, value: str, source: str, reason: str) -> Dict[str, Any]:
    """candidate/inferred/expired/revoked/constraint 被排除时说明原因（幂等）。"""
    from .store import _get_conn
    h = _event_hash(user_id, key, value, f"excluded:{source}")
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT 1 FROM preference_trace WHERE event_hash=?", (h,))
        if cur.fetchone():
            return {"recorded": 0, "skipped": 1}
        conn.execute(
            "INSERT INTO preference_trace (event_hash, user_id, pkey, pvalue, source, status, quality, matched, conflict, applied, reason, ts)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (h, user_id, key, value, source, "excluded", "", 0, 0, 0, reason, _now()),
        )
        conn.commit()
        return {"recorded": 1, "skipped": 0}
    finally:
        conn.close()


def get_traces(user_id: str) -> List[Dict[str, Any]]:
    from .store import _get_conn
    conn = _get_conn()
    try:
        cur = conn.execute("SELECT user_id, pkey AS key, pvalue AS value, source, status, quality, matched, conflict, applied, reason, ts FROM preference_trace WHERE user_id=? ORDER BY ts ASC, id ASC", (user_id,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def clear_traces(user_id: str):
    from .store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM preference_trace WHERE user_id=?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def verify_attribution(user_id: str, explanation: Dict[str, Any]) -> Dict[str, Any]:
    """“因为你的长期偏好”必须回溯到真实 active preference。"""
    from .store import get_active_preferences
    txt = (explanation or {}).get("preference_evidence", "")
    if "你的长期偏好" not in txt and "已确认长期偏好" not in txt:
        return {"ok": True, "reason": "未声称长期偏好，无需回溯"}
    active = {(p["key"], p["value"]) for p in get_active_preferences(user_id)}
    if not active:
        return {"ok": False, "reason": "声称长期偏好但无真实 active 记录"}
    return {"ok": True, "active_count": len(active)}


def verify_state_consistency(user_id: str, ui_active: List[Dict[str, Any]]) -> Dict[str, Any]:
    """UI / Application / Audit 三者状态一致。"""
    from .application import get_applicable_preferences
    from .audit import get_audit_trail
    app_active = {(p["key"], p["value"]) for p in get_applicable_preferences(user_id)}
    ui_set = {(p["key"], p["value"]) for p in (ui_active or [])}
    if ui_set != app_active:
        return {"ok": False, "reason": f"UI 与 Application 不一致: {ui_set ^ app_active}"}
    for k, v in app_active:
        trail = get_audit_trail(user_id, k, v)
        if not any(e["to_status"] == "active" for e in trail):
            return {"ok": False, "reason": f"{k}={v} 无合法 confirmation 审计"}
    return {"ok": True}


def verify_no_false_applied(user_id: str, current_applied: List[Dict[str, Any]] | None = None) -> Dict[str, Any]:
    """revoked 后不得留下“已应用”假象：当前应用集必须全部仍为 active。
    历史追踪记录保留作审计，不视为假象。"""
    from .store import get_active_preferences
    if current_applied is None:
        from .application import get_applicable_preferences
        current_applied = get_applicable_preferences(user_id)
    active = {(p["key"], p["value"]) for p in get_active_preferences(user_id)}
    for p in current_applied:
        if (p["key"], p["value"]) not in active:
            return {"ok": False, "reason": f"非 active 偏好出现在当前应用集: {p['key']}={p['value']}"}
    return {"ok": True}

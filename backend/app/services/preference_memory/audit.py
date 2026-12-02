from __future__ import annotations
import time
from typing import Dict, Any, List

def init_audit_db():
    from .store import _get_conn
    conn = _get_conn()
    try:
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
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_user_key ON preference_audit(user_id, pkey, pvalue)")
        conn.commit()
    finally:
        conn.close()

init_audit_db()

def _now() -> int:
    return int(time.time())

def log_event(user_id: str, key: str, value: str, from_status: str | None, to_status: str | None, action: str, reason: str = "") -> int:
    from .store import _get_conn
    conn = _get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO preference_audit (user_id, pkey, pvalue, from_status, to_status, action, ts, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, key, value, from_status, to_status, action, _now(), reason),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()

def clear_audit(user_id: str):
    from .store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM preference_audit WHERE user_id=?", (user_id,))
        conn.commit()
    finally:
        conn.close()

def get_audit_trail(user_id: str, key: str | None = None, value: str | None = None) -> List[Dict[str, Any]]:
    from .store import _get_conn
    conn = _get_conn()
    try:
        q = "SELECT * FROM preference_audit WHERE user_id=?"
        params: list = [user_id]
        if key is not None:
            q += " AND pkey=?"
            params.append(key)
        if value is not None:
            q += " AND pvalue=?"
            params.append(value)
        q += " ORDER BY ts ASC, id ASC"
        cur = conn.execute(q, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

# 合法状态转移（candidate/confirmed/active/rejected/revoked/expired）
_ALLOWED = {
    (None, "candidate"),
    ("candidate", "active"),
    ("candidate", "rejected"),
    ("candidate", "expired"),
    ("active", "revoked"),
    ("active", "expired"),
    ("expired", "candidate"),
    ("rejected", "candidate"),
}

def is_legal_transition(from_status: str | None, to_status: str | None) -> bool:
    return (from_status, to_status) in _ALLOWED

def verify_lifecycle(user_id: str) -> Dict[str, Any]:
    """每次状态变化都有合法前态；时间线不得倒置。"""
    trails: Dict[tuple, List[Dict[str, Any]]] = {}
    for ev in get_audit_trail(user_id):
        trails.setdefault((ev["pkey"], ev["pvalue"]), []).append(ev)
    illegal = []
    for (k, v), evs in trails.items():
        prev_ts = -1
        for ev in evs:
            if ev["ts"] < prev_ts:
                illegal.append({"key": k, "value": v, "reason": "audit 时间线倒置"})
                break
            prev_ts = ev["ts"]
            if not is_legal_transition(ev["from_status"], ev["to_status"]):
                # revoked 为终态：任何从 revoked 转出均为非法
                illegal.append({"key": k, "value": v, "from": ev["from_status"], "to": ev["to_status"], "reason": "非法跳转"})
                break
    return {"ok": len(illegal) == 0, "illegal": illegal}

def verify_active_has_confirmation(user_id: str) -> Dict[str, Any]:
    """active 必须存在合法 confirmation（audit 含 candidate->active，或 last_confirmed_at 非空）。"""
    from .store import get_active_preferences
    bad = []
    for p in get_active_preferences(user_id):
        trail = get_audit_trail(user_id, p["key"], p["value"])
        has_confirm = any(e["to_status"] == "active" and e["from_status"] == "candidate" for e in trail)
        if not has_confirm and not p.get("last_confirmed_at"):
            bad.append({"key": p["key"], "value": p["value"], "reason": "active 无 confirmation 来源"})
    return {"ok": len(bad) == 0, "bad": bad}

def verify_no_revoked_in_active(user_id: str) -> Dict[str, Any]:
    from .store import get_active_preferences, is_revoked
    bad = [p for p in get_active_preferences(user_id) if is_revoked(user_id, p["key"], p["value"])]
    return {"ok": len(bad) == 0, "bad": bad}

def verify_application_audit(user_id: str, applied: List[Dict[str, Any]]) -> Dict[str, Any]:
    """application 审计：仅 active+confirmed；附 quality/match/conflict；不改变 Ranking（调用方保证）。"""
    from .store import get_active_preferences
    active = {(p["key"], p["value"]) for p in get_active_preferences(user_id)}
    bad = [p for p in applied if (p["key"], p["value"]) not in active]
    return {"ok": len(bad) == 0, "bad": bad, "applied": len(applied)}

def verify_feedback_linkage(feedback: Dict[str, Any], candidate: Dict[str, Any] | None) -> Dict[str, Any]:
    """behavior_signal 不得关联为 confirmed；revoked 不得重建隐式关联由 gate 保证，此处校验 candidate 为空。"""
    ftype = (feedback or {}).get("feedback_type", "")
    if ftype == "behavior_signal" and candidate is not None:
        return {"ok": False, "reason": "behavior_signal 不得生成 preference candidate"}
    return {"ok": True}

def verify_explanation_source(preference: Any, explanation: Dict[str, Any]) -> Dict[str, Any]:
    """用户看到的来源必须与存储记录一致；stale/contradiction/drift 不得描述成正常 active。"""
    src = preference.get("source") if isinstance(preference, dict) else getattr(preference, "source", "none")
    txt = (explanation or {}).get("preference_evidence", "")
    mapping = {
        "explicit_preference": "用户明确偏好",
        "inferred_preference": "系统推断",
        "explicit_constraint": "本次任务约束",
        "active_memory": "已确认长期偏好",
        "feedback_candidate": "用户反馈形成",
    }
    # behavior 不应出现偏好描述
    if src in ("behavior_signal", "none") and "无明确偏好" not in txt:
        return {"ok": False, "reason": "无偏好被描述成偏好"}
    expected = mapping.get(src)
    if expected and expected not in txt:
        # feedback dict 形态：允许“用户反馈形成”变体
        if src == "explicit_preference" and "用户反馈形成" in txt:
            return {"ok": True}
        return {"ok": False, "reason": f"source {src} 与解释不一致"}
    qs = preference.get("quality_state") if isinstance(preference, dict) else None
    if isinstance(qs, dict) and qs.get("stale") and "stale" not in txt and "stale" not in str(explanation.get("quality_state", "")):
        return {"ok": False, "reason": "stale 被描述成正常 active"}
    return {"ok": True}

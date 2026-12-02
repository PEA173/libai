from __future__ import annotations
from typing import Dict, Any, List, Optional
from .store import upsert_preference, is_revoked
from app.services.recommendation.preference_extractor import PreferenceResult

def gate_preference(preference: PreferenceResult, query: str, user_id: str = "default") -> Dict[str, Any]:
    """
    准入闸门：
    1. explicit_preference → candidate (confirmed=false)
    2. confirmed=true 时才持久化为长期（需外部确认）
    3. explicit_constraint → session-only，不入库
    4. inferred_preference → candidate，禁止自动长期
    5. none → 不创建
    返回 {action, stored}
    """
    source = getattr(preference, "source", "none")
    prefs = getattr(preference, "preferences", {}) or {}

    if source == "explicit_preference":
        # 进入候选，需确认才长期； revoked 永久拒绝自动恢复
        from .audit import log_event
        from .store import _get_conn
        stored = []
        for k, v in prefs.items():
            if is_revoked(user_id, k, str(v)):
                stored.append({"key": k, "value": v, "id": None, "status": "revoked_blocked", "reason": "已撤销，禁止自动恢复"})
                continue
            # 若已存在 candidate/active 则不重复记 None->candidate
            _conn = _get_conn()
            try:
                _row = _conn.execute("SELECT status FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, k, str(v))).fetchone()
                _prev = dict(_row)["status"] if _row else None
            finally:
                _conn.close()
            pid = upsert_preference(user_id, k, str(v), source, preference.confidence, confirmed=False, raw_query=query)
            if _prev is None:
                log_event(user_id, k, str(v), None, "candidate", "create_candidate", f"gate:{source}")
            stored.append({"key": k, "value": v, "id": pid, "status": "candidate"})
        # 若全部被 revoked 拦截，则视为 blocked
        if stored and all(s.get("status") == "revoked_blocked" for s in stored):
            return {"action": "revoked_blocked", "source": source, "stored": stored, "needs_confirm": False, "reason": "撤销后禁止自动恢复"}
        return {"action": "candidate", "source": source, "stored": stored, "needs_confirm": True}

    if source == "explicit_constraint":
        # session-only，不入库，永远不升级
        return {"action": "session_only", "source": source, "stored": [], "needs_confirm": False, "reason": "任务约束不持久化"}

    if source == "inferred_preference":
        # 推断仅候选，禁止自动长期； revoked 同样拦截
        from .audit import log_event
        from .store import _get_conn
        stored = []
        for k, v in prefs.items():
            if is_revoked(user_id, k, str(v)):
                stored.append({"key": k, "value": v, "id": None, "status": "revoked_blocked"})
                continue
            _conn = _get_conn()
            try:
                _row = _conn.execute("SELECT status FROM preference_memory WHERE user_id=? AND key=? AND value=?", (user_id, k, str(v))).fetchone()
                _prev = dict(_row)["status"] if _row else None
            finally:
                _conn.close()
            pid = upsert_preference(user_id, k, str(v), source, preference.confidence, confirmed=False, raw_query=query)
            if _prev is None:
                log_event(user_id, k, str(v), None, "candidate", "create_candidate", f"gate:{source}")
            stored.append({"key": k, "value": v, "id": pid, "status": "candidate"})
        if stored and all(s.get("status") == "revoked_blocked" for s in stored):
            return {"action": "revoked_blocked", "source": source, "stored": stored, "needs_confirm": False}
        return {"action": "candidate", "source": source, "stored": stored, "needs_confirm": True, "reason": "推断需确认"}

    # none
    return {"action": "none", "source": source, "stored": [], "needs_confirm": False}

def confirm_preference(user_id: str, key: str, value: str) -> Dict[str, Any]:
    """用户确认后，将 candidate 转为 confirmed 长期记忆（经 confirmation 守卫）。"""
    from .confirmation import confirm_candidate
    res = confirm_candidate(user_id, key, value)
    if res.get("ok"):
        return {"ok": True, "key": key, "value": value, "confirmed": True}
    # 兼容旧调用：返回 ok=False + reason
    return {"ok": False, "reason": res.get("reason", "blocked"), "action": res.get("action")}

def reject_preference(user_id: str, key: str, value: str) -> Dict[str, Any]:
    """拒绝候选：candidate -> rejected。"""
    from .confirmation import reject_candidate
    return reject_candidate(user_id, key, value)

def is_allowed_for_ranking(user_id: str) -> List[Dict[str, Any]]:
    """Ranking 读取：仅 confirmed"""
    from .store import get_active_preferences
    return get_active_preferences(user_id)

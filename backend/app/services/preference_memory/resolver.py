from __future__ import annotations
import time
from typing import Dict, Any, List, Optional, Tuple

def check_conflict(user_id: str, key: str, new_value: str) -> Dict[str, Any]:
    """
    新偏好与旧偏好冲突时不得静默覆盖
    返回 {conflict: bool, existing, reason}
    """
    from .store import get_preferences
    prefs = get_preferences(user_id, only_confirmed=True, include_expired=False)
    for p in prefs:
        if p["key"] == key and p["value"] != new_value:
            return {
                "conflict": True,
                "existing": p,
                "new_value": new_value,
                "reason": f"已有偏好 {key}={p['value']} 与新值 {new_value} 冲突，需确认覆盖",
            }
    return {"conflict": False}

def resolve_ttl(user_id: str) -> Dict[str, Any]:
    """清理过期：标记 expired 或删除"""
    from .store import _get_conn
    import time as _time
    now = int(_time.time())
    conn = _get_conn()
    try:
        # 将过期且未确认的 candidate 标记为 expired
        cur = conn.execute("UPDATE preference_memory SET status='expired' WHERE user_id=? AND status='candidate' AND expires_at IS NOT NULL AND expires_at <= ?", (user_id, now))
        # 已过期的 confirmed 长期记忆也标记（但保留）
        cur2 = conn.execute("UPDATE preference_memory SET status='expired' WHERE user_id=? AND status='active' AND expires_at IS NOT NULL AND expires_at <= ?", (user_id, now))
        conn.commit()
        return {"cleaned_candidate": cur.rowcount, "expired_long": cur2.rowcount}
    finally:
        conn.close()

def get_effective_preferences(user_id: str) -> List[Dict[str, Any]]:
    """获取有效偏好（已确认且未过期）"""
    from .store import get_active_preferences
    # 先清理过期
    resolve_ttl(user_id)
    return get_active_preferences(user_id)

def is_expired(preference: Dict[str, Any]) -> bool:
    expires_at = preference.get("expires_at")
    if not expires_at:
        return False
    return int(expires_at) <= int(time.time())

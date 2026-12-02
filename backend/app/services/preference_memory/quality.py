from __future__ import annotations
import time
from typing import Dict, Any, List

# 默认 stale 阈值：30 天；测试可传入小阈值
STALE_AFTER_SEC = 30 * 86400
# 连续负反馈阈值
CONTRADICTION_NEGATIVE_THRESHOLD = 3

def _now() -> int:
    return int(time.time())

def is_stale(preference: Dict[str, Any], now: int | None = None, threshold_sec: int = STALE_AFTER_SEC) -> bool:
    """长期未使用/未确认 -> stale。仅标记，不删除，不改 Ranking。"""
    if preference.get("status") != "active":
        return False
    now = now if now is not None else _now()
    last = preference.get("last_used_at") or preference.get("last_confirmed_at") or preference.get("created_at")
    if not last:
        return False
    try:
        return (now - int(last)) > threshold_sec
    except Exception:
        return False

def check_drift(user_id: str, key: str, new_value: str) -> Dict[str, Any]:
    """新显式偏好与旧 active 冲突 -> drift，需确认后替换，不静默覆盖。"""
    from .resolver import check_conflict
    res = check_conflict(user_id, key, new_value)
    if res.get("conflict"):
        return {"drift": True, "existing": res.get("existing"), "new_value": new_value, "reason": f"drift：{res.get('reason')}"}
    return {"drift": False}

def check_contradiction(negative_count: int, threshold: int = CONTRADICTION_NEGATIVE_THRESHOLD) -> Dict[str, Any]:
    """连续负反馈达到阈值 -> contradiction，需确认，不自动 revoke。"""
    if negative_count >= threshold:
        return {"contradiction": True, "count": negative_count, "reason": f"连续 {negative_count} 次负反馈，需用户确认是否撤销"}
    return {"contradiction": False, "count": negative_count}

def get_quality_state(preference: Dict[str, Any], negative_count: int = 0, now: int | None = None, threshold_sec: int = STALE_AFTER_SEC) -> Dict[str, Any]:
    """返回偏好质量状态，供 Explanation 透明显示。"""
    state: Dict[str, Any] = {"fresh": True, "stale": False, "contradiction": False}
    if is_stale(preference, now=now, threshold_sec=threshold_sec):
        state["fresh"] = False
        state["stale"] = True
    c = check_contradiction(negative_count)
    if c.get("contradiction"):
        state["contradiction"] = True
        state["contradiction_reason"] = c.get("reason")
    return state

def quality_label(preference: Dict[str, Any], negative_count: int = 0, now: int | None = None, threshold_sec: int = STALE_AFTER_SEC) -> str:
    """Explanation 用标签：fresh / stale / contradiction。stale 不得说成当前偏好。"""
    st = get_quality_state(preference, negative_count=negative_count, now=now, threshold_sec=threshold_sec)
    parts = []
    if st.get("stale"):
        parts.append("stale（长期未使用，仅供参考）")
    else:
        parts.append("fresh（当前有效）")
    if st.get("contradiction"):
        parts.append("contradiction（存在连续负反馈，需确认）")
    return "；".join(parts)

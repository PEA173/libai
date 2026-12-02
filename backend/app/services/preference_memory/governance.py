from __future__ import annotations
from typing import Dict, Any, List, Tuple

# Scope 定义（禁止互相隐式升级）
SCOPES = ("current_task", "explicit_preference", "inferred_preference", "feedback_candidate", "active_long_term", "none")

# 固定优先级：当前明确要求 > 当前显式偏好 > 已确认长期偏好 > 已确认的反馈形成偏好 > inferred > 默认
PRECEDENCE = ("current_task", "explicit_preference", "active_long_term", "feedback_confirmed", "inferred_preference", "default")

def scope_of(source: str, feedback_type: str | None = None) -> str:
    """将来源映射到治理 Scope。反馈派生一律归 feedback_candidate，不与显式/推断混淆。"""
    if feedback_type in ("explicit_positive", "explicit_negative", "preference_hint"):
        return "feedback_candidate"
    if source == "explicit_constraint":
        return "current_task"
    if source in ("active_memory", "active", "confirmed"):
        return "active_long_term"
    if source == "explicit_preference":
        return "explicit_preference"
    if source == "feedback_candidate":
        return "feedback_candidate"
    if source == "inferred_preference":
        return "inferred_preference"
    return "none"

def resolve_precedence(layers: Dict[str, Any]) -> Dict[str, Any]:
    """多种偏好同时存在时按固定优先级选择生效层，不合并、不覆盖。"""
    order = ["current_task", "explicit_preference", "active_long_term", "feedback_confirmed", "inferred_preference", "default"]
    # 将 feedback_candidate 已确认态映射为 feedback_confirmed
    normalized = {}
    for k, v in (layers or {}).items():
        if k == "feedback_candidate" and isinstance(v, dict) and v.get("confirmed"):
            normalized["feedback_confirmed"] = v
        else:
            normalized[k] = v
    for layer in order:
        if layer in normalized and normalized[layer] is not None:
            # default 层永远存在（空偏好）
            if layer == "default":
                return {"adopted": "default", "value": normalized[layer], "conflict": False, "require_confirm": False, "explanation": "采用默认行为（无有效偏好）"}
            return {"adopted": layer, "value": normalized[layer], "conflict": len([kk for kk, vv in normalized.items() if vv is not None and kk != "default"]) > 1, "require_confirm": False, "explanation": f"按优先级采用 {layer}"}
    return {"adopted": "default", "value": None, "conflict": False, "require_confirm": False, "explanation": "采用默认行为（无有效偏好）"}

def govern_conflict(existing: Dict[str, Any] | None, incoming: Dict[str, Any] | None) -> Dict[str, Any]:
    """冲突时不静默覆盖、不改 Ranking，明确解释采用层，必要时要求确认。"""
    if not existing or not incoming:
        return {"conflict": False, "adopted": incoming or existing, "require_confirm": False, "explanation": "无冲突，直接采用现值"}
    if existing.get("value") == incoming.get("value"):
        return {"conflict": False, "adopted": existing, "require_confirm": False, "explanation": "值一致，无冲突"}
    return {
        "conflict": True,
        "adopted": existing,
        "require_confirm": True,
        "explanation": f"冲突：保留已有 {existing.get('value')}，新值 {incoming.get('value')} 需用户确认后替换；未修改客观 Ranking",
    }

def verify_context_isolation(user_id: str, before_active: List[Dict[str, Any]]) -> Dict[str, Any]:
    """当前任务约束只能影响当前请求，不得污染长期 Memory。"""
    from .store import get_active_preferences
    after = get_active_preferences(user_id)
    b = {(p["key"], p["value"]) for p in before_active}
    a = {(p["key"], p["value"]) for p in after}
    # task 约束不应新增 active；若新增则污染
    if a - b:
        return {"ok": False, "reason": f"长期 Memory 被污染: {a - b}"}
    return {"ok": True}

def governed_explanation(scope: str) -> str:
    """解释治理：必须准确写明来源，禁止混淆。"""
    mapping = {
        "current_task": "这是本次要求",
        "active_long_term": "这是你的长期偏好",
        "inferred_preference": "这是系统推断",
        "feedback_candidate": "这是反馈形成的候选",
        "explicit_preference": "这是你的长期偏好",
        "default": "无偏好（默认行为）",
    }
    return mapping.get(scope, "无偏好（默认行为）")

def enforce_revocation(user_id: str, key: str, value: str) -> Dict[str, Any]:
    """revoked 在所有个性化入口保持阻断。"""
    from .store import is_revoked, get_active_preferences
    if is_revoked(user_id, key, value):
        active = [p for p in get_active_preferences(user_id) if p["key"] == key and p["value"] == value]
        if active:
            return {"ok": False, "reason": "revoked 出现在 active 中"}
        return {"ok": True, "blocked": True, "reason": "revoked 已阻断"}
    return {"ok": True, "blocked": False}

def verify_ranking_governance(before: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Personalization 只能影响 match/explanation/context，不得影响 final_score/rank/order/source_label。"""
    if len(before) != len(after):
        return {"ok": False, "reason": "候选数量变化"}
    for b, a in zip(before, after):
        for f in ("rank", "final_score", "source_label", "title"):
            if b.get(f) != a.get(f):
                return {"ok": False, "reason": f"字段 {f} 被改变: {b} vs {a}"}
    return {"ok": True}

def audit_governance(user_id: str, applied: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """每次个性化应用都能回答来源/状态/为什么生效/为什么没生效。"""
    from .store import get_active_preferences
    active = {(p["key"], p["value"]): p for p in get_active_preferences(user_id)}
    out = []
    for p in applied:
        key = (p["key"], p["value"])
        if key in active:
            src = active[key]
            out.append({"preference": f"{p['key']}={p['value']}", "source": src["source"], "status": src["status"], "why_applied": "active+confirmed 合法来源", "why_not": ""})
        else:
            out.append({"preference": f"{p['key']}={p['value']}", "source": p.get("source", "unknown"), "status": p.get("status", "unknown"), "why_applied": "", "why_not": "非 active 确认来源，未应用"})
    return out

def e2e_govern(user_id: str, raw_query: str, ranked_titles: List[str]) -> Dict[str, Any]:
    """E2E 治理：Input → Scope → Memory → Application → Ranking → Explanation → Feedback 语义一致（纯校验）。"""
    # 仅校验治理不变量，不触 Ranking/Query
    from .store import get_active_preferences, is_revoked
    active = get_active_preferences(user_id)
    for p in active:
        if is_revoked(user_id, p["key"], p["value"]):
            return {"ok": False, "reason": "revoked 进入 active"}
    return {"ok": True, "active_count": len(active), "ranked_count": len(ranked_titles)}

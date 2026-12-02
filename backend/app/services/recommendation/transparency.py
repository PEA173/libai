from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from typing import Dict, Any, List

# 透明解释层：只读真实决策与状态，解释“为什么做/为什么没做”。
# 不改变决策、不写业务状态、不新增状态机、不改 Ranking。


def _safe_quality(pref: Dict[str, Any]) -> str:
    try:
        from app.services.preference_memory.quality import quality_label
        return quality_label(pref)
    except Exception:
        return "fresh（当前有效）"


def explain_applied(user_id: str, query: str, persona: str = "neutral", decision: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
    """已应用项：哪条长期偏好 / 当前状态 / quality / 为什么匹配。"""
    if decision is None:
        from .proactive import decide_proactive
        decision = decide_proactive(user_id=user_id, query=query, request_id=None, persona=persona, record_cooldown=False)
    out = []
    for a in decision.get("auto_applied", []):
        out.append({
            "preference": f"{a['key']}={a['value']}",
            "key": a["key"],
            "value": a["value"],
            "status": "active",
            "quality": "fresh（当前有效）",
            "why_matched": f"当前请求明确匹配该长期偏好；{a.get('message', '')}",
        })
    return out


def explain_not_applied(user_id: str, query: str = "") -> List[Dict[str, Any]]:
    """未应用项及明确原因：candidate / inferred / stale / expired / revoked / conflict / 不匹配。"""
    from app.services.preference_memory.confirmation import get_candidate_display
    from app.services.preference_memory.store import get_preferences
    from app.services.preference_memory.quality import is_stale
    from app.services.preference_memory.resolver import check_conflict
    out: List[Dict[str, Any]] = []
    try:
        candidates = [c for c in get_candidate_display(user_id) if c["status"] == "candidate"]
    except Exception:
        candidates = []
    for c in candidates:
        if c.get("source") == "inferred_preference":
            reason = "系统推断尚未确认，需你确认后才可应用"
        else:
            reason = "待确认候选尚未确认，需你确认后才可应用"
        try:
            if check_conflict(user_id, c["key"], c["value"]).get("conflict"):
                reason = "与已确认偏好冲突，需你确认后替换"
        except Exception as exc:
            logger.debug("[transparency] Suppressed: %s", exc)
        out.append({"preference": f"{c['key']}={c['value']}", "status": "candidate",
                    "source": c.get("source", ""), "reason": reason})
    try:
        actives = get_preferences(user_id, only_confirmed=True, include_expired=False)
    except Exception:
        actives = []
    for p in actives:
        try:
            stale = is_stale(p)
        except Exception:
            stale = False
        if stale:
            out.append({"preference": f"{p['key']}={p['value']}", "status": "active",
                        "source": p.get("source", ""), "reason": "长期未使用，已标记 stale，仅供参考，未作为确定偏好使用"})
    try:
        expired = [p for p in get_preferences(user_id, only_confirmed=False, include_expired=True) if p.get("status") == "expired"]
    except Exception:
        expired = []
    for p in expired:
        out.append({"preference": f"{p['key']}={p['value']}", "status": "expired",
                    "source": p.get("source", ""), "reason": "已过期，需重新生成候选并确认后才可应用"})
    try:
        revoked = get_preferences(user_id, only_confirmed=False, include_expired=True, include_revoked=True)
        revoked = [p for p in revoked if p.get("status") == "revoked"]
    except Exception:
        revoked = []
    for p in revoked:
        out.append({"preference": f"{p['key']}={p['value']}", "status": "revoked",
                    "source": p.get("source", ""), "reason": "已撤销，永久阻断，不再应用"})
    if query:
        q_lower = query.lower()
        matched_any = False
        try:
            for p in actives:
                if p.get("value") and str(p["value"]).lower() in q_lower:
                    matched_any = True
                    break
        except Exception:
            matched_any = True
        if not matched_any and actives:
            out.append({"preference": "（当前请求）", "status": "no_match",
                        "source": "", "reason": "与当前任务不匹配，未强行套用偏好"})
    return out


def explain_ask(decision: Dict[str, Any] | None) -> Dict[str, Any] | None:
    """主动询问说明：反馈候选 / 冲突解决 / 持续推断 + 置信度；永不写“已记住”。"""
    ask = (decision or {}).get("ask")
    if not ask:
        return None
    kind_text = {"conflict": "冲突解决", "candidate": "反馈候选", "inferred": "持续推断"}.get(ask.get("kind", ""), "待确认")
    return {"kind": ask.get("kind"), "key": ask.get("key"), "value": ask.get("value"),
            "message": ask.get("message", ""), "category": kind_text,
            "actions": ask.get("actions", ["confirm", "reject"]), "require_confirm": True,
            "note": "待你确认或拒绝；确认前不会被记住"}


def explain_not_asked(decision: Dict[str, Any] | None) -> List[Dict[str, Any]]:
    """未询问说明：低置信 / 行为不足 / 开关关闭 / 冷却抑制（不暴露内部实现细节）。"""
    out = []
    for s in (decision or {}).get("suppressed", []):
        reason = s.get("reason", "")
        if "低置信" in reason or "单次" in reason:
            text = "置信度不足，暂不打扰"
        elif "关闭" in reason:
            text = "你已关闭主动询问"
        elif "冷却" in reason or "去重" in reason:
            text = "近期已提示过，暂不重复打扰"
        else:
            text = "暂不符合询问条件"
        out.append({"preference": f"{s.get('key')}={s.get('value')}", "reason": text})
    return out


def build_transparency(user_id: str = "default", query: str = "", persona: str = "neutral") -> Dict[str, Any]:
    """完整透明载荷：应用 / 未应用 / 询问 / 未询问 / 任务偏好区分 / 控制状态。"""
    from .proactive import decide_proactive
    from app.services.preference_memory.control import get_control
    decision = decide_proactive(user_id=user_id, query=query, request_id=None, persona=persona, record_cooldown=False)
    try:
        control = get_control(user_id)
    except Exception:
        control = {"proactive_enabled": True, "ask_enabled": True, "updated_at": None}
    applied = explain_applied(user_id, query, persona, decision)
    return {
        "applied": applied,
        "not_applied": explain_not_applied(user_id, query),
        "ask": explain_ask(decision),
        "not_asked": explain_not_asked(decision),
        "understanding": decision.get("understanding", []),
        "control": control,
        "control_note": "主动个性化已关闭：不自动应用、不主动询问，已有记忆保留" if not control.get("proactive_enabled", True) else "",
    }

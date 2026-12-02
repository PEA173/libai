from __future__ import annotations
import threading
import time
from typing import Dict, Any, List, Optional

# 产品主动层：只决策“何时使用/何时询问/如何解释”，只读业务状态。
# 不新增状态机、不改 Ranking、不写 Memory（询问 cooldown 为进程内安全节流，非业务状态）。

ASK_COOLDOWN_SEC = 300
REQUEST_TTL_SEC = 3600
HIGH_CONFIDENCE_ASK = 0.85

_lock = threading.Lock()
_asked_at: Dict[tuple, float] = {}
_seen_requests: Dict[str, tuple] = {}  # request_id -> (ts, frozenset(action keys))


def clear_proactive_state():
    with _lock:
        _asked_at.clear()
        _seen_requests.clear()


def _prune(now: float):
    for k in [k for k, ts in _asked_at.items() if now - ts > ASK_COOLDOWN_SEC]:
        _asked_at.pop(k, None)
    for r in [r for r, (ts, _) in _seen_requests.items() if now - ts > REQUEST_TTL_SEC]:
        _seen_requests.pop(r, None)


_PHRASES = {
    "neutral": {
        "auto_applied": "已自动应用你的长期偏好",
        "ask_conflict": "新偏好与已确认偏好冲突，需你确认后替换",
        "ask_candidate": "发现待确认偏好，请确认或拒绝",
        "ask_inferred": "系统推断尚未确认，请确认或拒绝",
        "no_match": "无匹配的长期偏好，未强行套用",
    },
    "gentle": {
        "auto_applied": "已为你贴心应用长期偏好",
        "ask_conflict": "检测到偏好不一致，请你确认后再替换，好吗",
        "ask_candidate": "这里有个待确认偏好，方便时请确认或拒绝",
        "ask_inferred": "系统有个初步推断，请你确认或拒绝",
        "no_match": "没有找到匹配的长期偏好，这次就不套用啦",
    },
    "concise": {
        "auto_applied": "已应用长期偏好",
        "ask_conflict": "偏好冲突，需确认",
        "ask_candidate": "待确认偏好",
        "ask_inferred": "推断待确认",
        "no_match": "无匹配偏好",
    },
}


def _phrase(persona: str, key: str) -> str:
    table = _PHRASES.get(persona) or _PHRASES["neutral"]
    return table.get(key, _PHRASES["neutral"][key])


def _scope_label(scope: str) -> str:
    try:
        from app.services.preference_memory.governance import governed_explanation
        return governed_explanation(scope)
    except Exception:
        return scope


def decide_proactive(
    user_id: str = "default",
    query: str = "",
    request_id: str | None = None,
    persona: str = "neutral",
    record_cooldown: bool = True,
) -> Dict[str, Any]:
    """产品主动决策（只读）。返回 auto_applied / ask / understanding / suppressed。"""
    from app.services.preference_memory.application import get_applicable_preferences
    from app.services.preference_memory.quality import is_stale
    from app.services.preference_memory.store import is_revoked
    from app.services.preference_memory.resolver import check_conflict

    now = time.time()
    with _lock:
        _prune(now)
        seen_keys: set = set()
        if request_id:
            prev = _seen_requests.get(request_id)
            if prev:
                seen_keys = set(prev[1])

    def _mark_seen(action_key: str):
        if request_id:
            with _lock:
                _, keys = _seen_requests.get(request_id, (now, frozenset()))
                _seen_requests[request_id] = (now, frozenset(set(keys) | {action_key}))

    auto_applied: List[Dict[str, Any]] = []
    understanding: List[Dict[str, Any]] = []
    suppressed: List[Dict[str, Any]] = []
    ask: Dict[str, Any] | None = None

    # —— 用户控制开关（只读检查；OFF 直接返回，不写任何冷却/去重状态）——
    try:
        from app.services.preference_memory.control import get_control
        _ctrl = get_control(user_id)
    except Exception:
        _ctrl = {"proactive_enabled": True, "ask_enabled": True}
    _ask_enabled = bool(_ctrl.get("ask_enabled", True))
    if not _ctrl.get("proactive_enabled", True):
        return {"auto_applied": [], "ask": None, "understanding": [], "suppressed": [{"key": "*", "value": "*", "reason": "用户已关闭主动个性化"}], "persona": persona, "control": _ctrl}

    # —— 任务约束识别（只读，不写入 Memory）——
    task_scope = None
    try:
        from app.services.input_gate import understand as _understand
        from app.services.recommendation.preference_extractor import extract_preference as _extract
        _gate = _understand(query or "")
        _pref = _extract(_gate, _gate.normalized_text)
        if _pref.source == "explicit_constraint":
            task_scope = _pref
            understanding.append({"scope": "current_task", "label": _scope_label("current_task"), "text": f"我理解你这次要找：{query.strip()[:40]}"})
    except Exception:
        task_scope = None

    # —— 自动应用：当前请求明确匹配 active（stale 只提示不应用）——
    try:
        active = get_applicable_preferences(user_id)
    except Exception:
        active = []
    q_lower = (query or "").lower()
    for p in active:
        if is_revoked(user_id, p["key"], p["value"]):
            suppressed.append({"key": p["key"], "value": p["value"], "reason": "revoked 永久阻断"})
            continue
        action_key = f"apply:{p['key']}={p['value']}"
        if action_key in seen_keys:
            suppressed.append({"key": p["key"], "value": p["value"], "reason": "同一次请求已触发，去重"})
            continue
        if not p["value"] or str(p["value"]).lower() not in q_lower:
            continue
        if is_stale(p):
            understanding.append({"scope": "active_long_term", "label": _scope_label("active_long_term"), "text": f"长期偏好 {p['key']}={p['value']} 已长期未使用，仅供参考，未作为确定偏好使用"})
            _mark_seen(action_key)
            continue
        auto_applied.append({"key": p["key"], "value": p["value"], "source": p["source"], "message": _phrase(persona, "auto_applied")})
        understanding.append({"scope": "active_long_term", "label": _scope_label("active_long_term"), "text": f"这是你的已确认长期偏好：{p['key']}={p['value']}"})
        _mark_seen(action_key)
    if query and not auto_applied and task_scope is None:
        understanding.append({"scope": "none", "label": "无偏好", "text": _phrase(persona, "no_match")})

    # —— 主动询问：冲突 > 高置信候选 > 持续推断；低置信/行为/约束永不询问 ——
    try:
        from app.services.preference_memory.confirmation import get_candidate_display
        candidates = [c for c in get_candidate_display(user_id) if c["status"] == "candidate"]
    except Exception:
        candidates = []
    for c in candidates:
        if is_revoked(user_id, c["key"], c["value"]):
            continue
        ask_key = f"ask:{c['key']}={c['value']}"
        if ask_key in seen_keys:
            suppressed.append({"key": c["key"], "value": c["value"], "reason": "同一次请求已询问，去重"})
            continue
        with _lock:
            last = _asked_at.get((user_id, c["key"], c["value"]), 0)
            in_cooldown = (now - last) < ASK_COOLDOWN_SEC
        # 冲突优先
        try:
            conflict = check_conflict(user_id, c["key"], c["value"])
        except Exception:
            conflict = {}
        kind = None
        if conflict.get("conflict"):
            kind = "conflict"
        elif (c.get("confidence") or 0) >= HIGH_CONFIDENCE_ASK:
            kind = "candidate"
        elif c.get("source") == "inferred_preference":
            kind = "inferred"
        else:
            suppressed.append({"key": c["key"], "value": c["value"], "reason": "单次低置信推断，不主动询问"})
            continue
        if in_cooldown:
            suppressed.append({"key": c["key"], "value": c["value"], "reason": "会话冷却期内，抑制重复询问"})
            continue
        if ask is None:
            msg_key = {"conflict": "ask_conflict", "candidate": "ask_candidate", "inferred": "ask_inferred"}[kind]
            ask = {"kind": kind, "key": c["key"], "value": c["value"], "message": _phrase(persona, msg_key),
                   "actions": ["confirm", "reject"], "require_confirm": True}
            understanding.append({"scope": "feedback_candidate" if kind != "inferred" else "inferred_preference",
                                  "label": _scope_label("feedback_candidate" if kind != "inferred" else "inferred_preference"),
                                  "text": f"这是待确认候选：{c['key']}={c['value']}" if kind != "inferred" else f"这是系统推断：{c['key']}={c['value']}"})
            if record_cooldown and _ask_enabled:
                with _lock:
                    _asked_at[(user_id, c["key"], c["value"])] = now
            _mark_seen(ask_key)
        else:
            suppressed.append({"key": c["key"], "value": c["value"], "reason": "单次只询问一项，其余抑制"})

    if not _ask_enabled and ask is not None:
        suppressed.append({"key": ask["key"], "value": ask["value"], "reason": "用户已关闭主动询问（候选保留，可手动确认）"})
        ask = None
    return {"auto_applied": auto_applied, "ask": ask, "understanding": understanding, "suppressed": suppressed, "persona": persona, "control": _ctrl}


def pending_asks(user_id: str = "default", persona: str = "neutral") -> Dict[str, Any]:
    """无 query 时的待办询问（供 Drawer 展示），只读，不写冷却（展示轮询保持稳定）。"""
    return decide_proactive(user_id=user_id, query="", request_id=None, persona=persona, record_cooldown=False)

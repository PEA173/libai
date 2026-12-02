from __future__ import annotations
from typing import List, Dict, Any, Tuple
from collections import defaultdict

def merge_similar_feedback(feedbacks: List[Dict[str, Any]]) -> Dict[tuple, List[Dict[str, Any]]]:
    """
    按 key/value 聚合同类反馈
    - 排除 behavior_signal
    - 排除 explicit_constraint / session_only (通过 feedback_type 或 source)
    - 同一 feedback 不得重复计数（按 user_id+candidate_id+action+key+value 去重）
    返回 { (key,value): [feedbacks] }
    """
    grouped: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)
    seen: set = set()
    for fb in feedbacks:
        ftype = fb.get("feedback_type") or fb.get("type", "")
        # 排除 behavior_signal
        if ftype == "behavior_signal":
            continue
        # 排除 explicit_constraint / session_only
        source = fb.get("source", "")
        if source == "explicit_constraint" or fb.get("action") == "session_only":
            continue
        # 去重：同一条反馈重复提交
        dedup_key = (fb.get("user_id"), fb.get("candidate_id"), fb.get("action"), fb.get("key"), fb.get("value"))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        k = fb.get("key")
        v = fb.get("value")
        if not k or not v:
            continue
        grouped[(k, v)].append(fb)
    return dict(grouped)

def accumulate_confidence(candidate: Dict[str, Any], feedbacks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    仅对同向独立 feedback 累积
    - confidence 上限 0.95
    - 永远保持 candidate (confirmed=false)
    - 不得自动 confirmed / active
    """
    base = candidate.get("confidence", 0.75)
    # 每多一条独立 feedback +0.05
    extra = max(0, len(feedbacks) - 1) * 0.05
    new_conf = min(0.95, base + extra)
    # 保持 candidate
    result = dict(candidate)
    result["confidence"] = round(new_conf, 3)
    result["confirmed"] = False
    result["status"] = "candidate"
    return result

def detect_feedback_conflict(candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    正/负相反 → conflict=true
    检查 candidates 中是否存在同一 key 下既有 positive 又有 negative
    """
    # 按 key 分组
    by_key: Dict[str, List[str]] = defaultdict(list)
    for c in candidates:
        # candidate 需有 feedback_type
        ftype = c.get("feedback_type", "")
        key = c.get("key", "")
        by_key[key].append(ftype)
    for key, types in by_key.items():
        has_pos = any(t in ["explicit_positive", "preference_hint"] and "多推" in str(c.get("value","")) or t == "explicit_positive" for t, c in zip(types, [c for c in candidates if c.get("key")==key]))
        # 简化：检查是否有 explicit_positive 和 explicit_negative 共存
        has_positive = any(t == "explicit_positive" for t in types)
        has_negative = any(t == "explicit_negative" for t in types)
        # 也检查 preference_hint 的多推/少推
        for c in candidates:
            if c.get("key") == key:
                ft = c.get("feedback_type", "")
                if ft == "preference_hint":
                    # 通过 value 或 action 判断
                    if "少推" in str(c.get("value","")) or "少推" in str(c.get("action","")):
                        has_negative = True
                    if "多推" in str(c.get("value","")) or "多推" in str(c.get("action","")):
                        has_positive = True
        if has_positive and has_negative:
            return {"conflict": True, "key": key, "reason": f"同一偏好 {key} 存在正负相反反馈，需确认"}
    return {"conflict": False}

def build_candidate_preference(merged: Dict[tuple, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """
    输出 candidate，confirmed=false，复用现有 PreferenceResult 语义
    """
    result = []
    for (k, v), fbs in merged.items():
        # 取首条作为模板
        first = fbs[0]
        candidate = {
            "key": k,
            "value": v,
            "source": first.get("source", "explicit_preference"),
            "feedback_type": first.get("feedback_type", "explicit_positive"),
            "confidence": first.get("confidence", 0.75),
            "confirmed": False,
            "status": "candidate",
            "feedbacks": fbs,
        }
        # 累积置信度
        candidate = accumulate_confidence(candidate, fbs)
        result.append(candidate)
    return result

def require_confirmation(candidate: Dict[str, Any]) -> bool:
    """始终 true，最终升级必须走既有 confirm_preference()"""
    return True

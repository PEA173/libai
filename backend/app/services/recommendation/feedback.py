from __future__ import annotations
from typing import Dict, Any, Optional

# 反馈类型（独立于 PreferenceResult.source，避免污染）
FEEDBACK_TYPES = {"explicit_positive", "explicit_negative", "preference_hint", "behavior_signal"}

def classify_feedback(action: str) -> str:
    """
    将用户反馈动作分类为四类
    - 喜欢 / like → explicit_positive
    - 不喜欢 / dislike → explicit_negative
    - 以后多推 / 以后少推 / 多推 / 少推 → preference_hint
    - click / view / 浏览 / 点击 → behavior_signal
    """
    a = (action or "").strip().lower()
    # 显式正向
    if a in ["喜欢", "喜欢这本", "like", "thumbs_up", "up"]:
        return "explicit_positive"
    if a in ["不喜欢", "不喜欢这本", "dislike", "thumbs_down", "down"]:
        return "explicit_negative"
    # 偏好提示
    if any(k in a for k in ["以后多推", "多推", "多推荐", "以后少推", "少推", "少推荐"]):
        return "preference_hint"
    # 行为信号
    if a in ["click", "view", "浏览", "点击", "停留"]:
        return "behavior_signal"
    # 默认按关键词
    if "喜欢" in a:
        return "explicit_positive"
    if "不喜欢" in a:
        return "explicit_negative"
    if "多推" in a or "少推" in a:
        return "preference_hint"
    return "behavior_signal"

def feedback_to_preference_candidate(feedback: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    将反馈转为偏好候选（仅 candidate，confirmed=false）
    - explicit_positive / explicit_negative → candidate
    - preference_hint → candidate
    - behavior_signal → none
    返回 None 表示不生成候选
    """
    ftype = feedback.get("feedback_type") or classify_feedback(feedback.get("action", ""))
    if ftype == "behavior_signal":
        return None
    # 仅生成 candidate，需显式偏好或提示
    if ftype in ["explicit_positive", "explicit_negative", "preference_hint"]:
        # 提取偏好内容：从 feedback 的 category/platform/status 等
        # 要求 feedback 含 key/value
        key = feedback.get("key")
        value = feedback.get("value")
        if not key or not value:
            # 尝试从 candidate_id 解析
            return None
        return {
            "key": key,
            "value": value,
            "source": "explicit_preference" if ftype in ["explicit_positive", "explicit_negative"] else "inferred_preference",
            "feedback_type": ftype,
            "confirmed": False,
        }
    return None

def is_allowed_to_persist(candidate: Optional[Dict[str, Any]]) -> bool:
    """
    是否允许进入候选持久化流程（candidate 状态）
    - 仅 explicit_* / preference_hint 的 candidate 允许
    - 不得直接 active
    - revoked 需另由 gate 检查
    """
    if not candidate:
        return False
    if candidate.get("confirmed"):
        return False  # 不得直接 active
    ftype = candidate.get("feedback_type", "")
    if ftype in ["explicit_positive", "explicit_negative", "preference_hint"]:
        return True
    return False

def record_feedback(user_id: str, candidate_id: str, action: str, key: str = "", value: str = "") -> Dict[str, Any]:
    """
    记录反馈并生成候选（不直接 active，不影响当前 Ranking）
    返回 {feedback_type, candidate, allowed}
    """
    ftype = classify_feedback(action)
    feedback = {"user_id": user_id, "candidate_id": candidate_id, "action": action, "key": key, "value": value, "feedback_type": ftype}
    candidate = feedback_to_preference_candidate(feedback)
    allowed = is_allowed_to_persist(candidate) if candidate else False

    # 若为候选，则通过 memory_gate 入库（candidate 状态，confirmed=false）
    stored = None
    if candidate and allowed:
        from app.services.preference_memory import gate_preference
        from app.services.recommendation.preference_extractor import PreferenceResult
        # 构造虚拟 PreferenceResult 供 gate 使用
        pref = PreferenceResult(
            source="explicit_preference" if ftype in ["explicit_positive", "explicit_negative"] else "inferred_preference",
            preferences={key: value} if key and value else {},
            evidence=f"feedback:{ftype} {action}",
            confidence=0.92 if ftype in ["explicit_positive", "explicit_negative"] else 0.75,
            gate_correction=None,
        )
        gate_res = gate_preference(pref, f"feedback {action} {key} {value}", user_id)
        stored = gate_res

    return {
        "feedback_type": ftype,
        "candidate": candidate,
        "allowed": allowed,
        "stored": stored,
        "confirmed": False,  # 永远不直接 active
    }

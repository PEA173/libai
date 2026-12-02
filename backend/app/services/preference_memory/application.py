from __future__ import annotations
from typing import List, Dict, Any

def get_applicable_preferences(user_id: str = "default") -> List[Dict[str, Any]]:
    """
    仅读取 active + confirmed 长期偏好
    candidate / inferred / explicit_constraint / session_only / revoked / expired 一律排除
    不修改 Ranking，不新增 Query
    """
    from .store import get_active_preferences
    return get_active_preferences(user_id)

def build_preference_context(active_prefs: List[Dict[str, Any]]) -> str:
    """
    仅生成偏好匹配/解释上下文，供 kb_extra_context 使用
    不参与 final_score，不修改 candidate 顺序/rank/weights，不重新排序
    """
    if not active_prefs:
        return ""
    from .quality import quality_label
    lines = ["【已应用长期偏好】（仅 active+confirmed，不含 candidate/inferred/constraint/revoked/expired）"]
    for p in active_prefs:
        # stale 透明标记，不得说成当前偏好；不删除、不改 Ranking
        q = quality_label(p)
        lines.append(f"- {p['key']}={p['value']} (source:{p['source']} confirmed:{p['confirmed']} raw:{p.get('raw_query','')[:30]} quality:{q})")
    lines.append("说明：偏好仅作为匹配/解释依据，未修改客观 Ranking 顺序与评分")
    return "\n".join(lines)

def build_preference_match_info(candidate: Any, active_prefs: List[Dict[str, Any]]) -> str:
    """
    对单候选生成偏好匹配说明（用于 explainability）
    不修改 ranking，仅解释
    """
    if not active_prefs:
        return "无长期偏好匹配"
    meta = getattr(candidate, "metadata", {}) or {}
    matches = []
    for pref in active_prefs:
        key = pref["key"]
        val = pref["value"]
        cand_val = meta.get(key) or meta.get("category") if key == "category" else meta.get(key)
        # 简化：检查候选是否匹配偏好值
        if cand_val and val in str(cand_val) or val in str(meta):
            matches.append(f"{key}={val} 匹配")
        else:
            # 检查文本匹配
            text = f"{getattr(candidate, 'title','')} {getattr(candidate, 'snippet','')}".lower()
            if val.lower() in text:
                matches.append(f"{key}={val} 匹配")
    if matches:
        return "偏好匹配: " + "；".join(matches)
    return "与长期偏好无直接匹配"

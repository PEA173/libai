from __future__ import annotations
from typing import Dict, Any, List, Optional

def align_preference_with_ranking(
    preference: Any,
    ranked_candidates: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    偏好与客观 Ranking 对齐：不修改 Ranking 顺序，只透明解释冲突
    - 无偏好 → 保持原排序，标记 none
    - 显式偏好与 Ranking 首位不一致 → 保留 Ranking，仅说明冲突
    - 推断偏好置信低时不强行对齐
    返回  same list with added alignment_info
    """
    if not ranked_candidates:
        return ranked_candidates

    pref_source = getattr(preference, "source", "none") if preference else "none"
    prefs = getattr(preference, "preferences", {}) if preference else {}

    # 偏好对齐：explicit_preference / inferred_preference / active_memory / feedback_candidate 视为偏好
    # explicit_constraint / none / behavior 不进入偏好对齐
    if isinstance(preference, dict):
        pref_source = preference.get("source", pref_source)
        prefs = preference.get("preferences", prefs)
    _allowed = ("explicit_preference", "inferred_preference", "active_memory", "active", "confirmed", "feedback_candidate")
    if pref_source in ("none", "explicit_constraint") or not prefs or pref_source not in _allowed:
        for item in ranked_candidates:
            item["alignment"] = {
                "preference_source": "none" if pref_source in ("none", "explicit_constraint") else pref_source,
                "conflict": False,
                "note": "本次任务约束已用于筛选，未臆造为用户偏好，已按客观证据排序" if pref_source == "explicit_constraint" else "用户未提供明确偏好，未臆造，已按客观证据排序",
            }
        return ranked_candidates

    # 有偏好：检查首位是否符合偏好
    # 例如偏好 status=ACTIVE 但首位是 PAUSED/COMPLETED
    for item in ranked_candidates:
        cand = item["candidate"]
        meta = getattr(cand, "metadata", {}) or {}
        conflict = False
        notes = []
        # 检查状态冲突
        if "status" in prefs:
            pref_status = prefs["status"]
            cand_status = meta.get("normalized_status") or meta.get("status")
            # 偏好 ACTIVE 但候选非 ACTIVE
            if pref_status == "ACTIVE" and cand_status and cand_status != "ACTIVE":
                conflict = True
                notes.append(f"偏好连载但候选状态为{ cand_status }")
            if pref_status == "COMPLETED" and cand_status and cand_status != "COMPLETED":
                conflict = True
                notes.append(f"偏好完结但候选状态为{ cand_status }")
        # 检查分类
        if "category" in prefs:
            pref_cat = prefs["category"]
            cand_cat = meta.get("category") or ""
            if pref_cat and cand_cat and pref_cat not in cand_cat and cand_cat not in pref_cat:
                conflict = True
                notes.append(f"偏好分类{ pref_cat }与候选{ cand_cat }不完全匹配")

        # 不修改排序，仅标记
        if conflict:
            item["alignment"] = {
                "preference_source": pref_source,
                "conflict": True,
                "note": "偏好与客观 Ranking 冲突，已保留客观排序并透明说明: " + "；".join(notes),
            }
        else:
            if pref_source == "explicit_preference":
                note = f"符合用户明确偏好 ({pref_source})"
            elif pref_source == "inferred_preference":
                note = f"推断偏好一致 ({pref_source})"
            elif pref_source in ("active_memory", "active", "confirmed"):
                note = f"符合已确认长期偏好 ({pref_source})"
            elif pref_source in ("feedback_candidate",):
                note = f"符合用户反馈候选 ({pref_source})"
            else:
                note = f"符合任务约束 ({pref_source})"
            item["alignment"] = {
                "preference_source": pref_source,
                "conflict": False,
                "note": note,
            }

    # 首位冲突时，额外在首位添加全局说明（不重排）
    top = ranked_candidates[0]
    if top.get("alignment", {}).get("conflict"):
        top["alignment"]["note"] += "；[冲突透明] 未因偏好重排，保持证据排序"

    return ranked_candidates

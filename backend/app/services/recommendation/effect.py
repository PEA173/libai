from __future__ import annotations
from typing import Dict, Any, List, Tuple

def compute_match(active_pref: Dict[str, Any], candidate: Any) -> Dict[str, Any]:
    """active preference 与候选的匹配：可计算、可解释，不改 Ranking。"""
    key = active_pref.get("key", "")
    val = str(active_pref.get("value", ""))
    meta = getattr(candidate, "metadata", {}) or {}
    title = getattr(candidate, "title", "") or ""
    snippet = getattr(candidate, "snippet", "") or ""
    cand_val = meta.get(key, "")
    matched = False
    reason = ""
    if cand_val and val in str(cand_val):
        matched = True
        reason = f"{key}={val} 与候选字段一致"
    elif val and val.lower() in f"{title} {snippet}".lower():
        matched = True
        reason = f"{key}={val} 在标题/摘要中命中"
    else:
        reason = f"{key}={val} 与候选无直接匹配"
    return {"matched": matched, "reason": reason, "key": key, "value": val}

def snapshot_ranking(ranked: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ranking 快照：rank/order/final_score/source_label，用于前后对比。"""
    out = []
    for item in ranked:
        r = item.get("ranking")
        out.append({
            "title": item["candidate"].title,
            "rank": getattr(r, "rank", None),
            "final_score": getattr(r, "final_score", None),
            "source_label": getattr(r, "source_label", None),
        })
    return out

def verify_impact_boundary(before: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> Dict[str, Any]:
    """有/无 active 下 final_score/rank/order/source_label 必须不变。"""
    if len(before) != len(after):
        return {"ok": False, "reason": "候选数量变化"}
    for b, a in zip(before, after):
        if b["title"] != a["title"] or b["rank"] != a["rank"] or b["final_score"] != a["final_score"] or b["source_label"] != a["source_label"]:
            return {"ok": False, "reason": f"Ranking 被改变: {b} vs {a}", "before": before, "after": after}
    return {"ok": True}

def apply_with_audit(user_id: str, ranked: List[Dict[str, Any]]) -> Dict[str, Any]:
    """应用已确认偏好并审计：仅 active；返回匹配/冲突/解释一致性，不改 Ranking。"""
    from app.services.preference_memory.application import get_applicable_preferences
    from app.services.preference_memory.audit import verify_application_audit
    from .alignment import align_preference_with_ranking
    applied = get_applicable_preferences(user_id)
    audit = verify_application_audit(user_id, applied)
    # 为每个候选计算匹配（仅解释）
    match_info = []
    for item in ranked:
        per_candidate = []
        for pref in applied:
            per_candidate.append(compute_match(pref, item["candidate"]))
        match_info.append({"title": item["candidate"].title, "matches": per_candidate})
    # 对齐（不重排，由 alignment 保证）
    from app.services.recommendation.preference_extractor import PreferenceResult
    if applied:
        first = applied[0]
        pref_obj = PreferenceResult(source="active_memory", preferences={p["key"]: p["value"] for p in applied}, evidence="active", confidence=0.95)
    else:
        from app.services.recommendation.preference_extractor import PreferenceResult as _PR
        pref_obj = _PR(source="none", preferences={}, evidence="", confidence=0.0)
    before = snapshot_ranking(ranked)
    aligned = align_preference_with_ranking(pref_obj, ranked)
    after = snapshot_ranking(aligned)
    boundary = verify_impact_boundary(before, after)
    return {"applied": applied, "audit": audit, "match_info": match_info, "boundary": boundary, "aligned": aligned}

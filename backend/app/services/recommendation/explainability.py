from __future__ import annotations
from typing import Dict, Any, List, Optional

def build_explanation(
    candidate: Any,
    ranking: Any,
    preference: Any,
    gate_result: Any,
) -> Dict[str, str]:
    """
    每本推荐生成解释（不改 Ranking 权重）
    - 为什么推荐
    - 为什么排在当前位次
    - 偏好证据
    - Ranking 依据
    - 冲突说明
    - gate_correction
    """
    meta = getattr(candidate, "metadata", {}) or {}
    title = getattr(candidate, "title", "未知")
    # P2 Ranking 依据：直接使用实际 Ranking 权重，确保与 final_score 逐项对应
    ranking_basis = []
    if ranking and getattr(ranking, "weights", None):
        weights = ranking.weights
        # 按实际权重展示，缺失维度已重分配
        for dim in ["constraint", "evidence", "relevance", "popularity", "freshness"]:
            w = weights.get(dim, 0)
            score = getattr(ranking, f"{dim}_score", None)
            if w > 0:
                # 显示权重×得分
                if score is None:
                    score = 0
                ranking_basis.append(f"{dim}:{w:.0%}×{score:.2f}")
            else:
                if dim in getattr(ranking, "excluded_dimensions", []):
                    ranking_basis.append(f"{dim}:排除(无可靠数据,权重已重分配)")
                else:
                    ranking_basis.append(f"{dim}:0%")
        # 若有重分配，说明
        if getattr(ranking, "excluded_dimensions", []):
            ranking_basis.append(f"重分配: {', '.join(ranking.excluded_dimensions)}→约束/证据/相关性")
    elif ranking:
        # 回退旧逻辑（兼容无权重对象）
        ranking_basis.append(f"约束匹配{int(ranking.constraint_score*100)}%")
        ranking_basis.append(f"证据{ranking.evidence_score:.2f}({ranking.evidence_score})")
        if ranking.popularity_score is not None:
            ranking_basis.append(f"热度{ranking.popularity_score:.2f}")
        else:
            ranking_basis.append("热度无可靠数据(不计)")
        if ranking.freshness_score is not None:
            ranking_basis.append(f"新鲜度{ranking.freshness_score:.2f}")
    else:
        ranking_basis.append("无 Ranking 分数（搜索顺序）")

    # 偏好证据：区分 用户明确偏好 / 反馈候选 / 系统推断 / 已确认长期偏好 / 本次任务约束
    pref_source = getattr(preference, "source", "none") if preference else "none"
    pref_evidence = getattr(preference, "evidence", "") if preference else ""
    _fb_type = getattr(preference, "feedback_type", None) if preference else None
    if isinstance(preference, dict):
        _fb_type = preference.get("feedback_type", _fb_type)
        pref_source = preference.get("source", pref_source)
        pref_evidence = preference.get("evidence", pref_evidence)
    if _fb_type in ("explicit_positive", "explicit_negative", "preference_hint"):
        pref_txt = f"用户反馈形成的候选 ({pref_evidence or _fb_type}) — 待确认，非已确认偏好"
    elif pref_source == "feedback_candidate":
        pref_txt = f"用户反馈形成的候选 ({pref_evidence}) — 待确认，非已确认偏好"
    elif pref_source == "explicit_preference":
        pref_txt = f"用户明确偏好 ({pref_evidence})"
    elif pref_source == "inferred_preference":
        pref_txt = f"系统推断 ({pref_evidence}) 置信{getattr(preference,'confidence',0):.2f} — 已明确标记" if not isinstance(preference, dict) else f"系统推断 ({pref_evidence}) — 已明确标记"
    elif pref_source in ("active_memory", "confirmed", "active"):
        pref_txt = f"已确认长期偏好 ({pref_evidence})"
    elif pref_source == "explicit_constraint":
        pref_txt = f"本次任务约束 ({pref_evidence}) — 非用户偏好，未臆造为“你喜欢”"
    else:
        pref_txt = "无明确偏好（未臆造）"

    # 质量透明：stale/drift/contradiction 必须显示，不得把 stale 说成当前偏好
    _quality_txt = ""
    try:
        _pref_dict = None
        if isinstance(preference, dict):
            _pref_dict = preference
        elif preference and getattr(preference, "preferences", None):
            _pref_dict = {"source": pref_source, "evidence": pref_evidence}
        if _pref_dict is not None:
            # 若调用方传入 quality_state 则直接使用，否则仅标记 fresh（不臆测 stale）
            _qs = preference.get("quality_state") if isinstance(preference, dict) else None
            if isinstance(_qs, dict):
                _flags = []
                if _qs.get("stale"):
                    _flags.append("stale（长期未使用，仅供参考）")
                if _qs.get("contradiction"):
                    _flags.append(f"contradiction（{_qs.get('contradiction_reason','存在负反馈')}）")
                if _qs.get("drift"):
                    _flags.append("drift（与已确认偏好冲突，需确认）")
                if _flags:
                    _quality_txt = "质量状态：" + "；".join(_flags)
    except Exception:
        _quality_txt = ""

    # Gate 纠错透明
    gate_corr = getattr(preference, "gate_correction", None) if preference else None
    if not gate_corr and isinstance(preference, dict):
        gate_corr = preference.get("gate_correction")
    if not gate_corr and gate_result and getattr(gate_result, "selected_correction", None):
        sc = gate_result.selected_correction
        gate_corr = f"{sc.from_token}->{sc.to_token}"
    gate_txt = gate_corr if gate_corr else "无纠错"

    # 为什么推荐（兼容 PreferenceResult 与 dict）
    if isinstance(preference, dict):
        _pref_keys = list((preference.get("preferences") or {}).keys())
    else:
        _pref_keys = list(preference.preferences.keys()) if preference and getattr(preference, "preferences", None) else []
    why_recommend = f"满足约束 {_pref_keys}；证据类型 {getattr(candidate, 'evidence_type', 'FACT') if hasattr(candidate, 'evidence_type') else 'FACT'}；{pref_txt}"

    # 为什么排此位次
    why_rank = ranking.explanation if ranking and getattr(ranking, "explanation", None) else f"排序分 {ranking.final_score:.2f}" if ranking else "搜索出现顺序"
    # 冲突说明（由上游 alignment 注入，此处仅占位）
    conflict = "无冲突"
    if ranking and getattr(ranking, "source_label", "") and "冲突" in ranking.source_label:
        conflict = ranking.source_label

    _out = {
        "why_recommend": why_recommend,
        "why_rank": why_rank,
        "preference_evidence": pref_txt,
        "ranking_basis": "; ".join(ranking_basis),
        "conflict": conflict,
        "gate_correction": gate_txt,
    }
    if _quality_txt:
        _out["quality_state"] = _quality_txt
        _out["preference_evidence"] = pref_txt + f"；{_quality_txt}"
    return _out

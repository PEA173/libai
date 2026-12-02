"""
E2E Consistency V1 — Preference → Ranking → Explanation 全链路一致性验证
仅验证，不新增功能/Query，不修改冻结链路
"""
import pytest
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

def _cand(title, snippet, url, metadata=None, evidence_type="FACT", confidence=0.95):
    cand = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=confidence, evidence_type=evidence_type)
    return {"candidate": cand, "verdict": verdict, "evidence": ev}

# 1. explicit_preference 全链路一致
def test_e2e_explicit_preference_chain():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    verified = [_cand("都市高武A", "都市 高武 连载", "https://www.qidian.com/book/1", metadata={"has_structured": True}, evidence_type="FACT")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    aligned = align_preference_with_ranking(pref, ranked)
    expl = build_explanation(aligned[0]["candidate"], aligned[0]["ranking"], pref, gate)
    assert "用户明确偏好" in expl["preference_evidence"]
    assert aligned[0]["alignment"]["preference_source"] == "explicit_preference"
    assert not aligned[0]["alignment"]["conflict"] or "符合" in aligned[0]["alignment"]["note"]

# 2. explicit_constraint 不进入 preference
def test_e2e_explicit_constraint_not_preference():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    # 用于推荐时应视为 none（不臆造为偏好）
    verified = [_cand("A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat":10000}, evidence_type="FACT")]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "任务约束" in expl["preference_evidence"]
    assert "你喜欢" not in expl["preference_evidence"] or "未臆造" in expl["preference_evidence"]
    aligned = align_preference_with_ranking(pref, ranked)
    assert aligned[0]["alignment"]["preference_source"] == "none" or "任务约束" in aligned[0]["alignment"]["note"]

# 3. inferred_preference 标记及置信一致
def test_e2e_inferred_preference():
    # 无显式"喜欢"，但 Gate 推断有偏好且 confidence 0.70+
    gate = understand("给我找都市高武")  # 无喜欢，仅约束，但 Gate 可能推断
    pref = extract_preference(gate, gate.normalized_text)
    # 可能是 explicit_constraint 或 inferred，关键是若为 inferred 则需标记
    if pref.source == "inferred_preference":
        assert "推断" in pref.evidence
        assert 0 < pref.confidence < 0.9
        verified = [_cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1")]
        ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
        expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
        assert "推断" in expl["preference_evidence"]

# 4. none 不臆造
def test_e2e_none_no_hallucination():
    gate = understand("你好")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "none"
    assert not pref.preferences
    verified = [_cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert expl["preference_evidence"] == "无明确偏好（未臆造）"
    aligned = align_preference_with_ranking(pref, ranked)
    assert aligned[0]["alignment"]["preference_source"] == "none"

# 5. rank/final_score 与“为什么排此位”一致
def test_e2e_rank_position_consistency():
    gate = understand("给我找5本都市高武 按热度排序")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    # 按热度排序意图，热度高应在前
    assert ranked[0]["candidate"].title == "都市高武A"
    assert ranked[0]["rank"] == 1
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    # why_rank 应包含排名位次
    assert "1" in expl["why_rank"] or "排名" in expl["why_rank"]
    assert str(ranked[0]["ranking"].final_score) in expl["why_rank"] or "最终" in expl["why_rank"]

# 6. Ranking.weights 与 ranking_basis 逐项一致
def test_e2e_weights_basis_consistency():
    gate = understand("按热度排序 找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat":5000, "has_structured": True}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    ranking = ranked[0]["ranking"]
    expl = build_explanation(ranked[0]["candidate"], ranking, pref, gate)
    # basis 应逐项对应 weights
    for dim, w in ranking.weights.items():
        if w > 0:
            assert f"{dim}:" in expl["ranking_basis"]
        else:
            assert "排除" in expl["ranking_basis"] or "不计" in expl["ranking_basis"]
    # 重分配说明
    if ranking.excluded_dimensions:
        assert "重分配" in expl["ranking_basis"]

# 7. popularity/freshness 缺失与 excluded_dimensions 一致
def test_e2e_missing_dimensions_consistency():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1", metadata={}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    ranking = ranked[0]["ranking"]
    assert ranking.popularity_score is None
    assert ranking.weights["popularity"] == 0.0
    assert "popularity" in ranking.excluded_dimensions
    expl = build_explanation(ranked[0]["candidate"], ranking, pref, gate)
    assert "popularity" in expl["ranking_basis"] or "热度" in expl["ranking_basis"]
    assert "排除" in expl["ranking_basis"]

# 8. Gate raw/normalized/correction 与 gate_correction 一致
def test_e2e_gate_correction_consistency():
    gate = understand("给我找起点棒单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert gate.raw_text == "给我找起点棒单前5"
    assert gate.normalized_text == "给我找起点榜单前5"
    assert pref.gate_correction is not None
    assert "棒单->榜单" in pref.gate_correction
    verified = [_cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "棒单" in expl["gate_correction"] or "榜单" in expl["gate_correction"]
    # 无纠错时
    gate2 = understand("给我找起点榜单前5")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    assert pref2.gate_correction is None
    expl2 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref2, gate2)
    assert expl2["gate_correction"] == "无纠错"

# 9. preference/ranking conflict=True 且不重排
def test_e2e_conflict_not_reorder():
    gate = understand("我想要完结的都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("连载A", "都市 高武 连载 热度 9000", "https://www.qidian.com/book/1", metadata={"normalized_status":"ACTIVE", "heat":9000, "has_structured": True}, evidence_type="FACT"),
        _cand("完结B", "都市 高武 完结 热度 1000", "https://www.qidian.com/book/2", metadata={"normalized_status":"COMPLETED", "heat":1000, "has_structured": True}, evidence_type="FACT"),
    ]
    # 按热度，连载A应在前（与偏好完结冲突）
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    assert ranked[0]["candidate"].title == "连载A"
    aligned = align_preference_with_ranking(pref, ranked)
    # 不重排，首位仍为连载A，但标记冲突
    assert aligned[0]["candidate"].title == "连载A"
    assert aligned[0]["alignment"]["conflict"] is True
    assert "偏好" in aligned[0]["alignment"]["note"]
    assert "未因偏好重排" in aligned[0]["alignment"]["note"] or "保留" in aligned[0]["alignment"]["note"]

# 10. 不存在 Explanation 与实际执行逻辑分歧
def test_e2e_no_discrepancy():
    gate = understand("给我找5本都市高武 按热度排序")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 连载 热度 8000", "https://www.qidian.com/book/1", metadata={"heat":8000, "has_structured": True}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武 完结 热度 2000", "https://www.qidian.com/book/2", metadata={"heat":2000, "has_structured": True}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    for item in ranked:
        ranking = item["ranking"]
        # 手动按权重复算 final_score，确保一致
        w = ranking.weights
        c, e, r = ranking.constraint_score, ranking.evidence_score, ranking.relevance_score
        p = ranking.popularity_score or 0
        f = ranking.freshness_score or 0
        expected = c*w["constraint"] + e*w["evidence"] + r*w["relevance"] + p*w["popularity"] + f*w["freshness"]
        if item["evidence"].evidence_type == "INFERENCE":
            expected *= 0.9
        assert abs(ranking.final_score - round(expected,3)) < 0.01
        expl = build_explanation(item["candidate"], ranking, pref, gate)
        # 解释中的权重必须与实际权重一致
        for dim, wv in w.items():
            if wv > 0:
                assert f"{dim}:" in expl["ranking_basis"]

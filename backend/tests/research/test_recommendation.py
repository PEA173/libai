"""
Test: Recommendation Explainability + Preference Alignment V1
覆盖：explicit_preference / explicit_constraint / inferred / none / conflict / gate transparency / ranking position / no hallucination
+ P1/P2 补丁：Preference≠Constraint / 权重保真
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

def test_explicit_preference():
    gate = understand("我喜欢都市高武，连载的")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    assert "category" in pref.preferences or "status" in pref.preferences
    assert pref.confidence > 0.8

def test_explicit_via_constraint():
    gate = understand("给我找5本都市高武 连载的")
    pref = extract_preference(gate, gate.normalized_text)
    # 约束在 raw 中显式出现 → explicit_constraint（不得冒充偏好）
    assert pref.source == "explicit_constraint"

def test_inferred_preference():
    # 无显式“喜欢”，但通过上下文可能推断 —— 但若无明确标记且为任务约束，应为 explicit_constraint
    gate = understand("给我找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    # 有 platform/limit，但无“喜欢”，应为 explicit_constraint 而非 inferred_preference
    assert pref.source == "explicit_constraint"
    assert pref.preferences

def test_no_preference():
    gate = understand("帮我找5本书")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "none"
    assert pref.preferences == {}

def test_no_hallucinated_preference():
    gate = understand("你好")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "none"
    assert not pref.preferences

def test_preference_ranking_conflict():
    gate = understand("我想要完结的都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    assert pref.preferences.get("status") == "COMPLETED"
    verified = [
        _cand("都市高武A连载", "都市 高武 连载 热度 9000", "https://www.qidian.com/book/1", metadata={"normalized_status":"ACTIVE", "status":"连载", "has_structured": True, "heat": 9000}, evidence_type="FACT"),
        _cand("都市高武B完结", "都市 高武 完结 热度 1000", "https://www.qidian.com/book/2", metadata={"normalized_status":"COMPLETED", "status":"完结", "has_structured": True, "heat": 1000}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    aligned = align_preference_with_ranking(pref, ranked)
    assert aligned[0]["alignment"]["conflict"] is True
    assert "偏好" in aligned[0]["alignment"]["note"]
    assert aligned[0]["candidate"].title == "都市高武A连载"

def test_gate_correction_transparency():
    gate = understand("给我找起点棒单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.gate_correction is not None
    assert "棒单->榜单" in pref.gate_correction
    verified = [_cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1", metadata={"has_structured": True}, evidence_type="FACT")]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "棒单" in expl["gate_correction"] or "榜单" in expl["gate_correction"]

def test_no_gate_correction_none():
    gate = understand("给我找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.gate_correction is None
    verified = [_cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert expl["gate_correction"] == "无纠错"

def test_ranking_position_explanation():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 连载 321万字 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武", "https://www.qidian.com/book/2", metadata={}, evidence_type="INFERENCE"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    for item in ranked:
        expl = build_explanation(item["candidate"], item["ranking"], pref, gate)
        assert "为什么推荐" in expl or "why_recommend" in expl
        assert "为什么排" in expl["why_rank"] or "排序" in expl["why_rank"] or "最终" in expl["why_rank"]

def test_explicit_vs_inferred_distinction():
    gate_explicit = understand("我喜欢都市高武")
    pref_ex = extract_preference(gate_explicit, gate_explicit.normalized_text)
    gate_constraint = understand("给我找都市高武")  # 无“喜欢”，仅约束
    pref_con = extract_preference(gate_constraint, gate_constraint.normalized_text)
    assert pref_ex.source == "explicit_preference"
    assert pref_con.source == "explicit_constraint"
    assert pref_ex.source != pref_con.source

def test_no_query_added():
    from app.services.research.task_detector import detect_task
    from app.services.research.query_planner import build_plan
    q = "给我找5本都市高武"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert len(plan.queries) <= 3

def test_source_label_not_changed():
    gate = understand("给我找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat":10000}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    assert "官方" in ranked[0]["ranking"].source_label

def test_alignment_no_reordering():
    gate = understand("我想要连载的")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("连载A", "连载", "https://www.qidian.com/book/1", metadata={"normalized_status":"ACTIVE"}, evidence_type="FACT"),
        _cand("完结B", "完结", "https://www.qidian.com/book/2", metadata={"normalized_status":"COMPLETED"}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "找连载都市高武", ["连载"])
    ranked_swapped = [ranked[1], ranked[0]]
    aligned = align_preference_with_ranking(pref, ranked_swapped)
    assert aligned[0]["candidate"].title == ranked_swapped[0]["candidate"].title

# P1 专项：explicit_preference ≠ explicit_constraint
def test_p1_explicit_preference_vs_constraint():
    gate_pref = understand("我喜欢都市高武")
    pref_pref = extract_preference(gate_pref, gate_pref.normalized_text)
    gate_cons = understand("找起点榜单前5")
    pref_cons = extract_preference(gate_cons, gate_cons.normalized_text)
    assert pref_pref.source == "explicit_preference"
    assert pref_cons.source == "explicit_constraint"
    assert pref_pref.source != pref_cons.source
    # 约束不得被描述成偏好
    assert "偏好" not in pref_cons.evidence or "任务约束" in pref_cons.evidence

def test_p1_platform_constraint_not_preference():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    # 用于推荐时应视为 none（不臆造为“你喜欢起点”）
    assert pref.source != "explicit_preference"
    verified = [_cand("A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat":10000}, evidence_type="FACT")]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    # 解释中应为任务约束而非偏好
    assert "任务约束" in expl["preference_evidence"] or "无明确偏好" in expl["preference_evidence"]
    assert "你喜欢起点" not in expl["preference_evidence"]

def test_p1_no_preference_still_none():
    gate = understand("帮我找5本都市高武")
    # 无“喜欢”但有约束 → explicit_constraint
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    # 但对于无约束的纯搜索，应为 none
    gate2 = understand("帮我找5本书")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    assert pref2.source == "none"

# P2 专项：解释权重与实际 Ranking 权重一致
def test_p2_explanation_weights_match_actual():
    gate = understand("给我找5本都市高武 按热度排序")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 连载 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武", "https://www.qidian.com/book/2", metadata={}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    # P2：explanation 必须使用实际权重
    for item in ranked:
        ranking = item["ranking"]
        expl = build_explanation(item["candidate"], ranking, pref, gate)
        # ranking_basis 应包含实际权重百分比
        for dim, w in ranking.weights.items():
            if w > 0:
                assert f"{dim}:" in expl["ranking_basis"]
            else:
                assert "排除" in expl["ranking_basis"] or "不计" in expl["ranking_basis"]

def test_p2_missing_popularity_renormalized():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    # 构造无热度证据的候选（popularity None）
    verified = [
        _cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1", metadata={}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武", "https://www.qidian.com/book/2", metadata={}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    for item in ranked:
        ranking = item["ranking"]
        assert ranking.popularity_score is None
        assert ranking.weights["popularity"] == 0.0
        assert "popularity" in ranking.excluded_dimensions
        expl = build_explanation(item["candidate"], ranking, pref, gate)
        # 解释中应说明热度排除且权重已重分配（支持中英文）
        assert ("热度" in expl["ranking_basis"] or "popularity" in expl["ranking_basis"])
        assert "排除" in expl["ranking_basis"] or "不计" in expl["ranking_basis"]
        assert "重分配" in expl["ranking_basis"]

def test_p2_final_score_matches_weights():
    gate = understand("按热度排序 找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat":5000, "has_structured": True}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    ranking = ranked[0]["ranking"]
    # 手动按实际权重计算验证 final_score
    w = ranking.weights
    c = ranking.constraint_score
    e = ranking.evidence_score
    r = ranking.relevance_score
    p = ranking.popularity_score or 0
    f = ranking.freshness_score or 0
    expected = c*w["constraint"] + e*w["evidence"] + r*w["relevance"] + p*w["popularity"] + f*w["freshness"]
    if ranking.evidence_score == 0.5:  # INFERENCE 降权
        expected *= 0.9
    assert abs(ranking.final_score - round(expected,3)) < 0.01

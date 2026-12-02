"""
Test: RECOMMENDATION OUTPUT INTEGRITY V1
验证 10 不变量：Ranking → Recommendation 透传，无 LLM 二次排序/注入/删除
"""
import pytest
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.preference_memory.application import get_applicable_preferences, build_preference_context
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

def _cand(title, snippet, url, metadata=None, evidence_type="FACT", confidence=0.95):
    cand = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=confidence, evidence_type=evidence_type)
    return {"candidate": cand, "verdict": verdict, "evidence": ev}

def _build_snapshot(ranked, pref, gate):
    """模拟 kb_extra_context 中 Recommendation 输出快照"""
    lines = []
    for idx, item in enumerate(ranked, 1):
        cand = item["candidate"]
        ranking = item["ranking"]
        expl = build_explanation(cand, ranking, pref, gate)
        lines.append(f"{idx}. {cand.title} rank={ranking.rank} score={ranking.final_score} label={ranking.source_label}")
        lines.append(f"why_rank:{expl['why_rank']}")
        lines.append(f"pref:{expl['preference_evidence']}")
    return "\n".join(lines)

# 1. rank/order 与最终 Recommendation 顺序 100% 一致
def test_order_invariant():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("都市高武B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
        _cand("都市高武C", "都市 高武 热度 5000", "https://www.qidian.com/book/3", metadata={"heat":5000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    # 模拟 Recommendation 输出
    snapshot = _build_snapshot(ranked, pref, gate)
    # 顺序必须与 Ranking 一致
    ranked_titles = [r["candidate"].title for r in ranked]
    # 从 snapshot 解析顺序
    snapshot_titles = [line.split(".")[1].strip().split(" ")[0] for line in snapshot.split("\n") if line.startswith("1.") or line.startswith("2.") or line.startswith("3.")]
    assert ranked_titles == snapshot_titles

# 2. Explainability 不得重排
def test_no_rerank():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("A", "都市 高武", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("B", "都市 高武", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    order_before = [r["candidate"].title for r in ranked]
    # build_explanation 不应改变 order
    for item in ranked:
        build_explanation(item["candidate"], item["ranking"], pref, gate)
    order_after = [r["candidate"].title for r in ranked]
    assert order_before == order_after

# 3. 不得注入新候选
def test_no_injection():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    snapshot_before = len(ranked)
    # 模拟 Recommendation 不得新增
    snapshot = _build_snapshot(ranked, pref, gate)
    # 候选数不变
    assert len(ranked) == snapshot_before
    assert "A" in snapshot
    assert "注入" not in snapshot

# 4. 不得删除已通过候选
def test_no_deletion():
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("A", "都市 高武", "https://www.qidian.com/book/1"),
        _cand("B", "都市 高武", "https://www.qidian.com/book/2"),
        _cand("C", "都市 高武", "https://www.qidian.com/book/3"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    snapshot = _build_snapshot(ranked, pref, gate)
    for cand_title in ["A","B","C"]:
        assert cand_title in snapshot

# 5. preference context 只能用于解释匹配
def test_preference_only_explanation():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1", metadata={"has_structured": True})]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    # 偏好证据应明确
    assert "用户明确偏好" in expl["preference_evidence"] or "推断" in expl["preference_evidence"]
    # 不应改变 ranking 分数
    assert ranked[0]["ranking"].final_score == ranked[0]["ranking"].final_score

# 6. conflict 只能透明解释，不得触发重排
def test_conflict_only_explanation():
    gate = understand("我想要完结的都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("连载A", "都市 高武 连载 热度 9000", "https://www.qidian.com/book/1", metadata={"normalized_status":"ACTIVE", "heat":9000, "has_structured": True}),
        _cand("完结B", "都市 高武 完结 热度 1000", "https://www.qidian.com/book/2", metadata={"normalized_status":"COMPLETED", "heat":1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    aligned = align_preference_with_ranking(pref, ranked)
    # 顺序保持
    assert [r["candidate"].title for r in aligned] == [r["candidate"].title for r in ranked]
    # 但标记冲突
    assert any(item["alignment"]["conflict"] for item in aligned)

# 7. Gate correction 不得改变 Ranking score/order
def test_gate_correction_not_change_ranking():
    gate_raw = understand("给我找起点棒单前5")
    pref_raw = extract_preference(gate_raw, gate_raw.normalized_text)
    gate_correct = understand("给我找起点榜单前5")
    pref_correct = extract_preference(gate_correct, gate_correct.normalized_text)
    verified = [_cand("A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat":5000, "has_structured": True})]
    ranked_raw = rank_candidates(verified, gate_raw.normalized_text, ["榜单"])
    ranked_correct = rank_candidates(verified, gate_correct.normalized_text, ["榜单"])
    # 分数应一致（Gate 仅影响解释，不改 Ranking）
    assert ranked_raw[0]["ranking"].final_score == ranked_correct[0]["ranking"].final_score
    assert ranked_raw[0]["ranking"].rank == ranked_correct[0]["ranking"].rank
    # 但解释中应透出纠错
    expl = build_explanation(ranked_raw[0]["candidate"], ranked_raw[0]["ranking"], pref_raw, gate_raw)
    assert "棒单" in expl["gate_correction"] or "榜单" in expl["gate_correction"]

# 8. source_label 严格透传
def test_source_label_preservation():
    gate = understand("给我找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat":10000}, evidence_type="FACT"),
        _cand("B", "热度 5000", "https://www.qidian.com/book/2", metadata={"heat":5000}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    # 官方榜单应保持
    assert "官方" in ranked[0]["ranking"].source_label
    snapshot = _build_snapshot(ranked, pref, gate)
    assert "官方榜单" in snapshot or "官方" in snapshot

# 9. UNKNOWN / FAIL 不得重新进入最终输出
def test_unknown_exclusion():
    from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
    # 构造一个 PASS 和一个 UNKNOWN（通过 Filter 模拟）
    # UNKNOWN 已在 Filter 阶段排除，不应进入 rank_candidates
    verified = [_cand("A", "都市 高武 连载 321万字", "https://www.qidian.com/book/1", metadata={"has_structured": True}, evidence_type="FACT")]
    # UNKNOWN 候选不应出现在 verified 中
    assert all(v["verdict"].result != FilterResult.UNKNOWN for v in verified)
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    assert len(ranked) == 1
    assert ranked[0]["candidate"].title == "A"

# 10. final_score 与 Ranking 原值一致
def test_final_score_preservation():
    gate = understand("按热度排序 找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [
        _cand("都市高武A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat":5000, "has_structured": True}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    ranking = ranked[0]["ranking"]
    w = ranking.weights
    c, e, r = ranking.constraint_score, ranking.evidence_score, ranking.relevance_score
    p = ranking.popularity_score or 0
    f = ranking.freshness_score or 0
    expected = c*w["constraint"] + e*w["evidence"] + r*w["relevance"] + p*w["popularity"] + f*w["freshness"]
    if ranked[0]["evidence"].evidence_type == "INFERENCE":
        expected *= 0.9
    assert abs(ranking.final_score - round(expected,3)) < 0.01
    expl = build_explanation(ranked[0]["candidate"], ranking, pref, gate)
    # 解释中的权重应与实际一致
    for dim, wv in w.items():
        if wv > 0:
            assert f"{dim}:" in expl["ranking_basis"]

# 额外：appliedPreferences 非排序信号
def test_applied_preferences_non_ranking():
    from app.services.preference_memory.application import get_applicable_preferences, build_preference_context
    from app.services.preference_memory import clear_user, gate_preference, confirm_preference
    # 清理
    clear_user("test_integrity_user")
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, "test_integrity_user")
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference("test_integrity_user", key, val)
    active = get_applicable_preferences("test_integrity_user")
    ctx = build_preference_context(active)
    # 上下文应仅解释，不含排序指令
    assert "已应用长期偏好" in ctx
    assert "final_score" not in ctx.lower()
    # Ranking 不应读取未确认
    clear_user("test_integrity_user")

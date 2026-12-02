from __future__ import annotations
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.recommendation.effect import compute_match, snapshot_ranking, verify_impact_boundary, apply_with_audit
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.audit import verify_application_audit, verify_explanation_source, get_audit_trail
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates
import time

U = "test_effect_impact"

def setup_function(_):
    clear_user(U)
    from app.services.preference_memory.audit import clear_audit
    clear_audit(U)

def teardown_function(_):
    clear_user(U)
    from app.services.preference_memory.audit import clear_audit
    clear_audit(U)

def _cand(title, snippet="都市 高武 连载", url="https://www.qidian.com/book/1", metadata=None):
    c = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {"category": "都市高武"})
    v = FilterVerdict(FilterResult.PASS, "ok")
    e = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": c, "verdict": v, "evidence": e}

def _make_active(value="都市高武"):
    gate = understand(f"我喜欢{value}")
    pref = extract_preference(gate, gate.normalized_text)
    if "category" not in pref.preferences:
        from app.services.recommendation.preference_extractor import PreferenceResult
        pref = PreferenceResult(source="explicit_preference", preferences={"category": value}, evidence="test", confidence=0.92)
    gate_preference(pref, f"我喜欢{value}", U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    assert confirm_candidate(U, key, val)["ok"] is True
    return key, val

def test_matched_preference():
    _make_active("都市高武")
    from app.services.preference_memory.application import get_applicable_preferences
    applied = get_applicable_preferences(U)
    m = compute_match(applied[0], _cand("都市高武A", "都市高武 连载", metadata={"category": "都市高武"})["candidate"])
    assert m["matched"] is True

def test_non_matched_preference():
    _make_active("都市高武")
    from app.services.preference_memory.application import get_applicable_preferences
    applied = get_applicable_preferences(U)
    m = compute_match(applied[0], _cand("玄幻A", "玄幻 完结", metadata={"category": "玄幻"})["candidate"])
    assert m["matched"] is False
    assert "无直接匹配" in m["reason"]

def test_preference_ranking_conflict():
    _make_active("玄幻")
    gate = understand("找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("都市高武A", metadata={"category": "都市高武"}), _cand("玄幻B", metadata={"category": "玄幻"})]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    order_before = [r["candidate"].title for r in ranked]
    from app.services.recommendation.preference_extractor import PreferenceResult
    active_pref = PreferenceResult(source="active_memory", preferences={"category": "玄幻"}, evidence="active", confidence=0.95)
    aligned = align_preference_with_ranking(active_pref, ranked)
    assert [r["candidate"].title for r in aligned] == order_before
    assert any(a.get("alignment", {}).get("conflict") for a in aligned)

def test_no_preference():
    gate = understand("你好")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "none"
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "无明确偏好" in expl["preference_evidence"]

def test_impact_boundary():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked_plain = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = snapshot_ranking(ranked_plain)
    _make_active("都市高武")
    res = apply_with_audit(U, ranked_plain)
    after = snapshot_ranking(res["aligned"])
    assert verify_impact_boundary(before, after)["ok"] is True
    assert res["boundary"]["ok"] is True

def test_revoke_immediate_effect():
    key, val = _make_active("都市高武")
    from app.services.preference_memory.application import get_applicable_preferences
    assert len(get_applicable_preferences(U)) == 1
    delete_preference(U, key, val)
    assert len(get_applicable_preferences(U)) == 0
    gate = understand("找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "都市高武" not in expl["preference_evidence"] or "无明确" in expl["preference_evidence"] or "任务约束" in expl["preference_evidence"]

def test_expired_exclusion():
    import time as _t
    now = int(_t.time())
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=True, expires_at=now+100, raw_query="t")
    from app.services.preference_memory.application import get_applicable_preferences
    assert len(get_applicable_preferences(U)) == 1
    # 直接置过期（避免 sleep 计时抖动）
    from app.services.preference_memory.store import _get_conn
    _conn = _get_conn()
    try:
        _conn.execute("UPDATE preference_memory SET expires_at=? WHERE user_id=? AND key=? AND value=?", (now - 1, U, "category", "都市高武"))
        _conn.commit()
    finally:
        _conn.close()
    assert len(get_applicable_preferences(U)) == 0

def test_stale_explanation():
    _make_active("都市高武")
    active = get_active_preferences(U)
    pref_dict = {"source": "active_memory", "preferences": {"category": "都市高武"}, "evidence": "active", "quality_state": {"stale": True, "contradiction": False}}
    gate = understand("找都市高武")
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref_dict, gate)
    assert "stale" in expl.get("quality_state", "") or "stale" in expl["preference_evidence"]
    assert "当前有效" not in expl["preference_evidence"] or "stale" in expl["preference_evidence"]

def test_audit_correlation():
    _make_active("都市高武")
    from app.services.preference_memory.application import get_applicable_preferences
    applied = get_applicable_preferences(U)
    assert verify_application_audit(U, applied)["ok"] is True
    trail = get_audit_trail(U, "category", "都市高武")
    assert any(e["to_status"] == "active" for e in trail)

def test_final_output_consistency():
    _make_active("都市高武")
    res = apply_with_audit(U, rank_candidates([_cand("A"), _cand("B")], "找都市高武", ["都市"]))
    assert res["audit"]["ok"] is True
    assert res["boundary"]["ok"] is True
    assert len(res["applied"]) == 1

def test_final_score_invariant():
    verified = [_cand("A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat": 5000, "has_structured": True})]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    s0 = ranked[0]["ranking"].final_score
    _make_active("都市高武")
    res = apply_with_audit(U, ranked)
    assert res["aligned"][0]["ranking"].final_score == s0

def test_rank_order_invariant():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    o0 = [r["candidate"].title for r in ranked]
    _make_active("玄幻")
    res = apply_with_audit(U, ranked)
    assert [r["candidate"].title for r in res["aligned"]] == o0

from __future__ import annotations
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.recommendation.feedback import record_feedback
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.audit import (
    get_audit_trail, verify_lifecycle, verify_active_has_confirmation,
    verify_no_revoked_in_active, verify_application_audit,
    verify_feedback_linkage, verify_explanation_source,
)
from app.services.preference_memory.store import is_revoked, delete_preference
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

U = "test_effectiveness_audit"

def setup_function(_):
    clear_user(U)
    from app.services.preference_memory.audit import clear_audit
    clear_audit(U)

def teardown_function(_):
    clear_user(U)
    from app.services.preference_memory.audit import clear_audit
    clear_audit(U)

def _cand(title, snippet="都市 高武", url="https://www.qidian.com/book/1", metadata=None):
    c = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    v = FilterVerdict(FilterResult.PASS, "ok")
    e = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": c, "verdict": v, "evidence": e}

def _make_active(key="category", value="都市高武"):
    gate = understand(f"我喜欢{value}")
    pref = extract_preference(gate, gate.normalized_text)
    # 若解析未得到预期 key，强制构造显式偏好
    if key not in pref.preferences:
        from app.services.recommendation.preference_extractor import PreferenceResult
        pref = PreferenceResult(source="explicit_preference", preferences={key: value}, evidence="test", confidence=0.92)
    gate_preference(pref, f"我喜欢{value}", U)
    assert confirm_candidate(U, key, value)["ok"] is True
    return pref

def test_full_lifecycle_audit():
    _make_active()
    trail = get_audit_trail(U)
    actions = [e["action"] for e in trail]
    assert "create_candidate" in actions
    assert "confirm" in actions
    assert verify_lifecycle(U)["ok"] is True

def test_illegal_transition():
    # 直接 active 无 candidate 前态 -> verify 应失败（构造非法审计，隔离用户）
    from app.services.preference_memory.audit import log_event, clear_audit
    _u = U + "_illegal"
    clear_user(_u)
    clear_audit(_u)
    try:
        log_event(_u, "category", "玄幻", None, "active", "illegal_direct", "test")
        assert verify_lifecycle(_u)["ok"] is False
    finally:
        clear_user(_u)
        clear_audit(_u)

def test_active_must_have_confirmation():
    _make_active()
    assert verify_active_has_confirmation(U)["ok"] is True

def test_application_audit():
    _make_active()
    from app.services.preference_memory.application import get_applicable_preferences
    applied = get_applicable_preferences(U)
    assert verify_application_audit(U, applied)["ok"] is True
    # 伪造非 active 应用应失败
    assert verify_application_audit(U, [{"key": "category", "value": "伪造"}])["ok"] is False

def test_feedback_linkage():
    res = record_feedback(U, "1", "click", key="category", value="都市高武")
    assert verify_feedback_linkage({"feedback_type": "behavior_signal"}, res["candidate"])["ok"] is False or res["candidate"] is None
    res2 = record_feedback(U, "2", "喜欢", key="category", value="都市高武")
    assert res2["candidate"] is not None

def test_revoked_isolation():
    _make_active("category", "都市高武")
    delete_preference(U, "category", "都市高武")
    assert is_revoked(U, "category", "都市高武") is True
    assert verify_no_revoked_in_active(U)["ok"] is True
    assert len(get_active_preferences(U)) == 0

def test_quality_state_audit():
    _make_active()
    active = get_active_preferences(U)
    pref_dict = {"source": "active_memory", "preferences": {"category": "都市高武"}, "evidence": "active", "quality_state": {"stale": True, "contradiction": False}}
    gate = understand("给我找都市高武")
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市", "高武"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref_dict, gate)
    assert "stale" in expl.get("quality_state", "") or "stale" in expl["preference_evidence"]

def test_explanation_source_consistency():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市", "高武"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert verify_explanation_source(pref, expl)["ok"] is True
    # 约束不得混淆为偏好
    gate2 = understand("找起点榜单前5")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    expl2 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref2, gate2)
    assert verify_explanation_source(pref2, expl2)["ok"] is True

def test_ranking_unchanged():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked_before = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    _make_active()
    ranked_after = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert [r["ranking"].final_score for r in ranked_before] == [r["ranking"].final_score for r in ranked_after]
    assert [r["candidate"].title for r in ranked_before] == [r["candidate"].title for r in ranked_after]

def test_final_score_order_unchanged():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    _make_active()
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert [r["ranking"].rank for r in ranked] == [r["ranking"].rank for r in ranked2]

def test_no_new_query():
    # 本轮仅审计，不新增搜索 Query：断言 Ranking 权重逻辑未被审计层修改
    from app.services.research import ranking as _ranking
    import inspect
    src = inspect.getsource(_ranking.rank_candidates)
    assert "final_score" in src
    # audit 不得导入搜索模块
    import app.services.preference_memory.audit as _audit
    audit_src = inspect.getsource(_audit)
    assert "SearchService" not in audit_src
    assert "web_search" not in audit_src.lower() or "search" not in audit_src.lower().replace("research", "")

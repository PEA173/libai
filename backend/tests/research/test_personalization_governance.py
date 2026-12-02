from __future__ import annotations
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.recommendation.effect import snapshot_ranking
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.governance import (
    scope_of, resolve_precedence, govern_conflict, verify_context_isolation,
    governed_explanation, enforce_revocation, verify_ranking_governance,
    audit_governance, e2e_govern,
)
from app.services.preference_memory.audit import get_audit_trail
from app.services.preference_memory.store import delete_preference, is_revoked, upsert_preference
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates
import time

U = "test_personalization_governance"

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

def test_current_task_over_long_term():
    _make_active("都市高武")
    layers = {"current_task": {"category": "玄幻"}, "active_long_term": {"category": "都市高武"}, "default": {}}
    res = resolve_precedence(layers)
    assert res["adopted"] == "current_task"

def test_explicit_over_inferred():
    layers = {
        "explicit_preference": {"category": "都市高武"},
        "inferred_preference": {"category": "玄幻"},
        "default": {},
    }
    res = resolve_precedence(layers)
    assert res["adopted"] == "explicit_preference"

def test_feedback_candidate_no_escalation():
    assert scope_of("explicit_preference", "explicit_positive") == "feedback_candidate"
    assert scope_of("inferred_preference", "preference_hint") == "feedback_candidate"
    assert scope_of("explicit_constraint") == "current_task"
    assert scope_of("explicit_preference") == "explicit_preference"
    assert scope_of("inferred_preference") == "inferred_preference"
    assert scope_of("active_memory") == "active_long_term"

def test_conflict_no_silent_overwrite():
    existing = {"key": "category", "value": "都市高武"}
    incoming = {"key": "category", "value": "玄幻"}
    res = govern_conflict(existing, incoming)
    assert res["conflict"] is True
    assert res["adopted"] == existing
    assert res["require_confirm"] is True

def test_task_not_pollute_memory():
    _make_active("都市高武")
    before = get_active_preferences(U)
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    gate_preference(pref, gate.normalized_text, U)
    assert verify_context_isolation(U, before)["ok"] is True
    assert len(get_active_preferences(U)) == len(before)

def test_revoked_all_entries_blocked():
    key, val = _make_active("都市高武")
    delete_preference(U, key, val)
    assert is_revoked(U, key, val) is True
    assert enforce_revocation(U, key, val)["blocked"] is True
    assert len(get_active_preferences(U)) == 0
    # feedback 路径同样阻断
    from app.services.recommendation.feedback import record_feedback
    res = record_feedback(U, "1", "喜欢", key=key, value=val)
    assert res["stored"] is None or res["stored"]["action"] == "revoked_blocked"

def test_stale_expired_isolation():
    now = int(time.time())
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=True, expires_at=now+100, raw_query="t")
    from app.services.preference_memory.application import get_applicable_preferences
    from app.services.preference_memory.store import _get_conn
    assert len(get_applicable_preferences(U)) == 1
    # 直接将过期时间置为过去，避免 sleep flaky
    conn = _get_conn()
    try:
        conn.execute("UPDATE preference_memory SET expires_at=? WHERE user_id=? AND key=? AND value=?", (now - 1, U, "category", "都市高武"))
        conn.commit()
    finally:
        conn.close()
    assert len(get_applicable_preferences(U)) == 0

def test_explanation_source_correct():
    assert governed_explanation("current_task") == "这是本次要求"
    assert governed_explanation("active_long_term") == "这是你的长期偏好"
    assert governed_explanation("inferred_preference") == "这是系统推断"
    assert governed_explanation("feedback_candidate") == "这是反馈形成的候选"
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "用户明确偏好" in expl["preference_evidence"]

def test_audit_source_correct():
    _make_active("都市高武")
    trail = get_audit_trail(U, "category", "都市高武")
    assert any(e["to_status"] == "active" for e in trail)
    applied = get_active_preferences(U)
    from app.services.preference_memory.governance import audit_governance
    out = audit_governance(U, applied)
    assert out[0]["status"] == "active"
    assert "合法" in out[0]["why_applied"]

def test_ranking_not_affected():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = snapshot_ranking(ranked)
    _make_active("玄幻")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    from app.services.preference_memory.governance import verify_ranking_governance
    after = snapshot_ranking(ranked2)
    assert verify_ranking_governance(before, after)["ok"] is True

def test_final_score_rank_order_source_label_invariant():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    before = snapshot_ranking(ranked)
    _make_active("都市高武")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    after = snapshot_ranking(ranked2)
    assert before == after

def test_e2e_consistency():
    _make_active("都市高武")
    gate = understand("给我找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    res = e2e_govern(U, gate.normalized_text, [r["candidate"].title for r in ranked])
    assert res["ok"] is True

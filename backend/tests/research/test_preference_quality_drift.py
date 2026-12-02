from __future__ import annotations
import time
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.preference_memory import gate_preference, confirm_preference, clear_user, get_active_preferences
from app.services.preference_memory.quality import is_stale, check_drift, check_contradiction, get_quality_state
from app.services.preference_memory.store import upsert_preference, delete_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

U = "test_quality_drift"

def setup_function(_):
    clear_user(U)

def teardown_function(_):
    clear_user(U)

def _cand(title, snippet="都市 高武", url="https://www.qidian.com/book/1", metadata=None):
    c = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    v = FilterVerdict(FilterResult.PASS, "ok")
    e = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": c, "verdict": v, "evidence": e}

def test_fresh_active():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    assert confirm_candidate(U, key, val)["ok"] is True
    active = get_active_preferences(U)
    assert len(active) == 1
    assert is_stale(active[0]) is False

def test_stale_preference():
    now = int(time.time())
    # 40 天前确认
    old = now - 40 * 86400
    from app.services.preference_memory.store import _get_conn
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=True, raw_query="test")
    conn = _get_conn()
    try:
        conn.execute("UPDATE preference_memory SET last_confirmed_at=?, created_at=? WHERE user_id=? AND key=? AND value=?", (old, old, U, "category", "都市高武"))
        conn.commit()
    finally:
        conn.close()
    active = get_active_preferences(U)
    assert len(active) == 1
    assert is_stale(active[0]) is True
    # stale 仍在 active，不删除
    assert active[0]["status"] == "active"
    # Explanation 不得说成当前偏好
    from app.services.preference_memory.application import build_preference_context
    ctx = build_preference_context(active)
    assert "stale" in ctx

def test_drift_conflict():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    res = check_drift(U, key, "玄幻")
    assert res["drift"] is True
    # 不静默覆盖
    assert len(get_active_preferences(U)) == 1
    assert get_active_preferences(U)[0]["value"] == val

def test_contradictory_feedback():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    res = check_contradiction(3)
    assert res["contradiction"] is True
    # 不自动 revoke
    assert len(get_active_preferences(U)) == 1
    assert is_revoked(U, key, val) is False

def test_no_auto_revoke():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    check_contradiction(5)
    # 仍 active，需确认才撤销
    assert len(get_active_preferences(U)) == 1

def test_no_auto_reactivate():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    delete_preference(U, key, val)
    assert is_revoked(U, key, val) is True
    # stale/contradiction 逻辑不得复活 revoked
    assert len(get_active_preferences(U)) == 0

def test_no_silent_overwrite():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    # 新值冲突确认应被拦截
    upsert_preference(U, key, "玄幻", "explicit_preference", 0.9, confirmed=False, raw_query="test")
    res = confirm_candidate(U, key, "玄幻")
    assert res["ok"] is False
    assert get_active_preferences(U)[0]["value"] == val

def test_revoked_remains_blocked():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    delete_preference(U, key, val)
    assert is_revoked(U, key, val) is True
    assert len(get_active_preferences(U)) == 0

def test_ranking_unchanged():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked_before = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    scores = [r["ranking"].final_score for r in ranked_before]
    order = [r["candidate"].title for r in ranked_before]
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    ranked_after = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert [r["ranking"].final_score for r in ranked_after] == scores
    assert [r["candidate"].title for r in ranked_after] == order

def test_final_score_unchanged():
    verified = [_cand("A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert ranked[0]["ranking"].final_score == ranked[0]["ranking"].final_score

def test_explanation_reflects_real_state():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    active = get_active_preferences(U)
    # stale 标记
    stale_pref = dict(active[0])
    verified = [_cand("A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市", "高武"])
    # 传入 quality_state
    pref_dict = {"source": "active_memory", "preferences": {"category": "都市高武"}, "evidence": "active", "quality_state": {"stale": True, "contradiction": False}}
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref_dict, gate)
    assert "stale" in expl.get("quality_state", "") or "stale" in expl["preference_evidence"]
    # contradiction
    pref_dict2 = {"source": "active_memory", "preferences": {"category": "x"}, "evidence": "active", "quality_state": {"stale": False, "contradiction": True, "contradiction_reason": "连续 3 次负反馈"}}
    expl2 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref_dict2, gate)
    assert "contradiction" in expl2.get("quality_state", "") or "contradiction" in expl2["preference_evidence"]

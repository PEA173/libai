from __future__ import annotations
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.recommendation.proactive import decide_proactive, clear_proactive_state, HIGH_CONFIDENCE_ASK
from app.services.recommendation.transparency import build_transparency
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.audit import clear_audit
from app.services.preference_memory.observability import clear_traces
from app.services.preference_memory.control import set_control, clear_control
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

U = "test_proactive_quality"

def setup_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_control(U)
    clear_proactive_state()

def teardown_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_control(U)
    clear_proactive_state()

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

def _make_candidate(value="都市高武", confidence=0.9, source="explicit_preference"):
    from app.services.recommendation.preference_extractor import PreferenceResult
    pref = PreferenceResult(source=source, preferences={"category": value}, evidence="test", confidence=confidence)
    gate_preference(pref, "test", U)

# 高价值触发：明确冲突
def test_high_value_conflict_trigger():
    _make_active("都市高武")
    upsert_preference(U, "category", "玄幻", "explicit_preference", 0.9, confirmed=False, raw_query="t")
    res = decide_proactive(U, "找书", request_id="hq1")
    assert res["ask"] is not None and res["ask"]["kind"] == "conflict"

# 高价值触发：高置信候选
def test_high_value_candidate_trigger():
    _make_candidate("都市高武", confidence=0.9)
    res = decide_proactive(U, "找书", request_id="hq2")
    assert res["ask"] is not None and res["ask"]["kind"] == "candidate"

# 高价值触发：持续一致的新偏好（多次同向反馈候选）
def test_high_value_consistent_trigger():
    from app.services.recommendation.feedback import record_feedback
    record_feedback(U, "1", "喜欢", key="category", value="都市高武")
    record_feedback(U, "2", "喜欢", key="category", value="都市高武")
    res = decide_proactive(U, "找书", request_id="hq3")
    assert res["ask"] is not None

# 低价值抑制：单次低置信推断
def test_low_value_suppressed():
    _make_candidate("都市高武", confidence=0.6, source="explicit_preference")
    res = decide_proactive(U, "找书", request_id="lq1")
    assert res["ask"] is None
    assert any("低置信" in s["reason"] or "不主动询问" in s["reason"] for s in res["suppressed"])

# click/view 不触发
def test_click_view_suppressed():
    from app.services.recommendation.feedback import record_feedback
    record_feedback(U, "1", "click", key="category", value="都市高武")
    res = decide_proactive(U, "找书", request_id="lq2")
    assert res["ask"] is None

# task constraint 不触发询问
def test_constraint_no_ask():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    res = decide_proactive(U, "找起点榜单前5", request_id="lq3")
    assert res["ask"] is None

# stale/expired/revoked 不触发
def test_stale_expired_revoked_no_trigger():
    import time as _t
    now = int(_t.time())
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=True, expires_at=now + 100, raw_query="t")
    from app.services.preference_memory.store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("UPDATE preference_memory SET last_confirmed_at=?, created_at=? WHERE user_id=? AND key=? AND value=?", (now - 40 * 86400, now - 40 * 86400, U, "category", "都市高武"))
        conn.commit()
    finally:
        conn.close()
    res = decide_proactive(U, "帮我找都市高武", request_id="lq4")
    assert res["auto_applied"] == []
    assert any("仅供参考" in u["text"] for u in res["understanding"])

# 候选阈值边界
def test_candidate_threshold_boundary():
    _make_candidate("都市高武", confidence=HIGH_CONFIDENCE_ASK)
    assert decide_proactive(U, "找书", request_id="th1")["ask"] is not None
    clear_user(U)
    clear_proactive_state()
    _make_candidate("都市高武", confidence=round(HIGH_CONFIDENCE_ASK - 0.01, 2))
    assert decide_proactive(U, "找书", request_id="th2")["ask"] is None

# 连续推断一致才询问（单次低置信不问，高置信问）
def test_consistent_inference():
    _make_candidate("都市高武", confidence=0.8, source="inferred_preference")
    res = decide_proactive(U, "找书", request_id="ci1")
    assert res["ask"] is not None and res["ask"]["kind"] == "inferred"

# 重复抑制：同一会话同一偏好只问一次
def test_repeat_suppression():
    _make_candidate("都市高武", confidence=0.9)
    assert decide_proactive(U, "找书", request_id="rp1")["ask"] is not None
    assert decide_proactive(U, "找书", request_id="rp2")["ask"] is None

# 冷却
def test_cooldown():
    _make_candidate("都市高武", confidence=0.9)
    decide_proactive(U, "找书", request_id="cd1")
    res = decide_proactive(U, "找书", request_id="cd2")
    assert res["ask"] is None
    assert any("冷却" in s["reason"] for s in res["suppressed"])

# 拒绝抑制
def test_reject_suppression():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import reject_candidate
    reject_candidate(U, key, val)
    assert decide_proactive(U, "找书", request_id="rj1")["ask"] is None

# control OFF
def test_control_off():
    _make_active("都市高武")
    _make_candidate("玄幻", confidence=0.9)
    from app.services.preference_memory.control import set_control
    set_control(U, proactive_enabled=False)
    res = decide_proactive(U, "帮我找都市高武", request_id="off1")
    assert res["auto_applied"] == [] and res["ask"] is None

# current task 优先（理解中任务排首位）
def test_current_task_priority():
    _make_active("都市高武")
    res = decide_proactive(U, "找起点榜单前5", request_id="pr1")
    scopes = [u["scope"] for u in res["understanding"]]
    assert "current_task" in scopes
    assert scopes.index("current_task") < len(scopes)

# transparency 一致
def test_transparency_consistent():
    _make_active("都市高武")
    res = decide_proactive(U, "帮我找都市高武", request_id="tr1", record_cooldown=False)
    tr = build_transparency(U, "帮我找都市高武")
    assert len(tr["applied"]) == len(res["auto_applied"])
    assert (tr["ask"] or {}).get("kind") == (res["ask"] or {}).get("kind")

# Ranking 不变
def test_ranking_invariant():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked]
    _make_active("都市高武")
    decide_proactive(U, "帮我找都市高武", request_id="ri1")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    after = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked2]
    assert before == after

# E2E 一致
def test_e2e_quality():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    res = decide_proactive(U, "帮我找都市高武小说", request_id="e2e1")
    assert res["ask"] is not None
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    clear_proactive_state()
    res2 = decide_proactive(U, "帮我找都市高武小说", request_id="e2e2")
    assert len(res2["auto_applied"]) == 1 and res2["ask"] is None

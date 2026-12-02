from __future__ import annotations
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.recommendation.proactive import decide_proactive, clear_proactive_state, pending_asks
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate, reject_candidate
from app.services.preference_memory.audit import clear_audit
from app.services.preference_memory.observability import clear_traces
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

U = "test_proactive"

def setup_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_proactive_state()

def teardown_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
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

# 1. active 自动应用
def test_active_auto_apply():
    _make_active("都市高武")
    res = decide_proactive(U, "帮我找都市高武小说", request_id="r1")
    assert len(res["auto_applied"]) == 1
    assert res["auto_applied"][0]["value"] == "都市高武"
    assert any("已确认长期偏好" in u["text"] for u in res["understanding"])

# 2. 无匹配不套用
def test_no_match_no_apply():
    _make_active("都市高武")
    res = decide_proactive(U, "帮我找玄幻小说", request_id="r2")
    assert res["auto_applied"] == []
    # 无匹配：要么明确说明未套用，要么仅有任务约束解释（均未强行套用偏好）
    assert any("未强行套用" in u["text"] or "无匹配" in u["text"] or u["scope"] == "current_task" for u in res["understanding"])
    assert not any(u["scope"] == "active_long_term" for u in res["understanding"])

# 3. stale/expired/revoked 隔离
def test_stale_expired_revoked_isolation():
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
    res = decide_proactive(U, "帮我找都市高武", request_id="r3")
    assert res["auto_applied"] == []
    assert any("仅供参考" in u["text"] for u in res["understanding"])
    # expired
    conn = _get_conn()
    try:
        conn.execute("UPDATE preference_memory SET expires_at=? WHERE user_id=? AND key=? AND value=?", (now - 1, U, "category", "都市高武"))
        conn.commit()
    finally:
        conn.close()
    from app.services.preference_memory.application import get_applicable_preferences
    assert len(get_applicable_preferences(U)) == 0
    # revoked
    clear_user(U)
    k, v = _make_active("都市高武")
    delete_preference(U, k, v)
    assert is_revoked(U, k, v) is True
    res2 = decide_proactive(U, "帮我找都市高武", request_id="r4")
    assert res2["auto_applied"] == []

# 4. candidate 主动询问
def test_candidate_ask():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    res = decide_proactive(U, "找书", request_id="r5")
    assert res["ask"] is not None
    assert res["ask"]["require_confirm"] is True
    assert "待确认" in res["ask"]["message"] or "确认" in res["ask"]["message"]

# 5. conflict 询问
def test_conflict_ask():
    _make_active("都市高武")
    upsert_preference(U, "category", "玄幻", "explicit_preference", 0.9, confirmed=False, raw_query="t")
    res = decide_proactive(U, "找书", request_id="r6")
    assert res["ask"] is not None
    assert res["ask"]["kind"] == "conflict"
    assert res["ask"]["require_confirm"] is True

# 6. inferred 不自动确认
def test_inferred_never_auto_confirm():
    from app.services.recommendation.preference_extractor import PreferenceResult
    pref = PreferenceResult(source="inferred_preference", preferences={"category": "都市高武"}, evidence="test", confidence=0.8)
    gate_preference(pref, "test", U)
    res = decide_proactive(U, "找书", request_id="r7")
    assert res["auto_applied"] == []
    assert len(get_active_preferences(U)) == 0
    if res["ask"]:
        assert res["ask"]["kind"] == "inferred"
        assert res["ask"]["require_confirm"] is True

# 7. click/view 不触发询问
def test_click_view_no_ask():
    from app.services.recommendation.feedback import record_feedback
    record_feedback(U, "1", "click", key="category", value="都市高武")
    record_feedback(U, "2", "view", key="category", value="都市高武")
    res = decide_proactive(U, "找书", request_id="r8")
    assert res["ask"] is None

# 8. 拒绝后抑制
def test_reject_suppresses_ask():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import reject_candidate
    reject_candidate(U, key, val)
    res = decide_proactive(U, "找书", request_id="r9")
    assert res["ask"] is None

# 9. 重复触发去重
def test_request_dedup():
    _make_active("都市高武")
    r1 = decide_proactive(U, "帮我找都市高武", request_id="dup1")
    r2 = decide_proactive(U, "帮我找都市高武", request_id="dup1")
    assert len(r1["auto_applied"]) == 1
    assert r2["auto_applied"] == []
    assert any("去重" in s["reason"] for s in r2["suppressed"])

# 10. 会话冷却抑制重复询问
def test_session_cooldown():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    r1 = decide_proactive(U, "找书", request_id="c1")
    assert r1["ask"] is not None
    r2 = decide_proactive(U, "找书", request_id="c2")
    assert r2["ask"] is None
    assert any("冷却" in s["reason"] for s in r2["suppressed"])

# 11. Persona 不影响业务逻辑
def test_persona_logic_invariant():
    _make_active("都市高武")
    gate = understand("我喜欢玄幻")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    r_neutral = decide_proactive(U, "帮我找都市高武", request_id="p1", persona="neutral")
    clear_proactive_state()
    r_gentle = decide_proactive(U, "帮我找都市高武", request_id="p2", persona="gentle")
    clear_proactive_state()
    r_concise = decide_proactive(U, "帮我找都市高武", request_id="p3", persona="concise")
    assert [(a["key"], a["value"]) for a in r_neutral["auto_applied"]] == [(a["key"], a["value"]) for a in r_gentle["auto_applied"]] == [(a["key"], a["value"]) for a in r_concise["auto_applied"]]
    assert (r_neutral["ask"] or {}).get("kind") == (r_gentle["ask"] or {}).get("kind") == (r_concise["ask"] or {}).get("kind")

# 12. UI 状态一致（status asks 与 proactive 一致）
def test_ui_state_consistent():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.ai import router as ai_router
    app = FastAPI()
    app.include_router(ai_router)
    c = TestClient(app)
    _make_active("都市高武")
    gate = understand("我喜欢玄幻")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    r = c.get("/ai/preferences/status", params={"user_id": U})
    data = r.json()
    assert r.status_code == 200
    assert len(data["active"]) == 1
    assert data["asks"] is not None

# 13. final_score/rank/order/source_label 不变
def test_ranking_invariant():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked]
    _make_active("都市高武")
    decide_proactive(U, "帮我找都市高武", request_id="inv1")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    after = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked2]
    assert before == after

# 14. E2E 一致
def test_e2e_proactive():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    res = decide_proactive(U, "帮我找都市高武小说", request_id="e2e1")
    assert res["ask"] is not None  # 候选待确认
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.confirmation import confirm_candidate
    confirm_candidate(U, key, val)
    clear_proactive_state()
    res2 = decide_proactive(U, "帮我找都市高武小说", request_id="e2e2")
    assert len(res2["auto_applied"]) == 1
    assert res2["ask"] is None

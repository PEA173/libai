from __future__ import annotations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.ai import router as ai_router
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation
from app.services.recommendation.transparency import build_transparency
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.audit import clear_audit
from app.services.preference_memory.observability import clear_traces
from app.services.preference_memory.control import clear_control
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates
import time

app = FastAPI()
app.include_router(ai_router)
client = TestClient(app)

U = "test_transparency"

def setup_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_control(U)
    from app.services.recommendation.proactive import clear_proactive_state
    clear_proactive_state()

def teardown_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_control(U)
    from app.services.recommendation.proactive import clear_proactive_state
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

# 1. why applied
def test_why_applied():
    _make_active("都市高武")
    tr = build_transparency(U, "帮我找都市高武")
    assert len(tr["applied"]) == 1
    a = tr["applied"][0]
    assert a["status"] == "active"
    assert "为什么匹配" in a["why_matched"] or "匹配" in a["why_matched"]
    assert a["quality"] is not None

# 2. why not applied
def test_why_not_applied():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    tr = build_transparency(U, "找书")
    reasons = " ".join(n["reason"] for n in tr["not_applied"])
    assert "candidate" in reasons or "确认" in reasons
    assert len(tr["applied"]) == 0

# 3. why asked
def test_why_asked():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    tr = build_transparency(U, "找书")
    assert tr["ask"] is not None
    # 严禁写成“已记住/已经记住”（把候选冒充为已确认偏好）
    assert "已经记住" not in (tr["ask"]["message"] + tr["ask"].get("note", ""))
    assert "已记住" not in (tr["ask"]["message"] + tr["ask"].get("note", ""))
    assert tr["ask"]["require_confirm"] is True

# 4. why not asked
def test_why_not_asked():
    tr = build_transparency(U, "找书")
    # 无候选： Halk suppressed 为空或透明
    assert isinstance(tr["not_asked"], list)

def test_why_not_asked_low_confidence():
    from app.services.recommendation.preference_extractor import PreferenceResult
    pref = PreferenceResult(source="inferred_preference", preferences={"category": "都市高武"}, evidence="test", confidence=0.6)
    gate_preference(pref, "test", U)
    # 低置信推断 confidence<0.85 且非 inferred 高置信 → 可能被抑制
    tr = build_transparency(U, "找书")
    assert isinstance(tr["not_asked"], list)

# 5. task/preference 区分
def test_task_preference_distinction():
    _make_active("都市高武")
    tr = build_transparency(U, "找起点榜单前5")
    scopes = [u["scope"] for u in tr["understanding"]]
    assert "current_task" in scopes
    assert not any("你的长期偏好" in u["text"] and "榜单" in u["text"] for u in tr["understanding"])

# 6. inferred/candidate 区分
def test_inferred_candidate_distinction():
    from app.services.recommendation.preference_extractor import PreferenceResult
    pref = PreferenceResult(source="inferred_preference", preferences={"category": "都市高武"}, evidence="test", confidence=0.8)
    gate_preference(pref, "test", U)
    tr = build_transparency(U, "找书")
    assert tr["ask"] is not None
    assert tr["ask"]["kind"] == "inferred"

# 7. stale/expired/revoked 真实状态
def test_real_states():
    now = int(time.time())
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=True, expires_at=now + 100, raw_query="t")
    from app.services.preference_memory.store import _get_conn
    conn = _get_conn()
    try:
        conn.execute("UPDATE preference_memory SET last_confirmed_at=?, created_at=? WHERE user_id=? AND key=? AND value=?", (now - 40 * 86400, now - 40 * 86400, U, "category", "都市高武"))
        conn.commit()
    finally:
        conn.close()
    tr = build_transparency(U, "帮我找都市高武")
    assert len(tr["applied"]) == 0  # stale 不应用
    assert any(n["status"] == "active" and "stale" in n["reason"] or "仅供参考" in n["reason"] for n in tr["not_applied"])
    # revoked
    clear_user(U)
    k, v = _make_active("都市高武")
    delete_preference(U, k, v)
    tr2 = build_transparency(U, "帮我找都市高武")
    assert any(n["status"] == "revoked" for n in tr2["not_applied"])

# 8. control OFF 真实解释
def test_control_off_explanation():
    _make_active("都市高武")
    from app.services.preference_memory.control import set_control
    set_control(U, proactive_enabled=False)
    tr = build_transparency(U, "帮我找都市高武")
    assert tr["applied"] == []
    assert "关闭" in tr["control_note"]

# 9. audit/UI/Application 一致
def test_audit_ui_application_consistent():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    ui_active = {(p["key"], p["value"]) for p in r.json()["active"]}
    from app.services.preference_memory.application import get_applicable_preferences
    app_active = {(p["key"], p["value"]) for p in get_applicable_preferences(U)}
    assert ui_active == app_active
    from app.services.preference_memory.audit import get_audit_trail
    trail = get_audit_trail(U, "category", "都市高武")
    assert any(e["to_status"] == "active" for e in trail)

# 10. privacy boundary
def test_privacy_boundary():
    _make_active("都市高武")
    r = client.get("/ai/preferences/transparency", params={"user_id": U, "query": "帮我找都市高武"})
    assert r.status_code == 200
    import json
    body = json.dumps(r.json(), ensure_ascii=False)
    assert "raw_query" not in r.json()["applied"][0] if r.json()["applied"] else True
    # transparency 不得含 snippet/原文内容
    assert "snippet" not in body

# 11. Ranking 不变
def test_ranking_invariant():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked]
    _make_active("都市高武")
    build_transparency(U, "帮我找都市高武")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    after = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked2]
    assert before == after

# 12. final_score/rank/order/source_label 不变
def test_all_ranking_fields_invariant():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    o0 = [(r["ranking"].rank, r["ranking"].final_score, r["ranking"].source_label) for r in ranked]
    build_transparency(U, "找都市高武")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    assert [(r["ranking"].rank, r["ranking"].final_score, r["ranking"].source_label) for r in ranked2] == o0

# 13. E2E transparency consistency
def test_e2e_transparency():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    tr = build_transparency(U, "帮我找都市高武")
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "用户明确偏好" in expl["preference_evidence"]
    assert len(tr["applied"]) == 1
    assert [x["candidate"].title for x in ranked] == ["A", "B"]

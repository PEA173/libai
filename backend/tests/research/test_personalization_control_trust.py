from __future__ import annotations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.ai import router as ai_router
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.recommendation.proactive import decide_proactive, clear_proactive_state
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.control import get_control, set_control, clear_control
from app.services.preference_memory.audit import clear_audit
from app.services.preference_memory.observability import clear_traces
from app.services.preference_memory.store import delete_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

app = FastAPI()
app.include_router(ai_router)
client = TestClient(app)

U = "test_control_trust"

def setup_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_proactive_state()
    clear_control(U)

def teardown_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)
    clear_proactive_state()
    clear_control(U)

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

# 1. proactive ON 正常工作
def test_proactive_on_works():
    _make_active("都市高武")
    res = decide_proactive(U, "帮我找都市高武", request_id="on1")
    assert len(res["auto_applied"]) == 1

# 2. proactive OFF 完全停止
def test_proactive_off_stops():
    _make_active("都市高武")
    set_control(U, proactive_enabled=False)
    res = decide_proactive(U, "帮我找都市高武", request_id="off1")
    assert res["auto_applied"] == []
    assert res["ask"] is None
    # 经接口同样生效
    r = client.post("/ai/preferences/proactive", json={"user_id": U, "query": "帮我找都市高武", "request_id": "off2"})
    assert r.json()["auto_applied"] == [] and r.json()["ask"] is None

# 3. ask OFF 不主动询问
def test_ask_off_no_ask():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    set_control(U, ask_enabled=False)
    res = decide_proactive(U, "找书", request_id="askoff1")
    assert res["ask"] is None
    assert any("关闭主动询问" in s["reason"] or "询问" in s["reason"] for s in res["suppressed"])

# 4. Drawer 手动确认仍可用（开关不影响手动路径）
def test_manual_confirm_still_works():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    set_control(U, proactive_enabled=False, ask_enabled=False)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    r = client.post("/ai/preferences/confirm", json={"user_id": U, "key": key, "value": val})
    assert r.json()["success"] is True
    assert len(get_active_preferences(U)) == 1

# 5. active 透明展示
def test_active_transparent():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    data = r.json()
    assert data["active"][0]["display"] == "你的长期偏好"
    assert "control" in data

# 6. source/status/quality/audit 一致
def test_source_status_quality_audit():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    item = r.json()["active"][0]
    assert item["source"] == "explicit_preference"
    assert item["status"] == "active"
    assert "quality" in item
    from app.services.preference_memory.audit import get_audit_trail
    trail = get_audit_trail(U, item["key"], item["value"])
    assert any(e["to_status"] == "active" for e in trail)

# 7. OFF 不删除 Memory
def test_off_keeps_memory():
    _make_active("都市高武")
    set_control(U, proactive_enabled=False)
    assert len(get_active_preferences(U)) == 1

# 8. OFF 期间不产生主动行为
def test_off_no_proactive_behavior():
    _make_active("都市高武")
    gate = understand("我喜欢玄幻")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    set_control(U, proactive_enabled=False)
    res = decide_proactive(U, "帮我找都市高武", request_id="offb1")
    assert res["auto_applied"] == [] and res["ask"] is None

# 9. ON 后不补发历史询问（不自动确认旧 candidate）
def test_on_no_backfill():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    set_control(U, proactive_enabled=False)
    set_control(U, proactive_enabled=True)
    assert len(get_active_preferences(U)) == 0  # 仍为候选，未被自动确认

# 10. revoked 不恢复
def test_revoked_stays():
    k, v = _make_active("都市高武")
    set_control(U, proactive_enabled=True)
    from app.services.preference_memory.store import delete_preference as _del
    _del(U, k, v)
    assert is_revoked(U, k, v) is True
    res = decide_proactive(U, "帮我找都市高武", request_id="rev1")
    assert res["auto_applied"] == []

# 11. candidate 不自动 active
def test_candidate_never_auto_active():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    decide_proactive(U, "帮我找都市高武", request_id="cand1")
    assert len(get_active_preferences(U)) == 0

# 12. Ranking 不变
def test_ranking_invariant():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked]
    _make_active("都市高武")
    set_control(U, proactive_enabled=False)
    set_control(U, proactive_enabled=True)
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    after = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked2]
    assert before == after

# 13. final_score/rank/order/source_label 不变（开关翻转前后）
def test_control_toggle_ranking_stable():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    o0 = [(r["ranking"].rank, r["ranking"].final_score) for r in ranked]
    set_control(U, proactive_enabled=False)
    set_control(U, ask_enabled=False)
    set_control(U, proactive_enabled=True, ask_enabled=True)
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    assert [(r["ranking"].rank, r["ranking"].final_score) for r in ranked2] == o0

# 14. Persona 不越权
def test_persona_no_escalation():
    _make_active("都市高武")
    r1 = decide_proactive(U, "帮我找都市高武", request_id="pp1", persona="neutral")
    clear_proactive_state()
    r2 = decide_proactive(U, "帮我找都市高武", request_id="pp2", persona="gentle")
    assert [(a["key"], a["value"]) for a in r1["auto_applied"]] == [(a["key"], a["value"]) for a in r2["auto_applied"]]
    assert (r1["ask"] or {}).get("kind") == (r2["ask"] or {}).get("kind")

# 15. E2E 一致
def test_e2e_control():
    r = client.post("/ai/preferences/control", json={"user_id": U, "proactive_enabled": False})
    assert r.json()["control"]["proactive_enabled"] is False
    _make_active("都市高武")
    res = decide_proactive(U, "帮我找都市高武", request_id="e2e1")
    assert res["auto_applied"] == []
    client.post("/ai/preferences/control", json={"user_id": U, "proactive_enabled": True})
    clear_proactive_state()
    res2 = decide_proactive(U, "帮我找都市高武", request_id="e2e2")
    assert len(res2["auto_applied"]) == 1
    assert len(get_active_preferences(U)) == 1

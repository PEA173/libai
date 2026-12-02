from __future__ import annotations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.ai import router as ai_router
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked
from app.services.preference_memory.audit import get_audit_trail, clear_audit
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

app = FastAPI()
app.include_router(ai_router)
client = TestClient(app)

U = "test_ux_control"

def setup_function(_):
    clear_user(U)
    clear_audit(U)

def teardown_function(_):
    clear_user(U)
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

# 1. active 正确展示
def test_ux_active_display():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    assert r.status_code == 200
    data = r.json()
    assert data["success"] is True
    assert len(data["active"]) == 1
    assert data["active"][0]["display"] == "你的长期偏好"

# 2. candidate 显示待确认
def test_ux_candidate_pending():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    r = client.get("/ai/preferences/status", params={"user_id": U})
    data = r.json()
    assert len(data["active"]) == 0
    assert len(data["candidates"]) == 1
    assert "待确认" in data["candidates"][0]["display"]
    assert "已记住" not in data["candidates"][0]["display"]

# 3. inferred 显示系统推断
def test_ux_inferred_display():
    from app.services.recommendation.preference_extractor import PreferenceResult
    pref = PreferenceResult(source="inferred_preference", preferences={"category": "都市高武"}, evidence="test", confidence=0.8)
    gate_preference(pref, "test", U)
    r = client.get("/ai/preferences/status", params={"user_id": U})
    data = r.json()
    assert any("系统推断" in c["display"] for c in data["candidates"])
    assert not any(c["display"] == "你的长期偏好" for c in data["candidates"])

# 4. constraint 显示本次任务要求（不展示为偏好）
def test_ux_constraint_display():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    gate_preference(pref, gate.normalized_text, U)
    r = client.get("/ai/preferences/status", params={"user_id": U})
    data = r.json()
    assert len(data["active"]) == 0
    assert len(data["candidates"]) == 0

# 5. confirm → active
def test_ux_confirm_to_active():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    r = client.post("/ai/preferences/confirm", json={"user_id": U, "key": key, "value": val})
    assert r.json()["success"] is True
    assert len(get_active_preferences(U)) == 1

# 6. reject → rejected
def test_ux_reject():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    r = client.post("/ai/preferences/reject", json={"user_id": U, "key": key, "value": val})
    assert r.json()["success"] is True
    assert len(get_active_preferences(U)) == 0

# 7. update → candidate → confirm
def test_ux_update_flow():
    key, val = _make_active("都市高武")
    r = client.post("/ai/preferences/update", json={"user_id": U, "key": key, "new_value": "玄幻"})
    data = r.json()
    assert data["success"] is True
    assert data["needs_confirm"] is True
    # 原值仍 active，新值待确认
    assert get_active_preferences(U)[0]["value"] == "都市高武"
    r2 = client.post("/ai/preferences/confirm", json={"user_id": U, "key": key, "value": "玄幻"})
    # 冲突存在时确认应被拦截
    assert r2.json()["success"] is False

# 8. revoke → revoked 立即失效
def test_ux_revoke():
    key, val = _make_active("都市高武")
    r = client.post("/ai/preferences/revoke", json={"user_id": U, "key": key, "value": val})
    assert r.json()["success"] is True
    assert len(get_active_preferences(U)) == 0
    assert is_revoked(U, key, val) is True

# 9. revoked 永久不可恢复
def test_ux_revoked_permanent():
    key, val = _make_active("都市高武")
    client.post("/ai/preferences/revoke", json={"user_id": U, "key": key, "value": val})
    r = client.post("/ai/preferences/confirm", json={"user_id": U, "key": key, "value": val})
    assert r.json()["success"] is False

# 10. expired 不可直接确认
def test_ux_expired_block():
    import time as _t
    now = int(_t.time())
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=False, expires_at=now - 1, raw_query="t")
    r = client.post("/ai/preferences/confirm", json={"user_id": U, "key": "category", "value": "都市高武"})
    assert r.json()["success"] is False

# 11. stale 透明显示
def test_ux_stale_transparent():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    data = r.json()
    assert "quality" in data["active"][0]
    assert "stale" not in data["active"][0]["quality"] or "fresh" in data["active"][0]["quality"]

# 12. contradiction 透明显示
def test_ux_contradiction_transparent():
    _make_active("都市高武")
    pref_dict = {"source": "active_memory", "preferences": {"category": "都市高武"}, "evidence": "active", "quality_state": {"stale": False, "contradiction": True, "contradiction_reason": "连续 3 次负反馈"}}
    gate = understand("找都市高武")
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref_dict, gate)
    assert "contradiction" in expl.get("quality_state", "") or "contradiction" in expl["preference_evidence"]

# 13. feedback 不直接 active
def test_ux_feedback_not_active():
    r = client.post("/ai/preferences/feedback", json={"user_id": U, "candidate_id": "1", "action": "喜欢", "key": "category", "value": "都市高武"})
    data = r.json()
    assert data["success"] is True
    assert data["confirmed"] is False
    assert len(get_active_preferences(U)) == 0

# 14. click/view 不进入 preference
def test_ux_click_view_none():
    r = client.post("/ai/preferences/feedback", json={"user_id": U, "candidate_id": "1", "action": "click", "key": "category", "value": "都市高武"})
    assert r.json()["feedback_type"] == "behavior_signal"
    assert len(get_active_preferences(U)) == 0
    r2 = client.get("/ai/preferences/status", params={"user_id": U})
    assert len(r2.json()["candidates"]) == 0

# 15. UI 操作不改变 final_score
def test_ux_no_final_score_change():
    verified = [_cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True})]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    s0 = ranked[0]["ranking"].final_score
    _make_active("都市高武")
    client.post("/ai/preferences/revoke", json={"user_id": U, "key": "category", "value": "都市高武"})
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    assert ranked2[0]["ranking"].final_score == s0

# 16. 不改变 rank/order
def test_ux_no_rank_order_change():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    o0 = [r["candidate"].title for r in ranked]
    _make_active("玄幻")
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    assert [r["candidate"].title for r in ranked2] == o0

# 17. source_label 一致
def test_ux_source_label_stable():
    gate = understand("给我找起点榜单前5")
    verified = [_cand("A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat": 10000})]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    assert "官方" in ranked[0]["ranking"].source_label

# 18. explanation 与 source 一致
def test_ux_explanation_consistent():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "用户明确偏好" in expl["preference_evidence"]
    assert "你喜欢起点" not in expl["preference_evidence"]

# 19. audit 与 UI 状态一致
def test_ux_audit_ui_consistent():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    ui_active = {(p["key"], p["value"]) for p in r.json()["active"]}
    db_active = {(p["key"], p["value"]) for p in get_active_preferences(U)}
    assert ui_active == db_active
    trail = get_audit_trail(U, "category", "都市高武")
    assert any(e["to_status"] == "active" for e in trail)

# 20. E2E 一致
def test_ux_e2e():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    client.post("/ai/preferences/confirm", json={"user_id": U, "key": key, "value": val})
    r = client.get("/ai/preferences/status", params={"user_id": U})
    assert r.json()["active"][0]["display"] == "你的长期偏好"
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    aligned = align_preference_with_ranking(pref, ranked)
    assert [x["candidate"].title for x in aligned] == [x["candidate"].title for x in ranked]

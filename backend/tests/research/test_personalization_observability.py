from __future__ import annotations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.ai import router as ai_router
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.recommendation.effect import snapshot_ranking
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate
from app.services.preference_memory.application import get_applicable_preferences
from app.services.preference_memory.observability import (
    trace_application, trace_exclusion, get_traces, clear_traces,
    verify_attribution, verify_state_consistency, verify_no_false_applied,
)
from app.services.preference_memory.audit import clear_audit
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates
import time

app = FastAPI()
app.include_router(ai_router)
client = TestClient(app)

U = "test_observability"

def setup_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)

def teardown_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)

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

# 1. active 实际应用 trace
def test_active_trace():
    _make_active("都市高武")
    applied = get_applicable_preferences(U)
    res = trace_application(U, applied, ["A", "B"])
    assert res["recorded"] == 1
    traces = get_traces(U)
    assert len(traces) == 1
    assert traces[0]["applied"] == 1
    assert traces[0]["source"] == "explicit_preference"

# 2. candidate 排除 trace
def test_candidate_exclusion_trace():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    res = trace_exclusion(U, "category", "都市高武", "explicit_preference", "candidate 未确认，不得应用")
    assert res["recorded"] == 1
    assert get_traces(U)[0]["applied"] == 0

# 3. inferred 排除 trace
def test_inferred_exclusion_trace():
    res = trace_exclusion(U, "category", "都市高武", "inferred_preference", "推断偏好未确认，不得应用")
    assert res["recorded"] == 1
    assert "inferred" in get_traces(U)[0]["source"]

# 4. expired/revoked 排除 trace
def test_expired_revoked_exclusion_trace():
    key, val = _make_active("都市高武")
    delete_preference(U, key, val)
    assert is_revoked(U, key, val) is True
    res = trace_exclusion(U, key, val, "explicit_preference", "revoked 永久阻断，不得应用")
    assert res["recorded"] == 1
    assert len(get_applicable_preferences(U)) == 0

# 5. constraint 排除 trace
def test_constraint_exclusion_trace():
    res = trace_exclusion(U, "platform", "起点", "explicit_constraint", "任务约束仅当前请求，不进入长期应用")
    assert res["recorded"] == 1

# 6. explanation attribution
def test_explanation_attribution():
    _make_active("都市高武")
    gate = understand("找都市高武")
    verified = [_cand("A")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    pref_dict = {"source": "active_memory", "preferences": {"category": "都市高武"}, "evidence": "active"}
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref_dict, gate)
    assert verify_attribution(U, expl)["ok"] is True
    # 无 active 却声称长期偏好 → 失败
    clear_user(U)
    assert verify_attribution(U, expl)["ok"] is False

# 7. UI/Audit/Application 一致
def test_state_consistency():
    _make_active("都市高武")
    r = client.get("/ai/preferences/status", params={"user_id": U})
    ui_active = [{"key": p["key"], "value": p["value"]} for p in r.json()["active"]]
    assert verify_state_consistency(U, ui_active)["ok"] is True

# 8. revoke 后无假应用记录
def test_no_false_applied_after_revoke():
    key, val = _make_active("都市高武")
    applied = get_applicable_preferences(U)
    trace_application(U, applied, ["A"])
    delete_preference(U, key, val)
    assert verify_no_false_applied(U, get_applicable_preferences(U))["ok"] is True
    assert len(get_applicable_preferences(U)) == 0

# 9. duplicate trace 去重
def test_duplicate_trace_dedup():
    _make_active("都市高武")
    applied = get_applicable_preferences(U)
    r1 = trace_application(U, applied, ["A", "B"])
    r2 = trace_application(U, applied, ["A", "B"])
    assert r1["recorded"] == 1
    assert r2["recorded"] == 0
    assert r2["skipped"] == 1
    assert len(get_traces(U)) == 1

# 10. privacy 字段边界
def test_privacy_fields():
    _make_active("都市高武")
    applied = get_applicable_preferences(U)
    trace_application(U, applied, ["A"])
    t = get_traces(U)[0]
    allowed = {"user_id", "key", "value", "source", "status", "quality", "matched", "conflict", "applied", "reason", "ts"}
    assert set(t.keys()) <= allowed
    assert "raw_query" not in t
    assert "snippet" not in t

# 11. final_score 不变
def test_final_score_invariant():
    verified = [_cand("A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat": 5000, "has_structured": True})]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    s0 = ranked[0]["ranking"].final_score
    _make_active("都市高武")
    applied = get_applicable_preferences(U)
    trace_application(U, applied, ["A"])
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    assert ranked2[0]["ranking"].final_score == s0

# 12. rank/order 不变
def test_rank_order_invariant():
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, "找都市高武", ["都市"])
    o0 = [r["candidate"].title for r in ranked]
    _make_active("玄幻")
    applied = get_applicable_preferences(U)
    trace_application(U, applied, o0)
    ranked2 = rank_candidates(verified, "找都市高武", ["都市"])
    assert [r["candidate"].title for r in ranked2] == o0

# 13. source_label 不变
def test_source_label_invariant():
    gate = understand("给我找起点榜单前5")
    verified = [_cand("A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat": 10000})]
    ranked = rank_candidates(verified, gate.normalized_text, ["榜单"])
    label0 = ranked[0]["ranking"].source_label
    _make_active("都市高武")
    trace_application(U, get_applicable_preferences(U), ["A"])
    ranked2 = rank_candidates(verified, gate.normalized_text, ["榜单"])
    assert ranked2[0]["ranking"].source_label == label0

# 14. E2E trace 完整
def test_e2e_trace_complete():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    applied = get_applicable_preferences(U)
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    aligned = align_preference_with_ranking(pref, ranked)
    trace_application(U, applied, [r["candidate"].title for r in aligned])
    expl = build_explanation(aligned[0]["candidate"], aligned[0]["ranking"], pref, gate)
    assert verify_attribution(U, expl)["ok"] is True
    r = client.get("/ai/preferences/trace", params={"user_id": U})
    assert r.status_code == 200
    assert len(r.json()["traces"]) >= 1
    assert [x["candidate"].title for x in aligned] == [x["candidate"].title for x in ranked]

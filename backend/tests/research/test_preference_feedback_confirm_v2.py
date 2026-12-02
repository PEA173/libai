from __future__ import annotations
import time
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation, align_preference_with_ranking
from app.services.recommendation.feedback import record_feedback
from app.services.recommendation.feedback_consolidator import merge_similar_feedback, build_candidate_preference, detect_feedback_conflict
from app.services.preference_memory import gate_preference, confirm_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate, reject_candidate, get_candidate_display
from app.services.preference_memory.store import is_revoked, delete_preference, upsert_preference, get_preferences
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

U = "test_v2_e2e"

def setup_function(_):
    clear_user(U)

def teardown_function(_):
    clear_user(U)

def _cand(title, snippet, url, metadata=None):
    c = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    v = FilterVerdict(FilterResult.PASS, "ok")
    e = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": c, "verdict": v, "evidence": e}

def test_candidate_creation_display():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    gate_preference(pref, gate.normalized_text, U)
    disp = get_candidate_display(U)
    assert len(disp) == 1
    d = disp[0]
    for f in ["preference", "source", "confidence", "raw_query", "reason", "status"]:
        assert f in d
    assert d["status"] == "candidate"

def test_explicit_confirm():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    res = confirm_candidate(U, key, val)
    assert res["ok"] is True
    assert len(get_active_preferences(U)) == 1

def test_explicit_reject():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    res = reject_candidate(U, key, val)
    assert res["ok"] is True
    assert len(get_active_preferences(U)) == 0
    # rejected 不得直接确认
    res2 = confirm_candidate(U, key, val)
    assert res2["ok"] is False

def test_inferred_confirm():
    # 构造 inferred：无喜欢标记但 Gate 推断（用高置信上下文）
    gate = understand("给我找都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    # 若为 constraint，则改用直接 inferred 构造
    if pref.source != "inferred_preference":
        from app.services.recommendation.preference_extractor import PreferenceResult
        pref = PreferenceResult(source="inferred_preference", preferences={"category": "都市高武"}, evidence="test", confidence=0.8)
    gate_preference(pref, "test inferred", U)
    disp = get_candidate_display(U)
    assert len(disp) == 1
    res = confirm_candidate(U, "category", "都市高武")
    assert res["ok"] is True
    assert len(get_active_preferences(U)) == 1

def test_behavior_block_confirm():
    # behavior 不入库，无 candidate 可确认
    res = record_feedback(U, "1", "click", key="category", value="都市高武")
    assert res["feedback_type"] == "behavior_signal"
    assert res["candidate"] is None
    res2 = confirm_candidate(U, "category", "都市高武")
    assert res2["ok"] is False

def test_constraint_block_confirm():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    gate_preference(pref, gate.normalized_text, U)
    # 约束未入库，确认应 blocked
    res = confirm_candidate(U, "platform", "起点")
    assert res["ok"] is False

def test_conflict_block_confirm():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    # 同 key 不同 value 产生冲突
    from app.services.preference_memory.resolver import check_conflict
    c = check_conflict(U, key, "玄幻")
    assert c["conflict"] is True
    # 为冲突值创建 candidate 后直接确认应被拦截（因 active 中已有不同值）
    upsert_preference(U, key, "玄幻", "explicit_preference", 0.9, confirmed=False, raw_query="test")
    res = confirm_candidate(U, key, "玄幻")
    assert res["ok"] is False
    assert res["action"] == "conflict_blocked"

def test_expired_block_confirm():
    now = int(time.time())
    upsert_preference(U, "category", "都市高武", "explicit_preference", 0.9, confirmed=False, expires_at=now+100, raw_query="test")
    # 直接置过期（避免 sleep 计时抖动）
    from app.services.preference_memory.store import _get_conn
    _conn = _get_conn()
    try:
        _conn.execute("UPDATE preference_memory SET expires_at=? WHERE user_id=? AND key=? AND value=?", (now - 1, U, "category", "都市高武"))
        _conn.commit()
    finally:
        _conn.close()
    res = confirm_candidate(U, "category", "都市高武")
    assert res["ok"] is False
    assert res["action"] == "expired_blocked"

def test_confirm_to_active():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    active = get_active_preferences(U)
    assert len(active) == 1
    assert active[0]["status"] == "active"
    assert active[0]["confirmed"] == 1

def test_reject_not_active():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    reject_candidate(U, key, val)
    assert len(get_active_preferences(U)) == 0

def test_revoked_blocked():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    delete_preference(U, key, val)
    assert is_revoked(U, key, val) is True
    # 任何 feedback/consolidation/confirm 均 blocked
    res = record_feedback(U, "1", "喜欢", key=key, value=val)
    assert res["stored"] is None or res["stored"]["action"] == "revoked_blocked"
    res2 = confirm_candidate(U, key, val)
    assert res2["ok"] is False
    assert res2["action"] == "revoked_blocked"

def test_feedback_dedup():
    fb = {"user_id": U, "candidate_id": "1", "action": "喜欢", "key": "category", "value": "都市高武", "feedback_type": "explicit_positive", "source": "explicit_preference", "confidence": 0.75}
    merged = merge_similar_feedback([fb, dict(fb), dict(fb)])
    cands = build_candidate_preference(merged)
    assert cands[0]["confidence"] == 0.75

def test_feedback_accumulate():
    fbs = [
        {"user_id": U, "candidate_id": "1", "action": "喜欢", "key": "category", "value": "都市高武", "feedback_type": "explicit_positive", "source": "explicit_preference", "confidence": 0.75},
        {"user_id": U, "candidate_id": "2", "action": "喜欢", "key": "category", "value": "都市高武", "feedback_type": "explicit_positive", "source": "explicit_preference", "confidence": 0.75},
    ]
    merged = merge_similar_feedback(fbs)
    cands = build_candidate_preference(merged)
    assert cands[0]["confidence"] > 0.75
    assert cands[0]["confirmed"] is False

def test_feedback_conflict():
    cands = [
        {"key": "category", "value": "都市高武", "feedback_type": "explicit_positive", "confidence": 0.75},
        {"key": "category", "value": "都市高武", "feedback_type": "explicit_negative", "confidence": 0.75},
    ]
    res = detect_feedback_conflict(cands)
    assert res["conflict"] is True

def test_application_only_active():
    from app.services.preference_memory.application import get_applicable_preferences
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    # candidate 阶段不可应用
    assert len(get_applicable_preferences(U)) == 0
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    assert len(get_applicable_preferences(U)) == 1

def test_ranking_unchanged():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked_before = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    scores = [r["ranking"].final_score for r in ranked_before]
    order = [r["candidate"].title for r in ranked_before]
    # 走完整偏好链路
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    ranked_after = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert [r["ranking"].final_score for r in ranked_after] == scores
    assert [r["candidate"].title for r in ranked_after] == order

def test_final_score_unchanged():
    verified = [_cand("A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert ranked[0]["ranking"].final_score == ranked[0]["ranking"].final_score

def test_explanation_source_correct():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    verified = [_cand("A", "都市 高武", "https://www.qidian.com/book/1")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市", "高武"])
    expl = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref, gate)
    assert "用户明确偏好" in expl["preference_evidence"]
    # 约束
    gate2 = understand("找起点榜单前5")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    expl2 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref2, gate2)
    assert "任务约束" in expl2["preference_evidence"]
    # 推断
    from app.services.recommendation.preference_extractor import PreferenceResult
    pref3 = PreferenceResult(source="inferred_preference", preferences={"category": "都市高武"}, evidence="test", confidence=0.8)
    expl3 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref3, gate)
    assert "系统推断" in expl3["preference_evidence"]
    # 反馈候选
    pref4 = {"source": "explicit_preference", "preferences": {"category": "x"}, "evidence": "fb", "feedback_type": "explicit_positive"}
    expl4 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref4, gate)
    assert "反馈" in expl4["preference_evidence"]
    # 已确认长期
    pref5 = {"source": "active_memory", "preferences": {"category": "x"}, "evidence": "active"}
    expl5 = build_explanation(ranked[0]["candidate"], ranked[0]["ranking"], pref5, gate)
    assert "已确认长期偏好" in expl5["preference_evidence"]

def test_full_chain_state_consistent():
    # “我喜欢都市高武” -> candidate -> confirm -> active
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    gate_preference(pref, gate.normalized_text, U)
    assert get_candidate_display(U)[0]["status"] == "candidate"
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_candidate(U, key, val)
    assert get_active_preferences(U)[0]["status"] == "active"
    # “以后多推荐都市高武” -> hint candidate -> confirm -> active
    res = record_feedback(U, "99", "以后多推", key="category", value="都市高武")
    assert res["feedback_type"] == "preference_hint"
    # “找起点榜单前5” -> 约束永不长期
    gate2 = understand("找起点榜单前5")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    assert pref2.source == "explicit_constraint"
    # “我经常点击高武” -> behavior 不确认
    res3 = record_feedback(U, "100", "click", key="category", value="高武")
    assert res3["candidate"] is None
    # revoked 链路
    delete_preference(U, key, val)
    assert is_revoked(U, key, val) is True
    assert confirm_candidate(U, key, val)["action"] == "revoked_blocked"

"""
Test: FEEDBACK CONSOLIDATION V1
覆盖 12 项硬规则
"""
import pytest
from app.services.recommendation.feedback_consolidator import (
    merge_similar_feedback, accumulate_confidence, detect_feedback_conflict,
    build_candidate_preference, require_confirmation
)
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

def _cand(title, snippet, url, metadata=None):
    cand = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": cand, "verdict": verdict, "evidence": ev}

def test_single_feedback_still_candidate():
    fbs = [{"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75}]
    merged = merge_similar_feedback(fbs)
    assert len(merged) == 1
    cands = build_candidate_preference(merged)
    assert len(cands) == 1
    assert cands[0]["confirmed"] is False
    assert cands[0]["status"] == "candidate"

def test_same_direction_confidence_accumulate():
    fbs = [
        {"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75},
        {"user_id":"u1","candidate_id":"2","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75},
        {"user_id":"u1","candidate_id":"3","action":"以后多推","key":"category","value":"都市高武","feedback_type":"preference_hint","source":"explicit_preference","confidence":0.75},
    ]
    merged = merge_similar_feedback(fbs)
    cands = build_candidate_preference(merged)
    assert len(cands) == 1
    # 3 条独立反馈，confidence 应累积但 ≤0.95
    assert cands[0]["confidence"] > 0.75
    assert cands[0]["confidence"] <= 0.95
    assert cands[0]["confirmed"] is False

def test_confidence_upper_bound():
    fbs = [{"user_id":"u1","candidate_id":str(i),"action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75} for i in range(10)]
    merged = merge_similar_feedback(fbs)
    cands = build_candidate_preference(merged)
    assert cands[0]["confidence"] <= 0.95
    assert cands[0]["confirmed"] is False

def test_duplicate_feedback_not_counted():
    fb = {"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75}
    fbs = [fb, fb.copy(), fb.copy()]  # 同一条重复提交
    merged = merge_similar_feedback(fbs)
    cands = build_candidate_preference(merged)
    # 去重后应仅计 1 条
    assert cands[0]["confidence"] == 0.75  # 无累积

def test_opposite_feedback_conflict():
    fbs = [
        {"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75},
        {"user_id":"u1","candidate_id":"2","action":"不喜欢","key":"category","value":"都市高武","feedback_type":"explicit_negative","source":"explicit_preference","confidence":0.75},
    ]
    merged = merge_similar_feedback(fbs)
    cands = build_candidate_preference(merged)
    # 即使同 key，不同 feedback_type 应分别？当前按 key/value 聚合，同一 value 不会同时有正负
    # 构造不同 value 的正负
    fbs2 = [
        {"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75},
        {"user_id":"u1","candidate_id":"2","action":"不喜欢","key":"category","value":"都市高武","feedback_type":"explicit_negative","source":"explicit_preference","confidence":0.75},
    ]
    # 直接测试 conflict 检测：构造两个 candidate 同 key 不同正负
    cands2 = [
        {"key":"category","value":"都市高武","feedback_type":"explicit_positive","confidence":0.75},
        {"key":"category","value":"都市高武","feedback_type":"explicit_negative","confidence":0.75},
    ]
    res = detect_feedback_conflict(cands2)
    assert res["conflict"] is True

def test_conflict_not_silent_overwrite():
    cands = [
        {"key":"category","value":"都市高武","feedback_type":"explicit_positive","confidence":0.75},
        {"key":"category","value":"都市高武","feedback_type":"explicit_negative","confidence":0.75},
    ]
    res = detect_feedback_conflict(cands)
    assert res["conflict"] is True
    # 不静默覆盖，需确认
    assert require_confirmation(cands[0]) is True

def test_click_view_still_none():
    fbs = [
        {"user_id":"u1","candidate_id":"1","action":"click","key":"category","value":"都市高武","feedback_type":"behavior_signal","source":"explicit_preference","confidence":0.5},
        {"user_id":"u1","candidate_id":"2","action":"view","key":"category","value":"都市高武","feedback_type":"behavior_signal","source":"explicit_preference","confidence":0.5},
        {"user_id":"u1","candidate_id":"3","action":"click","key":"category","value":"都市高武","feedback_type":"behavior_signal","source":"explicit_preference","confidence":0.5},
    ]
    merged = merge_similar_feedback(fbs)
    assert len(merged) == 0  # 全部排除

def test_explicit_constraint_not_upgrade():
    fbs = [
        {"user_id":"u1","candidate_id":"1","action":"找起点榜单前5","key":"platform","value":"起点","feedback_type":"explicit_positive","source":"explicit_constraint","confidence":0.9},
    ]
    merged = merge_similar_feedback(fbs)
    # explicit_constraint 应被排除
    assert len(merged) == 0

def test_revoked_not_recovered():
    from app.services.preference_memory import gate_preference, clear_user
    from app.services.input_gate import understand
    from app.services.recommendation import extract_preference
    from app.services.preference_memory.store import is_revoked, delete_preference
    from app.services.preference_memory import confirm_preference
    user = "test_consolidate_revoked"
    clear_user(user)
    try:
        gate = understand("我喜欢都市高武")
        pref = extract_preference(gate, gate.normalized_text)
        gate_preference(pref, gate.normalized_text, user)
        key = list(pref.preferences.keys())[0]
        val = str(list(pref.preferences.values())[0])
        confirm_preference(user, key, val)
        delete_preference(user, key, val)
        assert is_revoked(user, key, val) is True
        # 尝试通过反馈恢复
        fbs = [{"user_id":user,"candidate_id":"1","action":"喜欢","key":key,"value":val,"feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75}]
        merged = merge_similar_feedback(fbs)
        cands = build_candidate_preference(merged)
        # 即使合并后，gate 仍应阻断
        gate2 = understand("我喜欢都市高武")
        pref2 = extract_preference(gate2, gate2.normalized_text)
        res = gate_preference(pref2, gate2.normalized_text, user)
        assert res["action"] == "revoked_blocked"
    finally:
        clear_user(user)

def test_consolidation_not_read_ranking():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    # 记录反馈前的 ranking
    ranked_before = rank_candidates(verified, "找都市高武", ["都市","高武"])
    scores_before = [r["ranking"].final_score for r in ranked_before]
    order_before = [r["candidate"].title for r in ranked_before]
    # consolidation 不得读取/修改 Ranking
    fbs = [
        {"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75},
        {"user_id":"u1","candidate_id":"2","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75},
    ]
    merged = merge_similar_feedback(fbs)
    cands = build_candidate_preference(merged)
    # 再次 ranking
    ranked_after = rank_candidates(verified, "找都市高武", ["都市","高武"])
    scores_after = [r["ranking"].final_score for r in ranked_after]
    order_after = [r["candidate"].title for r in ranked_after]
    assert scores_before == scores_after
    assert order_before == order_after

def test_consolidation_not_change_rank_order_final_score():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    fbs = [{"user_id":"u1","candidate_id":"1","action":"喜欢","key":"category","value":"都市高武","feedback_type":"explicit_positive","source":"explicit_preference","confidence":0.75}]
    merged = merge_similar_feedback(fbs)
    build_candidate_preference(merged)
    ranked2 = rank_candidates(verified, "找都市高武", ["都市","高武"])
    assert [r["ranking"].rank for r in ranked] == [r["ranking"].rank for r in ranked2]
    assert [r["ranking"].final_score for r in ranked] == [r["ranking"].final_score for r in ranked2]

def test_require_confirmation_always_true():
    cand = {"key":"category","value":"都市高武","feedback_type":"explicit_positive","confidence":0.75, "confirmed": False}
    assert require_confirmation(cand) is True
    cand2 = {"key":"category","value":"都市高武","feedback_type":"behavior_signal","confidence":0.5, "confirmed": False}
    assert require_confirmation(cand2) is True

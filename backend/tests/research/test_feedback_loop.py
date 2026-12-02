"""
Test: RECOMMENDATION FEEDBACK LOOP V1
覆盖 10 项：四类反馈分类 + 候选生成 + 不改 Ranking
"""
import pytest
from app.services.recommendation.feedback import classify_feedback, feedback_to_preference_candidate, is_allowed_to_persist, record_feedback
from app.services.recommendation import extract_preference
from app.services.input_gate import understand
from app.services.preference_memory import clear_user, get_active_preferences
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

TEST_USER_FB = "test_feedback_user"

@pytest.fixture(autouse=True)
def clean():
    clear_user(TEST_USER_FB)
    clear_user("default")
    yield
    clear_user(TEST_USER_FB)
    clear_user("default")

def _cand(title, snippet, url, metadata=None):
    cand = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": cand, "verdict": verdict, "evidence": ev}

def test_like_explicit_positive_candidate():
    assert classify_feedback("喜欢") == "explicit_positive"
    assert classify_feedback("喜欢这本") == "explicit_positive"
    cand = feedback_to_preference_candidate({"action": "喜欢", "key": "category", "value": "都市高武", "feedback_type": "explicit_positive"})
    assert cand is not None
    assert cand["confirmed"] is False
    assert is_allowed_to_persist(cand) is True

def test_dislike_explicit_negative_candidate():
    assert classify_feedback("不喜欢") == "explicit_negative"
    cand = feedback_to_preference_candidate({"action": "不喜欢", "key": "category", "value": "都市高武", "feedback_type": "explicit_negative"})
    assert cand is not None
    assert is_allowed_to_persist(cand) is True

def test_preference_hint_many():
    assert classify_feedback("以后多推") == "preference_hint"
    assert classify_feedback("以后多推高武") == "preference_hint"
    cand = feedback_to_preference_candidate({"action": "以后多推", "key": "category", "value": "高武", "feedback_type": "preference_hint"})
    assert cand is not None
    assert is_allowed_to_persist(cand) is True

def test_preference_hint_less():
    assert classify_feedback("以后少推") == "preference_hint"
    cand = feedback_to_preference_candidate({"action": "以后少推", "key": "category", "value": "玄幻", "feedback_type": "preference_hint"})
    assert cand is not None
    assert is_allowed_to_persist(cand) is True

def test_click_behavior_signal_none():
    assert classify_feedback("click") == "behavior_signal"
    cand = feedback_to_preference_candidate({"action": "click", "key": "category", "value": "都市高武", "feedback_type": "behavior_signal"})
    assert cand is None
    assert is_allowed_to_persist(cand) is False

def test_view_behavior_signal_none():
    assert classify_feedback("view") == "behavior_signal"
    assert classify_feedback("浏览") == "behavior_signal"
    cand = feedback_to_preference_candidate({"action": "view", "key": "category", "value": "都市高武", "feedback_type": "behavior_signal"})
    assert cand is None

def test_feedback_not_change_final_score():
    verified = [
        _cand("都市高武A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("都市高武B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    ranked_before = rank_candidates(verified, "找都市高武", ["都市","高武"])
    scores_before = [r["ranking"].final_score for r in ranked_before]
    # 记录反馈
    record_feedback(TEST_USER_FB, "1", "喜欢", key="category", value="都市高武")
    ranked_after = rank_candidates(verified, "找都市高武", ["都市","高武"])
    scores_after = [r["ranking"].final_score for r in ranked_after]
    assert scores_before == scores_after

def test_feedback_not_change_rank_order():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    ranked_before = rank_candidates(verified, "找都市高武", ["都市","高武"])
    order_before = [r["candidate"].title for r in ranked_before]
    record_feedback(TEST_USER_FB, "1", "以后多推", key="category", value="高武")
    ranked_after = rank_candidates(verified, "找都市高武", ["都市","高武"])
    order_after = [r["candidate"].title for r in ranked_after]
    assert order_before == order_after

def test_candidate_not_auto_active():
    res = record_feedback(TEST_USER_FB, "1", "喜欢", key="category", value="都市高武")
    assert res["candidate"] is not None
    assert res["candidate"]["confirmed"] is False
    assert res["confirmed"] is False
    # Ranking 读取应为空（未确认）
    assert len(get_active_preferences(TEST_USER_FB)) == 0

def test_revoked_not_recovered_via_feedback():
    # 先创建并确认，再撤销
    from app.services.preference_memory import gate_preference, confirm_preference
    from app.services.preference_memory.store import delete_preference, is_revoked
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_FB)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_FB, key, val)
    delete_preference(TEST_USER_FB, key, val)
    assert is_revoked(TEST_USER_FB, key, val) is True
    # 尝试通过 feedback 恢复同一偏好
    res = record_feedback(TEST_USER_FB, "1", "喜欢", key=key, value=val)
    # 若底层 gate 拦截，应为 revoked_blocked
    assert res["stored"] is not None
    assert res["stored"]["action"] == "revoked_blocked" or len(get_active_preferences(TEST_USER_FB)) == 0

def test_ranking_before_after_equality():
    verified = [
        _cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1"),
        _cand("都市高武B", "都市 高武", "https://www.qidian.com/book/2"),
    ]
    gate = understand("给我找5本都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    ranked_before = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    # 反馈后
    record_feedback(TEST_USER_FB, "1", "click", key="category", value="都市高武")
    ranked_after = rank_candidates(verified, gate.normalized_text, ["都市","高武"])
    assert [r["ranking"].final_score for r in ranked_before] == [r["ranking"].final_score for r in ranked_after]
    assert [r["ranking"].rank for r in ranked_before] == [r["ranking"].rank for r in ranked_after]

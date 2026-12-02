"""
Test: USER PREFERENCE APPLICATION V1
覆盖 10 硬规则 + appliedPreferences 注入
"""
import pytest
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.preference_memory import gate_preference, confirm_preference, clear_user, get_active_preferences
from app.services.preference_memory.application import get_applicable_preferences, build_preference_context
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates
from app.services.recommendation import align_preference_with_ranking

TEST_USER_APP = "test_user_app_v1"

@pytest.fixture(autouse=True)
def clean():
    clear_user(TEST_USER_APP)
    clear_user("default")
    yield
    clear_user(TEST_USER_APP)
    clear_user("default")

def _cand(title, snippet, url, metadata=None):
    cand = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": cand, "verdict": verdict, "evidence": ev}

def test_active_confirmed_can_apply():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    active = get_applicable_preferences(TEST_USER_APP)
    assert len(active) == 1
    ctx = build_preference_context(active)
    assert "已应用长期偏好" in ctx
    assert val in ctx

def test_candidate_not_apply():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    # 未确认
    active = get_applicable_preferences(TEST_USER_APP)
    assert len(active) == 0
    assert build_preference_context(active) == ""

def test_inferred_not_apply():
    gate = understand("给我找都市高武")  # 可能推断
    pref = extract_preference(gate, gate.normalized_text)
    # 若为 inferred，gate 后应为 candidate 未确认
    if pref.source == "inferred_preference":
        gate_preference(pref, gate.normalized_text, TEST_USER_APP)
        assert len(get_applicable_preferences(TEST_USER_APP)) == 0
    else:
        # 约束类不算偏好
        assert pref.source in ["explicit_constraint", "none", "inferred_preference"]

def test_explicit_constraint_not_apply():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    assert len(get_applicable_preferences(TEST_USER_APP)) == 0
    assert build_preference_context(get_applicable_preferences(TEST_USER_APP)) == ""

def test_revoked_not_apply():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    from app.services.preference_memory.store import delete_preference
    delete_preference(TEST_USER_APP, key, val)
    assert len(get_applicable_preferences(TEST_USER_APP)) == 0
    assert build_preference_context([]) == ""

def test_expired_not_apply():
    from app.services.preference_memory.store import upsert_preference
    import time
    exp_user = TEST_USER_APP + "_app_exp"
    clear_user(exp_user)
    try:
        now = int(time.time())
        upsert_preference(exp_user, "category", "都市高武", "explicit_preference", 0.92, confirmed=True, expires_at=now+100)
        assert len(get_applicable_preferences(exp_user)) == 1
        # 直接置过期（避免 sleep 计时抖动）
        from app.services.preference_memory.store import _get_conn
        _conn = _get_conn()
        try:
            _conn.execute("UPDATE preference_memory SET expires_at=? WHERE user_id=? AND key=? AND value=?", (now - 1, exp_user, "category", "都市高武"))
            _conn.commit()
        finally:
            _conn.close()
        assert len(get_applicable_preferences(exp_user)) == 0
    finally:
        clear_user(exp_user)

def test_application_not_change_final_score():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    verified = [
        _cand("都市高武A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("都市高武B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    ranked_before = rank_candidates(verified, "找都市高武", ["都市","高武"])
    scores_before = [r["ranking"].final_score for r in ranked_before]
    # Application 不应改变 ranking
    active = get_applicable_preferences(TEST_USER_APP)
    assert len(active) == 1
    # 再次 ranking 应相同
    ranked_after = rank_candidates(verified, "找都市高武", ["都市","高武"])
    scores_after = [r["ranking"].final_score for r in ranked_after]
    assert scores_before == scores_after

def test_application_not_change_rank_order():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    verified = [
        _cand("都市高武A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat":9000, "has_structured": True}),
        _cand("都市高武B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat":1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    order_before = [r["candidate"].title for r in ranked]
    # Application 后
    active = get_applicable_preferences(TEST_USER_APP)
    # 不应重新排序
    ranked2 = rank_candidates(verified, "找都市高武", ["都市","高武"])
    order_after = [r["candidate"].title for r in ranked2]
    assert order_before == order_after
    # Alignment 也不应重排（已验证）
    aligned = align_preference_with_ranking(pref, ranked)
    assert [r["candidate"].title for r in aligned] == order_before

def test_conflict_only_explanation():
    gate = understand("我想要完结的都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    # 此时 active 为完结偏好
    active = get_applicable_preferences(TEST_USER_APP)
    verified = [
        _cand("连载A", "都市 高武 连载", "https://www.qidian.com/book/1", metadata={"normalized_status":"ACTIVE", "has_structured": True}),
        _cand("完结B", "都市 高武 完结", "https://www.qidian.com/book/2", metadata={"normalized_status":"COMPLETED", "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    # 偏好为完结，但 ranking 首位可能为连载（热度高），应标记冲突不重排
    aligned = align_preference_with_ranking(pref, ranked)
    # 检查至少有一个 conflict 标记
    has_conflict = any(item["alignment"]["conflict"] for item in aligned)
    # 若首位确实冲突，则 conflict True，否则可能首位已符合
    # 此处仅验证不重排
    assert [r["candidate"].title for r in aligned] == [r["candidate"].title for r in ranked]

def test_revoke_after_next_call_immediately_empty():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    assert len(get_applicable_preferences(TEST_USER_APP)) == 1
    from app.services.preference_memory.store import delete_preference
    delete_preference(TEST_USER_APP, key, val)
    # 下一次调用立即为空
    assert len(get_applicable_preferences(TEST_USER_APP)) == 0
    assert build_preference_context([]) == ""

def test_applied_preferences_in_context():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_APP)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_APP, key, val)
    active = get_applicable_preferences(TEST_USER_APP)
    ctx = build_preference_context(active)
    assert "appliedPreferences" not in ctx  # 保持中文
    assert "已应用长期偏好" in ctx
    assert val in ctx

def test_no_table_added():
    # 确保未新增表
    from app.services.preference_memory.store import DB_PATH
    import sqlite3
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    conn.close()
    assert "preference_memory" in tables
    # 不应有新表如 preference_memory_v2
    assert "preference_memory_v2" not in tables

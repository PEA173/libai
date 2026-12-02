"""
Test: USER PREFERENCE MEMORY V1
覆盖 7 准入规则 + Ranking 不读取未确认
"""
import time
import pytest
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.preference_memory import (
    gate_preference, confirm_preference, get_preferences, get_active_preferences,
    clear_user, check_conflict, resolve_ttl, get_effective_preferences, is_allowed_for_ranking
)
from app.services.preference_memory.store import upsert_preference

TEST_USER = "test_user_memory_v1"

@pytest.fixture(autouse=True)
def clean():
    clear_user(TEST_USER)
    yield
    clear_user(TEST_USER)

def test_explicit_to_candidate():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    result = gate_preference(pref, gate.normalized_text, TEST_USER)
    assert result["action"] == "candidate"
    assert result["needs_confirm"] is True
    # candidate 入库，但未 confirmed，active 读取应为空
    active = get_active_preferences(TEST_USER)
    assert len(active) == 0
    # 但候选存在
    cands = get_preferences(TEST_USER, only_confirmed=False, include_expired=True)
    assert len(cands) == 1
    assert cands[0]["status"] == "candidate"

def test_confirmed_to_persist():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    # 确认
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    res = confirm_preference(TEST_USER, key, value)
    assert res["ok"] is True
    active = get_active_preferences(TEST_USER)
    assert len(active) == 1
    assert active[0]["confirmed"] == 1
    assert active[0]["status"] == "active"

def test_constraint_not_persist():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    result = gate_preference(pref, gate.normalized_text, TEST_USER)
    assert result["action"] == "session_only"
    # 不入库
    all_prefs = get_preferences(TEST_USER, only_confirmed=False, include_expired=True)
    assert len(all_prefs) == 0

def test_inferred_not_auto_persist():
    # 无显式喜欢，但 Gate 推断有偏好
    gate = understand("给我找都市高武")  # 无“喜欢”，可能为 inferred 或 explicit_constraint
    pref = extract_preference(gate, gate.normalized_text)
    # 若为 inferred，则应 candidate 且需确认
    if pref.source == "inferred_preference":
        result = gate_preference(pref, gate.normalized_text, TEST_USER)
        assert result["action"] == "candidate"
        active = get_active_preferences(TEST_USER)
        assert len(active) == 0
    elif pref.source == "explicit_constraint":
        # 有约束但非偏好，不持久化
        result = gate_preference(pref, gate.normalized_text, TEST_USER)
        assert result["action"] == "session_only"
    else:
        # none 也不持久化
        result = gate_preference(pref, gate.normalized_text, TEST_USER)
        assert result["action"] in ["none", "candidate", "session_only"]

def test_none_not_create():
    gate = understand("你好")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "none"
    result = gate_preference(pref, gate.normalized_text, TEST_USER)
    assert result["action"] == "none"
    assert len(get_preferences(TEST_USER, only_confirmed=False, include_expired=True)) == 0

def test_conflict_not_silent():
    # 先写入一个显式偏好并确认
    gate1 = understand("我喜欢都市高武")
    pref1 = extract_preference(gate1, gate1.normalized_text)
    gate_preference(pref1, gate1.normalized_text, TEST_USER)
    key = list(pref1.preferences.keys())[0]
    value1 = str(list(pref1.preferences.values())[0])
    confirm_preference(TEST_USER, key, value1)
    # 再尝试写入冲突值
    conflict = check_conflict(TEST_USER, key, "玄幻")
    assert conflict["conflict"] is True
    assert "已有偏好" in conflict["reason"]
    # 不应静默覆盖，仍为旧值
    active = get_active_preferences(TEST_USER)
    assert active[0]["value"] == value1

def test_ttl_expired():
    # 使用独立用户避免套件并发污染
    ttl_user = TEST_USER + "_ttl"
    clear_user(ttl_user)
    try:
        now = int(time.time())
        upsert_preference(ttl_user, "category", "都市高武", "explicit_preference", 0.92, confirmed=False, expires_at=now+100)
        cands = get_preferences(ttl_user, only_confirmed=False, include_expired=False)
        assert len(cands) == 1
        # 直接置过期（避免 sleep 计时抖动）
        from app.services.preference_memory.store import _get_conn
        _conn = _get_conn()
        try:
            _conn.execute("UPDATE preference_memory SET expires_at=? WHERE user_id=? AND key=? AND value=?", (now - 1, ttl_user, "category", "都市高武"))
            _conn.commit()
        finally:
            _conn.close()
        from app.services.preference_memory.resolver import resolve_ttl
        resolve_ttl(ttl_user)
        cands2 = get_preferences(ttl_user, only_confirmed=False, include_expired=False)
        assert len(cands2) == 0
        all_with_expired = get_preferences(ttl_user, only_confirmed=False, include_expired=True)
        # 过期后应至少有1条记录（状态可能为 expired）
        assert len(all_with_expired) >= 1
    finally:
        clear_user(ttl_user)

def test_ranking_not_read_unconfirmed():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    # 未确认，Ranking 读取应为空
    ranking_read = is_allowed_for_ranking(TEST_USER)
    assert len(ranking_read) == 0
    # 确认后可读
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER, key, value)
    ranking_read2 = is_allowed_for_ranking(TEST_USER)
    assert len(ranking_read2) == 1

def test_memory_source_distinction():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_preference"
    # 约束不应混入偏好记忆
    gate2 = understand("找起点榜单前5")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    assert pref2.source == "explicit_constraint"
    assert pref2.source != "explicit_preference"

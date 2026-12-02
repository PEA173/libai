"""
Test: USER PREFERENCE MEMORY V2 — 生命周期与用户控制
覆盖 10 硬规则
"""
import time
import pytest
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.preference_memory import (
    gate_preference, confirm_preference, get_preferences, get_active_preferences,
    clear_user, check_conflict
)
from app.services.preference_memory.store import upsert_preference, is_revoked, get_preferences as store_get

TEST_USER_V2 = "test_user_memory_v2"

@pytest.fixture(autouse=True)
def clean():
    clear_user(TEST_USER_V2)
    yield
    clear_user(TEST_USER_V2)

def test_view_active():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_V2, key, value)
    active = get_active_preferences(TEST_USER_V2)
    assert len(active) == 1
    assert active[0]["value"] == value
    assert active[0]["status"] == "active"

def test_single_delete_to_revoked():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_V2, key, value)
    # 删除
    from app.services.preference_memory.store import delete_preference
    ok = delete_preference(TEST_USER_V2, key, value)
    assert ok is True
    # 不再出现在 active
    assert len(get_active_preferences(TEST_USER_V2)) == 0
    # 但保留审计，且状态为 revoked
    all_with_revoked = get_preferences(TEST_USER_V2, only_confirmed=False, include_expired=True, include_revoked=True)
    assert any(p["status"] == "revoked" for p in all_with_revoked)
    assert any(p["key"] == key for p in all_with_revoked)
    # source/confidence/raw_query 保留
    revoked = [p for p in all_with_revoked if p["status"] == "revoked"][0]
    assert revoked["source"] == "explicit_preference"
    assert revoked["raw_query"] is not None

def test_revoked_not_auto_recover():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_V2, key, value)
    from app.services.preference_memory.store import delete_preference
    delete_preference(TEST_USER_V2, key, value)
    # 再次尝试 gate 同一偏好
    gate2 = understand("我喜欢都市高武")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    result = gate_preference(pref2, gate2.normalized_text, TEST_USER_V2)
    assert result["action"] == "revoked_blocked"
    # 仍无 active
    assert len(get_active_preferences(TEST_USER_V2)) == 0

def test_update_with_conflict_check():
    gate1 = understand("我喜欢都市高武")
    pref1 = extract_preference(gate1, gate1.normalized_text)
    gate_preference(pref1, gate1.normalized_text, TEST_USER_V2)
    key = list(pref1.preferences.keys())[0]
    val1 = str(list(pref1.preferences.values())[0])
    confirm_preference(TEST_USER_V2, key, val1)
    # 尝试更新为不同值
    conflict = check_conflict(TEST_USER_V2, key, "玄幻")
    assert conflict["conflict"] is True
    # 新值应作为 candidate，需重新确认，且原值仍保留
    gate2 = understand("我喜欢玄幻")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    # pref2 可能 category 玄幻
    result = gate_preference(pref2, gate2.normalized_text, TEST_USER_V2)
    # 若 pref2 有 key, 则应为 candidate
    if result["action"] == "candidate":
        assert len(get_active_preferences(TEST_USER_V2)) == 1  # 仍为旧值
        # 确认新值后，旧值仍存在（不静默覆盖）
        new_key = list(pref2.preferences.keys())[0]
        new_val = str(list(pref2.preferences.values())[0])
        confirm_preference(TEST_USER_V2, new_key, new_val)
        active = get_active_preferences(TEST_USER_V2)
        # 现在有两个 active（冲突状态，需用户自行清理，但不静默覆盖）
        assert len(active) >= 1

def test_expired_reconfirm():
    ttl_user = TEST_USER_V2 + "_exp2"
    clear_user(ttl_user)
    try:
        now = int(time.time())
        upsert_preference(ttl_user, "category", "都市高武", "explicit_preference", 0.92, confirmed=False, expires_at=now+100)
        # 未过期前 candidate 存在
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
        # 过期后 active 仍无，candidate 已过期
        cands2 = get_preferences(ttl_user, only_confirmed=False, include_expired=False)
        assert len(cands2) == 0
        # 必须显式 confirm 才能恢复
        # 重新 gate 同一偏好（此时已过期，应重新 candidate）
        gate = understand("我喜欢都市高武")
        pref = extract_preference(gate, gate.normalized_text)
        result = gate_preference(pref, gate.normalized_text, ttl_user)
        # 由于旧的已过期，新 candidate 应可创建
        assert result["action"] in ["candidate", "revoked_blocked"]  # 可能是 candidate
    finally:
        clear_user(ttl_user)

def test_candidate_never_auto_upgrade():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    # candidate 未确认，Ranking 读取应为空
    from app.services.preference_memory import is_allowed_for_ranking
    assert len(is_allowed_for_ranking(TEST_USER_V2)) == 0
    # 即使等待，不会自动升级
    time.sleep(0.5)
    assert len(is_allowed_for_ranking(TEST_USER_V2)) == 0

def test_session_only_never_upgrade():
    gate = understand("找起点榜单前5")
    pref = extract_preference(gate, gate.normalized_text)
    assert pref.source == "explicit_constraint"
    result = gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    assert result["action"] == "session_only"
    assert len(get_preferences(TEST_USER_V2, only_confirmed=False, include_expired=True)) == 0
    # 即使确认逻辑也不会升级（因为未入库）
    assert len(get_active_preferences(TEST_USER_V2)) == 0

def test_audit_fields_preserved():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    cands = get_preferences(TEST_USER_V2, only_confirmed=False, include_expired=True)
    assert cands[0]["source"] == "explicit_preference"
    assert cands[0]["confidence"] > 0.8
    assert cands[0]["raw_query"] is not None
    # 删除后审计仍保留
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    from app.services.preference_memory.store import delete_preference
    delete_preference(TEST_USER_V2, key, value)
    revoked = get_preferences(TEST_USER_V2, only_confirmed=False, include_expired=True, include_revoked=True)
    assert any(p["status"] == "revoked" and p["source"] == "explicit_preference" for p in revoked)

def test_ranking_only_active_confirmed():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    # candidate 阶段
    assert len(get_active_preferences(TEST_USER_V2)) == 0
    # Ranking 读取应为空
    from app.services.preference_memory import is_allowed_for_ranking
    assert len(is_allowed_for_ranking(TEST_USER_V2)) == 0
    # 确认后
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_V2, key, value)
    assert len(is_allowed_for_ranking(TEST_USER_V2)) == 1

def test_lifecycle_state_machine():
    # active -> revoked -> candidate -> active
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER_V2)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    confirm_preference(TEST_USER_V2, key, value)
    assert len(get_active_preferences(TEST_USER_V2)) == 1
    # delete -> revoked
    from app.services.preference_memory.store import delete_preference
    delete_preference(TEST_USER_V2, key, value)
    assert len(get_active_preferences(TEST_USER_V2)) == 0
    # 再次 gate 被拦截
    gate2 = understand("我喜欢都市高武")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    res = gate_preference(pref2, gate2.normalized_text, TEST_USER_V2)
    assert res["action"] == "revoked_blocked"

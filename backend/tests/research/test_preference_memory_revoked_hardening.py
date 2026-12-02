"""
Test: Revoked Tombstone Hardening — hard_delete 不得绕过 revoked 阻断
"""
import pytest
from app.services.input_gate import understand
from app.services.recommendation import extract_preference
from app.services.preference_memory import gate_preference, get_active_preferences, clear_user
from app.services.preference_memory.store import is_revoked, hard_delete_preference, delete_preference, get_preferences

TEST_USER = "test_revoked_hardening"

@pytest.fixture(autouse=True)
def clean():
    clear_user(TEST_USER)
    yield
    clear_user(TEST_USER)

def test_hard_delete_after_revoked_still_blocked():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    from app.services.preference_memory import confirm_preference
    confirm_preference(TEST_USER, key, value)
    # 删除 -> revoked
    delete_preference(TEST_USER, key, value)
    assert is_revoked(TEST_USER, key, value) is True
    # 尝试 hard_delete 撤销墓碑
    result = hard_delete_preference(TEST_USER, key, value)
    assert result is False  # 拒绝删除墓碑
    assert is_revoked(TEST_USER, key, value) is True
    # 再次 gate 应仍被阻断
    gate2 = understand("我喜欢都市高武")
    pref2 = extract_preference(gate2, gate2.normalized_text)
    res = gate_preference(pref2, gate2.normalized_text, TEST_USER)
    assert res["action"] == "revoked_blocked"

def test_delete_revoked_hard_delete_still_blocked():
    gate = understand("我喜欢玄幻")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    from app.services.preference_memory import confirm_preference
    confirm_preference(TEST_USER, key, value)
    delete_preference(TEST_USER, key, value)
    # hard_delete 尝试
    hard_delete_preference(TEST_USER, key, value)
    gate3 = understand("我喜欢玄幻")
    pref3 = extract_preference(gate3, gate3.normalized_text)
    res = gate_preference(pref3, gate3.normalized_text, TEST_USER)
    assert res["action"] == "revoked_blocked"
    assert is_revoked(TEST_USER, key, value) is True

def test_user_path_no_physical_delete():
    # 用户侧 delete 永远是 soft revoke
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    from app.services.preference_memory import confirm_preference
    confirm_preference(TEST_USER, key, value)
    delete_preference(TEST_USER, key, value)
    # 通过 include_revoked 查询应能看到墓碑
    all_with_revoked = get_preferences(TEST_USER, only_confirmed=False, include_expired=True, include_revoked=True)
    assert any(p["status"] == "revoked" for p in all_with_revoked)
    # 普通查询不包含 revoked
    assert len(get_active_preferences(TEST_USER)) == 0
    assert len(get_preferences(TEST_USER, only_confirmed=False, include_expired=False)) == 0

def test_active_query_excludes_revoked():
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    from app.services.preference_memory import confirm_preference
    confirm_preference(TEST_USER, key, value)
    assert len(get_active_preferences(TEST_USER)) == 1
    delete_preference(TEST_USER, key, value)
    assert len(get_active_preferences(TEST_USER)) == 0
    # 即使 include_expired=True 但不含 revoked 也不应返回
    assert len(get_preferences(TEST_USER, only_confirmed=False, include_expired=False)) == 0
    # 仅当 include_revoked=True 才可见
    assert len(get_preferences(TEST_USER, only_confirmed=False, include_expired=True, include_revoked=True)) == 1

def test_hard_delete_non_revoked_allowed():
    # hard_delete 对非 revoked 的 candidate/active 允许物理删除
    gate = understand("我喜欢都市高武")
    pref = extract_preference(gate, gate.normalized_text)
    gate_preference(pref, gate.normalized_text, TEST_USER)
    key = list(pref.preferences.keys())[0]
    value = str(list(pref.preferences.values())[0])
    # 此时为 candidate
    assert hard_delete_preference(TEST_USER, key, value) is True
    assert is_revoked(TEST_USER, key, value) is False
    assert len(get_preferences(TEST_USER, only_confirmed=False, include_expired=True, include_revoked=True)) == 0

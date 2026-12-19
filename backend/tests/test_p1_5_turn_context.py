"""P1-5 去摊平：system/user 分离、新旧语义等价、回退开关。"""
import os

from app.api.ai import _dsh_turn_prompt, _dsh_turn_prompt_parts

MSGS = [
    {"role": "system", "content": "你是梨白助手"},
    {"role": "system", "content": "[长期记忆] 主角叫林晚"},
    {"role": "user", "content": "旧问题"},
    {"role": "assistant", "content": "旧回答"},
    {"role": "user", "content": "继续写下一章"},
]


def test_system_and_user_separated_with_session():
    user_text, context = _dsh_turn_prompt_parts(
        MSGS, session_id="session-1", user_message="继续写下一章")
    assert "继续写下一章" in user_text
    assert "林晚" not in user_text and "梨白助手" not in user_text
    assert "林晚" in context and "梨白助手" in context
    assert "旧问题" not in context and "旧回答" not in context


def test_semantic_equivalence_same_blocks():
    old = _dsh_turn_prompt(MSGS, session_id="session-1", user_message="继续写下一章")
    user_text, context = _dsh_turn_prompt_parts(
        MSGS, session_id="session-1", user_message="继续写下一章")
    for block in ("你是梨白助手", "主角叫林晚", "继续写下一章"):
        assert block in old
        assert block in (context + user_text)


def test_seed_turn_and_kill_switch_fall_back(monkeypatch):
    user_text, context = _dsh_turn_prompt_parts(
        MSGS, session_id="", user_message="继续写下一章")
    assert context == "" and "旧问题" in user_text
    monkeypatch.setenv("LZH_TURN_CONTEXT_SECTION", "0")
    user_text, context = _dsh_turn_prompt_parts(
        MSGS, session_id="session-1", user_message="继续写下一章")
    assert context == "" and "林晚" in user_text

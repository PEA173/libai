"""P0-4：内核续接时只送本轮，避免“全量历史 + session_id”双注入。

判据（用户口径）：
- 没有 session：完整历史作为新会话种子送一次；
- 有 session：只送本轮 system 增强 + 最后一条 user；历史 user/assistant 不再进 prompt；
- 系统提示/知识库/记忆块不能因为去重而丢。
"""
from app.api.ai import _dsh_turn_prompt


HISTORY = [
    {"role": "system", "content": "你是梨最好食的写作助手。"},
    {"role": "user", "content": "第一轮：帮我列一下主角设定"},
    {"role": "assistant", "content": "第一轮回答：主角叫沈砚。"},
    {"role": "user", "content": "第二轮：他为什么离开故乡？"},
    {"role": "assistant", "content": "第二轮回答：因为旧案牵连。"},
    {"role": "user", "content": "第三轮：继续写一段开场。"},
]


def test_no_session_sends_full_history_once_as_seed():
    prompt = _dsh_turn_prompt(HISTORY, session_id="", user_message="第三轮：继续写一段开场。")
    assert "第一轮：帮我列一下主角设定" in prompt
    assert "第二轮回答：因为旧案牵连。" in prompt
    assert "第三轮：继续写一段开场。" in prompt
    # 系统提示只出现一次
    assert prompt.count("你是梨最好食的写作助手。") == 1


def test_with_session_drops_historical_turns_but_keeps_system_and_current_user():
    prompt = _dsh_turn_prompt(
        HISTORY,
        session_id="session-11111111-2222-3333-4444-555555555555",
        user_message="第三轮：继续写一段开场。",
    )
    # 历史 user / assistant 不再注入
    assert "第一轮：帮我列一下主角设定" not in prompt
    assert "第一轮回答：主角叫沈砚。" not in prompt
    assert "第二轮回答：因为旧案牵连。" not in prompt
    # 本轮 system + 最后一条 user 必须保留
    assert "你是梨最好食的写作助手。" in prompt
    assert "第三轮：继续写一段开场。" in prompt
    # 同一段历史不会出现两遍
    assert prompt.count("第三轮：继续写一段开场。") == 1


def test_with_session_keeps_turn_system_augmentations():
    msgs = [
        {"role": "system", "content": "你是梨最好食的写作助手。"},
        {"role": "system", "content": "【跨会话记忆】上次你说主角怕水。"},
        {"role": "system", "content": "【知识库】第 7 章：他在河边停住了。"},
        {"role": "user", "content": "上一轮问题"},
        {"role": "assistant", "content": "上一轮回答"},
        {"role": "user", "content": "这一轮：他为什么怕水？"},
    ]
    prompt = _dsh_turn_prompt(msgs, session_id="session-x", user_message="这一轮：他为什么怕水？")
    assert "【跨会话记忆】上次你说主角怕水。" in prompt
    assert "【知识库】第 7 章：他在河边停住了。" in prompt
    assert "上一轮问题" not in prompt
    assert "上一轮回答" not in prompt
    assert "这一轮：他为什么怕水？" in prompt


def test_with_session_falls_back_to_last_user_when_messages_lack_user():
    prompt = _dsh_turn_prompt(
        [{"role": "system", "content": "系统提示"}],
        session_id="session-y",
        user_message="从请求体兜底的提问",
    )
    assert "系统提示" in prompt
    assert "从请求体兜底的提问" in prompt

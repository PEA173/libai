import pytest
from app.api.ai import _entry_key_for_stream_loop, _iter_stream_tool_loop_global
from app.api.agent import _iter_stream_tool_loop_creative
from app.core.agent_tier import tier_for_entry
from app.core import dsh_bridge


def test_stream_loop_entry_identification():
    # 全局助手入口
    assert _entry_key_for_stream_loop(_iter_stream_tool_loop_global) == "ai_chat_stream"
    assert tier_for_entry("ai_chat_stream") == "global"
    assert dsh_bridge.assistant_engine_for_entry("ai_chat_stream") == "dsh"

    # 创作助手入口
    assert _entry_key_for_stream_loop(_iter_stream_tool_loop_creative) == "agent_run"
    assert tier_for_entry("agent_run") == "creative"
    assert dsh_bridge.assistant_engine_for_entry("agent_run") == "dsh"


@pytest.mark.asyncio
async def test_creative_stream_dsh_dispatch(monkeypatch):
    """验证创作助手流式调用确实走进 run_assistant_stream 且携带 creative 档与 novel_id。"""
    recorded_calls = []

    async def fake_run_assistant_stream(prompt, **kwargs):
        recorded_calls.append({"prompt": prompt, **kwargs})
        yield {"type": "session", "session_id": "session-fake-123"}
        yield {"type": "content", "content": "创作助手回复"}
        yield {"type": "done", "session_id": "session-fake-123", "elapsed_s": 0.5}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_run_assistant_stream)

    from app.api.ai import _ai_chat_stream_core

    req = {
        "messages": [{"role": "user", "content": "帮我续写第一章"}],
        "novel_id": "novel-test-999",
        "model": "deepseek-chat",
    }

    frames = []
    stream_resp = await _ai_chat_stream_core(req, _iter_stream_tool_loop_creative, as_frames=True)
    async for frame in stream_resp:
        frames.append(frame)

    assert len(recorded_calls) == 1
    call = recorded_calls[0]
    assert call["tier"] == "creative"
    assert call["novel_id"] == "novel-test-999"

    # 检查流式帧
    event_types = [f[1].get("type") if isinstance(f, tuple) and isinstance(f[1], dict) else None for f in frames]
    assert "session" in event_types
    assert "content" in event_types
    assert "done" in event_types

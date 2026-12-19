"""P1-1 非流式续 session：收集器计数/usage/session 回写。假事件流，不 spawn 内核。"""
import asyncio

import pytest

from app.core import dsh_bridge


def _fake_stream(events, captured):
    async def gen(prompt, **kwargs):
        captured.update(kwargs)
        captured["prompt"] = prompt
        for evt in events:
            yield evt
    return gen


@pytest.fixture()
def patched(monkeypatch):
    captured = {}
    remembered = {}
    monkeypatch.setattr(dsh_bridge, "load_dsh_session", lambda sid: "session-old")
    monkeypatch.setattr(
        dsh_bridge, "remember_dsh_session",
        lambda chat_sid, dsh_sid: remembered.update({chat_sid: dsh_sid}),
    )
    return captured, remembered


def test_collector_counts_tools_usage_and_resumes_session(monkeypatch, patched):
    captured, remembered = patched
    events = [
        {"type": "session", "session_id": "session-new"},
        {"type": "content", "content": "你好"},
        {"type": "tool_call", "tool": "read_file"},
        {"type": "tool_call", "tool": "grep"},
        {"type": "status", "phase": "step_end", "usage": {"totalTokens": 120}},
        {"type": "content", "content": "世界"},
        {"type": "status", "phase": "step_end",
         "usage": {"inputTokens": 30, "outputTokens": 10}},
        {"type": "done", "session_id": "session-new"},
    ]
    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", _fake_stream(events, captured))
    result = asyncio.run(dsh_bridge.run_assistant_task(
        "继续", chat_session_id="chat-1"))
    assert result.ok and result.text == "你好世界"
    assert result.tool_calls == 2
    assert result.tokens_used == 160
    assert result.session_id == "session-new"
    # 续接：把已落盘的内核 session 传给流式入口，新 session 回写落盘
    assert captured["session_id"] == "session-old"
    assert remembered == {"chat-1": "session-new"}


def test_collector_error_without_text_is_failure(monkeypatch, patched):
    captured, _ = patched
    events = [{"type": "error", "status": "provider_error", "reason": "上游 429"}]
    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", _fake_stream(events, captured))
    result = asyncio.run(dsh_bridge.run_assistant_task("继续", chat_session_id="chat-1"))
    assert not result.ok
    assert result.status == "provider_error"
    assert result.tool_calls == 0
    assert result.tokens_used is None  # unknown，不填 0


def test_dsh_result_defaults_unknown_not_zero():
    from app.core.dsh.protocols import DshResult

    result = DshResult(ok=True, status="ok", text="x")
    assert result.tool_calls is None and result.tokens_used is None

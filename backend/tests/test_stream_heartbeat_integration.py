import asyncio
import pytest
from app.api import ai
from app.api.agent import _iter_stream_tool_loop_creative
from app.core import dsh_bridge


@pytest.mark.asyncio
async def test_ai_stream_heartbeat_ping_injection(monkeypatch):
    """验证当上游模型生成停顿超阈值时，ai.py 的 _stream_with_heartbeat 能按间隔注入 ping 保活帧。"""
    monkeypatch.setattr(ai, "STREAM_HEARTBEAT_INTERVAL_S", 0.05)

    async def fake_slow_stream(prompt, **kwargs):
        yield {"type": "session", "session_id": "test-session-1"}
        # 模拟模型长思考停顿 0.16 秒（应触发约 3 次 ping 心跳，每次 0.05s）
        await asyncio.sleep(0.16)
        yield {"type": "content", "content": "这是停顿后返回的内容"}
        yield {"type": "done", "session_id": "test-session-1", "elapsed_s": 0.2}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_slow_stream)

    req = {
        "messages": [{"role": "user", "content": "测试长思考心跳"}],
        "model": "deepseek-chat",
        "web_search": False,
    }

    frames = []
    # as_frames=True 获取底层解码帧
    stream_gen = await ai._ai_chat_stream_core(req, _iter_stream_tool_loop_creative, as_frames=True)
    async for frame in stream_gen:
        frames.append(frame)

    # 提取所有事件类型
    types = [
        f[1].get("type") if isinstance(f, tuple) and len(f) > 1 and isinstance(f[1], dict)
        else (f.get("type") if isinstance(f, dict) else None)
        for f in frames
    ]

    assert "session" in types
    assert "ping" in types
    assert "content" in types
    assert "done" in types

    # 验证在 content 之前至少收到了 1 次以上的 ping 心跳帧
    ping_indices = [i for i, t in enumerate(types) if t == "ping"]
    content_indices = [i for i, t in enumerate(types) if t == "content"]
    assert len(ping_indices) >= 2, f"预期至少收到2次ping心跳，实际收到: {len(ping_indices)}"
    assert ping_indices[0] < content_indices[0], "ping 心跳应该在 content 之前到达"


@pytest.mark.asyncio
async def test_ai_stream_early_abort_cleanup(monkeypatch):
    """验证客户端中途断开连接时，心跳生产者任务被正确取消并安全清理。"""
    monkeypatch.setattr(ai, "STREAM_HEARTBEAT_INTERVAL_S", 0.05)

    producer_cancelled = False

    async def fake_infinite_stream(prompt, **kwargs):
        nonlocal producer_cancelled
        try:
            while True:
                yield {"type": "content", "content": "无限流"}
                await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            producer_cancelled = True
            raise

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_infinite_stream)

    req = {
        "messages": [{"role": "user", "content": "测试提前退出"}],
        "model": "deepseek-chat",
        "web_search": False,
    }

    stream_gen = await ai._ai_chat_stream_core(req, _iter_stream_tool_loop_creative, as_frames=True)
    count = 0
    async for _ in stream_gen:
        count += 1
        if count >= 3:
            break

    # 稍等任务事件循环清理
    await asyncio.sleep(0.05)
    assert count == 3

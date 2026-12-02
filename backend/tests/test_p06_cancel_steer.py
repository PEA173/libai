"""P0-6：真中断 / 真插话的协议层测试。

覆盖三件事：
1. ResidentKernel.cancel / steer 写出的 stdin 载荷是内核 P-16 认识的形状；
2. dsh_bridge 的活跃轮次台账能按产品会话 id 找到内核；
3. /api/ai/chat/steer 的成功/失败返回可判定。
"""
import asyncio

import pytest

from app.core import dsh_bridge
from app.core.dsh_resident import ResidentKernel


class _FakeKernel:
    def __init__(self):
        self.cancelled = []
        self.steered = []

    async def cancel(self, *, reason="user"):
        self.cancelled.append(reason)
        return True

    async def steer(self, message):
        self.steered.append(message)
        return True


@pytest.mark.asyncio
async def test_resident_kernel_cancel_writes_p16_op(monkeypatch):
    kernel = ResidentKernel(key="sig", cmd=["node"], env={}, cwd=".", label="test")
    writes = []

    async def _fake_write(payload):
        writes.append(payload)

    monkeypatch.setattr(ResidentKernel, "alive", property(lambda self: True))
    monkeypatch.setattr(kernel, "_write_line", _fake_write)

    assert await kernel.cancel(reason="user") is True
    assert writes == [{"op": "cancel", "reason": "user"}]


@pytest.mark.asyncio
async def test_resident_kernel_steer_writes_p16_op(monkeypatch):
    kernel = ResidentKernel(key="sig", cmd=["node"], env={}, cwd=".", label="test")
    writes = []

    async def _fake_write(payload):
        writes.append(payload)

    monkeypatch.setattr(ResidentKernel, "alive", property(lambda self: True))
    monkeypatch.setattr(kernel, "_write_line", _fake_write)

    assert await kernel.steer("  方向不对，改成悬疑开场  ") is True
    assert writes == [{"op": "steer", "message": "方向不对，改成悬疑开场"}]


@pytest.mark.asyncio
async def test_drain_after_cancel_swallows_stale_turn_end():
    kernel = ResidentKernel(key="sig", cmd=["node"], env={}, cwd=".", label="test")
    await kernel._queue.put({"type": "content", "content": "旧轮残留"})
    await kernel._queue.put({"type": "turn_end", "ok": False, "reason": "aborted"})

    assert await kernel._drain_stale_after_cancel(timeout_s=1.0) is True
    assert kernel._queue.empty()


@pytest.mark.asyncio
async def test_active_turn_registry_steer_and_cancel():
    fake = _FakeKernel()
    dsh_bridge._ACTIVE_TURNS["chat-p06"] = {"kernel": fake, "signature": "sig"}

    assert await dsh_bridge.steer_active_turn("chat-p06", "补一句") is True
    assert fake.steered == ["补一句"]
    assert await dsh_bridge.cancel_active_turn("chat-p06") is True
    assert fake.cancelled == ["user"]

    dsh_bridge._forget_active_turn("chat-p06", fake)
    assert dsh_bridge.active_turn_info("chat-p06") is None


@pytest.mark.asyncio
async def test_steer_api_returns_steered_true(monkeypatch):
    from app.api.ai import ai_chat_steer

    async def _ok(session_id, message):
        return True

    monkeypatch.setattr(dsh_bridge, "steer_active_turn", _ok)
    result = await ai_chat_steer({"session_id": "chat-1", "message": "纠偏"})
    assert result["code"] == 0
    assert result["data"]["steered"] is True


@pytest.mark.asyncio
async def test_steer_api_returns_steered_false_when_no_active_turn(monkeypatch):
    from app.api.ai import ai_chat_steer

    async def _none(session_id, message):
        return False

    monkeypatch.setattr(dsh_bridge, "steer_active_turn", _none)
    result = await ai_chat_steer({"session_id": "chat-1", "message": "纠偏"})
    assert result["code"] == 1
    assert result["data"]["steered"] is False

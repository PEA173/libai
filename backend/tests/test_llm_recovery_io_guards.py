"""LLM 恢复路径的并发与资源关闭回归。"""
import asyncio
import time

import pytest

from app.core import llm_helper


@pytest.mark.asyncio
async def test_expired_circuit_probe_is_single_flight_and_rechecks_inside_lock(monkeypatch):
    """两个并发请求同时遇到冷却到期：只允许一个真实探活，第二个锁内直接放行。"""
    key = ("custom", "single-flight-probe")
    llm_helper._record_circuit_success(*key)
    llm_helper._LLM_CIRCUIT_UNTIL[key] = time.monotonic() - 1
    llm_helper._LLM_RECOVERY_LOCKS.pop(key, None)

    probe_calls = 0
    entered = asyncio.Event()
    release = asyncio.Event()

    async def _probe(*_args, **_kwargs):
        nonlocal probe_calls
        probe_calls += 1
        entered.set()
        await release.wait()
        llm_helper._record_circuit_success(*key)
        return True

    monkeypatch.setattr(llm_helper, "probe_provider_for_recovery", _probe)

    async def _attempt():
        return await llm_helper.recover_circuit_if_due(
            "custom", "sk-test", "https://example.com/v1", "single-flight-probe"
        )

    first = asyncio.create_task(_attempt())
    await entered.wait()
    second = asyncio.create_task(_attempt())
    await asyncio.sleep(0.02)
    release.set()
    assert await first == "recovered"
    assert await second == "recovered"
    assert probe_calls == 1
    llm_helper._record_circuit_success(*key)


class _ClosingStream:
    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._chunks:
            return self._chunks.pop(0)
        raise StopAsyncIteration

    async def aclose(self):
        self.closed = True


class _KeyState:
    def __init__(self, key_id, key):
        self.key_id = key_id
        self.key = key
        self.masked_key = key[:6]


class _Pool:
    def __init__(self):
        self.keys = [_KeyState("k1", "sk-one"), _KeyState("k2", "sk-two")]


class _PoolManager:
    def __init__(self, pool):
        self.pool = pool
        self.next_index = 0

    async def get_pool(self, _base_url):
        return self.pool

    async def next_key(self, pool):
        if self.next_index >= len(pool.keys):
            return None
        key = pool.keys[self.next_index]
        self.next_index += 1
        return key

    async def mark_failure(self, *_args, **_kwargs):
        return None

    async def mark_success(self, *_args, **_kwargs):
        return None


@pytest.mark.asyncio
async def test_key_rotation_closes_failed_stream_before_next_key(monkeypatch):
    pool = _Pool()
    manager = _PoolManager(pool)
    failed_stream = _ClosingStream(['data: {"error":{"message":"HTTP 429"}}'])
    good_stream = _ClosingStream(['data: {"choices":[{"delta":{"content":"ok"}}]}'])
    streams = [failed_stream, good_stream]
    monkeypatch.setattr(
        "app.core.key_rotator.get_key_pool_manager", lambda: manager
    )

    def _stream_factory(*args, **kwargs):
        return streams.pop(0)

    monkeypatch.setattr(llm_helper, "stream_openai_compatible", _stream_factory)

    chunks = []
    async for chunk in llm_helper._stream_with_key_rotation(
        "sk-one", "https://example.com/v1", "m", [], provider="custom"
    ):
        chunks.append(chunk)

    assert len(chunks) == 1 and "ok" in chunks[0]
    # 第一个流必须在换 key 前显式关闭，不能依赖 GC 延迟释放连接。
    assert failed_stream.closed is True
    assert good_stream.closed is False
    assert manager.next_index == 2

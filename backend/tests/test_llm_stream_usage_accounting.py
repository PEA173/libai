"""流式 Token 记账回归（P0）。

背景（2026-12-08 Muse 复核）：`stream_openai_compatible` 过去只把上游 usage 塞进
`done` 帧，调用方（如多榜解读主审流）只消费 content/thinking，token 数被整段丢弃，
结果"流式成功时 Token 大盘记 0，只有失败重试走非流式才记账"。

现在的口径：
1. 请求体必须显式带 `stream_options.include_usage`（否则不少网关根本不回传 usage）；
2. 记账收敛在 `stream_openai_compatible` 这个唯一出口，成功收尾只记一次；
3. 失败（error 帧/超时/异常）不记，由调用方的重试路径记 —— 成功与重试互斥；
4. 上游明确拒绝 stream_options 时自动降级重试一次，不因兼容性丢掉整次生成。
"""
import asyncio

import pytest

from app.core import llm_helper


class _FakeResponse:
    status_code = 200

    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"content":"你好"}}]}'
        yield (
            'data: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":7,'
            '"prompt_tokens_details":{"cached_tokens":3}}}'
        )
        yield "data: [DONE]"

    async def aiter_text(self):
        yield ""

    async def aread(self):
        return b""


class _NoUsageResponse(_FakeResponse):
    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"content":"你好"}}]}'
        yield "data: [DONE]"


class _ErrorFrameResponse(_FakeResponse):
    async def aiter_lines(self):
        yield 'data: {"error":{"message":"upstream exploded"}}'
        yield "data: [DONE]"


class _RejectStreamOptionsResponse(_FakeResponse):
    status_code = 400

    async def aread(self):
        return b'{"error":{"message":"Unknown parameter: stream_options"}}'

    async def aiter_text(self):
        yield '{"error":{"message":"Unknown parameter: stream_options"}}'


class _FakeStream:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeClient:
    """按顺序返回预置响应，并记录每次请求体（用于断言 stream_options 与降级）。"""

    def __init__(self, response):
        self._responses = response if isinstance(response, list) else [response]
        self.payloads = []

    def stream(self, method, url, headers=None, json=None):
        self.payloads.append(json or {})
        idx = min(len(self.payloads) - 1, len(self._responses) - 1)
        return _FakeStream(self._responses[idx])


async def _consume(monkeypatch, response):
    client = _FakeClient(response)
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: client)
    chunks = []
    async for chunk in llm_helper.stream_openai_compatible(
        "test-key",
        "https://api.test/v1",
        "test-model",
        [{"role": "user", "content": "hi"}],
        provider="openrouter",
        max_tokens=32,
    ):
        chunks.append(chunk)
    await asyncio.sleep(0)  # 让 create_task 记账真正执行
    return chunks, client


def _done_frame(chunks):
    import json

    for chunk in reversed(chunks):
        text = chunk.strip()
        if not text.startswith("data:"):
            continue
        ev = json.loads(text[5:].strip())
        if ev.get("type") == "done":
            return ev
    return {}


@pytest.mark.asyncio
async def test_stream_requests_usage_explicitly(monkeypatch):
    async def _fake_record(*args, **kwargs):
        return None

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    _, client = await _consume(monkeypatch, _FakeResponse())

    assert client.payloads[0].get("stream_options") == {"include_usage": True}


@pytest.mark.asyncio
async def test_stream_done_usage_is_recorded_once(monkeypatch):
    calls = []

    async def _fake_record(model_name, prompt_tokens, completion_tokens, cached_tokens, provider_name=""):
        calls.append((model_name, prompt_tokens, completion_tokens, cached_tokens, provider_name))

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    chunks, _ = await _consume(monkeypatch, _FakeResponse())

    # 只记一次，且数值与 done 帧完全一致
    assert calls == [("test-model", 11, 7, 3, "openrouter")]
    assert _done_frame(chunks).get("prompt_tokens") == 11
    assert _done_frame(chunks).get("completion_tokens") == 7
    # 已自记标记：调用方（ai 原生流/续写流/chat）见此不再二次记账
    assert _done_frame(chunks).get("usage_recorded") is True


@pytest.mark.asyncio
async def test_stream_without_usage_records_nothing(monkeypatch):
    """上游仍不回传 usage 时不编造数字：失败重试才是唯一记账点。"""
    calls = []

    async def _fake_record(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    chunks, _ = await _consume(monkeypatch, _NoUsageResponse())

    assert calls == []
    assert not _done_frame(chunks).get("usage_recorded")


@pytest.mark.asyncio
async def test_stream_error_frame_records_nothing(monkeypatch):
    """错误帧不是成功收尾：不记账，交给调用方重试后的那一次记账。"""
    calls = []

    async def _fake_record(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    await _consume(monkeypatch, _ErrorFrameResponse())

    assert calls == []


@pytest.mark.asyncio
async def test_stream_falls_back_when_stream_options_rejected(monkeypatch):
    """上游点名拒绝 stream_options 时去掉该字段重试，成功仍只记一次。"""
    calls = []

    async def _fake_record(model_name, prompt_tokens, completion_tokens, cached_tokens, provider_name=""):
        calls.append((model_name, prompt_tokens, completion_tokens))

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    chunks, client = await _consume(
        monkeypatch, [_RejectStreamOptionsResponse(), _FakeResponse()]
    )

    assert client.payloads[0].get("stream_options") == {"include_usage": True}
    assert "stream_options" not in client.payloads[1]
    assert calls == [("test-model", 11, 7)]
    # 降级重试后仍产出正常 done 帧
    assert _done_frame(chunks).get("prompt_tokens") == 11

"""流式 Token 记账回归（P0）。

背景（2026-12-08 Muse 复核）：`stream_openai_compatible` 过去只把上游 usage 塞进
`done` 帧，调用方（如多榜解读主审流）只消费 content/thinking，token 数被整段丢弃，
结果"流式成功时 Token 大盘记 0，只有失败重试走非流式才记账"。
现在记账收敛到 `stream_openai_compatible` 这个唯一出口。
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


class _NoUsageResponse(_FakeResponse):
    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"content":"你好"}}]}'
        yield "data: [DONE]"


class _FakeStream:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeClient:
    def __init__(self, response):
        self._response = response

    def stream(self, method, url, headers=None, json=None):
        return _FakeStream(self._response)


async def _consume(monkeypatch, response):
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: _FakeClient(response))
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
    return chunks


@pytest.mark.asyncio
async def test_stream_done_usage_is_recorded(monkeypatch):
    recorded = {}

    async def _fake_record(model_name, prompt_tokens, completion_tokens, cached_tokens, provider_name=""):
        recorded["args"] = (model_name, prompt_tokens, completion_tokens, cached_tokens, provider_name)

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    chunks = await _consume(monkeypatch, _FakeResponse())

    assert recorded.get("args") == ("test-model", 11, 7, 3, "openrouter")
    # done 帧仍携带 usage，前端/调用方行为不变
    assert '"prompt_tokens": 11' in chunks[-1]


@pytest.mark.asyncio
async def test_stream_without_usage_records_nothing(monkeypatch):
    calls = []

    async def _fake_record(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(llm_helper, "_record_token_usage", _fake_record)
    await _consume(monkeypatch, _NoUsageResponse())

    assert calls == []

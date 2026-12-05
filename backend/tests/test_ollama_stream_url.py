import json
from contextlib import asynccontextmanager

import pytest

from app.core import llm_helper


class _FakeStreamResponse:
    status_code = 200

    async def aiter_lines(self):
        yield json.dumps({"message": {"content": "你好"}, "done": False})
        yield json.dumps({"done": True, "prompt_eval_count": 5, "eval_count": 2})


class _FakeLocalClient:
    def __init__(self):
        self.called_urls = []

    @asynccontextmanager
    async def stream(self, method, url, json=None, timeout=None):
        self.called_urls.append((method, url, json))
        yield _FakeStreamResponse()


@pytest.mark.asyncio
async def test_stream_ollama_native_resolves_packaged_port_and_strips_v1(monkeypatch):
    monkeypatch.setenv("LIZUI_PACKAGED", "1")
    monkeypatch.setenv("LIZUI_OLLAMA_PORT", "11435")
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: {})

    fake_client = _FakeLocalClient()
    monkeypatch.setattr(llm_helper, "get_local_http_client", lambda: fake_client)

    for raw_url in (
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "http://127.0.0.1:11434/v1",
        "",
    ):
        chunks = []
        async for chunk in llm_helper.stream_ollama_native(
            raw_url, "qwen3.5:9b", [{"role": "user", "content": "hi"}]
        ):
            chunks.append(chunk)
        assert any('"content": "你好"' in c for c in chunks)

    assert [u for _, u, _ in fake_client.called_urls] == [
        "http://127.0.0.1:11435/api/chat",
        "http://127.0.0.1:11435/api/chat",
        "http://127.0.0.1:11435/api/chat",
        "http://127.0.0.1:11435/api/chat",
    ]

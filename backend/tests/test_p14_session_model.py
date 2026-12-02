"""P1-4：会话级模型 —— 请求里的 model/provider 真正决定本轮候选。

钉三件事：
  ① `_pick_model` 按 (provider, modelId) 精确选，同 id 跨供应商不串台；
  ② `fallback_candidates` 的第一候选就是请求的模型，不是全局 activeModel；
  ③ `/api/ai/chat/stream` 把请求的 model/provider 原样交给内核桥。
"""
from __future__ import annotations

import json

import pytest

from app.core import dsh_bridge


CFG = {
    "activeModelId": "agnes-2.5-flash",
    "models": [
        {"provider": "agnes", "modelId": "agnes-2.5-flash", "baseUrl": "https://a/v1"},
        {"provider": "google", "modelId": "gemini-3.8-flash", "baseUrl": "https://g/v1"},
        {"provider": "custom", "modelId": "gemini-3.8-flash", "baseUrl": "https://c/v1"},
    ],
    "fallbackChain": [],
}


def test_pick_model_provider_disambiguates():
    picked = dsh_bridge._pick_model(CFG, model_id="gemini-3.8-flash", provider="custom")
    assert picked is not None and picked["provider"] == "custom"
    google = dsh_bridge._pick_model(CFG, model_id="gemini-3.8-flash", provider="google")
    assert google is not None and google["provider"] == "google"
    # 点名的供应商不存在：不许拿另一家的同名模型顶替
    assert dsh_bridge._pick_model(CFG, model_id="gemini-3.8-flash", provider="nope") is None


def test_fallback_candidates_first_is_requested_model():
    cands = dsh_bridge.fallback_candidates(
        CFG, policy=dsh_bridge.DshFallbackPolicy(
            enabled=True, max_candidates=3, total_budget_s=30.0
        ),
        model_id="gemini-3.8-flash", provider="custom",
    )
    assert cands[0]["provider"] == "custom"
    assert cands[0]["modelId"] == "gemini-3.8-flash"
    # 不传 model_id 时仍按全局 activeModel（改造前行为不变）
    default = dsh_bridge.fallback_candidates(
        CFG, policy=dsh_bridge.DshFallbackPolicy(
            enabled=True, max_candidates=3, total_budget_s=30.0
        )
    )
    assert default[0]["provider"] == "agnes"


@pytest.mark.asyncio
async def test_流式入口把请求模型交给内核桥(tmp_path, monkeypatch):
    from app.api import ai as ai_api

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    captured: dict = {}

    async def fake_stream(prompt, **kwargs):
        captured.update(kwargs)
        yield {"type": "content", "content": "好的。"}
        yield {"type": "done", "engine": "dsh", "session_id": "s-p14",
               "elapsed_s": 1.0, "attempts": ()}

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)

    response = await ai_api._ai_chat_stream_core({
        "messages": [{"role": "user", "content": "你好"}],
        "session_id": "chat-p14",
        "model": "gemini-3.8-flash",
        "provider": "custom",
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    assert captured["model_id"] == "gemini-3.8-flash"
    assert captured["model_provider"] == "custom"
    assert '"type": "done"' in body

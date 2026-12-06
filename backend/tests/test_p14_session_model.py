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


def test_未知显式供应商不以跨商同名模型冒充首选():
    cands = dsh_bridge.fallback_candidates(
        CFG,
        policy=dsh_bridge.DshFallbackPolicy(
            enabled=False, max_candidates=1, total_budget_s=30.0
        ),
        model_id="gemini-3.8-flash", provider="nope",
    )
    assert cands == [], "找不到请求供应商时不得把 google/custom 同名条目当 selected"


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
        "messages": [{"role": "user", "content": "请分析这段剧情结构并给出修改建议"}],
        "session_id": "chat-p14",
        "model": "gemini-3.8-flash",
        "provider": "custom",
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    assert captured["model_id"] == "gemini-3.8-flash"
    assert captured["model_provider"] == "custom"
    assert captured["chat_session_id"] == "chat-p14"
    assert '"type": "done"' in body


@pytest.mark.asyncio
async def test_显式供应商不被跨商同名模型顶替(monkeypatch):
    from app.api import ai as ai_api

    cfg = {
        "models": [
            {"id": "cfg-google", "provider": "google", "modelId": "shared-model",
             "baseUrl": "https://g/v1", "apiKey": "g"},
            {"id": "cfg-custom", "provider": "custom", "modelId": "custom-real",
             "baseUrl": "https://c/v1", "apiKey": "c"},
        ],
        "activeModelId": "cfg-google",
    }
    from app.core import llm_helper

    monkeypatch.delenv("CUSTOM_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(ai_api, "load_model_config", lambda: cfg)
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda: None)
    # 走真实 get_model_credentials，只隔离它内部的磁盘配置与供应商账本；
    # spy 记录真实返回值，用来证明 B 供应商的 key/baseUrl 没被 A 借走。
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    monkeypatch.setattr(
        llm_helper._provider_store, "resolve_route",
        lambda *_a, **_k: {"enabled": True, "apiKeys": [], "baseUrl": ""},
    )
    resolved_credentials = {}
    real_get_credentials = llm_helper.get_model_credentials

    def _credential_spy(provider, model):
        result = real_get_credentials(provider, model)
        resolved_credentials["value"] = result
        return result

    monkeypatch.setattr(ai_api, "get_model_credentials", _credential_spy)

    captured = {}

    async def fake_run(prompt, **kwargs):
        captured.update(kwargs)
        yield {"type": "done", "engine": "dsh", "session_id": "s", "attempts": ()}

    async def no_quality(*args, **kwargs):
        return {"allow_commit": True, "issues": [], "repaired": False}

    async def no_memory(*args, **kwargs):
        return False

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_run)
    monkeypatch.setattr(ai_api, "_assess_answer_quality_enforced", no_quality)
    monkeypatch.setattr(ai_api, "_remember_assistant_turn", no_memory)
    response = await ai_api._ai_chat_stream_core({
        "messages": [{"role": "user", "content": "请分析这段剧情结构并给出修改建议"}],
        "session_id": "chat-provider-boundary",
        "model": "shared-model",
        "provider": "custom",
    })
    async for _ in response.body_iterator:
        pass

    assert captured["model_provider"] == "custom"
    assert captured["model_id"] == "shared-model"
    assert captured["chat_session_id"] == "chat-provider-boundary"
    # custom 下没有 shared-model 条目：仍按 custom 解析。同供应商 key 池允许
    # 复用（这里是 c），但绝不能拿 google 的 https://g/v1 + key=g，也不能把
    # actual_model 改成 google 条目的模型。
    assert resolved_credentials["value"] == ("c", "", "shared-model")

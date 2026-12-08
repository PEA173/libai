"""多模型联合解读：显式模型优先于功能域映射（Token 大盘按真实模型记账）。"""
import pytest

from app.core import llm_helper


def _fake_config():
    return {
        "activeModelId": "cfg_agnes",
        "featureModelMapping": {"market_radar": "cfg_agnes"},
        "models": [
            {
                "id": "cfg_agnes", "provider": "agnes", "modelId": "agnes-3.0-flash",
                "apiKey": "k1", "baseUrl": "https://agnes.example/v1", "enabled": True,
            },
            {
                "id": "cfg_doc", "provider": "docode", "modelId": "deepseek-v4.1-flash",
                "apiKey": "k2", "baseUrl": "https://docode.example/v1", "enabled": True,
            },
        ],
    }


def test_explicit_model_wins_when_feature_domain_is_none(monkeypatch):
    monkeypatch.setattr(llm_helper, "load_live_model_config", _fake_config)
    monkeypatch.setattr(llm_helper, "get_active_model_id", lambda: "cfg_agnes")

    provider, model_id, _key, _url, cfg_id = llm_helper.validate_and_resolve_model(
        model_id="deepseek-v4.1-flash", provider=None, feature_domain=None,
    )
    assert (provider, model_id, cfg_id) == ("docode", "deepseek-v4.1-flash", "cfg_doc")


def test_feature_domain_mapping_still_overrides_when_explicitly_requested(monkeypatch):
    """保留既有功能域语义：调用方仍可用 feature_domain 主动路由。"""
    monkeypatch.setattr(llm_helper, "load_live_model_config", _fake_config)
    monkeypatch.setattr(llm_helper, "get_active_model_id", lambda: "cfg_agnes")

    provider, model_id, _key, _url, cfg_id = llm_helper.validate_and_resolve_model(
        model_id="deepseek-v4.1-flash", provider=None, feature_domain="market_radar",
    )
    assert (provider, model_id, cfg_id) == ("agnes", "agnes-3.0-flash", "cfg_agnes")


@pytest.mark.asyncio
async def test_explicit_ollama_model_skips_vram_auto_select(monkeypatch):
    """显式点名的 Ollama 模型不得被显存自动选模替换（Muse 复核 P1）。"""
    captured = {}

    async def _must_not_auto_select(*args, **kwargs):
        raise AssertionError("显式指定模型时不得触发 VRAM 自动选模")

    async def _fake_inner(provider, api_key, base_url, model, *args, **kwargs):
        captured["model"] = model
        return "ok"

    monkeypatch.setattr(llm_helper, "_auto_select_local_model", _must_not_auto_select)
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _fake_inner)

    out = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}],
        model="qwen2.5:14b",
        provider="ollama",
        api_key="k",
        base_url="http://127.0.0.1:11434/v1",
    )
    assert out == "ok"
    assert captured["model"] == "qwen2.5:14b"


@pytest.mark.asyncio
async def test_unspecified_ollama_model_still_auto_selects(monkeypatch):
    """未点名模型时保留原行为：按显存自动选模。"""
    captured = {}

    async def _fake_auto_select(task_type, max_tokens):
        return "auto-picked:7b"

    async def _fake_inner(provider, api_key, base_url, model, *args, **kwargs):
        captured["model"] = model
        return "ok"

    monkeypatch.setattr(llm_helper, "_auto_select_local_model", _fake_auto_select)
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _fake_inner)

    out = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}],
        provider="ollama",
        api_key="k",
        base_url="http://127.0.0.1:11434/v1",
    )
    assert out == "ok"
    assert captured["model"] == "auto-picked:7b"

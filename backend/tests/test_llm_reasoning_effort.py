"""推理强度（reasoning effort）配置与映射的单测。

T-018c 口径（用户决定）：
1. 声明优先：模型配置里显式声明的 `reasoningEfforts` 是唯一可选档位集，声明之外一律丢弃；
2. 未声明（键缺失 / 空数组）：通用档位 low/medium/high 是**正式来源**，用户显式选择后透传；
3. 默认不选：没选 = 空 = 请求里不带 `reasoning_effort`（绝不自动选 medium）。
"""

import pytest

from app.core import llm_helper
from app.core.llm_helper import (
    GENERIC_REASONING_EFFORTS,
    _normalize_reasoning_effort,
    _reasoning_thinking_budget,
    get_model_declared_reasoning_efforts,
    get_model_reasoning_efforts,
    infer_model_reasoning,
    stream_openai_compatible,
)

_DECLARED_FULL = ["low", "medium", "high"]
_DECLARED_MAX = ["low", "medium", "high", "max"]


def test_global_tier_tuple_is_gone():
    """旧的全集常量不得再存在（否则它又会变成「唯一档位来源」）。"""
    assert not hasattr(llm_helper, "_REASONING_EFFORTS")


def test_generic_efforts_exclude_max():
    """通用档位 = low/medium/high（max 只在声明过它的路由上原样发出）。"""
    assert tuple(GENERIC_REASONING_EFFORTS) == ("low", "medium", "high")


def test_normalize_reasoning_effort_declared_wins():
    # 已声明：按声明放行（大小写归一）
    assert _normalize_reasoning_effort("low", "agnes", _DECLARED_FULL) == "low"
    assert _normalize_reasoning_effort("HIGH", "openai", _DECLARED_FULL) == "high"
    # 声明了，但用户选的档位不在声明内 → 丢弃
    assert _normalize_reasoning_effort("high", "openai", ["low"]) == ""
    # off / 空 / 未知值
    assert _normalize_reasoning_effort("off", "deepseek", _DECLARED_FULL) == ""
    assert _normalize_reasoning_effort("", "deepseek", _DECLARED_FULL) == ""
    assert _normalize_reasoning_effort("ultra", "deepseek", _DECLARED_FULL) == ""
    # max 只对 DeepSeek 原样发送，其他网关按声明降级为 high（避免 400）
    assert _normalize_reasoning_effort("max", "deepseek", _DECLARED_MAX) == "max"
    assert _normalize_reasoning_effort("max", "nvidia", _DECLARED_MAX) == "high"


def test_normalize_reasoning_effort_generic_when_undeclared():
    # 未声明（None / 空列表）：通用集合内的显式选择透传
    assert _normalize_reasoning_effort("low", "agnes", []) == "low"
    assert _normalize_reasoning_effort("medium", "openai", None) == "medium"
    assert _normalize_reasoning_effort("HIGH", "custom") == "high"
    # 通用集合之外（max / 未知值）→ 丢弃
    assert _normalize_reasoning_effort("max", "deepseek", []) == ""
    assert _normalize_reasoning_effort("max", "openai") == ""
    assert _normalize_reasoning_effort("ultra", "openai", None) == ""
    # 默认不选 → 不发送
    assert _normalize_reasoning_effort("", "openai", []) == ""
    assert _normalize_reasoning_effort("off", "openai") == ""
    # provider 映射同样生效：Anthropic 把通用档位映射成扩展思考预算
    assert _reasoning_thinking_budget(_normalize_reasoning_effort("low", "anthropic", [])) == 2048
    assert _reasoning_thinking_budget(_normalize_reasoning_effort("high", "anthropic", None)) == 16384


def test_reasoning_thinking_budget():
    assert _reasoning_thinking_budget("low") == 2048
    assert _reasoning_thinking_budget("medium") == 8192
    assert _reasoning_thinking_budget("high") == 16384
    assert _reasoning_thinking_budget("max") == 32768
    assert _reasoning_thinking_budget("off") == 0


def test_get_model_reasoning_efforts_only_reads_declaration():
    assert get_model_reasoning_efforts({"reasoningEfforts": ["low", "ULTRA", "high", "off", "low"]}) == [
        "low", "high",
    ]
    assert get_model_reasoning_efforts({"reasoningEfforts": []}) == []
    assert get_model_reasoning_efforts({"name": "deepseek-r1"}) == []
    assert get_model_reasoning_efforts(None) == []


def test_declared_lookup_matches_model_id_and_provider(monkeypatch):
    config = {
        "models": [
            {"id": "cfg-1", "modelId": "shared-model", "provider": "nvidia", "reasoningEfforts": ["low"]},
            {"id": "cfg-2", "modelId": "shared-model", "provider": "deepseek", "reasoningEfforts": _DECLARED_MAX},
            {"id": "cfg-3", "modelId": "plain-model", "provider": "agnes"},
        ]
    }
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)
    assert get_model_declared_reasoning_efforts("shared-model", "deepseek") == _DECLARED_MAX
    assert get_model_declared_reasoning_efforts("shared-model", "nvidia") == ["low"]
    assert get_model_declared_reasoning_efforts("cfg-2") == _DECLARED_MAX
    # 未声明 → 空列表（调用方据此走通用档位）
    assert get_model_declared_reasoning_efforts("plain-model", "agnes") == []
    assert get_model_declared_reasoning_efforts("unknown-model") == []


def test_infer_model_reasoning_only_touches_known_reasoning_models():
    config = {
        "models": [
            {"id": "1", "name": "deepseek-v4-flash", "provider": "nvidia"},
            {"id": "2", "name": "agnes-2.5-flash", "provider": "agnes"},
            {"id": "3", "name": "my-model", "provider": "custom", "reasoningEfforts": []},
            {"id": "4", "name": "o3-mini", "provider": "openai"},
            {"id": "5", "name": "deepseek-v4-pro", "provider": "deepseek"},
        ]
    }
    assert infer_model_reasoning(config) is True
    by_id = {m["id"]: m for m in config["models"]}
    assert by_id["1"]["reasoningEfforts"] == ["low", "medium", "high"]
    assert by_id["1"]["defaultReasoningEffort"] == "medium"
    assert "reasoningEfforts" not in by_id["2"]
    # 显式空数组 = 用户关闭，不得回填
    assert by_id["3"]["reasoningEfforts"] == []
    assert by_id["4"]["reasoningEfforts"] == ["low", "medium", "high"]
    assert by_id["5"]["reasoningEfforts"] == ["low", "medium", "high", "max"]
    # 幂等：第二次不再产生变更
    assert infer_model_reasoning(config) is False


class _FakeResponse:
    status_code = 200

    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"reasoning_content":"先想一下","content":"答案"}}]}'
        yield 'data: [DONE]'

    async def aiter_text(self):
        yield ""


class _FakeStream:
    async def __aenter__(self):
        return _FakeResponse()

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeClient:
    def __init__(self):
        self.payload = {}

    def stream(self, method, url, headers=None, json=None):
        self.payload = json or {}
        return _FakeStream()


async def _collect(captured, **kwargs):
    fake = _FakeClient()
    original = llm_helper.get_http_client
    llm_helper.get_http_client = lambda: fake
    try:
        chunks = []
        async for chunk in stream_openai_compatible(
            "test-key", "https://example.test/v1", "test-model",
            [{"role": "user", "content": "hi"}],
            **kwargs,
        ):
            chunks.append(chunk)
    finally:
        llm_helper.get_http_client = original
    captured.update(fake.payload)
    return chunks


@pytest.fixture
def _declared_test_model(monkeypatch):
    """test-model 在配置里声明 low/medium/high/max。"""
    config = {"models": [{
        "id": "cfg-test", "modelId": "test-model", "provider": "openai",
        "reasoningEfforts": _DECLARED_MAX,
    }]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)


@pytest.fixture
def _undeclared_test_model(monkeypatch):
    """test-model 在配置里未声明档位（模拟老模型/普通模型）。"""
    config = {"models": [{"id": "cfg-test", "modelId": "test-model", "provider": "openai"}]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)


@pytest.mark.asyncio
async def test_verify1_declared_effort_passed_through(_declared_test_model):
    """验收①：声明内的档位 → 请求里带同名 reasoning_effort。"""
    captured = {}
    chunks = await _collect(captured, reasoning_effort="high", provider="openai")
    assert captured["reasoning_effort"] == "high"
    assert captured["chat_template_kwargs"] == {"thinking": True}
    assert any('"type": "thinking"' in c for c in chunks)
    assert any('"type": "content"' in c for c in chunks)


@pytest.mark.asyncio
async def test_verify2_effort_outside_declaration_dropped(monkeypatch):
    """验收②：声明外的档位 → 请求里没有 reasoning_effort（声明不得被放开）。"""
    config = {"models": [{
        "id": "cfg-test", "modelId": "test-model", "provider": "openai",
        "reasoningEfforts": ["low"],
    }]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)
    captured = {}
    await _collect(captured, reasoning_effort="high", provider="openai")
    assert "reasoning_effort" not in captured
    assert captured["chat_template_kwargs"] == {"thinking": False}


@pytest.mark.asyncio
async def test_verify3_undeclared_explicit_choice_passed_through(_undeclared_test_model):
    """验收③：未声明 + 用户显式选择通用档位 → 透传 reasoning_effort。"""
    captured = {}
    await _collect(captured, reasoning_effort="low", provider="openai")
    assert captured["reasoning_effort"] == "low"
    assert captured["chat_template_kwargs"] == {"thinking": True}
    # 通用集合之外的值仍然丢弃（未声明 ≠ 什么都收）
    captured = {}
    await _collect(captured, reasoning_effort="max", provider="openai")
    assert "reasoning_effort" not in captured


@pytest.mark.asyncio
async def test_verify4_undeclared_without_choice_sends_nothing(_undeclared_test_model):
    """验收④：未声明 + 用户未选（空/off）→ payload 里没有 reasoning_effort。"""
    captured = {}
    await _collect(captured, reasoning_effort="", provider="openai")
    assert "reasoning_effort" not in captured
    assert captured["chat_template_kwargs"] == {"thinking": False}
    captured = {}
    await _collect(captured, reasoning_effort="off", provider="openai")
    assert "reasoning_effort" not in captured


@pytest.mark.asyncio
async def test_stream_payload_max_maps_to_provider_contract(monkeypatch):
    config = {"models": [
        {"id": "cfg-a", "modelId": "test-model", "provider": "nvidia", "reasoningEfforts": _DECLARED_MAX},
        {"id": "cfg-b", "modelId": "test-model", "provider": "deepseek", "reasoningEfforts": _DECLARED_MAX},
    ]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)
    captured = {}
    await _collect(captured, reasoning_effort="max", provider="nvidia")
    assert captured["reasoning_effort"] == "high"
    captured = {}
    await _collect(captured, reasoning_effort="max", provider="deepseek")
    assert captured["reasoning_effort"] == "max"


@pytest.mark.asyncio
async def test_stream_payload_without_effort_keeps_thinking_disabled(_declared_test_model):
    captured = {}
    await _collect(captured, reasoning_effort="off", provider="openai")
    assert "reasoning_effort" not in captured
    assert captured["chat_template_kwargs"] == {"thinking": False}


@pytest.mark.asyncio
async def test_models_endpoint_exposes_declared_efforts(monkeypatch):
    """GET /api/ai/models 把「模型 → 可用档位」暴露给前端（未声明 = 空列表）。"""
    import app.api.ai as ai_api
    import app.api.ollama as ollama_api

    monkeypatch.setattr(ollama_api, "cleanup_orphaned_model_config", lambda *a, **k: None, raising=False)
    config = {"models": [
        {"id": "cfg-1", "modelId": "deepseek-v4-pro", "name": "DeepSeek V4 Pro",
         "provider": "deepseek", "reasoningEfforts": _DECLARED_MAX, "defaultReasoningEffort": "medium"},
        {"id": "cfg-2", "modelId": "agnes-2.5-flash", "name": "Agnes 2.5 Flash", "provider": "agnes"},
    ]}
    monkeypatch.setattr(ai_api, "load_model_config", lambda: config)

    data = await ai_api.get_models()
    models = {m["model_id"]: m for m in data["data"]["configuredModels"]}
    assert models["deepseek-v4-pro"]["reasoning_efforts"] == _DECLARED_MAX
    assert models["deepseek-v4-pro"]["default_reasoning_effort"] == "medium"
    assert models["deepseek-v4-pro"]["config_id"] == "cfg-1"
    assert models["agnes-2.5-flash"]["reasoning_efforts"] == []

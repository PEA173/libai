"""P1 function calling 基座：call_llm_structured / _call_llm_inner 的 tools 透传与解析

钉三条契约：
1. 旧路径字节级不变：不传 tools 时 payload 里不许出现 tools/tool_choice，
   _call_llm_inner 默认返回 str（既有 monkeypatch 的 fake_inner 按旧签名收参）。
2. tool_calls 统一形状 {id,name,arguments(dict)}：OpenAI 的 arguments 是 JSON 字符串，
   解析失败保留 {"_raw": 原文}（模型吐坏 JSON 是要暴露的事实，不许静默丢）。
3. Ollama 原生通道 + tools = 显式 ValueError：静默忽略等于骗调用方说它有工具能力。
"""
import pytest

from app.core import llm_helper


TOOLS = [{
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "搜索互联网",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}]


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


class _FakeHttpClient:
    def __init__(self, data):
        self.data = data
        self.captured = []

    async def post(self, url, headers=None, json=None):
        self.captured.append({"url": url, "headers": headers, "payload": json})
        return _FakeResponse(self.data)


def _pool_manager_stub():
    class M:
        @staticmethod
        async def get_pool(*a, **k):
            return None
    return lambda: M()


@pytest.mark.asyncio
async def test_openai_tools_passthrough_and_tool_calls_parsed(monkeypatch):
    """OpenAI 兼容协议：payload 带 tools/tool_choice；JSON 字符串 arguments 解析成 dict"""
    client = _FakeHttpClient({
        "choices": [{
            "message": {
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "web_search", "arguments": "{\"query\": \"三体\"}"},
                }],
            },
        }],
    })
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: client)

    result = await llm_helper._call_llm_inner(
        "deepseek", "sk-test", "https://api.test/v1", "test-model",
        [{"role": "user", "content": "搜一下三体"}],
        0.7, 2000, 0.9, 0.0, 0.0, False,
        None,
        tools=TOOLS, tool_choice="auto", return_structured=True,
    )

    payload = client.captured[0]["payload"]
    assert payload["tools"] == TOOLS
    assert payload["tool_choice"] == "auto"
    assert result["tool_calls"] == [{
        "id": "call_1", "name": "web_search", "arguments": {"query": "三体"},
    }]
    assert result["finish_reason"] == "tool_calls"
    assert result["provider"] == "deepseek"


@pytest.mark.asyncio
async def test_openai_without_tools_keeps_payload_and_str_return(monkeypatch):
    """旧路径回归守卫：不传 tools 时 payload 无 tools 键，默认返回 str"""
    client = _FakeHttpClient({
        "choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}],
    })
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: client)

    result = await llm_helper._call_llm_inner(
        "deepseek", "sk-test", "https://api.test/v1", "test-model",
        [{"role": "user", "content": "你好"}],
        0.7, 2000, 0.9, 0.0, 0.0, False,
        None,
    )

    assert "tools" not in client.captured[0]["payload"]
    assert "tool_choice" not in client.captured[0]["payload"]
    assert result == "你好"


@pytest.mark.asyncio
async def test_openai_bad_json_arguments_kept_raw(monkeypatch):
    """arguments 不是合法 JSON 时保留 _raw 原文，不静默丢弃"""
    client = _FakeHttpClient({
        "choices": [{
            "message": {
                "content": "",
                "tool_calls": [{
                    "id": "call_2",
                    "type": "function",
                    "function": {"name": "web_search", "arguments": "不是json"},
                }],
            },
        }],
    })
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: client)

    result = await llm_helper._call_llm_inner(
        "deepseek", "sk-test", "https://api.test/v1", "test-model",
        [{"role": "user", "content": "x"}],
        0.7, 2000, 0.9, 0.0, 0.0, False,
        None,
        tools=TOOLS, return_structured=True,
    )

    assert result["tool_calls"][0]["arguments"] == {"_raw": "不是json"}


@pytest.mark.asyncio
async def test_anthropic_tools_converted_and_tool_use_parsed(monkeypatch):
    """Anthropic：OpenAI schema 转 input_schema；tool_use blocks 拆成 tool_calls"""
    client = _FakeHttpClient({
        "content": [
            {"type": "text", "text": "我先搜一下。"},
            {"type": "tool_use", "id": "tu_1", "name": "web_search",
             "input": {"query": "三体"}},
        ],
        "stop_reason": "tool_use",
    })
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: client)

    result = await llm_helper._call_llm_inner(
        "anthropic", "sk-test", "https://api.test", "claude-test",
        [{"role": "user", "content": "搜一下三体"}],
        0.7, 2000, 0.9, 0.0, 0.0, False,
        None,
        tools=TOOLS, tool_choice="required", return_structured=True,
    )

    payload = client.captured[0]["payload"]
    assert payload["tools"] == [{
        "name": "web_search",
        "description": "搜索互联网",
        "input_schema": TOOLS[0]["function"]["parameters"],
    }]
    assert payload["tool_choice"] == {"type": "any"}
    assert result["content"] == "我先搜一下。"
    assert result["tool_calls"] == [{
        "id": "tu_1", "name": "web_search", "arguments": {"query": "三体"},
    }]
    assert result["finish_reason"] == "tool_calls"


@pytest.mark.asyncio
async def test_anthropic_tool_choice_name_mapping(monkeypatch):
    """{"type":"function","function":{"name":X}} → {"type":"tool","name":X}"""
    client = _FakeHttpClient({"content": [{"type": "text", "text": "ok"}]})
    monkeypatch.setattr(llm_helper, "get_http_client", lambda: client)

    await llm_helper._call_llm_inner(
        "anthropic", "sk-test", "https://api.test", "claude-test",
        [{"role": "user", "content": "x"}],
        0.7, 2000, 0.9, 0.0, 0.0, False,
        None,
        tools=TOOLS,
        tool_choice={"type": "function", "function": {"name": "web_search"}},
        return_structured=True,
    )

    assert client.captured[0]["payload"]["tool_choice"] == {"type": "tool", "name": "web_search"}


@pytest.mark.asyncio
async def test_ollama_with_tools_raises_honestly():
    """Ollama 原生通道 + tools = 显式 ValueError（在 worker pool 之前拦）"""
    with pytest.raises(ValueError, match="function calling"):
        await llm_helper._call_llm_inner(
            "ollama", "ollama", "http://localhost:11434", "qwen3:8b",
            [{"role": "user", "content": "x"}],
            0.7, 2000, 0.9, 0.0, 0.0, False,
            None,
            tools=TOOLS, return_structured=True,
        )


@pytest.mark.asyncio
async def test_call_llm_structured_rejects_ollama_before_fallback(monkeypatch):
    """入口层守卫：ollama + tools 在 fallback 循环之前就报错，不触发跨 provider 级联"""
    async def _no_auto(task_type, max_tokens):
        return None

    monkeypatch.setattr(llm_helper, "_auto_select_local_model", _no_auto)

    with pytest.raises(ValueError, match="function calling"):
        await llm_helper.call_llm_structured(
            [{"role": "user", "content": "hi"}],
            provider="ollama", model="test-model",
            api_key="ollama", base_url="http://localhost:11434",
            skip_auto_injection=True,
            tools=TOOLS,
        )


@pytest.mark.asyncio
async def test_call_llm_structured_wraps_plain_text_result(monkeypatch):
    """模型没吐 tool_calls 时也返回统一 dict 形状（agent 循环不用猜返回类型）"""
    captured_kwargs = {}

    async def fake_inner(provider, key, base_url, model, *args, **kwargs):
        captured_kwargs.update(kwargs)
        return "纯文本回复"

    monkeypatch.setattr(llm_helper, "_call_llm_inner", fake_inner)
    monkeypatch.setattr(llm_helper, "_load_fallback_config", lambda: {
        "enabled": False, "timeoutSeconds": 5,
        "maxRetriesPerProvider": 1, "backoffBaseSeconds": 0,
        "backoffMaxSeconds": 0, "backoffJitter": 0,
    })
    monkeypatch.setattr(llm_helper, "_load_fallback_chain", lambda: [])
    monkeypatch.setattr("app.core.key_rotator.get_key_pool_manager", _pool_manager_stub())

    async def _no_usage(*a, **k):
        pass

    monkeypatch.setattr("app.api.billing.record_cloud_usage", _no_usage)

    result = await llm_helper.call_llm_structured(
        [{"role": "user", "content": "hi"}],
        provider="deepseek", model="test-model",
        api_key="sk-test", base_url="https://api.test/v1",
        skip_auto_injection=True,
        tools=TOOLS,
    )

    assert captured_kwargs.get("return_structured") is True
    assert captured_kwargs.get("tools") == TOOLS
    assert result == {
        "content": "纯文本回复",
        "tool_calls": [],
        "finish_reason": "stop",
        "provider": "deepseek",
        "model": "test-model",
    }

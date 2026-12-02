"""T-343 g) 后端把请求体里的 reasoning_effort 变成上游参数的证据（单测，断言真实 payload）。

链路（前端选择 → 请求体 → 上游 payload）：
  ui-frontend/src/api/ai.ts:487-489 / :804-806   选择 → payload.reasoning_effort
  backend/app/api/ai.py:1578 / :2767 / :4938     请求体读取 reasoning_effort
  backend/app/core/llm_helper.py:3648-3655       流式 OpenAI 兼容 payload 注入点
  backend/app/core/llm_helper.py:3229-3240       非流式 OpenAI 兼容 payload 注入点
  backend/app/core/llm_helper.py:636-676         _normalize_reasoning_effort（门禁 + wire 映射）
  backend/app/core/effort_declaration.py:161-182 map_effort_to_wire（max 的三条去向）

本文件不 mock llm_helper 的档位逻辑，只 mock 掉 HTTP 客户端，
断言**真正要发出去的 json**。
"""

import pytest

from app.core import llm_helper
from app.core.llm_helper import _normalize_reasoning_effort, stream_openai_compatible

NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"


class _FakeResponse:
    status_code = 200

    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"reasoning_content":"先想一下","content":"答案"}}]}'
        yield "data: [DONE]"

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


async def _capture(reasoning_effort: str, provider: str = "nvidia", model: str = NVIDIA_MODEL):
    fake = _FakeClient()
    original = llm_helper.get_http_client
    llm_helper.get_http_client = lambda: fake
    try:
        chunks = []
        async for chunk in stream_openai_compatible(
            "test-key",
            "https://integrate.api.nvidia.com/v1",
            model,
            [{"role": "user", "content": "1+1=?"}],
            reasoning_effort=reasoning_effort,
            provider=provider,
            max_tokens=64,
        ):
            chunks.append(chunk)
    finally:
        llm_helper.get_http_client = original
    return fake.payload, chunks


@pytest.fixture
def undeclared_nvidia(monkeypatch):
    """用户当前在用的模型：nvidia 家、模型配置里**没有**声明档位。"""
    config = {"models": [{"id": "cfg-nv", "modelId": NVIDIA_MODEL, "provider": "nvidia"}]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)


@pytest.mark.asyncio
async def test_t343_g_low_and_high_reach_upstream_payload(undeclared_nvidia):
    """低/高两档真的出现在上游 payload 里，且值不同。"""
    low, _ = await _capture("low")
    high, _ = await _capture("high")
    assert low["reasoning_effort"] == "low"
    assert high["reasoning_effort"] == "high"
    assert low["reasoning_effort"] != high["reasoning_effort"]
    # 开启思考时同时注入模板开关（llama.cpp 系认识；云端忽略）
    assert low["chat_template_kwargs"] == {"thinking": True}
    assert high["chat_template_kwargs"] == {"thinking": True}


@pytest.mark.asyncio
async def test_t343_g_default_and_off_send_nothing(undeclared_nvidia):
    """默认（空）/ off / 「自动」未解析 → payload 里根本没有 reasoning_effort。"""
    for value in ("", "off", "auto"):
        payload, _ = await _capture(value)
        assert "reasoning_effort" not in payload, f"{value!r} 不应发出 reasoning_effort"
        assert payload["chat_template_kwargs"] == {"thinking": False}


def test_t343_g_auto_is_not_a_wire_value():
    """「自动」是界面取值，不是发给模型的档位：走到后端只会被丢弃（并记 warning）。"""
    assert _normalize_reasoning_effort("auto", "nvidia", []) == ""
    assert _normalize_reasoning_effort("high", "nvidia", []) == "high"


def test_t343_g_declared_model_gates_the_field(monkeypatch):
    """模型声明了档位 → 只放行声明内的值（声明外的不会发出去）。"""
    config = {"models": [{"id": "cfg-nv", "modelId": NVIDIA_MODEL, "provider": "nvidia", "reasoningEfforts": ["medium"]}]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)
    assert _normalize_reasoning_effort("high", "nvidia", ["medium"]) == ""
    assert _normalize_reasoning_effort("medium", "nvidia", ["medium"]) == "medium"


def test_t343_g_api_layer_passes_the_field_through():
    """/api/ai/chat 与 /api/ai/chat/stream 都从请求体取 reasoning_effort 并透传给 llm_helper。

    源码级断言：这里只锁「字段被读取并继续往下传」这件事，行为由上面几条实测覆盖。
    """
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "api" / "ai.py"
    text = src.read_text(encoding="utf-8")
    assert 'request.get("reasoning_effort"' in text
    assert "reasoning_effort=reasoning_effort" in text

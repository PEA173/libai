"""T-355 g) 后端这一层的口径：思考开关是二值的，档位只是照发（单测，断言真实 payload）。

链路（前端档位 → 请求体 → 上游 payload）：
  ui-frontend/src/lib/reasoning.ts  THINKING_LADDER / resolveSendThinking   四档 → thinking + 附加提示
  ui-frontend/src/api/ai.ts         applyThinkingPlan                       reasoning_effort / enable_thinking / messages
  backend/app/api/ai.py:1578        请求体读取 reasoning_effort
  backend/app/core/llm_helper.py:3648-3655（流式）、:3229-3255（非流式）
                                    档位归一 + chat_template_kwargs.thinking 注入

本文件只 mock 掉 HTTP 客户端，断言真正要发出去的 json：
  1. 关闭 ⇒ thinking=false 且不带 reasoning_effort；
  2. 低/中/高 ⇒ thinking=true（三档**同一个值**，wire 上只有两种状态）；
  3. 附加提示不进 wire 字段（前端并进 system 消息），后端不凭空造字段。

实测背景（docs/T-355-思考强度界限.md）：reasoning_effort 上游认，但不决定思考量。
"""

import pytest

from app.core import llm_helper
from app.core.llm_helper import stream_openai_compatible

NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"


class _FakeResponse:
    status_code = 200

    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"content":"答案"}}]}'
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


async def _capture(reasoning_effort: str, enable_thinking: bool, messages=None):
    fake = _FakeClient()
    original = llm_helper.get_http_client
    llm_helper.get_http_client = lambda: fake
    try:
        async for _ in stream_openai_compatible(
            "test-key",
            "https://integrate.api.nvidia.com/v1",
            NVIDIA_MODEL,
            messages or [{"role": "user", "content": "1+1=?"}],
            reasoning_effort=reasoning_effort,
            enable_thinking=enable_thinking,
            provider="nvidia",
            max_tokens=64,
        ):
            pass
    finally:
        llm_helper.get_http_client = original
    return fake.payload


@pytest.fixture
def undeclared_nvidia(monkeypatch):
    """用户当前在用的模型：nvidia 家、模型配置里没有声明档位（只放行通用 low/medium/high）。"""
    config = {"models": [{"id": "cfg-nv", "modelId": NVIDIA_MODEL, "provider": "nvidia"}]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)


@pytest.mark.asyncio
async def test_t355_g_thinking_is_binary_on_the_wire(undeclared_nvidia):
    """低/中/高在 wire 上必须是**同一个** thinking 值：只有两种状态可表达。"""
    payloads = {}
    for effort in ("low", "medium", "high"):
        payloads[effort] = await _capture(effort, enable_thinking=True)

    thinking_values = {effort: payload["chat_template_kwargs"]["thinking"] for effort, payload in payloads.items()}
    assert thinking_values == {"low": True, "medium": True, "high": True}
    # 档位只是照发（上游认这个字段），三档的值不同但 thinking 相同
    assert [payloads[e]["reasoning_effort"] for e in ("low", "medium", "high")] == ["low", "medium", "high"]


@pytest.mark.asyncio
async def test_t355_g_off_means_thinking_false_and_no_effort(undeclared_nvidia):
    """关闭 = thinking false + 不带 reasoning_effort（与"低"形成唯一的二值对照）。"""
    payload = await _capture("", enable_thinking=False)
    assert payload["chat_template_kwargs"] == {"thinking": False}
    assert "reasoning_effort" not in payload


@pytest.mark.asyncio
async def test_t355_g_hint_travels_as_system_message_not_as_wire_field(undeclared_nvidia):
    """附加提示走 messages（前端并进去），后端不新增任何 wire 字段。"""
    hint = "作答前请先列出要点，再展开作答；要点用短句，不要复述问题。"
    payload = await _capture(
        "medium",
        enable_thinking=True,
        messages=[{"role": "system", "content": hint}, {"role": "user", "content": "1+1=?"}],
    )
    assert payload["messages"][0]["role"] == "system"
    assert hint in payload["messages"][0]["content"]
    for key in ("reasoning_hint", "thinking_hint", "thinking_budget"):
        assert key not in payload

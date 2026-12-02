"""T-420：模型「测试 / 诊断」的结构化归因回归。

钉住（任务书 a / b / e）：
  a. 4 种失败（DNS / 连不上 / 401 / 404 模型不存在）都返回结构化 reason + 可执行建议；
  b. 成功时给真值（模型名 / 延迟 / tokens / 状态码），失败时**不返回伪造值**
     （字段是 None，不是 "-"，也不是编出来的 0）；
  e. `nvidia/nemotron-3-super-120b-a12b` 的 404 有明确结论：
     服务商说「Not found for account」→ 账户没开通 → 建议换模型，**不许建议改 Base URL**；
     只有网关纯文本 404（路径没命中）才建议查 Base URL。

全部走 httpx.MockTransport 桩，不联网。
"""

import asyncio
import json

import httpx
import pytest

from app.api import ai as ai_api
from app.core import model_diagnose as md


def _transport(status: int = 200, body: str = "", headers=None, exc=None):
    """桩 HTTP：给什么回什么；exc 非空时抛异常（模拟 DNS/连接失败）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if exc is not None:
            raise exc
        return httpx.Response(status, text=body, headers=headers or {})

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """不读真实 .env；每个用例结束后恢复正常联网。"""
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda: None)
    yield
    md.set_transport_for_tests(None)


def _diagnose(model_id: str = "m", provider: str = "nvidia", api_key: str = "nvapi-test-key-1234"):
    return asyncio.run(
        ai_api.diagnose_model_connection(
            {
                "baseUrl": "https://integrate.api.nvidia.com/v1",
                "modelId": model_id,
                "provider": provider,
                "capabilities": ["chat"],
                "apiKey": api_key,
                "testPrompt": "Ping",
            }
        )
    )


# ---------- a. 四种失败：reason + 可执行建议 ----------
@pytest.mark.parametrize(
    "case,transport,expected_reason",
    [
        (
            "dns",
            _transport(exc=httpx.ConnectError("[Errno 11001] getaddrinfo failed")),
            md.REASON_DNS,
        ),
        (
            "connect",
            _transport(exc=httpx.ConnectError("Connection refused")),
            md.REASON_CONNECT,
        ),
        (
            "auth",
            _transport(401, json.dumps({"error": {"message": "Invalid API key"}})),
            md.REASON_AUTH,
        ),
        (
            "404-model",
            _transport(404, json.dumps({"status": 404, "title": "Not Found",
                                        "detail": "Function 'x': Not found for account 'y'"})),
            md.REASON_MODEL_NOT_ENTITLED,
        ),
    ],
)
def test_four_failures_give_structured_reason_and_advice(case, transport, expected_reason):
    md.set_transport_for_tests(transport)
    out = _diagnose()

    assert out["code"] == 1, case
    data = out["data"]
    assert data["status"] == "error"
    assert data["reason"] == expected_reason, (case, data["reason"])
    assert data["reasonLabel"], "结论必须有一句人话"
    assert data["advice"], "必须给下一步怎么办"
    # 建议要可执行：不能是空的，也不能是原始英文异常
    assert "Traceback" not in data["advice"]


def test_real_reasons_have_distinct_copy():
    """四种失败的文案必须彼此不同，否则用户还是分不清。"""
    labels = {md.reason_label(r) for r in (
        md.REASON_DNS, md.REASON_CONNECT, md.REASON_AUTH, md.REASON_MODEL_NOT_ENTITLED,
    )}
    advices = {md.advice_for(r) for r in (
        md.REASON_DNS, md.REASON_CONNECT, md.REASON_AUTH, md.REASON_MODEL_NOT_ENTITLED,
    )}
    assert len(labels) == 4
    assert len(advices) == 4


# ---------- b. 成功给真值；失败不伪造 ----------
def test_success_returns_real_fields():
    body = json.dumps(
        {
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "id": "chatcmpl-abc123",
            "choices": [{"message": {"content": "你好"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        }
    )
    md.set_transport_for_tests(_transport(200, body, {"nvcf-reqid": "req-abc"}))

    data = _diagnose(model_id="nvidia/nemotron-3.5-lightning-30b-a3b")["data"]

    assert data["status"] == "connected"
    assert data["reason"] == md.REASON_OK
    assert data["actualModel"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert data["requestId"] == "req-abc"
    assert data["httpStatus"] == 200
    assert data["latencyMs"] is not None and data["latencyMs"] >= 0
    assert data["usage"] == {"promptTokens": 12, "completionTokens": 3, "totalTokens": 15}


def test_failure_has_no_fabricated_values():
    md.set_transport_for_tests(
        _transport(404, json.dumps({"status": 404, "detail": "Not found for account 'y'"}))
    )
    data = _diagnose()["data"]

    # 拿不到的就是 None：不写 "-"，也不编 0 tokens / 假模型名
    assert data["actualModel"] is None
    assert data["usage"] is None
    assert data["requestId"] is None
    assert data["httpStatus"] == 404
    for key in ("actualModel", "requestId", "usage"):
        assert data[key] != "-"
    assert '"usage": 0' not in json.dumps(data)


def test_200_but_unexpected_shape_is_reported_not_invented():
    """200 却不是聊天补全：归因为返回格式不对，不假装成功、不编模型名。"""
    md.set_transport_for_tests(_transport(200, json.dumps({"hello": "world"})))
    data = _diagnose()["data"]

    assert data["status"] == "error"
    assert data["reason"] == md.REASON_BAD_RESPONSE
    assert data["actualModel"] is None


# ---------- e. 那个 NVIDIA 404 的结论 ----------
def test_nvidia_404_says_switch_model_not_change_base_url():
    """实机原文：{"detail": "Function '…': Not found for account '…'"} → 换模型。"""
    md.set_transport_for_tests(
        _transport(404, json.dumps({
            "status": 404, "title": "Not Found",
            "detail": "Function 'ac74040f-9fc9-4c5e': Not found for account 'Z6xT'",
        }))
    )
    data = _diagnose(model_id="nvidia/nemotron-3-super-120b-a12b")["data"]

    assert data["reason"] == md.REASON_MODEL_NOT_ENTITLED
    assert "换一个模型" in data["advice"]
    # 关键：不许再把人往 Base URL 上带
    assert "Base URL" not in data["advice"]


def test_gateway_text_404_points_at_base_url():
    """网关纯文本 404（路径没命中）才该建议查地址。"""
    md.set_transport_for_tests(_transport(404, "404 page not found"))
    data = _diagnose()["data"]

    assert data["reason"] == md.REASON_ENDPOINT_MISSING
    assert "Base URL" in data["advice"]


# ---------- 回归：密钥只在 .env 时，诊断也要真发请求 ----------
def test_env_key_fallback_prevents_empty_apikey_400(monkeypatch):
    """旧实现：前端留空 key（密钥在 .env）→ 直接 400，一次请求都没发，面板全 "-"。"""
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-from-env-123456")
    md.set_transport_for_tests(
        _transport(404, json.dumps({"detail": "Not found for account 'y'"}))
    )

    out = asyncio.run(
        ai_api.diagnose_model_connection(
            {
                "baseUrl": "https://integrate.api.nvidia.com/v1",
                "modelId": "nvidia/nemotron-3-super-120b-a12b",
                "provider": "nvidia",
                "capabilities": ["chat"],
            }
        )
    )

    assert out["code"] == 1
    assert out["data"]["reason"] == md.REASON_MODEL_NOT_ENTITLED
    assert out["data"]["httpStatus"] == 404


# ---------- 脱敏 ----------
def test_provider_message_is_redacted():
    secret = "nvapi-supersecret-abcdef123456"
    md.set_transport_for_tests(
        _transport(401, json.dumps({"error": {"message": f"bad key {secret} for account"}}))
    )
    data = _diagnose(api_key=secret)["data"]

    dumped = json.dumps(data, ensure_ascii=False)
    assert secret not in dumped
    assert "***" in (data["providerMessage"] or "")

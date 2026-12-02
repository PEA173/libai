"""T-371：按服务商适配「获取可用模型」。

覆盖：Gemini / OpenAI 兼容 / Anthropic 三个适配器的请求形状与解析、
Ollama 原生、不支持的服务商、四类失败 reason、以及端点层不泄漏上游原文。
全部用桩，不联网（不读任何真实密钥）。
"""
from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.api import model_list_adapters as adapters
from app.core import model_catalog


class _Resp:
    def __init__(self, status_code: int = 200, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("响应没有 JSON 体")
        return self._payload


def _install(monkeypatch, *, response=None, raises=None, sink=None):
    """把 httpx.AsyncClient 换成桩；sink 收集 (url, headers, params)。"""

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, headers=None, params=None, **kwargs):
            if sink is not None:
                sink.append({"url": url, "headers": dict(headers or {}), "params": dict(params or {})})
            if raises is not None:
                raise raises
            return response

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)


def _run(provider: str, base_url: str, api_key: str = "stub-key"):
    """跑一次**联网**适配器。

    `use_catalog=False`：T-423 之后内置提供商（google/anthropic/openai…）会先读
    DSH 内置目录、根本不联网，而这一批用例要钉的是联网适配器的线形（URL / 头 /
    解析 / reason 分类），所以显式关掉目录。目录优先由 test_model_catalog_t423.py 钉。
    """
    import asyncio

    return asyncio.run(adapters.fetch_provider_models(provider, base_url, api_key, use_catalog=False))


# ------------------------------------------------------- a. Gemini 适配器
def test_gemini_adapter_strips_models_prefix(monkeypatch):
    """a. 桩返回 {models:[{name:"models/gemini-2.5-flash"}]} ⇒ 解析出 gemini-2.5-flash。"""
    calls: list[dict] = []
    payload = {"models": [{"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "inputTokenLimit": 1048576}]}
    _install(monkeypatch, response=_Resp(200, payload), sink=calls)

    result = _run("google", "https://generativelanguage.googleapis.com/v1beta", "AIza-stub")

    assert result.ok, result.reason
    assert result.adapter == "gemini"
    assert [m["id"] for m in result.models] == ["gemini-2.5-flash"]
    assert result.models[0]["name"] == "Gemini 2.5 Flash"
    assert result.models[0]["context_length"] == 1048576
    # 请求形状：GET {base}/models，密钥走 x-goog-api-key 头（不进 URL）
    assert calls[0]["url"] == "https://generativelanguage.googleapis.com/v1beta/models"
    assert calls[0]["headers"]["x-goog-api-key"] == "AIza-stub"
    assert "stub" not in calls[0]["url"]
    assert "Authorization" not in calls[0]["headers"]


def test_gemini_adapter_uses_provider_id_not_url_shape(monkeypatch):
    """适配器只看 provider id：同样的 OpenAI 风格地址，google 仍按 Gemini 学会解析 models[]。"""
    _install(monkeypatch, response=_Resp(200, {"models": [{"name": "gemini-2.0-flash"}]}))
    result = _run("google", "https://example.invalid/v1beta")
    assert result.adapter == "gemini"
    assert [m["id"] for m in result.models] == ["gemini-2.0-flash"]


# ------------------------------------------------------- b. OpenAI 兼容适配器
def test_openai_compatible_adapter_parses_data(monkeypatch):
    """b. 桩返回 {data:[{id:"x"}]} ⇒ 解析出 x，且带 Bearer 头。"""
    calls: list[dict] = []
    _install(monkeypatch, response=_Resp(200, {"data": [{"id": "x", "owned_by": "vendor"}]}), sink=calls)

    result = _run("nvidia", "https://integrate.api.nvidia.com/v1", "nvapi-stub")

    assert result.ok, result.reason
    assert result.adapter == "openai"
    assert [m["id"] for m in result.models] == ["x"]
    assert result.models[0]["owned_by"] == "vendor"
    assert calls[0]["url"] == "https://integrate.api.nvidia.com/v1/models"
    assert calls[0]["headers"]["Authorization"] == "Bearer nvapi-stub"


def test_unknown_provider_falls_back_to_openai_shape(monkeypatch):
    """未知 provider id ⇒ OpenAI 兼容兜底（不是直接放弃）。"""
    _install(monkeypatch, response=_Resp(200, {"data": [{"id": "m-1"}]}))
    result = _run("some-new-vendor", "https://api.example.invalid/v1")
    assert result.ok
    assert result.adapter == "openai"
    assert [m["id"] for m in result.models] == ["m-1"]


# ------------------------------------------------------- c. Anthropic 适配器
def test_anthropic_adapter_headers_and_parse(monkeypatch):
    """c. 桩返回 {data:[{id:"claude-3"}]} ⇒ 解析出 claude-3，头里带 x-api-key + anthropic-version。"""
    calls: list[dict] = []
    _install(monkeypatch, response=_Resp(200, {"data": [{"id": "claude-3", "display_name": "Claude 3"}]}), sink=calls)

    result = _run("anthropic", "https://api.anthropic.com/v1", "sk-ant-stub")

    assert result.ok, result.reason
    assert result.adapter == "anthropic"
    assert [m["id"] for m in result.models] == ["claude-3"]
    headers = calls[0]["headers"]
    assert headers["x-api-key"] == "sk-ant-stub"
    assert headers["anthropic-version"] == adapters.ANTHROPIC_VERSION
    assert "Authorization" not in headers
    assert calls[0]["url"] == "https://api.anthropic.com/v1/models?limit=1000"


# ------------------------------------------------------- Ollama 原生 / 不支持
def test_ollama_adapter_uses_api_tags(monkeypatch):
    """Ollama 的根地址上没有 /models，走原生 GET /api/tags。"""
    calls: list[dict] = []
    _install(monkeypatch, response=_Resp(200, {"models": [{"name": "llama3.2:3b"}]}), sink=calls)
    result = _run("ollama", "http://127.0.0.1:11434", "")
    assert result.ok
    assert [m["id"] for m in result.models] == ["llama3.2:3b"]
    assert calls[0]["url"] == "http://127.0.0.1:11434/api/tags"


def test_unsupported_provider_never_hits_network(monkeypatch):
    """没有官方列表接口的服务商 ⇒ 明确标 unsupported，且不发请求。"""
    calls: list[dict] = []
    _install(monkeypatch, response=_Resp(200, {"data": []}), sink=calls)
    result = _run("cloudflare", "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1")
    assert result.reason == adapters.REASON_UNSUPPORTED
    assert calls == []
    assert result.message == "这个服务商不能自动获取模型，请手动填写模型名"


# ------------------------------------------------------- d. 四类失败文案
@pytest.mark.parametrize("status,reason,message", [
    (401, "auth", "这个密钥不能用，请检查是否填对"),
    (403, "auth", "这个密钥不能用，请检查是否填对"),
    (404, "unsupported", "这个服务商不能自动获取模型，请手动填写模型名"),
    (405, "unsupported", "这个服务商不能自动获取模型，请手动填写模型名"),
    (500, "other", "获取失败，请稍后再试"),
])
def test_http_status_maps_to_reason_and_neutral_copy(monkeypatch, status, reason, message):
    """d. 状态码 → reason → 一句中性人话，上游原文不外传。"""
    _install(monkeypatch, response=_Resp(status, None, text="upstream trace id=abc"))
    result = _run("openai", "https://api.example.invalid/v1")
    assert result.reason == reason
    assert result.message == message
    assert "trace id" not in result.message


def test_gemini_invalid_key_400_maps_to_auth(monkeypatch):
    """Gemini 对无效 key 给 400 + API_KEY_INVALID ⇒ 归到 auth，而不是泛泛的 other。"""
    _install(monkeypatch, response=_Resp(400, None, text='{"error":{"status":"INVALID_ARGUMENT","message":"API key not valid"}}'))
    result = _run("google", "https://generativelanguage.googleapis.com/v1beta")
    assert result.reason == "auth"


def test_network_errors_map_to_network(monkeypatch):
    """d. 连不上/超时 ⇒ network（一句「连接不上」，不是「请稍后再试」）。"""
    _install(monkeypatch, raises=httpx.ConnectError("boom"))
    result = _run("openai", "https://api.example.invalid/v1")
    assert result.reason == "network"
    assert result.message == "连接不上这个服务商，请检查网络后重试"

    _install(monkeypatch, raises=httpx.TimeoutException("slow"))
    result = _run("openai", "https://api.example.invalid/v1")
    assert result.reason == "network"


def test_empty_list_maps_to_empty(monkeypatch):
    """g. 取到 0 个 ⇒ reason=empty（界面「没有取到模型，请手动填写」）。"""
    _install(monkeypatch, response=_Resp(200, {"data": []}))
    result = _run("openai", "https://api.example.invalid/v1")
    assert result.reason == "empty"
    assert result.message == "没有取到模型，请手动填写"


def test_upstream_detail_only_reaches_logger(monkeypatch, caplog):
    """④ 上游状态码 / 原文写日志，但不进返回值。"""
    _install(monkeypatch, response=_Resp(418, None, text="secret-upstream-detail"))
    with caplog.at_level("WARNING"):
        result = _run("openai", "https://api.example.invalid/v1")
    assert result.reason == "other"
    assert "secret-upstream-detail" in caplog.text
    assert "secret-upstream-detail" not in (result.message or "")


# ------------------------------------------------------- 端点层：reason 回传 + 不泄漏
@pytest.fixture()
def api_client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")
    return TestClient(mini)


def test_endpoint_returns_reason_and_never_echoes_upstream(api_client, monkeypatch):
    """e. 端点返回 reason，正文里不出现上游 URL / 原始报错 / 堆栈。"""
    _install(monkeypatch, response=_Resp(401, None, text="Traceback: upstream url https://api.example.invalid/v1/models boom"))
    body = api_client.post(
        "/api/ai/models/fetch-remote",
        json={"provider": "openai", "baseUrl": "https://api.example.invalid/v1", "apiKey": "sk-stub"},
    ).json()

    assert body["code"] == 1
    assert body["data"]["reason"] == "auth"
    assert body["message"] == "这个密钥不能用，请检查是否填对"
    dumped = str(body)
    assert "api.example.invalid" not in dumped
    assert "Traceback" not in dumped
    assert "401" not in body["message"]


def test_endpoint_gemini_success_payload(api_client, monkeypatch):
    """端点 + Gemini 适配器串起来：count/adapter/模型名都对，name 已去 models/ 前缀。

    google 是内置提供商，T-423 之后端点会先读目录；这里把目录关掉，测联网那条路
    （目录优先 / 不联网由 test_model_catalog_t423.py 钉）。
    """
    monkeypatch.setattr(model_catalog, "resolve_route", lambda provider, base_url="": None)
    _install(monkeypatch, response=_Resp(200, {"models": [
        {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "inputTokenLimit": 1048576},
        {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro"},
    ]}))
    body = api_client.post(
        "/api/ai/models/fetch-remote",
        json={"provider": "google", "baseUrl": "https://generativelanguage.googleapis.com/v1beta", "apiKey": "AIza-stub"},
    ).json()

    assert body["code"] == 0, body
    assert body["data"]["count"] == 2
    assert body["data"]["adapter"] == "gemini"
    assert [m["id"] for m in body["data"]["models"]] == ["gemini-2.5-flash", "gemini-2.5-pro"]
    assert body["data"]["models"][0]["name"] == "Gemini 2.5 Flash"

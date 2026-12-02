"""fetch-remote 的口径（T-126R 立，T-371 改）。

T-371 改动：**取到 0 个 = 失败类**（code:1 + data.reason="empty"），
因为界面必须说「没有取到模型，请手动填写」，不能假装成功；
四类失败一律只回中性文案，状态码/上游原文只在日志里。
全部用桩，不联网。
"""
from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")  # router 自带 /ai 前缀
    return TestClient(mini)


class _Resp:
    def __init__(self, status_code: int = 200, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("响应没有 JSON 体")
        return self._payload


def _install_transport(monkeypatch, *, response=None, raises=None, sink=None):
    """把 httpx.AsyncClient 换成桩：默认返回 response，raises 非空时抛该异常。"""

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, headers=None, **kwargs):
            if sink is not None:
                sink.append({"url": url, "headers": dict(headers or {})})
            if raises is not None:
                raise raises
            return response

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)


def _call(client, **overrides):
    body = {
        "provider": "openai",
        "baseUrl": "https://stub.invalid/v1",
        "apiKey": "sk-test-stub",
    }
    body.update(overrides)
    return client.post("/api/ai/models/fetch-remote", json=body)


# -------------------------------------------------- 空列表 = 失败类（T-371 新口径）
def test_empty_model_list_is_a_failure_class(client, monkeypatch):
    """提供商标 200 且 data=[] ⇒ code:1 + reason=empty + 「没有取到模型，请手动填写」。"""
    calls: list[dict] = []
    _install_transport(monkeypatch, response=_Resp(200, {"data": []}), sink=calls)
    resp = _call(client)

    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 1, body
    assert body["data"]["reason"] == "empty"
    assert body["message"] == "没有取到模型，请手动填写"
    # 真的是打到了 baseUrl + /models，不是被别的东西短路
    assert calls and calls[0]["url"] == "https://stub.invalid/v1/models"


def test_empty_model_list_missing_data_key_also_empty_reason(client, monkeypatch):
    """老服务商可能连 data 字段都没有 ⇒ 同样按「没有取到模型」处理。"""
    _install_transport(monkeypatch, response=_Resp(200, {}))
    body = _call(client).json()
    assert body["code"] == 1, body
    assert body["data"]["reason"] == "empty"


# -------------------------------------------------- 真失败：reason + 中性文案
@pytest.mark.parametrize("status,reason", [(401, "auth"), (403, "auth"), (500, "other"), (404, "unsupported"), (405, "unsupported")])
def test_http_error_maps_to_reason_without_echoing_status(client, monkeypatch, status, reason):
    """鉴权/权限/服务商异常仍是失败：code:1 + machine-readable reason，正文不回显状态码。"""
    _install_transport(monkeypatch, response=_Resp(status, None, text="stub body"))
    body = _call(client).json()
    assert body["code"] == 1, body
    assert body["data"]["reason"] == reason
    assert str(status) not in body["message"]
    assert "stub body" not in str(body)


def test_connect_error_maps_to_network(client, monkeypatch):
    """网络不通 ⇒ reason=network + 「连接不上这个服务商」。"""
    _install_transport(monkeypatch, raises=httpx.ConnectError("boom"))
    body = _call(client).json()
    assert body["code"] == 1, body
    assert body["data"]["reason"] == "network"
    assert body["message"] == "连接不上这个服务商，请检查网络后重试"


def test_timeout_maps_to_network(client, monkeypatch):
    """超时 ⇒ reason=network。"""
    _install_transport(monkeypatch, raises=httpx.TimeoutException("slow"))
    body = _call(client).json()
    assert body["code"] == 1, body
    assert body["data"]["reason"] == "network"


# -------------------------------------------------- 非空列表口径不变
def test_non_empty_list_unchanged(client, monkeypatch):
    """有模型时口径不变：code:0 + 完整字段（id/name/owned_by/capabilities/context_length）。"""
    payload = {
        "data": [
            {"id": "gpt-4o-mini", "name": "gpt-4o-mini", "owned_by": "openai", "context_length": 128000},
            {"id": "gpt-4o", "name": "gpt-4o", "owned_by": "openai"},
        ]
    }
    _install_transport(monkeypatch, response=_Resp(200, payload))
    body = _call(client).json()

    assert body["code"] == 0, body
    models = body["data"]["models"]
    assert [m["id"] for m in models] == ["gpt-4o-mini", "gpt-4o"]
    assert body["data"]["count"] == 2
    assert body["data"]["adapter"] == "openai"
    assert models[0]["context_length"] == 128000
    assert models[0]["owned_by"] == "openai"
    assert isinstance(models[0]["capabilities"], list)
    assert models[1]["context_length"] is None

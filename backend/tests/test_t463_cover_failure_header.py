# -*- coding: utf-8 -*-
"""T-463 · 封面失败「卡在哪一步」必须真的送到浏览器。

断点背景：T-451 把步骤标记放进响应头 X-Cover-Failure-Kind，但 main.py 的全局
HTTPException 拦截器重建响应体时不转交 exc.headers —— 隔离实例实测 400 响应里
根本没有这个头，前端只能按状态码猜成 request_invalid（「参数没通过检查」），
把「模型不支持出图」说成「你的参数有问题」。本文件钉住：
  a. 生成失败的状态码照旧（4xx 原样，其余 502）；
  b. 响应头里真的有 X-Cover-Failure-Kind；
  c. 正文仍是那句中性人话，形状与全局拦截器一致（success/msg/message/detail/data）；
  d. 认不出步骤时不给假的标记（宁可不给）。
"""
import httpx
import pytest
from fastapi import FastAPI, HTTPException

from app.api import cover as cover_mod
from app.main import http_exception_handler


def _app():
    """真实的 app 形状：全局 HTTPException 拦截器 + 封面路由。

    T-465 起封面路由不再挂 route_class 子类（响应头由全局拦截器转交，见 main.py），
    所以这里必须装**真的**那个拦截器 —— 否则测到的是框架默认行为，不是线上那条路。
    """
    app = FastAPI()
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.include_router(cover_mod.router, prefix="/api")
    return app


async def _post(payload):
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/cover/generate", json=payload)


_PAYLOAD = {"engine": "text2img", "prompt": "一只猫", "width": 256, "height": 340}


@pytest.mark.asyncio
async def test_no_image_model_reaches_browser_as_header(monkeypatch):
    def _no_model(_mid=None):
        raise cover_mod._cover_failure(400, kind=cover_mod.COVER_STEP_NO_IMAGE_MODEL)

    monkeypatch.setattr(cover_mod, "_resolve_model", _no_model)
    resp = await _post(_PAYLOAD)
    assert resp.status_code == 400
    assert resp.headers.get(cover_mod.COVER_FAILURE_KIND_HEADER) == "no_image_model"
    body = resp.json()
    assert body["detail"] == cover_mod.NEUTRAL_COVER_FAILURE_MESSAGE
    assert body["msg"] == cover_mod.NEUTRAL_COVER_FAILURE_MESSAGE
    assert body["success"] is False
    assert body["data"] == []
    assert body["status_code"] == 400
    for leak in ("agnes", "http", "traceback", "model_id"):
        assert leak not in resp.text.lower(), "失败正文回显了内部信息: " + leak


@pytest.mark.asyncio
async def test_provider_unsupported_maps_to_its_own_step(monkeypatch):
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(_MODEL))

    async def _unsupported(*_a, **_kw):
        raise cover_mod.HTTPException(status_code=400, detail="暂不支持该生图供应商: xyz")

    monkeypatch.setattr(cover_mod, "_is_agnes_image_model", lambda _m: False)
    monkeypatch.setattr(cover_mod, "_generate_openai_compatible", _unsupported)
    resp = await _post(_PAYLOAD)
    assert resp.status_code == 400
    assert resp.headers.get(cover_mod.COVER_FAILURE_KIND_HEADER) == "image_provider_unsupported"


@pytest.mark.asyncio
async def test_upstream_failure_keeps_502_and_kind(monkeypatch):
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(_MODEL))

    async def _boom(*_a, **_kw):
        raise RuntimeError("upstream exploded https://api.example/v1")

    monkeypatch.setattr(cover_mod, "_is_agnes_image_model", lambda _m: False)
    monkeypatch.setattr(cover_mod, "_generate_openai_compatible", _boom)
    resp = await _post(_PAYLOAD)
    assert resp.status_code == 502
    assert resp.headers.get(cover_mod.COVER_FAILURE_KIND_HEADER) == "upstream_failed"


@pytest.mark.asyncio
async def test_unknown_step_gives_no_header_at_all(monkeypatch):
    """宁可不给标记，也不给一个错的步骤（前端会按状态码保守归类）。"""

    def _anonymous(_mid=None):
        raise cover_mod._cover_failure(400)

    monkeypatch.setattr(cover_mod, "_resolve_model", _anonymous)
    resp = await _post(_PAYLOAD)
    assert resp.status_code == 400
    assert cover_mod.COVER_FAILURE_KIND_HEADER not in resp.headers
    assert resp.json()["detail"] == cover_mod.NEUTRAL_COVER_FAILURE_MESSAGE


@pytest.mark.asyncio
async def test_validation_error_still_goes_through_framework(monkeypatch):
    """422 参数校验不归本单接管：仍由框架原样回 422。"""
    resp = await _post({"prompt": "缺少 engine"})
    assert resp.status_code == 422


_MODEL = {
    "id": "m1",
    "provider": "custom",
    "baseUrl": "https://api.example/v1",
    "apiKey": "k",
    "modelId": "img-1",
    "capabilities": ["image"],
}
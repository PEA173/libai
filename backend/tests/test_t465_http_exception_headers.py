# -*- coding: utf-8 -*-
"""T-465 · 全局 HTTPException 拦截器必须转交 exc.headers。

断点背景：拦截器重建响应体（success/msg/message/detail/data）时漏了 exc.headers，
于是 raise HTTPException(..., headers={"x-...": ...}) 的标记到不了浏览器 ——
T-451 的 X-Cover-Failure-Kind 就是这么丢的，T-463 只能用 APIRoute 子类绕。
根因修在拦截器上之后，本文件钉住：
  a. 任意 HTTPException 的自定义头原样出现在响应里；
  b. 状态码与正文形状一个字都没变（前端三种读法不受影响）；
  c. 没带 headers 时不多出空头；
  d. 封面路由不再靠自己造响应，也能带着步骤标记到浏览器（防回退）。
"""
import httpx
import pytest
from fastapi import FastAPI, HTTPException

from app.main import http_exception_handler


def _app():
    """最小 app + **真的**那个全局拦截器。"""
    app = FastAPI()
    app.add_exception_handler(HTTPException, http_exception_handler)

    @app.get("/boom")
    async def _boom():
        raise HTTPException(status_code=418, detail="上游原始报错 upstream boom", headers={"x-test": "1"})

    @app.get("/plain")
    async def _plain():
        raise HTTPException(status_code=404, detail="没找到")

    return app


async def _get(path):
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


@pytest.mark.asyncio
async def test_custom_header_survives_the_global_handler():
    resp = await _get("/boom")
    assert resp.status_code == 418
    assert resp.headers.get("x-test") == "1"


@pytest.mark.asyncio
async def test_status_and_body_shape_are_unchanged():
    resp = await _get("/boom")
    body = resp.json()
    assert body["success"] is False
    assert body["msg"] == body["message"] == body["detail"]
    assert body["data"] == []
    assert body["status_code"] == 418
    assert body["detail"], "正文必须还是那句中文人话"


@pytest.mark.asyncio
async def test_no_headers_means_no_extra_header():
    resp = await _get("/plain")
    assert resp.status_code == 404
    assert "x-test" not in resp.headers


@pytest.mark.asyncio
async def test_cover_failure_kind_still_reaches_browser_without_route_subclass(monkeypatch):
    """T-463 的 APIRoute 子类已删（T-465 修根因）：标记仍必须到浏览器。"""
    from app.api import cover as cover_mod

    app = FastAPI()
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.include_router(cover_mod.router, prefix="/api")

    def _no_model(_mid=None):
        raise cover_mod._cover_failure(400, kind=cover_mod.COVER_STEP_NO_IMAGE_MODEL)

    monkeypatch.setattr(cover_mod, "_resolve_model", _no_model)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/cover/generate",
            json={"engine": "text2img", "prompt": "一只猫", "width": 256, "height": 340},
        )
    assert resp.status_code == 400
    assert resp.headers.get(cover_mod.COVER_FAILURE_KIND_HEADER) == cover_mod.COVER_STEP_NO_IMAGE_MODEL
    assert resp.json()["detail"] == cover_mod.NEUTRAL_COVER_FAILURE_MESSAGE

"""T-021C：/api/plugins/native/* 的真装链路（开关 / 校验 / 证据透传）。

原则：这些用例 **不真的装任何包** —— 用 monkeypatch 替掉 np.install，
只验证『开关关闭要 409』『profile 非法要 400』『成功要透传三条证据』这三件事。

为什么不直接挂 app.main：main.py 有「启动窗口 warming_up」中间件，
延迟路由在后台线程挂载，测试进程里没挂完 -> 未匹配路由被转成 503。
这里只挂 plugins_router 成一个迷你 app，测的就是这几个 handler 本身。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.plugins import plugins_router
from app.services import dsh_native_plugins as np


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(plugins_router, prefix="/api")
    return TestClient(mini)


def test_开关关闭时安装返回409并说明原因(client, monkeypatch):
    monkeypatch.delenv(np._ENV, raising=False)
    r = client.post("/api/plugins/native/install", json={"package": "@kyf-eng/dsh-threads"})
    assert r.status_code == 409
    body = r.json()
    assert body["success"] is False
    assert "PLUGIN_NATIVE" in body["message"]
    assert body["data"]["switch"] == "PLUGIN_NATIVE"


def test_开关打开但缺少package返回400(client, monkeypatch):
    monkeypatch.setenv(np._ENV, "dsh")
    r = client.post("/api/plugins/native/install", json={})
    assert r.status_code == 400
    assert r.json()["success"] is False


def test_desktop_profile被拒(client, monkeypatch):
    monkeypatch.setenv(np._ENV, "dsh")
    r = client.post("/api/plugins/native/install",
                    json={"package": "@kyf-eng/dsh-threads", "profile": "desktop"})
    assert r.status_code == 400
    assert "desktop" in r.json()["message"]


def test_成功时透传三条证据(client, monkeypatch):
    monkeypatch.setenv(np._ENV, "dsh")
    fake = {
        "ok": True, "code": 0, "profile": "lzh-app", "package": "@x/y",
        "evidence": {"dump_config": True, "dependencies": True, "bundles": True},
        "created_profile": False, "error": None,
    }
    monkeypatch.setattr(np, "install", lambda *a, **k: dict(fake))
    r = client.post("/api/plugins/native/install", json={"package": "@x/y", "profile": "lzh-app"})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["data"]["evidence"] == {"dump_config": True, "dependencies": True, "bundles": True}


def test_失败时返回502并带脚本错误(client, monkeypatch):
    monkeypatch.setenv(np._ENV, "dsh")
    monkeypatch.setattr(np, "install",
                        lambda *a, **k: {"ok": False, "code": 5, "error": "安装失败(code=1)"})
    r = client.post("/api/plugins/native/install", json={"package": "@nope/nope"})
    assert r.status_code == 502
    body = r.json()
    assert body["success"] is False
    assert "安装失败" in body["message"]


def test_status只读且带开关状态(client, monkeypatch):
    monkeypatch.setenv(np._ENV, "dsh")
    r = client.get("/api/plugins/native/status?profile=lzh-app")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["enabled"] is True
    assert data["profile"] == "lzh-app"
    assert isinstance(data["dependencies"], list)
    assert isinstance(data["bundles"], list)


def test_status对非法profile返回400(client, monkeypatch):
    monkeypatch.setenv(np._ENV, "dsh")
    r = client.get("/api/plugins/native/status?profile=desktop")
    assert r.status_code == 400


def test_profile名校验():
    assert np.validate_profile("lzh-app") is None
    assert np.validate_profile("desktop") is not None
    assert np.validate_profile("Bad_Name") is not None
    assert np.validate_profile("") is not None

# -*- coding: utf-8 -*-
"""T-457：保存接口「被防线拦下」要能说清，不许冒成 500。

现场取证（隔离实例 8109，真机请求）：
    PUT /api/ai/model-config   {"models": [1 个]}   （磁盘上原有 9 个）
    → 500 {"success": false, "msg": "服务器内部错误，请查看日志", "data": []}

D3 缩水防线抛的是 ConfigShrinkRefused，但没有任何一层把它翻译成业务拒绝，
于是前端只拿到「500」，界面既说不出原因、也没法讲人话。

本文件钉住：
  a. PUT /ai/model-config 被 D3 拦下 ⇒ 409 + 结构化 detail（数量真值，不含上游原文）；
  b. PUT /ai/model-config/providers 同口径；
  c. 文案里没有数量真值时也能给出 code（不编数）；
  d. 其余异常照旧冒泡（不被伪装成业务拒绝）。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.core import model_provider_store


SHRINK_MESSAGE = (
    "拒绝写入模型配置：数量断崖式缩水（模型 9 → 1）；旧值已备份到 /tmp/x.bak；"
    "确需缩水请显式设置 LZH_ALLOW_CONFIG_SHRINK=1"
)


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(ai_module.router, prefix="/api")
    return TestClient(app)


def _no_registry_sync(monkeypatch):
    async def _noop(_config):
        return {}
    monkeypatch.setattr(ai_module, "_sync_prompts_to_registry", _noop)


def test_put_model_config_maps_shrink_refusal_to_409(client, monkeypatch):
    monkeypatch.setattr(ai_module, "load_model_config", lambda: {"models": [{"id": "a", "provider": "google"}]})
    monkeypatch.setattr(ai_module, "_cascade_sanitize_config", lambda cfg: cfg)
    _no_registry_sync(monkeypatch)

    def _refuse(_config):
        raise ai_module.ConfigShrinkRefused(SHRINK_MESSAGE)

    monkeypatch.setattr(ai_module, "save_model_config", _refuse)

    resp = client.put("/api/ai/model-config", json={"models": [{"id": "a", "provider": "google"}]})

    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "config_shrink_refused"
    assert detail["oldModels"] == 9 and detail["newModels"] == 1
    # 上游原文（备份路径 / 环境变量名）不往界面走
    assert "LZH_ALLOW_CONFIG_SHRINK" not in resp.text
    assert ".bak" not in resp.text


def test_shrink_refusal_body_survives_the_global_http_exception_handler(client, monkeypatch):
    """真机口径（隔离 8109）：detail 必须是对象。

    裸 raise HTTPException(detail=dict) 会被 app/main.py 的拦截器压成字符串
    （实测变成 "请求失败：{'code': ...}"），前端拿不到数量真值。这条守住「绕过压平」。
    """
    monkeypatch.setattr(ai_module, "load_model_config", lambda: {"models": [{"id": "a"}]})
    monkeypatch.setattr(ai_module, "_cascade_sanitize_config", lambda cfg: cfg)
    _no_registry_sync(monkeypatch)

    def _refuse(_config):
        raise ai_module.ConfigShrinkRefused(SHRINK_MESSAGE)

    monkeypatch.setattr(ai_module, "save_model_config", _refuse)
    body = client.put("/api/ai/model-config", json={"models": [{"id": "a"}]}).json()

    assert isinstance(body["detail"], dict), body
    assert body["detail"]["newModels"] == 1
    assert body["code"] == 1


def test_put_providers_maps_shrink_refusal_to_409(client, monkeypatch):
    monkeypatch.setattr(ai_module, "load_model_config", lambda: {"models": [], "providers": []})
    monkeypatch.setattr(model_provider_store, "provider_list", lambda _cfg: [])
    monkeypatch.setattr(model_provider_store, "upsert_provider", lambda _cfg, item: dict(item))

    def _refuse(_config):
        raise ai_module.ConfigShrinkRefused("拒绝写入模型配置：数量断崖式缩水（提供商 3 → 1）；旧值已备份到 /tmp/y.bak")

    monkeypatch.setattr(ai_module, "save_model_config", _refuse)

    resp = client.put("/api/ai/model-config/providers", json={"providers": [{"id": "google"}]})

    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "config_shrink_refused"
    assert detail["oldProviders"] == 3 and detail["newProviders"] == 1


@pytest.mark.parametrize(
    "message, expected",
    [
        ("拒绝写入模型配置：数量断崖式缩水（模型 14 → 1）；其它", {"oldModels": 14, "newModels": 1}),
        ("拒绝写入模型配置：数量断崖式缩水（提供商 4 → 1）；其它", {"oldProviders": 4, "newProviders": 1}),
        ("拒绝写入模型配置：数量断崖式缩水（模型 9 → 1、提供商 3 → 1）",
         {"oldModels": 9, "newModels": 1, "oldProviders": 3, "newProviders": 1}),
        ("拒绝写入模型配置：数量断崖式缩水（）", {}),  # 数量真值缺失：只给 code，不编数
    ],
)
def test_shrink_refusal_detail_extracts_counts(message, expected):
    detail = ai_module._shrink_refusal_detail(RuntimeError(message))
    assert detail["code"] == "config_shrink_refused"
    for key, value in expected.items():
        assert detail[key] == value
    for key in ("oldModels", "newModels", "oldProviders", "newProviders"):
        if key not in expected:
            assert key not in detail


def test_other_write_failures_still_bubble(client, monkeypatch):
    """写盘真炸（磁盘满 / 权限）不是业务拒绝：保持 500，不伪装成 409。"""
    monkeypatch.setattr(ai_module, "load_model_config", lambda: {"models": [{"id": "a"}]})
    monkeypatch.setattr(ai_module, "_cascade_sanitize_config", lambda cfg: cfg)
    _no_registry_sync(monkeypatch)

    def _boom(_config):
        raise OSError("disk full")

    monkeypatch.setattr(ai_module, "save_model_config", _boom)

    with pytest.raises(OSError):
        client.put("/api/ai/model-config", json={"models": [{"id": "a"}]})

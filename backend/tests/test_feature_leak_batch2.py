# -*- coding: utf-8 -*-
"""功能漏修复批2：后端假成功 501 + 危险裸端点鉴权 + Obsidian 旧域弃用明示。

- B-02 m2_17 五端点：禁止假 accepted/恒空/恒 404，统一 501 明示未实现。
- B-03 m2_19 三端点：禁止 200 空数据与假 activated_at，统一 501；422 校验不变。
- 危险面：reveal-key / sync 整库上传下载 / lan 开关与导出 / settings update-apply /
  agent-reach update / font-health rebuild / obsidian 写端点，只认设备密钥。
- Obsidian 旧域：不删路由，deprecated 标记 + 弃用响应头，导入维持 501。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DEVICE_TOKEN = "batch2-device-secret"


@pytest.fixture()
def auth_settings(monkeypatch):
    from app.core.pipeline_config import settings

    monkeypatch.setattr(settings, "AUTH_SECRET_KEY", DEVICE_TOKEN)
    return settings


def _client(*routers_with_prefix) -> TestClient:
    app = FastAPI()
    for router, prefix in routers_with_prefix:
        app.include_router(router, prefix=prefix)
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------- B-02
def test_m2_17_all_endpoints_501_no_fake_success():
    from app.api.m2_17.enhancement import router as enh_router
    from app.api.m2_17.summary import router as sum_router

    client = _client((enh_router, ""), (sum_router, ""))
    cases = [
        ("POST", "/api/m2_17/enhance", {"narrative_id": "x", "analysis_types": ["emotion"]}),
        ("GET", "/api/m2_17/enhancement", None),
        ("GET", "/api/m2_17/enhancement/abc", None),
        ("GET", "/api/m2_17/summary/abc", None),
        ("POST", "/api/m2_17/summary/abc/regenerate", None),
    ]
    for method, url, body in cases:
        resp = client.request(method, url, json=body)
        assert resp.status_code == 501, (method, url, resp.status_code, resp.text)
        assert "尚未实现" in resp.json()["detail"]
        assert "accepted" not in resp.text
        assert "enh_placeholder" not in resp.text


# ---------------------------------------------------------------- B-03
def test_m2_19_all_endpoints_501_no_fake_timestamp():
    from app.m2_19.api.routes import router

    client = _client((router, ""))
    resp = client.post("/api/v1/m2-19/generate", json={"request_id": "r1", "num_candidates": 3})
    assert resp.status_code == 501 and "尚未实现" in resp.json()["detail"]

    resp = client.get("/api/v1/m2-19/plot-plans")
    assert resp.status_code == 501 and "尚未实现" in resp.json()["detail"]

    resp = client.put("/api/v1/m2-19/plot-plans/plan_1/activate", json={"approved_by": "author"})
    assert resp.status_code == 501 and "尚未实现" in resp.json()["detail"]
    assert "activated_at" not in resp.text


def test_m2_19_request_validation_still_422():
    from app.m2_19.api.routes import router

    client = _client((router, ""))
    assert client.post("/api/v1/m2-19/generate", json={"num_candidates": 3}).status_code == 422
    assert client.post(
        "/api/v1/m2-19/generate", json={"request_id": "r", "num_candidates": 99}
    ).status_code == 422
    assert client.put(
        "/api/v1/m2-19/plot-plans/p/activate", json={"approved_by": "a", "extra": 1}
    ).status_code == 422


# ---------------------------------------------------------------- 危险面依赖清单
def _route_deps(router, path: str, method: str):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in (getattr(route, "methods", set()) or set()):
            return [getattr(d, 'dependency', None) or getattr(d, 'call', None) for d in route.dependencies]
    raise AssertionError(f"route not found: {method} {path}")


def test_dangerous_endpoints_require_destructive_auth(monkeypatch):
    # 沙箱 NO_PROXY 含 [::1] 会让 httpx 在 ranking 导入期解析代理时抛 InvalidURL（环境问题非代码问题）
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    from app.middleware.auth import require_destructive_auth
    from app.api import ai as ai_module
    from app.api import obsidian as obsidian_module
    from app.api import ranking as ranking_module
    from app.api import settings as settings_module
    from app.api import sync as sync_module
    from app.api.ai_subroutes import agent_ops

    cases = [
        (ai_module.router, "/ai/model-config/reveal-key", "POST"),
        (sync_module.router, "/sync/webdav/upload", "POST"),
        (sync_module.router, "/sync/webdav/download", "POST"),
        (sync_module.router, "/sync/webdav/test", "POST"),
        (sync_module.router, "/sync/lan/toggle", "POST"),
        (sync_module.router, "/sync/lan/pack", "GET"),
        (settings_module.router, "/api/settings/update/apply", "POST"),
        (agent_ops.router, "/agent-reach/update", "POST"),
        (ranking_module.router, "/ranking/font-health/rebuild", "POST"),
        (obsidian_module.router, "/api/obsidian/vault/config", "POST"),
        (obsidian_module.router, "/api/obsidian/sync/export", "POST"),
    ]
    for router, path, method in cases:
        assert require_destructive_auth in _route_deps(router, path, method), (method, path)


def test_sync_download_rejects_missing_and_wrong_token(auth_settings):
    from app.api.sync import router

    client = _client((router, "/api"))
    body = {"base_url": "https://dav.example", "username": "u", "password": "p"}
    assert client.post("/api/sync/webdav/download", json=body).status_code == 401
    resp = client.post(
        "/api/sync/webdav/download", json=body, headers={"Authorization": "Bearer wrong"}
    )
    assert resp.status_code == 403
    # LAN 导出同样拒绝无凭据
    assert client.get("/api/sync/lan/pack").status_code == 401


def test_sync_download_with_device_token_passes_auth_gate(auth_settings, monkeypatch):
    """带设备密钥应越过鉴权门（远端无数据回 404，而不是 401/403），且不覆盖整库。"""
    from app.api import sync as sync_module

    class _FakeService:
        def __init__(self, **kwargs):
            pass

        async def download(self, scope):
            return None

    monkeypatch.setattr(sync_module, "WebDavSyncService", _FakeService)
    client = _client((sync_module.router, "/api"))
    resp = client.post(
        "/api/sync/webdav/download",
        json={"base_url": "https://dav.example", "username": "u", "password": "p"},
        headers={"Authorization": f"Bearer {DEVICE_TOKEN}"},
    )
    assert resp.status_code == 404, resp.text


def test_reveal_key_requires_device_token(auth_settings, tmp_path, monkeypatch):
    from app.api import ai as ai_module
    from app.core import llm_helper

    cfg = {
        "models": [],
        "providers": [{
            "id": "only", "name": "Only", "baseUrl": "https://only.example/v1",
            "protocol": "openai",
            "apiKeys": [{"keyId": "only-k", "key": "sk-only", "enabled": True}],
            "enabled": True,
        }],
        "defaultModelId": "",
        "activeModelId": "",
    }
    target = tmp_path / "model_config.json"
    target.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)

    client = _client((ai_module.router, "/api"))
    body = {"providerId": "only", "keyId": "only-k"}
    assert client.post("/api/ai/model-config/reveal-key", json=body).status_code == 401
    resp = client.post(
        "/api/ai/model-config/reveal-key", json=body, headers={"Authorization": "Bearer wrong"}
    )
    assert resp.status_code == 403
    assert "sk-only" not in resp.text
    resp = client.post(
        "/api/ai/model-config/reveal-key", json=body,
        headers={"Authorization": f"Bearer {DEVICE_TOKEN}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json().get("data", {}).get("key") == "sk-only"


# ---------------------------------------------------------------- Obsidian 旧域
def test_obsidian_legacy_domain_deprecated_but_routes_kept(auth_settings):
    from app.api.obsidian import router

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.get("/api/obsidian/detect")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("x-libai-deprecated", "").startswith("obsidian-legacy")

    resp = client.post("/api/obsidian/sync/import")
    assert resp.status_code == 501
    assert "不可用" in resp.json()["detail"]
    assert resp.headers.get("x-libai-deprecated", "").startswith("obsidian-legacy")

    # 写端点无设备密钥拒绝
    assert client.post("/api/obsidian/vault/config", json={"vault_path": "/tmp"}).status_code == 401

    schema = app.openapi()
    assert schema["paths"]["/api/obsidian/detect"]["get"].get("deprecated") is True
    assert schema["paths"]["/api/obsidian/sync/import"]["post"].get("deprecated") is True

"""作品物理删除的独立设备密钥门禁与批量请求形状。

不启动完整 app：只挂 novel router 的删除路径，并用替身接管级联实现，
确保 401/403 发生在任何删除副作用之前。
"""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import novel as novel_api
from app.middleware import auth as auth_middleware


@pytest.fixture()
def delete_client(monkeypatch):
    calls: list[list[str]] = []

    async def _fake_cascade(ids):
        calls.append(list(ids))
        return {
            "deleted_count": len(ids),
            "deleted_ids": list(ids),
            "cleaned_tables": ["novels"],
        }

    monkeypatch.setattr(novel_api, "_cascade_delete_novels", _fake_cascade)
    # 关键：全局鉴权关闭时，删除端点仍必须校验设备密钥。
    monkeypatch.setattr(
        auth_middleware,
        "settings",
        SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="device-secret"),
    )

    app = FastAPI()
    app.include_router(novel_api.router, prefix="/api")
    client = TestClient(app)
    return client, calls


def test_batch_delete_requires_device_token_even_when_global_auth_off(delete_client):
    client, calls = delete_client
    response = client.post("/api/novel/batch-delete", json={"novel_ids": ["n1"]})
    assert response.status_code == 401
    assert calls == []

    forbidden = client.post(
        "/api/novel/batch-delete",
        json={"novel_ids": ["n1"]},
        headers={"Authorization": "Bearer wrong"},
    )
    assert forbidden.status_code == 403
    assert calls == []


def test_batch_delete_with_valid_token_deletes_only_submitted_ids(delete_client):
    client, calls = delete_client
    response = client.post(
        "/api/novel/batch-delete",
        json={"novel_ids": ["n1", "n1", " n2 "]},
        headers={"Authorization": "Bearer device-secret"},
    )
    assert response.status_code == 200, response.text
    assert calls == [["n1", "n2"]], "应去除空白与重复 ID，且不扩大删除集"
    assert response.json()["data"]["deleted_ids"] == ["n1", "n2"]


def test_single_delete_requires_token_and_keeps_response_shape(delete_client):
    client, calls = delete_client
    denied = client.delete("/api/novel/n1")
    assert denied.status_code == 401
    assert calls == []

    ok = client.delete(
        "/api/novel/n1", headers={"Authorization": "Bearer device-secret"}
    )
    assert ok.status_code == 200, ok.text
    assert calls == [["n1"]]
    data = ok.json()["data"]
    assert data == {"deleted_id": "n1", "cleaned_tables": ["novels"]}


@pytest.mark.parametrize("payload", [{"novel_ids": []}, {"novel_ids": ["", "  "]}])
def test_empty_batch_selection_is_rejected_before_delete(delete_client, payload):
    client, calls = delete_client
    response = client.post(
        "/api/novel/batch-delete",
        json=payload,
        headers={"Authorization": "Bearer device-secret"},
    )
    # 空数组由 Pydantic min_length 拦；全空白由端点归一化后拦。
    assert response.status_code == 422
    assert calls == []


def _bootstrap_request(host="127.0.0.1", headers=None):
    return SimpleNamespace(
        client=SimpleNamespace(host=host), headers=headers or {},
    )


def test_local_bootstrap_returns_device_key_when_global_auth_off(monkeypatch):
    """删除鉴权依赖设备密钥：全局鉴权关闭时引导也必须给同一把密钥。"""
    import asyncio

    import app.main as main_module

    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="device-secret"),
    )
    res = asyncio.run(main_module.auth_local_bootstrap(_bootstrap_request()))
    assert res == {"auth_enabled": False, "token": "device-secret"}


def test_local_bootstrap_generates_key_when_missing(monkeypatch):
    import asyncio

    import app.main as main_module

    fake = SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="")
    monkeypatch.setattr(main_module, "settings", fake)
    res = asyncio.run(main_module.auth_local_bootstrap(_bootstrap_request()))
    assert res["token"] and fake.AUTH_SECRET_KEY == res["token"]
    assert len(res["token"]) >= 20


def test_local_bootstrap_rejects_non_loopback_and_tunnel_headers(monkeypatch):
    import asyncio

    from fastapi import HTTPException

    import app.main as main_module

    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="device-secret"),
    )

    for req in (
        _bootstrap_request(host="192.168.1.50"),
        _bootstrap_request(headers={"cf-connecting-ip": "203.0.113.5"}),
        _bootstrap_request(headers={"x-forwarded-for": "198.51.100.8"}),
        _bootstrap_request(headers={"x-real-ip": "203.0.113.9"}),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(main_module.auth_local_bootstrap(req))
        assert exc.value.status_code == 403


def test_device_key_persists_across_settings_instances():
    """重启后设备密钥必须复用，否则前端旧 token 全部失效。"""
    from app.core.pipeline_config import Settings

    s1, s2 = Settings(), Settings()
    assert s1.AUTH_SECRET_KEY
    assert s1.AUTH_SECRET_KEY == s2.AUTH_SECRET_KEY


def test_middleware_requires_device_token_for_all_api_deletes(monkeypatch):
    """生产中间件统一收口：任意 /api DELETE 都必须带设备密钥（非仅小说）。"""
    from fastapi import FastAPI

    from app.middleware.auth import AuthMiddleware

    monkeypatch.setattr(
        auth_middleware,
        "settings",
        SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="device-secret"),
    )
    app = FastAPI()

    @app.delete("/api/creative/characters/1")
    async def _delete_character():
        return {"code": 0}

    app.add_middleware(AuthMiddleware, skip_paths=[])
    client = TestClient(app)

    assert client.delete("/api/creative/characters/1").status_code == 401
    assert client.delete(
        "/api/creative/characters/1",
        headers={"Authorization": "Bearer wrong"},
    ).status_code == 403
    assert client.delete(
        "/api/creative/characters/1",
        headers={"Authorization": "Bearer device-secret"},
    ).status_code == 200


def test_all_delete_routes_are_under_api_prefix():
    """路由表棘轮：中间件只拦 /api/ 前缀，任何 DELETE 路由不得挂到前缀之外。

    注意：import app.main 只装配核心路由，40+ 重型路由挂在
    _mount_deferred_routers() 里（lifespan 才执行）。不先挂载就枚举，
    这批路由对棘轮是隐形的——等于只锁了半张路由表。
    """
    import asyncio

    import app.main as main_module
    from app.core import startup_state

    if not startup_state.routes_ready():
        asyncio.run(main_module._mount_deferred_routers())
        startup_state.set_flag("routes_ready", True)

    delete_paths = []
    for route in main_module.app.routes:
        methods = getattr(route, "methods", None) or set()
        if "DELETE" in methods:
            delete_paths.append(str(getattr(route, "path", "")))

    # 非空下限：延迟挂载失败/被跳过时，枚举结果会缩水成个位数，棘轮必须自己叫。
    assert len(delete_paths) >= 20, (
        f"枚举到的 DELETE 路由仅 {len(delete_paths)} 条，延迟路由很可能未挂载: {delete_paths}"
    )
    offenders = [p for p in delete_paths if not p.startswith("/api/")]
    assert offenders == [], f"存在 /api 前缀之外的 DELETE 路由（不会被鉴权中间件拦截）: {offenders}"


def test_audit_clear_requires_device_token(monkeypatch):
    """清空审计日志是最危险的组合入口：必须与删除同门禁。"""
    from fastapi import FastAPI

    from app.api import settings as settings_api

    monkeypatch.setattr(
        auth_middleware,
        "settings",
        SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="device-secret"),
    )
    app = FastAPI()
    app.include_router(settings_api.router)
    client = TestClient(app)

    assert client.post("/api/settings/audit-clear").status_code == 401
    assert client.post(
        "/api/settings/audit-clear",
        headers={"Authorization": "Bearer wrong"},
    ).status_code == 403

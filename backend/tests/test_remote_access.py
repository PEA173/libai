"""
远程访问真做通：局域网开启入口 / PIN 放行 HTTP / 隐形开关默认关 /
PIN 哈希+轮换+限流 / 自建域名不被隧道覆盖 / 随启动自动开启。
"""
import json
import socket
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import remote_access
from app.core.pipeline_config import settings
from app.middleware.auth import AuthMiddleware
from app.api import mobile_sync
from app.api.mobile_sync import router as mobile_router

DEVICE_TOKEN = "test-device-token-0123456789abcdef"
REMOTE = {"x-forwarded-for": "192.168.1.50"}
AUTH = {"authorization": f"Bearer {DEVICE_TOKEN}"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    cfg_path = tmp_path / "mobile_sync_config.json"
    monkeypatch.setattr(remote_access, "CONFIG_PATH", str(cfg_path))
    monkeypatch.setattr(remote_access, "_LEGACY_CONFIG_PATH", str(tmp_path / "legacy.json"))
    monkeypatch.setattr(remote_access, "_current_pin", "")
    remote_access.reset_pin_rate_limit()
    monkeypatch.setattr(settings, "AUTH_SECRET_KEY", DEVICE_TOKEN)
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    monkeypatch.setattr(settings, "TUNNEL_AUTH_REQUIRED", False)

    app = FastAPI()
    app.add_middleware(AuthMiddleware, skip_paths=list(settings.AUTH_SKIP_PATHS))
    app.include_router(mobile_router, prefix="/api/settings/mobile")

    @app.get("/api/workspace/ping")
    def ping():
        return {"ok": True}

    @app.delete("/api/workspace/item")
    def delete_item():
        return {"ok": True}

    client = TestClient(app, raise_server_exceptions=False)
    yield client, cfg_path
    remote_access.reset_pin_rate_limit()


def _enable_lan_config():
    pin = remote_access.ensure_pin()
    remote_access.update_config(lan_remote_enabled=True)
    return pin


# ---------- 默认状态：回环可用，远程不放行，开关默认关 ----------

def test_defaults_switches_off_and_remote_rejected(env):
    client, _ = env
    cfg = remote_access.load_config()
    assert cfg["lan_remote_enabled"] is False
    assert cfg["sync_enabled"] is False
    assert cfg["screen_mirror_enabled"] is False
    assert cfg["allow_remote_control"] is False
    assert cfg["auto_scroll_sync"] is False

    assert client.get("/api/workspace/ping").status_code == 200  # 本机回环
    assert client.get("/api/workspace/ping", headers=REMOTE).status_code == 401
    # 远程没开启时，即使 PIN 正确也不放行
    pin = remote_access.ensure_pin()
    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code == 401


def test_legacy_config_migration(env):
    _client, cfg_path = env
    cfg_path.write_text(json.dumps({
        "public_url": "https://my.example.com",
        "sync_enabled": True, "screen_mirror_enabled": True,
        "allow_remote_control": True, "auto_scroll_sync": True,
        "pin": "OLD123",
    }), encoding="utf-8")
    cfg = remote_access.load_config()
    assert cfg["sync_enabled"] is False
    assert cfg["screen_mirror_enabled"] is False
    assert cfg["allow_remote_control"] is False
    assert cfg["custom_public_url"] == "https://my.example.com"
    assert "pin" not in cfg
    assert cfg["pin_hash"].startswith("pbkdf2_sha256$")
    # 旧明文 PIN 已轮换作废
    ok, _ = remote_access.verify_pin("OLD123", "10.0.0.1")
    assert ok is False
    assert "OLD123" not in cfg_path.read_text(encoding="utf-8")


# ---------- PIN 放行 HTTP（扫码完整工作区） ----------

def test_pin_authorizes_http_when_remote_enabled(env):
    client, _ = env
    pin = _enable_lan_config()

    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code == 200
    # 扫码落地：?pin= 打开页面种 cookie，之后 cookie 自动携带
    r = client.get(f"/mobile?pin={pin}", headers=REMOTE)
    assert "libai_pin=" in (r.headers.get("set-cookie") or "")
    r = client.get("/api/workspace/ping", headers={**REMOTE, "cookie": f"libai_pin={pin}"})
    assert r.status_code == 200
    # 无 PIN / 错误 PIN 拒绝（先清掉落地时种下的 cookie jar）
    client.cookies.clear()
    assert client.get("/api/workspace/ping", headers=REMOTE).status_code == 401
    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": "WRONG1"})
    assert r.status_code == 401
    # 远程 DELETE 带 PIN 可用；本机 DELETE 无设备密钥仍拒绝
    r = client.delete("/api/workspace/item", headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code == 200
    client.cookies.clear()
    assert client.delete("/api/workspace/item").status_code == 401
    # 控制面（改 PIN）只认设备密钥，PIN 本身不放行
    r = client.post("/api/settings/mobile/tunnel/pin", json={},
                    headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code in (401, 403)


def test_pin_rate_limit(env):
    client, _ = env
    pin = _enable_lan_config()
    codes = []
    for _ in range(remote_access.PIN_MAX_FAILURES):
        r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": "BADBAD"})
        codes.append(r.status_code)
    assert codes[-1] == 429
    # 锁定期内正确 PIN 也拒绝
    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code == 429


# ---------- PIN 哈希落盘 + 轮换 ----------

def test_pin_hashed_on_disk(env):
    _client, cfg_path = env
    remote_access.set_custom_pin("SECRET9")
    text = cfg_path.read_text(encoding="utf-8")
    assert "SECRET9" not in text
    cfg = json.loads(text)
    assert cfg["pin_hash"].startswith("pbkdf2_sha256$")
    assert "pin" not in cfg
    ok, _ = remote_access.verify_pin("SECRET9", "10.0.0.2")
    assert ok is True


def test_stop_tunnel_rotates_pin_and_keeps_custom_url(env):
    client, _ = env
    pin = _enable_lan_config()
    remote_access.update_config(tunnel_active=True, custom_public_url="https://my.example.com")
    r = client.post("/api/settings/mobile/tunnel/stop", headers=AUTH)
    assert r.status_code == 200
    cfg = remote_access.load_config()
    assert cfg["tunnel_active"] is False
    assert cfg["custom_public_url"] == "https://my.example.com"  # 不被隧道状态覆盖
    # 旧 PIN 失效（局域网仍开着，纯粹是轮换生效）
    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code == 401
    assert remote_access.current_pin_if_known() != pin


def test_disable_lan_rotates_pin(env, monkeypatch):
    client, _ = env
    pin = _enable_lan_config()
    monkeypatch.setattr(mobile_sync.lan_listener, "stop", lambda: None)
    r = client.post("/api/settings/mobile/lan-remote", json={"enabled": False}, headers=AUTH)
    assert r.status_code == 200
    assert remote_access.load_config()["lan_remote_enabled"] is False
    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": pin})
    assert r.status_code == 401


def test_enable_lan_endpoint_starts_listener(env, monkeypatch):
    client, _ = env
    calls = {}

    def fake_start(app, port, frontend_port):
        calls["port"] = port
        return {"success": True, "port": port, "msg": "ok"}

    monkeypatch.setattr(mobile_sync.lan_listener, "start", fake_start)
    r = client.post("/api/settings/mobile/lan-remote", json={"enabled": True}, headers=AUTH)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["lan_remote_enabled"] is True
    assert data["lan_port"] == calls["port"]
    assert data["pin"] == remote_access.current_pin_if_known()
    # 开启后带 PIN 的远程 HTTP 成功
    r = client.get("/api/workspace/ping", headers={**REMOTE, "x-libai-pin": data["pin"]})
    assert r.status_code == 200


# ---------- 自建域名：可清除、临时域名拒绝 ----------

def test_custom_url_clear_and_ephemeral_rejected(env):
    client, _ = env
    r = client.post("/api/settings/mobile/public-url",
                    json={"public_url": "https://x.trycloudflare.com"}, headers=AUTH)
    assert r.json()["success"] is False
    assert remote_access.load_config()["custom_public_url"] == ""

    r = client.post("/api/settings/mobile/public-url",
                    json={"public_url": "https://my.example.com"}, headers=AUTH)
    assert r.json()["success"] is True
    assert remote_access.load_config()["custom_public_url"] == "https://my.example.com"

    r = client.post("/api/settings/mobile/public-url", json={"public_url": ""}, headers=AUTH)
    assert r.json()["success"] is True
    assert remote_access.load_config()["custom_public_url"] == ""


# ---------- 隐形开关：设置页可开关、运行时真消费 ----------

def test_features_toggle_persists(env):
    client, _ = env
    r = client.get("/api/settings/mobile/network")
    data = r.json()["data"]
    assert data["sync_enabled"] is False
    assert data["screen_mirror_enabled"] is False
    assert data["allow_remote_control"] is False
    assert data["lan_remote_enabled"] is False

    r = client.post("/api/settings/mobile/features",
                    json={"sync_enabled": True, "allow_remote_control": True}, headers=AUTH)
    assert r.status_code == 200
    assert r.json()["data"]["sync_enabled"] is True
    cfg = remote_access.load_config()
    assert cfg["sync_enabled"] is True
    assert cfg["screen_mirror_enabled"] is False


def test_ws_remote_requires_pin(env):
    client, _ = env
    pin = _enable_lan_config()
    with pytest.raises(Exception):
        with client.websocket_connect(
            "/api/settings/mobile/sync/ws?device_id=m1&device_type=mobile&pin=WRONG1",
            headers=REMOTE,
        ) as ws:
            ws.receive_json()
    with client.websocket_connect(
        f"/api/settings/mobile/sync/ws?device_id=m2&device_type=mobile&pin={pin}",
        headers=REMOTE,
    ) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "DEVICE_JOINED"


# ---------- 随启动自动开启 + 真监听 ----------

def test_auto_start_remote_access(env, monkeypatch):
    _client, _ = env
    remote_access.update_config(lan_remote_enabled=True, auto_start_tunnel=True,
                                tunnel_active=True)  # 残留状态应先复位
    started = {}

    def fake_lan_start(app, port, fp):
        started["lan"] = port
        return {"success": True, "port": port}

    def fake_tunnel_start(**kw):
        started["tunnel"] = True
        return {"success": True}

    monkeypatch.setattr(mobile_sync.lan_listener, "start", fake_lan_start)
    monkeypatch.setattr(mobile_sync.tunnel_manager, "start_tunnel", fake_tunnel_start)
    monkeypatch.setattr(mobile_sync.tunnel_manager, "_running", False)
    result = mobile_sync.auto_start_remote_access(object())
    assert started.get("lan")
    assert started.get("tunnel") is True
    assert result["lan"]["success"] is True


def test_lan_listener_real_bind_and_stop(env):
    async def tiny_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"lan-ok"})

    # 找一个空闲端口作优选端口
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    free_port = sock.getsockname()[1]
    sock.close()

    listener = mobile_sync.LanRemoteListener()
    res = listener.start(tiny_app, free_port, 5200)
    assert res["success"] is True
    try:
        with socket.create_connection(("127.0.0.1", res["port"]), timeout=3) as conn:
            conn.sendall(b"GET /api/workspace/ping HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            data = conn.recv(4096)
        assert b"lan-ok" in data
    finally:
        listener.stop()
    time.sleep(0.3)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", res["port"]), timeout=1)

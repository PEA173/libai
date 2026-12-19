"""
单元测试：手机访问与实时同屏 API
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.mobile_sync import router as mobile_sync_router
from app.core import remote_access
from app.core.pipeline_config import settings

_test_app = FastAPI()
_test_app.include_router(mobile_sync_router, prefix="/api/settings/mobile")
client = TestClient(_test_app)

_DEVICE_TOKEN = "test-device-token-0123456789abcdef"
_AUTH = {"authorization": f"Bearer {_DEVICE_TOKEN}"}


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    """配置落 tmp 并注入设备密钥：控制面端点只认设备密钥，且不许写真实配置。"""
    monkeypatch.setattr(remote_access, "CONFIG_PATH", str(tmp_path / "mobile_sync_config.json"))
    monkeypatch.setattr(remote_access, "_LEGACY_CONFIG_PATH", str(tmp_path / "legacy.json"))
    monkeypatch.setattr(remote_access, "_current_pin", "")
    remote_access.reset_pin_rate_limit()
    monkeypatch.setattr(settings, "AUTH_SECRET_KEY", _DEVICE_TOKEN)
    yield
    remote_access.reset_pin_rate_limit()


def test_get_mobile_network_info():
    """测试获取局域网与网络配置信息"""
    response = client.get("/api/settings/mobile/network")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    res_data = data["data"]
    assert "ips" in res_data
    assert isinstance(res_data["ips"], list)
    assert res_data["frontend_port"] == 5200
    assert isinstance(res_data["backend_port"], int)
    assert "primary_ip" in res_data


def test_save_public_url():
    """测试保存公网访问地址"""
    # 临时隧道域名不能保存为固定公网域名
    payload = {"public_url": "https://test-novel.trycloudflare.com"}
    response = client.post("/api/settings/mobile/public-url", json=payload, headers=_AUTH)
    assert response.status_code == 200
    assert response.json()["success"] is False
    # 自建域名可保存、可清除
    response = client.post("/api/settings/mobile/public-url",
                           json={"public_url": "https://my.example.com"}, headers=_AUTH)
    assert response.json()["success"] is True
    assert response.json()["data"]["public_url"] == "https://my.example.com"
    response = client.post("/api/settings/mobile/public-url",
                           json={"public_url": ""}, headers=_AUTH)
    assert response.json()["success"] is True
    assert response.json()["data"]["public_url"] == ""


def test_test_url_connectivity_invalid():
    """测试对不可达或空 URL 的连通性探测防御"""
    response = client.post("/api/settings/mobile/test-url", json={"url": "http://127.0.0.1:9999/not-exist"}, headers=_AUTH)
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["reachable"] is False


def test_websocket_mobile_sync_flow():
    """测试 WebSocket 实时同屏信令与 PING/PONG 交互"""
    with client.websocket_connect(
        "/api/settings/mobile/sync/ws?device_id=test_pc_1&device_type=pc&device_name=TestPC&room_id=test_room"
    ) as ws_pc:
        # 连接成功后收到初始加入通知
        init_msg = ws_pc.receive_json()
        assert init_msg["type"] == "DEVICE_JOINED"
        assert init_msg["device"]["id"] == "test_pc_1"

        # PC 发送 PING
        ws_pc.send_json({"type": "PING", "ts": 12345678})
        res = ws_pc.receive_json()
        assert res["type"] == "PONG"
        assert res["ts"] == 12345678

        # 发送 SYNC_STATE
        ws_pc.send_json({
            "type": "SYNC_STATE",
            "payload": {
                "currentPath": "/chapters/1",
                "chapterTitle": "第一章 降临",
                "scrollRatio": 0.45,
                "wordCount": 3200,
            }
        })

        # 发送 REMOTE_ACTION
        ws_pc.send_json({
            "type": "REMOTE_ACTION",
            "action": "insert_note",
            "payload": {"text": "主角忽然抬头看向星空"}
        })


@pytest.mark.asyncio
async def test_sync_hub_multi_device_broadcast():
    """测试同屏信令中枢跨设备广播与房间隔离"""
    from app.api.mobile_sync import sync_hub

    class MockWS:
        def __init__(self):
            self.msgs = []
        async def accept(self):
            pass
        async def send_json(self, data):
            self.msgs.append(data)

    ws_pc = MockWS()
    ws_phone = MockWS()
    room_id = "test_multi_room"

    conn_pc = await sync_hub.connect(ws_pc, "mock_pc", "pc", "MockPC", room_id)
    assert len(ws_pc.msgs) == 1
    assert ws_pc.msgs[0]["type"] == "DEVICE_JOINED"

    conn_phone = await sync_hub.connect(ws_phone, "mock_phone", "mobile", "MockPhone", room_id)
    # 手机加入后，PC 和手机都能收到通知
    assert any(m.get("type") == "DEVICE_JOINED" and m["device"]["id"] == "mock_phone" for m in ws_pc.msgs)
    assert any(m.get("type") == "DEVICE_JOINED" and m["device"]["id"] == "mock_phone" for m in ws_phone.msgs)

    # 模拟 PC 端广播状态同步
    await sync_hub.broadcast_to_room(room_id, {
        "type": "SYNC_STATE",
        "payload": {"chapterTitle": "第一章 降临", "scrollRatio": 0.45},
        "sender_id": "mock_pc"
    }, exclude_device_id="mock_pc")

    # 手机端收到 SYNC_STATE，PC 端由于 exclude_device_id 被过滤
    assert any(m.get("type") == "SYNC_STATE" and m["payload"]["chapterTitle"] == "第一章 降临" for m in ws_phone.msgs)

    # 清理断开
    await sync_hub.disconnect("mock_pc")
    await sync_hub.disconnect("mock_phone")


def test_tunnel_status_and_pin_flow():
    """测试 Cloudflare Quick Tunnel 状态与安全 PIN 管理"""
    # 1. 状态查询
    res = client.get("/api/settings/mobile/tunnel/status")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    tunnel_data = data["data"]
    assert "installed" in tunnel_data
    assert "running" in tunnel_data
    assert "pin" in tunnel_data
    assert len(tunnel_data["pin"]) >= 4

    # 2. 更新或重置 PIN
    update_res = client.post("/api/settings/mobile/tunnel/pin", json={"pin": "PASS99"}, headers=_AUTH)
    assert update_res.status_code == 200
    up_data = update_res.json()
    assert up_data["success"] is True
    assert up_data["data"]["pin"] == "PASS99"

    # 3. 再次查询状态验证持久化
    res2 = client.get("/api/settings/mobile/tunnel/status")
    assert res2.json()["data"]["pin"] == "PASS99"

    # 4. 停止隧道调用幂等性测试（隧道未运行不轮换 PIN）
    stop_res = client.post("/api/settings/mobile/tunnel/stop", headers=_AUTH)
    assert stop_res.status_code == 200
    assert stop_res.json()["success"] is True

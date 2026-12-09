"""桌面 <webview> 桥：会话选择、ref 同源、超时不重放与离线降级。"""

import pytest

from app.core import browser_action_tools as bat
from app.core import webview_bridge


@pytest.fixture(autouse=True)
def _online(monkeypatch):
    monkeypatch.setattr(webview_bridge, "_last_seen", 0.0)
    monkeypatch.setattr(webview_bridge, "_status", {})
    bat._BROWSER_SNAPSHOT_CACHE.clear()
    yield
    bat._BROWSER_SNAPSHOT_CACHE.clear()


def test_preferred_session_prefers_explicit_then_active(monkeypatch):
    monkeypatch.setattr(webview_bridge, "_status", {
        "active_session_id": "visible-tab",
        "tabs": [{"session_id": "old-tab"}],
    })
    assert webview_bridge.preferred_session_id("browser:explicit") == "explicit"
    assert webview_bridge.preferred_session_id("") == "visible-tab"


@pytest.mark.asyncio
async def test_snapshot_and_click_stay_on_same_desktop_tab(monkeypatch):
    monkeypatch.setattr(webview_bridge, "is_online", lambda: True)
    calls = []

    async def fake_call(action, params=None, timeout=15):
        calls.append((action, dict(params or {})))
        if action == "snapshot":
            return {"success": True, "data": {
                "session_id": "tab-a", "url": "https://example.com/", "title": "示例",
                "elements": [{"ref": "e1", "selector": "[data-ai-ref=e1]", "text": "保存"}],
            }}
        if action == "interact":
            return {"success": True, "data": {
                "session_id": "tab-a", "url": "https://example.com/saved", "title": "已保存",
                "before": {"url": "https://example.com/", "title": "示例", "text_length": 10, "child_count": 5, "text_hash": "1"},
                "after": {"url": "https://example.com/saved", "title": "已保存", "text_length": 20, "child_count": 6, "text_hash": "2"},
            }}
        raise AssertionError(action)

    monkeypatch.setattr(webview_bridge, "call", fake_call)
    snap = await bat._browser_snapshot(session_id="tab-a")
    assert snap["success"] is True
    assert snap["transport"] == "electron_webview"

    acted = await bat._browser_interact(session_id="tab-a", action="click", ref="e1")
    assert acted["success"] is True
    assert acted["transport"] == "electron_webview"
    assert acted["url_changed"] is True
    assert [name for name, _ in calls] == ["snapshot", "interact"]
    assert calls[1][1]["session_id"] == "tab-a"


@pytest.mark.asyncio
async def test_interact_timeout_does_not_fall_back_to_playwright(monkeypatch):
    monkeypatch.setattr(webview_bridge, "is_online", lambda: True)
    bat._BROWSER_SNAPSHOT_CACHE["tab-a"] = {
        "transport": "electron_webview",
        "elements": {"e1": {"ref": "e1"}},
    }

    async def fake_call(action, params=None, timeout=15):
        return {"success": False, "error": "前端响应超时", "commandId": "cmd-1"}

    monkeypatch.setattr(webview_bridge, "call", fake_call)

    def fail_service():
        raise AssertionError("命令已下发，禁止改投 Playwright 重放")

    import app.services.web_browser_service as wbs
    monkeypatch.setattr(wbs, "get_web_browser_service", fail_service)

    result = await bat._browser_interact(session_id="tab-a", action="click", ref="e1")
    assert result["success"] is False
    assert result["bridge_command_id"] == "cmd-1"
    assert "不要直接重复" in result["error"]


@pytest.mark.asyncio
async def test_offline_bridge_reports_offline_without_wait(monkeypatch):
    assert webview_bridge.is_online() is False
    result = await webview_bridge.call("snapshot", {})
    assert result["bridge_offline"] is True
    assert result["success"] is False


def test_bridge_heartbeat_ttl(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(webview_bridge.time, "monotonic", lambda: now[0])
    webview_bridge.mark_online({"available": True, "active_session_id": "a", "tabs": []})
    assert webview_bridge.is_online() is True
    now[0] += 46
    assert webview_bridge.is_online() is False

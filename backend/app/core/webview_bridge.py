"""桌面内置 <webview> 的远程执行桥。

复用 /ws/notifications 的 commandId → Future 机制。这里只判断“桌面前端是否在线”，
不保存 Cookie、网页正文或截图。命令一旦下发，写操作超时后禁止自动改投另一个浏览器重放。
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_ONLINE_TTL_SECONDS = 45.0
_last_seen: float = 0.0
_status: Dict[str, Any] = {"available": False, "active_session_id": "", "tabs": []}


def mark_online(status: Optional[Dict[str, Any]] = None) -> None:
    """收到 Electron 前端的感知上报时调用；普通浏览器不会标记在线。"""
    global _last_seen, _status
    _last_seen = time.monotonic()
    if isinstance(status, dict):
        tabs = status.get("tabs")
        _status = {
            "available": status.get("available") is True,
            "active_session_id": str(status.get("active_session_id") or ""),
            "tabs": tabs if isinstance(tabs, list) else [],
        }


def is_online() -> bool:
    return _last_seen > 0 and (time.monotonic() - _last_seen) <= _ONLINE_TTL_SECONDS


def status() -> Dict[str, Any]:
    return {
        "online": is_online(),
        "active_session_id": str(_status.get("active_session_id") or ""),
        "tabs": _status.get("tabs") if isinstance(_status.get("tabs"), list) else [],
    }


def normalize_session_id(session_id: str = "") -> str:
    sid = str(session_id or "").strip()
    if sid.startswith("browser:"):
        sid = sid[len("browser:"):]
    return sid


def preferred_session_id(session_id: str = "") -> str:
    """显式 ID 优先；否则用前端正在看的浏览器标签，而不是后台 Playwright 最后一页。"""
    sid = normalize_session_id(session_id)
    if sid:
        return sid
    active = str(_status.get("active_session_id") or "")
    if active:
        return active
    tabs = _status.get("tabs") if isinstance(_status.get("tabs"), list) else []
    for tab in reversed(tabs):
        if isinstance(tab, dict) and tab.get("active") is True:
            return str(tab.get("session_id") or "")
    for tab in reversed(tabs):
        if isinstance(tab, dict) and tab.get("session_id"):
            return str(tab.get("session_id") or "")
    return ""


async def call(action: str, params: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Dict[str, Any]:
    """执行固定动作；返回前端 data，并保留 success/error 语义。"""
    from app.core.frontend_action_tools import _send_and_wait
    from app.services.proactive_conversation import proactive_system

    if not is_online():
        return {"success": False, "error": "桌面浏览器桥不在线", "bridge_offline": True}

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action=f"webview_{action}",
        payload=dict(params or {}),
        timeout=timeout,
    )
    if not isinstance(result, dict):
        return {"success": False, "error": "桌面浏览器返回格式无效"}
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    if result.get("success") is True and data.get("success") is False:
        return {"success": False, "error": str(data.get("error") or "网页操作失败")}
    return {
        "success": bool(result.get("success")),
        "data": data,
        "error": result.get("error") or data.get("error"),
        "commandId": result.get("commandId"),
    }

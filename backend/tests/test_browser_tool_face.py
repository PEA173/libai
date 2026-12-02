"""T-338：浏览器动作面（4 个内核工具）的薄接口与执行端点的判据。

钉住四件事：
  ① 薄接口只做「参数校验 → 调既有 handler → 失败中性化」，没有第二份业务逻辑：
     四个内核工具名映射到梨侧注册表里的 browser.* 全名，参数按真实签名钳制；
  ② 失败中性：异常原文（路径 / 堆栈 / Playwright 异常名）只进日志，模型看到的是人话；
  ③ 执行端点：只读档**硬拒**写工具且零执行；档位拒绝同样零执行；
     写面放行时不再生成第二张工单（工单在插件门禁那一次裁决里已经核销）；
  ④ 契约一致：tool-face.json 的浏览器分面与插件真实注册逐条相等（编在
     test_dsh_tool_face_slice.py 里，这里只核执行侧）。
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.core import browser_action_tools as bt


def _run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------- ① 薄接口
def test_四个工具映射到既有handler且参数按签名钳制(monkeypatch):
    seen = {}

    async def fake_open(url, session_id="", switch_to_tab=True, new_tab=False):
        seen["open"] = (url, session_id, switch_to_tab, new_tab)
        return {"success": True, "session_id": session_id or "auto", "title": "标题", "url": url}

    async def fake_read(session_id="", max_chars=5000):
        seen["read"] = (session_id, max_chars)
        return {"success": True, "session_id": session_id or "auto", "title": "标题", "text": "正文"}

    async def fake_tabs():
        seen["tabs"] = True
        return {"success": True, "total": 0, "tabs": []}

    async def fake_close(session_id):
        seen["close"] = session_id
        return {"success": True, "session_id": session_id, "message": "标签页已关闭"}

    async def fake_snapshot(session_id="", max_elements=50):
        seen["snapshot"] = (session_id, max_elements)
        return {"success": True, "session_id": session_id,
                "elements": [{"ref": "e1", "tag": "button", "text": "开始写作", "selector": "#x"}]}

    monkeypatch.setattr(bt, "_browser_open_url", fake_open)
    monkeypatch.setattr(bt, "_browser_read_page", fake_read)
    monkeypatch.setattr(bt, "_browser_list_tabs", fake_tabs)
    monkeypatch.setattr(bt, "_browser_close_tab", fake_close)
    monkeypatch.setattr(bt, "_browser_snapshot", fake_snapshot)

    opened = _run(bt.execute_browser_action_tool("browser.open_url", {"url": "http://127.0.0.1:5200"}))
    assert opened["success"] and opened["title"] == "标题"
    assert seen["open"] == ("http://127.0.0.1:5200", "", True, False)

    read = _run(bt.execute_browser_action_tool(
        "browser.read_page", {"session_id": "s1", "max_chars": 999999, "max_elements": 3}))
    assert seen["read"] == ("s1", 50000), "max_chars 必须钳制在签名允许的上限内"
    assert seen["snapshot"] == ("s1", 3)
    assert read["elements"] == [{"ref": "e1", "tag": "button", "text": "开始写作"}], (
        "元素摘要只保留模型判断得上的字段（selector 这类内部串不进模型描述）")

    tabs = _run(bt.execute_browser_action_tool("browser.list_tabs", {}))
    assert tabs["success"] and seen["tabs"] is True

    closed = _run(bt.execute_browser_action_tool("browser.close_tab", {"session_id": "s1"}))
    assert closed["success"] and seen["close"] == "s1"


def test_缺参数与未知工具一律中性且不泄漏内部信息():
    unknown = _run(bt.execute_browser_action_tool("browser.explode", {}))
    assert unknown["success"] is False
    assert "browser.explode" not in unknown["error"]

    missing = _run(bt.execute_browser_action_tool("browser.open_url", {}))
    assert missing["success"] is False and "网址" in missing["error"]
    assert missing["missing"] == ["url"]

    missing_sid = _run(bt.execute_browser_action_tool("browser.close_tab", {"session_id": "  "}))
    assert missing_sid["success"] is False and "标签页标识" in missing_sid["error"]


def test_内部异常与原始error不进模型(monkeypatch):
    async def boom(session_id="", max_chars=5000):
        raise RuntimeError(r"C:\secret\path\page.py line 42: TargetClosedError")

    monkeypatch.setattr(bt, "_browser_read_page", boom)
    result = _run(bt.execute_browser_action_tool("browser.read_page", {}))
    assert result["success"] is False
    assert result["error"] == bt.BROWSER_NEUTRAL_FAILURE
    assert "secret" not in json.dumps(result, ensure_ascii=False)
    assert "Traceback" not in json.dumps(result, ensure_ascii=False)


def test_后端失败结果被中性化并保留稳定错误码(monkeypatch):
    async def failed(session_id="", max_chars=5000):
        return {"success": False, "session_id": session_id,
                "error": r"playwright target closed at C:\tmp\x.py",
                "error_code": bt.BrowserErrorCode.BACKEND_UNAVAILABLE}

    monkeypatch.setattr(bt, "_browser_read_page", failed)
    result = _run(bt.execute_browser_action_tool("browser.read_page", {"session_id": "s9"}))
    assert result["success"] is False
    assert result["error"] == bt.BROWSER_NEUTRAL_FAILURE
    assert result["error_code"] == bt.BrowserErrorCode.BACKEND_UNAVAILABLE
    assert result["session_id"] == "s9"
    assert "playwright" not in json.dumps(result, ensure_ascii=False)


# --------------------------------------------------------------- ② 执行端点
@pytest.fixture()
def endpoint(monkeypatch):
    """把门禁、写档位、审计换成桩：本用例只判端点自己的取舍。"""
    from app.api import agent as agent_api
    from app.core import agent_runtime, ai_write_permission

    state = {"verdict": None, "mode": ai_write_permission.MODE_CONFIRM, "executed": [], "audit": []}

    def fake_authorize(tool, ctx, channel=None, registry=None):
        return state["verdict"]

    async def fake_get_mode():
        return state["mode"]

    async def fake_execute(tool, arguments):
        state["executed"].append((tool, dict(arguments or {})))
        return {"success": True, "session_id": str((arguments or {}).get("session_id") or "s1"),
                "message": "标签页已关闭"}

    async def fake_audit(**kwargs):
        state["audit"].append(kwargs)

    monkeypatch.setattr(agent_runtime, "authorize_tool", fake_authorize)
    monkeypatch.setattr(ai_write_permission, "get_mode", fake_get_mode)
    monkeypatch.setattr(bt, "execute_browser_action_tool", fake_execute)
    monkeypatch.setattr(agent_api, "_audit_domain_tool_call", fake_audit)
    return SimpleNamespace(api=agent_api, runtime=agent_runtime, state=state)


def _verdict(runtime, *, action, level, error=None):
    return SimpleNamespace(action=action, permission_level=level, error=error, reason="放行")


def _payload(response):
    return json.loads(bytes(response.body).decode("utf-8"))


def test_只读档关闭标签被硬拒且零执行(endpoint):
    from app.core import ai_write_permission

    endpoint.state["mode"] = ai_write_permission.MODE_READ_ONLY
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.CONFIRM_SSE, level="WRITE")
    response = _run(endpoint.api.agent_browser_tool("browser.close_tab", {
        "profile": "lzh-assistant", "session_id": "s1"}))
    body = _payload(response)
    assert response.status_code == 403 and body["allowed"] is False
    assert body["error_code"] == "read_only_denied"
    assert endpoint.state["executed"] == [], "只读档下执行原语一次都不许进"
    assert endpoint.state["audit"], "拒绝也要落审计"


def test_免确认档关闭标签执行并落审计(endpoint):
    from app.core import ai_write_permission

    endpoint.state["mode"] = ai_write_permission.MODE_AUTO
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.CONFIRM_SSE, level="WRITE")
    body = _payload(_run(endpoint.api.agent_browser_tool("browser.close_tab", {
        "profile": "lzh-assistant", "session_id": "s1"})))
    assert body["allowed"] is True and body["success"] is True
    assert endpoint.state["executed"] == [("browser.close_tab", {"session_id": "s1"})]
    assert endpoint.state["audit"] and endpoint.state["audit"][0]["permission_level"] == "WRITE"


def test_只读工具放行后执行(endpoint):
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.EXECUTE, level="READ")
    body = _payload(_run(endpoint.api.agent_browser_tool("browser.list_tabs", {
        "profile": "lzh-assistant"})))
    assert body["allowed"] is True and body["success"] is True
    assert endpoint.state["executed"] == [("browser.list_tabs", {})]


def test_档位拒绝时零执行(endpoint):
    denial = {"code": "tier_denied", "message": "这一步超出你当前的权限范围"}
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.DENY, level="READ", error=denial)
    response = _run(endpoint.api.agent_browser_tool("browser.list_tabs", {"profile": "lzh-assistant"}))
    assert response.status_code == 403
    assert endpoint.state["executed"] == []


def test_未知浏览器工具直接404(endpoint):
    response = _run(endpoint.api.agent_browser_tool("browser.upload_file", {}))
    body = _payload(response)
    assert response.status_code == 404 and body["allowed"] is False
    assert endpoint.state["executed"] == []

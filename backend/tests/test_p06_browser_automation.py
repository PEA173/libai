"""P1-6：浏览器自动化四动作（act / extract / observe / screenshot）的判据。

钉住五件事：
  ① 四个动作**没有第二份浏览器实现**：act 落到 _browser_interact，extract 落到
     get_page_text_content / 一次 evaluate，observe 落到 observe_page + snapshot + assert，
     screenshot 落到 capture_still；会话留空时统一取当前活跃标签页；
  ② 参数钳制与"缺什么就说缺什么"：抽出错要指明是选择器还是说明，不返回空结果冒充成功；
  ③ 语义抽取只走统一网关（call_llm），模型回非 JSON 时**诚实失败**，不把原文当结果；
  ④ 截图落 DATA_DIR/browser_shots 并回绝对路径，超限拒绝而不是写半个文件；
  ⑤ 权限口径三处一致：BROWSER_KERNEL_TOOL_FACE / BROWSER_EXEC_TOOLS / 注册表 permission_level，
     act 是 WRITE（只读档拒、免确认档执行并落审计），其余三条只读。
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core import browser_action_tools as bt


def _run(coro):
    return asyncio.run(coro)


def _fake_page(**overrides):
    """一个够用的假 page：evaluate 按脚本内容分流，其余动作都是 no-op。"""
    page = MagicMock()
    page.evaluate = AsyncMock(return_value=overrides.get("evaluate_result", []))
    page.wait_for_selector = AsyncMock(return_value=None)
    page.screenshot = AsyncMock(return_value=b"\x89PNG-fake-full-page")
    return page


def _fake_session(page, url="http://127.0.0.1:5200/", title="梨最好食"):
    sess = MagicMock()
    sess.page = page
    sess.title = title
    sess.loading = False
    sess.public_url.return_value = url
    return sess


def _fake_svc(sess, active="tab-1"):
    svc = MagicMock()
    svc.get = AsyncMock(return_value=sess)
    svc.list_active_sessions.return_value = [{"session_id": active, "title": "t", "url": "u"}]
    svc.get_page_text_content = AsyncMock(return_value={
        "title": "梨最好食", "url": "http://127.0.0.1:5200/",
        "content": "首页 作品 章节 设置", "total_chars": 10,
    })
    svc.capture_still = AsyncMock(return_value=b"\x89PNG-viewport")
    svc.observe_page = AsyncMock(return_value={
        "url": "http://127.0.0.1:5200/", "title": "梨最好食",
        "ready_state": "complete", "text_length": 10,
        "child_count": 42, "text_hash": 1234, "resource_count": 7,
        "selector_matches": 1, "text_found": True,
    })
    return svc


# ------------------------------------------------------------------ ① act 委托
def test_act_委托给既有interact且会话留空走活跃页(monkeypatch):
    seen = {}

    async def fake_interact(session_id, action, ref="", value="", scroll_y=300,
                            wait_ms=500, wait_for="", wait_timeout_ms=10000,
                            wait_expected=""):
        seen.update(locals())
        return {"success": True, "session_id": session_id, "action": action}

    monkeypatch.setattr(bt, "_browser_interact", fake_interact)
    svc = _fake_svc(_fake_session(_fake_page()), active="tab-9")
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_act(action="click", ref="e3", wait_for="navigation"))

    assert result["success"] is True
    assert seen["session_id"] == "tab-9", "会话留空时必须落到当前活跃标签页"
    assert seen["action"] == "click" and seen["ref"] == "e3"
    assert seen["wait_for"] == "navigation"


def test_act_没有标签页时给中性人话而不是抛异常(monkeypatch):
    called = {"n": 0}

    async def fake_interact(**kwargs):
        called["n"] += 1
        return {"success": True}

    monkeypatch.setattr(bt, "_browser_interact", fake_interact)
    svc = _fake_svc(_fake_session(_fake_page()))
    svc.list_active_sessions.return_value = []
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_act(action="click", ref="e1"))

    assert result["success"] is False
    assert result["error"] == bt.BROWSER_NO_TAB_TEXT
    assert result["error_code"] == bt.BrowserErrorCode.NO_TAB, (
        "「没有标签页」必须有自己的错误码：并进 backend_unavailable 会被中性化覆盖成"
        "「浏览器暂时不可用」，模型就不知道下一步该 open_url"
    )
    assert bt._neutralize(dict(result))["error"] == bt.BROWSER_NO_TAB_TEXT, (
        "过中性化层之后这句提示也要原样保留"
    )
    assert called["n"] == 0, "没有标签页时不该进交互实现"


# ------------------------------------------------------------------ ② extract
def test_extract_选择器分支一次evaluate并按字段取值():
    page = _fake_page(evaluate_result=[
        {"title": "第一章 觉醒", "link": "/c/1"},
        {"title": "第二章 突破", "link": "/c/2"},
    ])
    svc = _fake_svc(_fake_session(page))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_extract(
            session_id="tab-1", selector="ul.chapters > li",
            fields={"title": "@text", "link": "@href"}, max_items=10,
        ))

    assert result["success"] is True
    assert result["mode"] == "selector" and result["count"] == 2
    assert result["items"][0]["title"] == "第一章 觉醒"
    assert result["items"][1]["link"] == "/c/2"
    args = page.evaluate.await_args.args
    assert args[1][0] == "ul.chapters > li" and args[1][2] == 10, "选择器/上限必须原样传给页面"
    assert "attr:" in args[0] and "@href" in args[0], "字段规格要在页面侧解释"


def test_extract_选择器命中0条时如实说明而不是假装成功():
    page = _fake_page(evaluate_result=[])
    svc = _fake_svc(_fake_session(page))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_extract(session_id="tab-1", selector=".nope",
                                          fields={"t": "@text"}))
    assert result["success"] is True and result["count"] == 0
    assert "没有命中" in result["note"]


def test_extract_fields不合法要指名道姓():
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        empty = _run(bt._browser_extract(session_id="tab-1", selector="li", fields={}))
        blank = _run(bt._browser_extract(session_id="tab-1", selector="li",
                                         fields={"标题": "  "}))
    assert empty["success"] is False and "fields" in empty["error"]
    assert blank["success"] is False and "标题" in blank["error"]


def test_extract_什么都不给时提示缺什么(monkeypatch):
    monkeypatch.setattr(bt, "_extract_by_llm", AsyncMock(side_effect=AssertionError("不该进模型")))
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_extract(session_id="tab-1"))
    assert result["success"] is False
    assert "selector" in result["error"] and "instruction" in result["error"]


def test_extract_语义分支只走统一网关且非JSON诚实失败(monkeypatch):
    calls = {}

    async def fake_llm(messages, **kwargs):
        calls["messages"] = messages
        calls["kwargs"] = kwargs
        return "这不是 JSON，我直接复述原文"

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm, raising=False)
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_extract(
            session_id="tab-1", instruction="提取前 10 条标题",
            schema={"type": "object", "properties": {"titles": {"type": "array"}}},
        ))

    assert result["success"] is False
    assert "JSON" in result["error"], "非 JSON 必须诚实失败，不能把原文当抽取结果"
    assert calls["messages"][0]["role"] == "user"
    assert "只依据给出的网页正文" in calls["messages"][0]["content"]
    assert "schema" in calls["messages"][0]["content"].lower() or "JSON Schema" in calls["messages"][0]["content"]


def test_extract_语义分支合法JSON回填data(monkeypatch):
    async def fake_llm(messages, **kwargs):
        return '```json\n{"titles": ["第一章", "第二章"]}\n```'

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm, raising=False)
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_extract(session_id="tab-1", instruction="提取标题"))

    assert result["success"] is True and result["mode"] == "instruction"
    assert result["data"] == {"titles": ["第一章", "第二章"]}, "代码块围栏要剥掉，内容不许改"


# ------------------------------------------------------------------ ③ observe
def test_observe合并状态元素与断言(monkeypatch):
    async def fake_snapshot(session_id="", max_elements=50):
        return {"success": True, "session_id": session_id,
                "elements": [{"ref": "e1", "tag": "button", "text": "开始写作", "selector": "#x"}]}

    async def fake_assert(session_id, kind, expected, timeout_ms=3000):
        return {"success": True, "pass": True, "actual": "http://127.0.0.1:5200/write",
                "reason": "当前地址 包含 '/write'"}

    monkeypatch.setattr(bt, "_browser_snapshot", fake_snapshot)
    monkeypatch.setattr(bt, "_browser_assert", fake_assert)
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_observe(
            session_id="tab-1", assert_kind="url_contains", assert_expected="/write"))

    assert result["success"] is True
    assert result["ready_state"] == "complete" and result["dom_digest"] == "42:10:1234"
    assert result["elements"] == [{"ref": "e1", "tag": "button", "text": "开始写作"}], (
        "元素摘要不许把内部 selector 串交给模型"
    )
    assert result["assert"]["pass"] is True


def test_observe元素拿不到时如实标注而不是丢掉字段(monkeypatch):
    async def broken_snapshot(session_id="", max_elements=50):
        return {"success": False, "error": r"C:\tmp\x.py TargetClosedError"}

    monkeypatch.setattr(bt, "_browser_snapshot", broken_snapshot)
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_observe(session_id="tab-1"))

    assert result["success"] is True and result["elements"] == []
    assert result["elements_error"] == bt.BROWSER_NEUTRAL_FAILURE
    assert "TargetClosed" not in json.dumps(result, ensure_ascii=False)


# ------------------------------------------------------------------ ④ screenshot
def test_screenshot落盘到_DATA_DIR并回绝对路径(tmp_path, monkeypatch):
    from app.core import paths
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    svc = _fake_svc(_fake_session(_fake_page()))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        result = _run(bt._browser_screenshot(session_id="tab/1"))

    assert result["success"] is True
    saved = tmp_path / "browser_shots"
    files = list(saved.glob("*.png"))
    assert len(files) == 1, f"应恰好落一张 png，实际 {files}"
    assert result["path"] == str(files[0]) and result["format"] == "png"
    assert result["bytes"] == len(b"\x89PNG-viewport")
    assert "/" not in files[0].stem, "标签页标识里的路径分隔符必须被清洗掉"
    assert svc.capture_still.await_args.args[0] == "tab/1"


def test_screenshot整页走page且超限拒绝(tmp_path, monkeypatch):
    from app.core import paths
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    page = _fake_page()
    svc = _fake_svc(_fake_session(page))
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        ok = _run(bt._browser_screenshot(session_id="tab-1", full_page=True))
    assert ok["success"] is True and ok["full_page"] is True
    assert page.screenshot.await_args.kwargs.get("full_page") is True

    monkeypatch.setattr(bt, "SCREENSHOT_MAX_BYTES", 4)
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        too_big = _run(bt._browser_screenshot(session_id="tab-1"))
    assert too_big["success"] is False and "上限" in too_big["error"]
    assert len(list((tmp_path / "browser_shots").glob("*.png"))) == 1, "超限不许留半个文件"


# ------------------------------------------------------------------ ⑤ 权限口径
def test_内核工具面与注册表权限逐条一致():
    from app.core.agent_tool_registry import AgentToolRegistry

    bt.initialize_browser_action_tools()
    meta = {
        m["name"]: m
        for m in AgentToolRegistry.get_all_tools_metadata()
        if m["name"].startswith("browser.")
    }

    assert set(bt.BROWSER_KERNEL_TOOL_FACE) == {
        "browser.open_url", "browser.read_page", "browser.list_tabs", "browser.close_tab",
        "browser.act", "browser.extract", "browser.observe", "browser.screenshot",
    }
    for name, spec in bt.BROWSER_KERNEL_TOOL_FACE.items():
        assert name in meta, f"{name} 必须真实注册"
        expected = "WRITE" if spec["mode"] == "write" else "READ"
        assert str(meta[name]["permission_level"]).upper() == expected, (
            f"{name} 的注册表权限 {meta[name]['permission_level']} 与工具面的 {spec['mode']} 不一致"
        )


def test_执行端点与工具面读写逐条一致():
    from app.api.agent import BROWSER_EXEC_TOOLS

    assert BROWSER_EXEC_TOOLS == {
        name: spec["mode"] for name, spec in bt.BROWSER_KERNEL_TOOL_FACE.items()
    }


def test_动作面在只读档按名被拒且两子档也不给():
    """只读档按名拒 + 动作面仅 global。

    这里**故意**不调 `agent_tier.is_key_allowed()`：它会按当时的注册表快照写进模块级
    `_CEILINGS` 缓存，本文件较早执行时注册表还没 bootstrap 完整，缓存一旦落定，
    后面的 `test_agent_tier_registry_alignment` 就会看到缺 plugin_* 的陈旧索引而整片变红
    （实测 5 个用例连坐）。行为级断言由 `test_agent_tier_registry_alignment` 的
    BROWSER_ACTION_KEYS 参数化负责；这里只核「机制在位」：名字进了 deny 表、只读档按名拒。
    """
    from app.core import agent_access_mode as am
    from app.core.agent_tier import SUBTIER_DENY_TOOLS

    for tool in ("browser.act", "browser.interact"):
        allowed, reason = am.access_mode_allows("read_only", "WRITE", tool, "/ws/root")
        assert allowed is False and "仅可查看" in reason
        assert tool in SUBTIER_DENY_TOOLS, f"{tool} 必须登记在 SUBTIER_DENY_TOOLS（动作面仅 global）"

    for tool in ("browser.extract", "browser.observe", "browser.screenshot"):
        assert am.access_mode_allows("read_only", "READ", tool, "/ws/root")[0] is True
        assert tool not in SUBTIER_DENY_TOOLS


# ------------------------------------------------------------------ ⑥ 薄接口
def test_薄接口分发四个新动作(monkeypatch):
    seen = {}

    async def fake_act(**kwargs):
        seen["act"] = kwargs
        return {"success": True, "action": kwargs["action"]}

    async def fake_extract(**kwargs):
        seen["extract"] = kwargs
        return {"success": True, "count": 3, "items": []}

    async def fake_observe(**kwargs):
        seen["observe"] = kwargs
        return {"success": True, "url": "u"}

    async def fake_shot(**kwargs):
        seen["shot"] = kwargs
        return {"success": True, "path": "p"}

    monkeypatch.setattr(bt, "_browser_act", fake_act)
    monkeypatch.setattr(bt, "_browser_extract", fake_extract)
    monkeypatch.setattr(bt, "_browser_observe", fake_observe)
    monkeypatch.setattr(bt, "_browser_screenshot", fake_shot)

    _run(bt.execute_browser_action_tool("browser.act", {
        "session_id": "t1", "action": "type", "ref": "e2", "value": "hi",
        "wait_for": "text_present", "wait_expected": "已保存", "scroll_y": 99999,
    }))
    assert seen["act"]["session_id"] == "t1" and seen["act"]["action"] == "type"
    assert seen["act"]["scroll_y"] == 20000, "滚动距离必须钳进 ±20000"

    _run(bt.execute_browser_action_tool("browser.extract", {
        "session_id": "t1", "selector": "li", "fields": {"a": "@text"}, "max_items": 999,
    }))
    assert seen["extract"]["max_items"] == bt.EXTRACT_MAX_ITEMS_CAP

    _run(bt.execute_browser_action_tool("browser.observe", {"max_elements": 999}))
    assert seen["observe"]["max_elements"] == 200

    _run(bt.execute_browser_action_tool("browser.screenshot", {"full_page": True}))
    assert seen["shot"]["full_page"] is True


def test_薄接口不把内部异常交给模型(monkeypatch):
    async def boom(**kwargs):
        raise RuntimeError(r"C:\secret\browser.py line 88")

    monkeypatch.setattr(bt, "_browser_observe", boom)
    result = _run(bt.execute_browser_action_tool("browser.observe", {}))
    assert result["success"] is False
    assert result["error"] == bt.BROWSER_NEUTRAL_FAILURE
    assert "secret" not in json.dumps(result, ensure_ascii=False)


def test_act缺action时指名缺什么():
    result = _run(bt.execute_browser_action_tool("browser.act", {"session_id": "t1"}))
    assert result["success"] is False and "action" in result["missing"]


# ------------------------------------------------------------------ ⑦ 执行端点
@pytest.fixture()
def endpoint(monkeypatch):
    from app.api import agent as agent_api
    from app.core import agent_runtime, ai_write_permission

    state = {"verdict": None, "mode": ai_write_permission.MODE_CONFIRM,
             "executed": [], "audit": []}

    def fake_authorize(tool, ctx, channel=None, registry=None):
        return state["verdict"]

    async def fake_get_mode():
        return state["mode"]

    async def fake_execute(tool, arguments):
        state["executed"].append((tool, dict(arguments or {})))
        return {"success": True, "session_id": "t1"}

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


def test_只读档拒act且零执行(endpoint):
    from app.core import ai_write_permission

    endpoint.state["mode"] = ai_write_permission.MODE_READ_ONLY
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.CONFIRM_SSE, level="WRITE")
    response = _run(endpoint.api.agent_browser_tool("browser.act", {
        "profile": "lzh-assistant", "action": "click", "ref": "e1"}))
    body = _payload(response)
    assert response.status_code == 403 and body["error_code"] == "read_only_denied"
    assert endpoint.state["executed"] == []
    assert endpoint.state["audit"], "拒绝也要落审计"


def test_免确认档act执行并落审计(endpoint):
    from app.core import ai_write_permission

    endpoint.state["mode"] = ai_write_permission.MODE_AUTO
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.CONFIRM_SSE, level="WRITE")
    body = _payload(_run(endpoint.api.agent_browser_tool("browser.act", {
        "profile": "lzh-assistant", "action": "click", "ref": "e1"})))
    assert body["allowed"] is True and body["success"] is True
    assert endpoint.state["executed"] == [("browser.act", {"action": "click", "ref": "e1"})]
    assert endpoint.state["audit"][0]["permission_level"] == "WRITE"


def test_只读工具screenshot放行并落审计(endpoint):
    endpoint.state["verdict"] = _verdict(
        endpoint.runtime, action=endpoint.runtime.AuthAction.EXECUTE, level="READ")
    body = _payload(_run(endpoint.api.agent_browser_tool("browser.screenshot", {
        "profile": "lzh-assistant"})))
    assert body["allowed"] is True
    assert endpoint.state["executed"] == [("browser.screenshot", {})]
    assert endpoint.state["audit"][0]["permission_level"] == "READ"

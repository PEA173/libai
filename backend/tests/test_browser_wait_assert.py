"""
backend/tests/test_browser_wait_assert.py — T-022 B-A：条件等待 / 前后指纹 / 断言

这三块能力的判定逻辑全部抽成**纯函数**（吃观察字典、吐结论），真实页面观察由
WebBrowserService.observe_page 提供。所以本文件不需要真实浏览器、不启动 Chrome：
涉及 CDP 的路径一律用可注入的桩（_StubPage.evaluate 直接回一份观察字典）。

覆盖：
  1. wait_for 枚举规范化与超时/间隔钳制（含轮询间隔 >=100ms 的硬下限）
  2. DOM 指纹与前后对比（dom_changed 保守口径）
  3. judge_wait_condition 四种条件的判定
  4. evaluate_assertion 三种断言 + 非法类型
  5. poll_until_satisfied 的有界性、异常容忍、取消传播
  6. browser.interact 的 before/after/wait_satisfied 结构化返回（桩驱动）
  7. browser.assert 的 pass/actual/reason（桩驱动）
  8. 工具注册：browser.assert 已注册、wait_for 已进 schema、老工具 required 未变
"""

import asyncio
from unittest.mock import patch

import pytest

from app.core.browser_action_tools import (
    ASSERT_KINDS,
    DEFAULT_ASSERT_TIMEOUT_MS,
    MAX_TIMEOUT_MS,
    MIN_POLL_INTERVAL_MS,
    MIN_TIMEOUT_MS,
    WAIT_CONDITIONS,
    _BROWSER_SNAPSHOT_CACHE,
    _browser_assert,
    _browser_interact,
    build_page_digest,
    clamp_interval_ms,
    clamp_timeout_ms,
    diff_page_digest,
    dom_digest,
    evaluate_assertion,
    judge_wait_condition,
    normalize_wait_condition,
    page_summary,
    poll_until_satisfied,
)


# ---------------------------------------------------------------------------
# 桩：没有真实浏览器时，用一份可脚本化的观察序列冒充 CDP
# ---------------------------------------------------------------------------


def _obs(
    url="https://example.com/a",
    title="示例页",
    text_length=100,
    child_count=5,
    text_hash=7,
    ready_state="complete",
    resource_count=3,
    selector_matches=0,
    text_found=False,
):
    """一份 observe_page() 形状的观察字典（字段与 PAGE_OBSERVATION_JS 一致）。"""
    return {
        "url": url,
        "title": title,
        "ready_state": ready_state,
        "text_length": text_length,
        "child_count": child_count,
        "text_hash": text_hash,
        "resource_count": resource_count,
        "selector_matches": selector_matches,
        "text_found": text_found,
    }


class _StubPage:
    """只实现 evaluate 的假 page：条件等待/指纹都不该用到别的能力。"""

    def __init__(self, observations=None):
        self.observations = list(observations or [_obs()])
        self.evaluate_calls = []

    async def evaluate(self, script, arg=None):
        self.evaluate_calls.append(arg)
        return self.observations[min(len(self.evaluate_calls) - 1, len(self.observations) - 1)]


class _StubSession:
    def __init__(self, url="https://example.com/a", title="示例页", page=None):
        self.url = url
        self.title = title
        self.loading = False
        self.page = page if page is not None else _StubPage()

    def public_url(self):
        return self.url


class _StubService:
    """假 WebBrowserService：observe_page 按调用序返回脚本化的观察序列。"""

    def __init__(self, sess, observations):
        self._sess = sess
        self.observations = list(observations)
        self.observe_calls = 0

    async def get(self, session_id):
        return self._sess

    async def observe_page(self, sess, selector="", expected_text=""):
        idx = min(self.observe_calls, len(self.observations) - 1)
        self.observe_calls += 1
        return self.observations[idx]


@pytest.fixture(autouse=True)
def clean_snapshots():
    _BROWSER_SNAPSHOT_CACHE.clear()
    yield
    _BROWSER_SNAPSHOT_CACHE.clear()


# ---------------------------------------------------------------------------
# 1. 枚举规范化与钳制
# ---------------------------------------------------------------------------


def test_wait_condition_enum_covers_required_values():
    assert set(WAIT_CONDITIONS) == {"navigation", "network_idle", "element_visible", "text_present"}
    assert set(ASSERT_KINDS) == {"url_contains", "element_present", "text_present"}


def test_normalize_wait_condition_accepts_known_and_swallows_unknown():
    assert normalize_wait_condition("navigation") == "navigation"
    assert normalize_wait_condition("  TEXT_PRESENT ") == "text_present"
    assert normalize_wait_condition("") == ""
    assert normalize_wait_condition(None) == ""
    # 拼错的枚举值退回「不等待」而不是报错：动作本身可能已经生效
    assert normalize_wait_condition("network-idle-typo") == ""


def test_clamp_timeout_ms_bounds():
    assert clamp_timeout_ms(10000) == 10000
    assert clamp_timeout_ms(1) == MIN_TIMEOUT_MS
    assert clamp_timeout_ms(-5) == MIN_TIMEOUT_MS
    assert clamp_timeout_ms(10 ** 9) == MAX_TIMEOUT_MS
    assert clamp_timeout_ms("not-a-number") == 10000
    assert clamp_timeout_ms(None, DEFAULT_ASSERT_TIMEOUT_MS) == DEFAULT_ASSERT_TIMEOUT_MS


def test_clamp_interval_ms_never_below_100ms():
    assert clamp_interval_ms(1) == MIN_POLL_INTERVAL_MS
    assert clamp_interval_ms(0) == MIN_POLL_INTERVAL_MS
    assert clamp_interval_ms(None) >= MIN_POLL_INTERVAL_MS
    assert clamp_interval_ms(99999) <= 1000


# ---------------------------------------------------------------------------
# 2. 指纹与前后对比
# ---------------------------------------------------------------------------


def test_dom_digest_is_cheap_three_int_fingerprint():
    assert dom_digest(5, 100, 7) == "5:100:7"
    assert dom_digest("5", "100", "7") == "5:100:7"
    # 缺字段算 0，不抛
    assert dom_digest(None, None, None) == "0:0:0"


def test_build_page_digest_falls_back_without_raising():
    digest = build_page_digest(None, fallback_url="https://fallback/x", fallback_title="兜底")
    assert digest["url"] == "https://fallback/x"
    assert digest["title"] == "兜底"
    assert digest["text_length"] == 0
    assert digest["dom_digest"] == "0:0:0"

    digest2 = build_page_digest(_obs(text_length=42, child_count=9, text_hash=3))
    assert digest2["text_length"] == 42
    assert digest2["dom_digest"] == "9:42:3"


def test_diff_page_digest_detects_change_and_is_conservative():
    before = build_page_digest(_obs(text_length=100, child_count=5, text_hash=7))
    after_same = build_page_digest(_obs(text_length=100, child_count=5, text_hash=7))
    after_changed = build_page_digest(_obs(text_length=180, child_count=5, text_hash=7))

    same = diff_page_digest(before, after_same)
    assert same["dom_changed"] is False
    assert set(same.keys()) == {"url", "title", "text_length", "dom_changed"}

    changed = diff_page_digest(before, after_changed)
    assert changed["dom_changed"] is True
    assert changed["text_length"] == 180

    # 任一侧缺失指纹 -> 一律 False（宁可口径保守，也不能让模型误判生效）
    assert diff_page_digest(before, None)["dom_changed"] is False
    assert diff_page_digest(None, after_changed)["dom_changed"] is False


def test_page_summary_shape():
    summary = page_summary(build_page_digest(_obs()))
    assert summary == {"url": "https://example.com/a", "title": "示例页", "text_length": 100, "dom_changed": False}


# ---------------------------------------------------------------------------
# 3. judge_wait_condition
# ---------------------------------------------------------------------------


def test_judge_navigation_by_url_change_and_by_reload():
    before = build_page_digest(_obs(url="https://example.com/a"))
    ok, reason = judge_wait_condition("navigation", _obs(url="https://example.com/b"), None, before)
    assert ok is True and "跳转" in reason

    # 地址没变但发生过一次加载循环（prev 不是 complete、现在 complete）
    ok2, reason2 = judge_wait_condition(
        "navigation",
        _obs(url="https://example.com/a", ready_state="complete"),
        _obs(url="https://example.com/a", ready_state="loading"),
        before,
    )
    assert ok2 is True and "重新加载" in reason2

    ok3, _ = judge_wait_condition("navigation", _obs(url="https://example.com/a"), None, before)
    assert ok3 is False


def test_judge_network_idle_needs_two_stable_polls():
    first = _obs()
    ok, reason = judge_wait_condition("network_idle", first, None)
    assert ok is False and "尚未静默" in reason

    ok2, reason2 = judge_wait_condition("network_idle", _obs(), first)
    assert ok2 is True and "静默" in reason2

    # 资源数在涨 -> 不静默
    ok3, _ = judge_wait_condition("network_idle", _obs(resource_count=9), first)
    assert ok3 is False

    # 还没加载完 -> 不静默
    ok4, reason4 = judge_wait_condition("network_idle", _obs(ready_state="loading"), first)
    assert ok4 is False and "尚未加载完成" in reason4


def test_judge_element_visible_and_text_present():
    ok, reason = judge_wait_condition("element_visible", _obs(selector_matches=2))
    assert ok is True and "2" in reason
    assert judge_wait_condition("element_visible", _obs(selector_matches=0))[0] is False
    ok_bad, reason_bad = judge_wait_condition("element_visible", _obs(selector_matches=-1))
    assert ok_bad is False and "语法非法" in reason_bad

    assert judge_wait_condition("text_present", _obs(text_found=True))[0] is True
    assert judge_wait_condition("text_present", _obs(text_found=False))[0] is False

    assert judge_wait_condition("unknown-cond", _obs())[0] is False


# ---------------------------------------------------------------------------
# 4. evaluate_assertion
# ---------------------------------------------------------------------------


def test_evaluate_assertion_url_contains_is_case_insensitive():
    res = evaluate_assertion("url_contains", "Example.COM/B", _obs(url="https://example.com/b?q=1"))
    assert res["pass"] is True
    assert res["actual"] == "https://example.com/b?q=1"

    miss = evaluate_assertion("url_contains", "nowhere", _obs(url="https://example.com/b"))
    assert miss["pass"] is False and miss["actual"] == "https://example.com/b"


def test_evaluate_assertion_element_and_text():
    ok = evaluate_assertion("element_present", "#submit", _obs(selector_matches=1))
    assert ok["pass"] is True and ok["actual"] == "matches=1"

    miss = evaluate_assertion("element_present", "#submit", _obs(selector_matches=0))
    assert miss["pass"] is False and miss["actual"] == "matches=0"

    bad = evaluate_assertion("element_present", "div[[[", _obs(selector_matches=-1))
    assert bad["pass"] is False and "语法非法" in bad["reason"]

    text_ok = evaluate_assertion("text_present", "搜索结果", _obs(text_found=True))
    assert text_ok["pass"] is True and text_ok["actual"] == "text_length=100"


def test_evaluate_assertion_rejects_unknown_kind_without_raising():
    res = evaluate_assertion("magic", "x", _obs())
    assert res["pass"] is False
    assert "不支持的断言类型" in res["reason"]


# ---------------------------------------------------------------------------
# 5. poll_until_satisfied 的有界性 / 异常容忍 / 取消
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_poll_returns_immediately_when_satisfied():
    calls = {"n": 0}

    async def probe():
        calls["n"] += 1
        return _obs(text_found=True)

    res = await poll_until_satisfied(probe, lambda o, p: judge_wait_condition("text_present", o))
    assert res["satisfied"] is True
    assert calls["n"] == 1
    assert res["attempts"] == 1


@pytest.mark.asyncio
async def test_poll_gives_up_at_deadline_and_reports_reason():
    started = asyncio.get_event_loop().time()

    async def probe():
        return _obs(text_found=False)

    res = await poll_until_satisfied(
        probe,
        lambda o, p: judge_wait_condition("text_present", o),
        timeout_ms=500,
        interval_ms=100,
    )
    elapsed = asyncio.get_event_loop().time() - started
    assert res["satisfied"] is False
    assert "500ms 内未满足" in res["reason"]
    assert res["attempts"] >= 2
    # 有界：绝不无限轮询
    assert elapsed < 3.0


@pytest.mark.asyncio
async def test_poll_tolerates_probe_exceptions():
    seq = {"n": 0}

    async def probe():
        seq["n"] += 1
        if seq["n"] == 1:
            raise RuntimeError("页面已关闭")
        return _obs(selector_matches=1)

    res = await poll_until_satisfied(
        probe,
        lambda o, p: judge_wait_condition("element_visible", o),
        timeout_ms=1000,
        interval_ms=100,
    )
    assert res["satisfied"] is True
    assert seq["n"] >= 2


@pytest.mark.asyncio
async def test_poll_is_cancellable():
    async def probe():
        return _obs()

    task = asyncio.create_task(
        poll_until_satisfied(probe, lambda o, p: (False, "永不满足"), timeout_ms=30000, interval_ms=200)
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ---------------------------------------------------------------------------
# 6. browser.interact：before/after + wait_for（桩驱动，无真实 CDP）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_interact_returns_before_after_fingerprints():
    sess = _StubSession(url="https://example.com/list")
    svc = _StubService(
        sess,
        [
            _obs(url="https://example.com/list", text_length=100, text_hash=7),
            _obs(url="https://example.com/list", text_length=180, text_hash=9),
        ],
    )
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_interact(session_id="s1", action="wait", wait_ms=50)

    assert res["success"] is True
    assert set(res["before"].keys()) == {"url", "title", "text_length", "dom_changed"}
    assert res["before"]["dom_changed"] is False
    assert res["after"]["text_length"] == 180
    assert res["dom_changed"] is True
    assert res["url_changed"] is False
    assert "elapsed_ms" in res


@pytest.mark.asyncio
async def test_interact_wait_for_text_present_satisfied():
    sess = _StubSession()
    svc = _StubService(
        sess,
        [
            _obs(text_length=100, text_hash=7),                 # before
            _obs(text_length=100, text_hash=7),                 # after action
            _obs(text_length=160, text_hash=8, text_found=True),  # 轮询：命中
            _obs(text_length=160, text_hash=8, text_found=True),  # 等待后的最终指纹
        ],
    )
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_interact(
            session_id="s2",
            action="wait",
            wait_ms=50,
            wait_for="text_present",
            wait_expected="搜索结果",
            wait_timeout_ms=2000,
        )

    assert res["success"] is True
    assert res["wait_for"] == "text_present"
    assert res["wait_satisfied"] is True
    assert res["wait_attempts"] >= 1
    assert res["after"]["dom_changed"] is True


@pytest.mark.asyncio
async def test_interact_wait_timeout_is_not_an_error():
    sess = _StubSession()
    svc = _StubService(sess, [_obs(text_length=100, text_hash=7)])  # 永远同一帧：文本永不出现
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_interact(
            session_id="s3",
            action="wait",
            wait_ms=20,
            wait_for="text_present",
            wait_expected="不会出现的文本",
            wait_timeout_ms=500,
        )

    # 关键语义：动作本身没失败，只是等待条件没满足
    assert res["success"] is True
    assert res["wait_satisfied"] is False
    assert "500ms 内未满足" in res["wait_reason"]


@pytest.mark.asyncio
async def test_interact_element_visible_without_target_short_circuits():
    sess = _StubSession()
    svc = _StubService(sess, [_obs()])
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_interact(
            session_id="s4",
            action="wait",
            wait_ms=20,
            wait_for="element_visible",
        )
    assert res["success"] is True
    assert res["wait_satisfied"] is False
    assert "wait_expected" in res["wait_reason"]
    # 三次观察 = 动作前 + 动作后 + 等待结束后的最终指纹；attempts=0 说明压根没进轮询
    assert res["wait_attempts"] == 0
    assert svc.observe_calls == 3


@pytest.mark.asyncio
async def test_interact_ignores_unknown_wait_for():
    sess = _StubSession()
    svc = _StubService(sess, [_obs()])
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_interact(session_id="s5", action="wait", wait_ms=20, wait_for="bogus")
    assert res["success"] is True
    assert "wait_satisfied" not in res


# ---------------------------------------------------------------------------
# 7. browser.assert（桩驱动）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assert_passes_after_retry():
    sess = _StubSession()
    svc = _StubService(sess, [_obs(selector_matches=0), _obs(selector_matches=1)])
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_assert(
            session_id="a1", kind="element_present", expected="#result", timeout_ms=2000
        )
    assert res["success"] is True
    assert res["pass"] is True
    assert res["actual"] == "matches=1"
    assert res["attempts"] >= 2


@pytest.mark.asyncio
async def test_assert_failure_is_a_result_not_an_exception():
    sess = _StubSession(url="https://example.com/a")
    svc = _StubService(sess, [_obs(url="https://example.com/a")])
    with patch("app.services.web_browser_service.get_web_browser_service", return_value=svc):
        res = await _browser_assert(
            session_id="a2", kind="url_contains", expected="checkout", timeout_ms=500
        )
    assert res["success"] is True
    assert res["pass"] is False
    assert res["actual"] == "https://example.com/a"
    assert "内未满足" in res["reason"]


@pytest.mark.asyncio
async def test_assert_rejects_unknown_kind_and_empty_expected():
    res = await _browser_assert(session_id="a3", kind="magic", expected="x")
    assert res["success"] is True and res["pass"] is False
    assert "不支持的断言类型" in res["reason"]

    res2 = await _browser_assert(session_id="a3", kind="text_present", expected="  ")
    assert res2["pass"] is False and "expected 不能为空" in res2["reason"]


@pytest.mark.asyncio
async def test_assert_missing_session_is_structured():
    class _NoSession:
        async def get(self, session_id):
            return None

    with patch("app.services.web_browser_service.get_web_browser_service", return_value=_NoSession()):
        res = await _browser_assert(session_id="ghost", kind="text_present", expected="x")
    assert res["success"] is True and res["pass"] is False
    assert "不可用" in res["reason"]


# ---------------------------------------------------------------------------
# 8. 工具注册（证明能力真的接在总线上，而不是写完没人调用）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_observe_page_passes_selector_and_text_to_evaluate():
    """observe_page 的 CDP 契约：一次 evaluate + [selector, expected_text] 两个参数。"""
    from app.services.web_browser_service import WebBrowserService

    captured = {}

    class _Page:
        async def evaluate(self, script, arg=None):
            captured["arg"] = arg
            return _obs(selector_matches=1, text_found=True)

    svc = WebBrowserService()
    sess = _StubSession(page=_Page())
    obs = await svc.observe_page(sess, selector="#go", expected_text="搜索")

    assert captured["arg"] == ["#go", "搜索"]
    assert obs["selector_matches"] == 1
    assert obs["text_found"] is True


@pytest.mark.asyncio
async def test_service_observe_page_falls_back_instead_of_raising():
    from app.services.web_browser_service import WebBrowserService

    class _BrokenPage:
        async def evaluate(self, script, arg=None):
            raise RuntimeError("Target closed")

    svc = WebBrowserService()
    obs = await svc.observe_page(_StubSession(url="https://example.com/z", page=_BrokenPage()))
    assert obs["url"] == "https://example.com/z"
    assert "text_length" not in obs

    # 没有 page（页已关）也不抛
    sess_no_page = _StubSession(url="https://example.com/closed")
    sess_no_page.page = None
    obs2 = await svc.observe_page(sess_no_page)
    assert obs2["url"] == "https://example.com/closed"


def test_registration_exposes_assert_and_wait_params(monkeypatch):
    from app.core import browser_action_tools as mod
    from app.core.agent_tool_registry import AgentToolRegistry

    captured = {}

    def _fake_register(cls, name, description, func, schema, **kwargs):
        captured[name] = {"func": func, "schema": schema, "kwargs": kwargs}

    monkeypatch.setattr(AgentToolRegistry, "register_tool", classmethod(_fake_register))
    mod.initialize_browser_action_tools()

    # browser.assert 已注册，且指向真实实现
    assert "browser.assert" in captured
    assert captured["browser.assert"]["func"] is mod._browser_assert
    assert captured["browser.assert"]["schema"]["required"] == ["session_id", "kind", "expected"]

    # wait_for / wait_timeout_ms / wait_expected 已进 browser.interact schema
    interact_props = captured["browser.interact"]["schema"]["properties"]
    assert "wait_for" in interact_props
    assert interact_props["wait_for"]["enum"] == ["", *mod.WAIT_CONDITIONS]
    assert "wait_timeout_ms" in interact_props
    assert "wait_expected" in interact_props


def test_old_tool_required_lists_are_unchanged(monkeypatch):
    """向后兼容硬指标：老工具的 required 列表一个都不能变。"""
    from app.core import browser_action_tools as mod
    from app.core.agent_tool_registry import AgentToolRegistry

    captured = {}

    def _fake_register(cls, name, description, func, schema, **kwargs):
        captured[name] = schema

    monkeypatch.setattr(AgentToolRegistry, "register_tool", classmethod(_fake_register))
    mod.initialize_browser_action_tools()

    assert captured["browser.open_url"]["required"] == ["url"]
    assert captured["browser.read_page"]["required"] == []
    assert captured["browser.list_tabs"]["required"] == []
    assert captured["browser.close_tab"]["required"] == ["session_id"]
    assert captured["browser.snapshot"]["required"] == []
    assert captured["browser.interact"]["required"] == ["session_id", "action"]
    # 7 个工具全在：6 个老工具 + browser.assert
    assert set(captured) == {
        "browser.open_url",
        "browser.read_page",
        "browser.list_tabs",
        "browser.close_tab",
        "browser.snapshot",
        "browser.interact",
        "browser.assert",
        # P1-6：新增的自动化四动作（老工具的 required 逐条不变，只加不改）
        "browser.act",
        "browser.extract",
        "browser.observe",
        "browser.screenshot",
    }
    # P1-6：新动作的入参口径（act 只要 action，会话留空=当前标签页）
    assert captured["browser.act"]["required"] == ["action"]
    assert captured["browser.extract"]["required"] == []
    assert captured["browser.observe"]["required"] == []
    assert captured["browser.screenshot"]["required"] == []

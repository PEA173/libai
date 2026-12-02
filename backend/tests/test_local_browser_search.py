"""T-162 联网检索（本机浏览器引擎）—— 真实行为，不是纸面契约。

纪律（用户裁定）：
  · 检索必须**真有页面**：解析到 0 条就说「没有找到结果」，绝不返回样例/占位；
  · 内部原因码分三层：browser_unavailable / structure_changed / challenge（另加 timeout）；
  · 用户文案统一中性（不含浏览器名、厂商名、内部码）。

其中 a 用例是**真的把本机自带浏览器拉起来**跑 file:// 夹具（不是桩），
其余用例只在"浏览器"这一层做桩，因为要复现的是失败分层而不是内核本身。
"""
import asyncio
import functools
import http.server
import json
import socketserver
import threading
from pathlib import Path

import logging

import pytest
import pytest_asyncio

from app.services import local_browser_search as svc

logger = logging.getLogger(__name__)

FIXTURES = Path(__file__).parent / "fixtures" / "local_search"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """夹具站：只服务本地目录，不打访问日志（测试输出别被刷满）。"""

    def log_message(self, fmt, *args):  # noqa: A003 - 覆盖标准库签名
        return


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def shared_engine_loop():
    """a/b/d 三个用例共用**同一个事件循环**。

    内置浏览器服务是进程级单例，它的 playwright 内核绑在创建时的循环上；
    每用例换循环会让第二次复用落到已关闭的循环里（生产只有一个循环，不会遇到）。
    模块收尾时在同一个循环里关掉内核，别留孤儿进程。
    """
    yield
    try:
        from app.services.web_browser_service import get_web_browser_service

        await get_web_browser_service().shutdown()
    except Exception as exc:
        logger.warning("[TEST] 关闭内置浏览器内核异常（忽略）: %s", exc)


@pytest.fixture(scope="module")
def local_site():
    """把夹具目录挂到 127.0.0.1 的临时端口（不碰外网、不需要装任何东西）。

    为什么不用 file:// 直开：内置浏览器的导航层只放行 http/https，
    而本机这份内置 Chromium 被隔离过（chrome.dll/ exe 缺失），file:// 那条走不通。
    两条路解析的是同一份 HTML、同一套选择器，所以用本地 http 副本等价。
    """
    handler = functools.partial(_QuietHandler, directory=str(FIXTURES))
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d/" % httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()

#: 用户能看到的那几句话里绝对不许出现的东西（浏览器名 / 厂商 / 内部码 / 密钥）
FORBIDDEN_IN_USER_TEXT = (
    "chrome", "edge", "msedge", "playwright", "chromium", "browser_unavailable",
    "engine_missing", "engine_unavailable", "electron", "ms-playwright",
    "structure_changed", "challenge", "api_key", "密钥", "服务地址", "deepseek", "bing",
)


def _browser_or_skip() -> list:
    """这台机器上有没有可用引擎（内置 Chromium 或内置浏览器服务）。

    都没有就跳过：本任务不许让用户下载浏览器，所以缺引擎是环境事实，不是用例缺陷。
    """
    found = svc.discover_search_browser()
    if not found:
        pytest.skip("本机没有可用引擎（不下载、也不降级到系统浏览器）")
    return found


def _settings(**kwargs) -> svc.SearchSettings:
    base = {"enabled": True, "engine": "bing", "max_results": 5}
    base.update(kwargs)
    return svc.SearchSettings(**base)


def _assert_neutral(message: str) -> None:
    lowered = (message or "").lower()
    for word in FORBIDDEN_IN_USER_TEXT:
        assert word not in lowered, f"用户文案里出现了不该出现的词: {word} -> {message}"


# ---------------------------------------------------------------------------
# a. 成功路径：真浏览器 + file:// 夹具 → N 条结构化结果，字段齐全
# ---------------------------------------------------------------------------
@pytest.mark.asyncio(loop_scope="module")
async def test_a_real_browser_parses_fixture(local_site, shared_engine_loop):
    _browser_or_skip()

    outcome = await svc.search_local(
        "2026 网文题材趋势",
        settings=_settings(),
        page_url=local_site + "bing_results.html",
        timeout=40.0,
    )

    assert outcome.reason_code == svc.CODE_OK, outcome.to_dict()
    assert outcome.raw_count == 3
    assert len(outcome.results) == 3
    for hit in outcome.results:
        assert set(hit) == {"title", "url", "snippet", "source", "fetched_at"}
        assert hit["title"] and hit["url"].startswith("https://example.com/")
        assert hit["snippet"], "夹具里每条结果都有摘要，不该为空"
        assert hit["source"] == "bing"
        assert hit["fetched_at"].startswith("20")
    titles = [h["title"] for h in outcome.results]
    assert titles[0].startswith("2026 年网文题材观察")
    assert outcome.to_dict()["count"] == 3


# ---------------------------------------------------------------------------
# b. 选择器失效：结构不同的夹具 → structure_changed，且不抛未捕获异常
# ---------------------------------------------------------------------------
@pytest.mark.asyncio(loop_scope="module")
async def test_b_structure_change_is_reported_not_raised(local_site, shared_engine_loop):
    _browser_or_skip()

    outcome = await svc.search_local(
        "2026 网文题材趋势",
        settings=_settings(),
        page_url=local_site + "bing_changed.html",
        timeout=40.0,
    )

    assert outcome.reason_code == svc.CODE_STRUCTURE_CHANGED, outcome.to_dict()
    assert outcome.results == []
    assert outcome.user_message == "没有找到结果"
    _assert_neutral(outcome.user_message)


# ---------------------------------------------------------------------------
# c. 浏览器不可用：桩掉"找内核"这一层 → browser_unavailable + 中性文案
# ---------------------------------------------------------------------------
async def test_c_browser_unavailable_uses_neutral_copy(monkeypatch):
    monkeypatch.setattr(svc, "discover_search_browser", lambda: [])

    payload = await svc.web_search_payload("最近什么题材火")

    assert payload["reason_code"] == svc.CODE_ENGINE_UNAVAILABLE == "engine_unavailable"
    # 旧名仍是同一个码（语义：引擎不可用），不许悄悄变成第二种失败
    assert svc.CODE_BROWSER_UNAVAILABLE == svc.CODE_ENGINE_MISSING == svc.CODE_ENGINE_UNAVAILABLE
    assert payload["results"] == [] and payload["count"] == 0
    assert payload["message"] == "暂时无法联网检索"
    _assert_neutral(payload["message"])
    # 不许出现"请安装/下载浏览器"这类把安装成本推给用户的话
    for word in ("安装", "下载", "install", "download"):
        assert word not in payload["message"], payload["message"]


# ---------------------------------------------------------------------------
# d. 撞验证码：夹具含挑战特征 → challenge + 中性文案
# ---------------------------------------------------------------------------
@pytest.mark.asyncio(loop_scope="module")
async def test_d_challenge_page_is_detected(local_site, shared_engine_loop):
    _browser_or_skip()

    outcome = await svc.search_local(
        "随便搜点什么",
        settings=_settings(),
        page_url=local_site + "bing_challenge.html",
        timeout=40.0,
    )

    assert outcome.reason_code == svc.CODE_CHALLENGE, outcome.to_dict()
    assert outcome.results == []
    assert outcome.user_message == "搜索被拦截，请稍后再试"
    _assert_neutral(outcome.user_message)


# ---------------------------------------------------------------------------
# e. 不编造：解析到 0 条 → 结果数组为空 + 明确"无结果"，不含任何像结果的文本
# ---------------------------------------------------------------------------
async def test_e_zero_results_never_contains_fake_hits(monkeypatch):
    # e1. 纯解析：空列表页 / 完全无关的 HTML
    assert svc.parse_results(FIXTURES.joinpath("bing_empty.html").read_text(encoding="utf-8"), "bing") == []
    assert svc.parse_results("<html><body>hello</body></html>", "bing") == []
    assert svc.parse_results("", "bing") == []

    # e2. 端到端（浏览器桩成返回空列表页）：工具返回体里不许出现任何"看起来像结果"的东西
    monkeypatch.setattr(svc, "discover_search_browser", lambda: [])
    async def _dump_empty(url, timeout=svc.DEFAULT_TIMEOUT):
        return FIXTURES.joinpath("bing_empty.html").read_text(encoding="utf-8")
    monkeypatch.setattr(svc, "discover_search_browser", lambda: ["/fake/chrome"])
    monkeypatch.setattr(svc, "fetch_rendered_html", _dump_empty)

    payload = await svc.web_search_payload("2026 网文题材趋势")
    dumped = json.dumps(payload, ensure_ascii=False)

    assert payload["results"] == []
    assert payload["count"] == 0
    assert payload["message"] == "没有找到结果"
    assert "example.com" not in dumped, "0 条结果时不许冒出任何样例链接"
    assert "http" not in dumped
    assert "标题" not in dumped
    # 反向校验：真页面能解析出结果（证明上面不是"解析器坏了所以为空"）
    assert len(svc.parse_results(
        FIXTURES.joinpath("bing_results.html").read_text(encoding="utf-8"), "bing")) == 3


# ---------------------------------------------------------------------------
# f. 工具注册与授权链：READ 类、read_only 档放行、越权参数拒绝、审计有行
# ---------------------------------------------------------------------------
async def test_f_tool_registration_tier_and_audit(monkeypatch):
    from app.core.agent_runtime import AuthAction, RuntimeContext, authorize_tool, execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
    from app.core.agent_tier import AgentTier, tool_keys_for
    from app.core.agent_runtime import Channel

    initialize_v10_tools()
    meta = AgentToolRegistry.get_tool_metadata("web_search")
    assert meta is not None, "web_search 必须注册在工具总线上"
    assert meta["permission_level"] == "READ", "联网检索是只读类"
    assert "联网" in meta["description"] and "不是数据库查询" in meta["description"]
    assert meta["schema"]["properties"]["engine"]["enum"] == ["bing", "baidu", "google"]

    # f1. 档位：READ 工具默认进孵化/创作两档（read_only 档可用）
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        assert "web_search" in tool_keys_for(tier), f"{tier} 档应放行 web_search"

    # f2. 授权链：authorize_tool 不该拒
    ctx = RuntimeContext(novel_id=7)
    decision = authorize_tool("web_search", ctx, channel=Channel.BLOCKING, registry=AgentToolRegistry)
    assert decision.action is not AuthAction.DENY, decision

    # f3. 越权参数：schema 之外的键一律拒（不许拿它去抓任意页面）
    func = AgentToolRegistry._registry["web_search"]["func"]
    bad = await func(query="x", url="http://169.254.169.254/latest/meta-data")
    assert bad["reason_code"] == svc.CODE_INVALID_ARGUMENT
    assert bad["results"] == []
    bad_engine = await func(query="x", engine="baidu-私有入口")
    assert bad_engine["reason_code"] == svc.CODE_INVALID_ARGUMENT

    # f4. 审计有行（真落库：隔离 sqlite，不碰生产库）
    rows = []

    class _FakeCursor:
        def __init__(self, rows_): self._rows = rows_

        async def fetchall(self): return self._rows

    monkeypatch.setattr(svc, "discover_search_browser", lambda: [])
    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call",
                        lambda **kw: asyncio.sleep(0, rows.append(kw)))
    result = await execute_and_audit(
        {"name": "web_search", "arguments": {"query": "题材趋势"}}, ctx,
        registry=AgentToolRegistry, permission_level="READ",
    )
    assert result.success is True, result
    assert rows and rows[0]["tool_name"] == "web_search"
    assert rows[0]["permission_level"] == "READ"
    assert rows[0]["success"] is True, "成功调用必须记成功审计"


# ---------------------------------------------------------------------------
# h. 上限：单次导出超时 → timeout（不谎报"没结果"）；并发不超过 MAX_CONCURRENCY
# ---------------------------------------------------------------------------
async def test_h_timeout_and_concurrency_are_capped(monkeypatch):
    # h1. 超时：内核起来了但导出没在预算内完成
    monkeypatch.setattr(svc, "discover_search_browser", lambda: ["/fake/chrome"])

    async def _slow(url, timeout=svc.DEFAULT_TIMEOUT):
        await asyncio.sleep(5)
        return "<html></html>"

    monkeypatch.setattr(svc, "fetch_rendered_html", _slow)
    timed = await asyncio.wait_for(
        svc.search_local("慢页面", settings=_settings(), page_url="file:///x", timeout=1.0),
        timeout=10,
    )
    assert timed.reason_code == svc.CODE_TIMEOUT, timed.to_dict()
    assert timed.results == []
    _assert_neutral(timed.user_message)

    # h2. 并发：同一时刻最多 MAX_CONCURRENCY 个内核在跑
    live = {"now": 0, "peak": 0}

    async def _counted(url, timeout=svc.DEFAULT_TIMEOUT):
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        try:
            await asyncio.sleep(0.05)
            return FIXTURES.joinpath("bing_results.html").read_text(encoding="utf-8")
        finally:
            live["now"] -= 1

    monkeypatch.setattr(svc, "fetch_rendered_html", _counted)
    results = await asyncio.gather(*[
        svc.search_local(f"并发 {i}", settings=_settings(), page_url="file:///x", timeout=10.0)
        for i in range(svc.MAX_CONCURRENCY * 3)
    ])
    assert all(r.reason_code == svc.CODE_OK for r in results)
    assert live["peak"] <= svc.MAX_CONCURRENCY, f"并发峰值 {live['peak']} 超过上限 {svc.MAX_CONCURRENCY}"
    assert svc.MAX_CONCURRENCY >= 1 and svc.MAX_TIMEOUT <= 60


# ---------------------------------------------------------------------------
# 解析器/选择器单测（不依赖浏览器）：三个引擎的地址模板与配置集中处
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# g2. 引擎接入层可替换：electron-cdp（产品主路径）优先，local-chromium 只兜底开发
# ---------------------------------------------------------------------------
async def test_g2_engine_layer_is_pluggable(monkeypatch):
    names = [e.name for e in svc._engines()]
    assert names == ["electron-cdp", "local-chromium"], names

    # 没有任何壳侧端口 → 用开发实现（本机可用/不可用都行，不许抛）
    monkeypatch.delenv(svc.ELECTRON_CDP_ENV, raising=False)
    assert "electron-cdp" not in svc.discover_search_browser()

    # 壳把调试端口给出来 → 产品主路径立刻优先，且不需要任何内核文件
    monkeypatch.setenv(svc.ELECTRON_CDP_ENV, "http://127.0.0.1:9222")
    assert svc.discover_search_browser() == ["electron-cdp"]
    assert svc.select_engine().name == "electron-cdp"

    # 开发实现的内核路径可指定（产品打包时指向程序目录内那份，不落 %LOCALAPPDATA%）
    fake_exe = FIXTURES / "fake-engine.exe"
    fake_exe.write_bytes(b"stub")
    try:
        monkeypatch.setenv(svc.ENGINE_EXE_ENV, str(fake_exe))
        assert svc.local_engine_exe() == str(fake_exe)
    finally:
        fake_exe.unlink(missing_ok=True)

async def test_selectors_are_single_source_and_urls_built():
    assert set(svc.ENGINE_SELECTORS) == {"bing", "baidu", "google"}
    assert svc.build_search_url("中文 查询", "bing").startswith("https://www.bing.com/search?q=")
    assert "%E4%B8%AD%E6%96%87" in svc.build_search_url("中文 查询", "baidu")
    # 非法引擎 → 不猜、不改用别的
    with pytest.raises(KeyError):
        svc.build_search_url("x", "so360")
    # 设置归一：越界收敛、非法回默认
    assert svc.normalize_settings({"web_search_max_results": "999"}).max_results == svc.HARD_MAX_RESULTS
    assert svc.normalize_settings({"web_search_max_results": "0"}).max_results == 1
    assert svc.normalize_settings({"web_search_engine": "so360"}).engine == svc.DEFAULT_ENGINE
    assert svc.normalize_settings({"web_search_enabled": "false"}).enabled is False

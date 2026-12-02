"""
tests/api/test_web_browser.py — 内置浏览器引擎的纯逻辑测试

只测**不依赖 Chromium 的部分**（URL 归一化 + 安全护栏）。
真浏览器要拉 200MB Chromium，不进 CI；那条链路靠手工验证
（见 .trae/rules/project_memory.md 的「内置浏览器」条目）。
"""

import asyncio

import pytest

from app.services.web_browser_service import (
    MAX_SESSIONS,
    NAV_TIMEOUT_MS,
    normalize_input_url,
)


class TestNormalizeInputUrl:
    """地址栏把用户输入变成网址 —— Chrome 语义：裸输入补 https。"""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("www.example.com", "https://www.example.com"),
            ("example.com", "https://example.com"),
            ("localhost:8000", "https://localhost:8000"),
            ("127.0.0.1:5173", "https://127.0.0.1:5173"),
            ("192.168.1.5", "https://192.168.1.5"),
            ("example.com/path?q=1", "https://example.com/path?q=1"),
            ("//cdn.example.com/a.js", "https://cdn.example.com/a.js"),
        ],
    )
    def test_补全协议(self, raw, expected):
        assert normalize_input_url(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        ["https://example.com", "http://localhost:3000/x"],
    )
    def test_已有协议原样保留(self, raw):
        assert normalize_input_url(raw) == raw

    @pytest.mark.parametrize(
        "raw",
        ["", "   ", "人工智能最新进展", "hello world", "3.14", "1.2.3"],
    )
    def test_不是网址返回None(self, raw):
        # 这些要让上层决定「走搜索」而不是硬当网址（硬当会打到不存在的域名）
        assert normalize_input_url(raw) is None

    def test_有base时原样返回(self):
        # 站内相对地址交给浏览器自己解析，不能在这里补协议
        assert normalize_input_url("/settings", base="https://example.com") == "/settings"

    def test_中文搜索词不当网址(self):
        # 关键回归：「帮我搜下人工智能」不能变成 https://帮我搜下人工智能
        assert normalize_input_url("帮我搜下人工智能") is None


class TestSecurityGuards:
    """护栏常量：这些是安全边界，不是可调参数。"""

    def test_只允许http协议(self):
        # file:// 能读本机文件、data: 能跑内联脚本，两者都不许进引擎
        from app.services.web_browser_service import ALLOWED_SCHEMES

        assert "http" in ALLOWED_SCHEMES
        assert "https" in ALLOWED_SCHEMES
        assert "file" not in ALLOWED_SCHEMES
        assert "data" not in ALLOWED_SCHEMES
        assert "javascript" not in ALLOWED_SCHEMES

    def test_会话上限存在(self):
        # 无上限会让「开 50 个标签」变成 50 个 Chromium page 把内存吃光
        assert 0 < MAX_SESSIONS <= 32

    def test_导航超时在合理区间(self):
        # 卡死的站点不能把用户永远吊在「加载中」
        assert 5_000 <= NAV_TIMEOUT_MS <= 60_000


class TestClampViewport:
    """窗口自适应的尺寸收敛 —— 前端容器报多大，后端视口就取多大（带上下限）。"""

    def test_原样采纳正常尺寸(self):
        from app.services.web_browser_service import clamp_viewport

        assert clamp_viewport(1000, 640) == {"width": 1000, "height": 640}

    def test_零尺寸被顶到下限(self):
        # 侧栏折叠到极致时 clientWidth/Height 可能是 0，直接喂给
        # set_viewport_size 会抛错 —— 必须收敛到可用值
        from app.services.web_browser_service import MIN_VIEWPORT, clamp_viewport

        size = clamp_viewport(0, 0)
        assert size["width"] == MIN_VIEWPORT[0]
        assert size["height"] == MIN_VIEWPORT[1]

    def test_负数被顶到下限(self):
        from app.services.web_browser_service import MIN_VIEWPORT, clamp_viewport

        size = clamp_viewport(-500, -1)
        assert size["width"] >= MIN_VIEWPORT[0]
        assert size["height"] >= MIN_VIEWPORT[1]

    def test_超大尺寸被压到上限(self):
        # 不设上限的话「拖到 8K 屏」会让 Chromium 按 8000×6000 出帧，内存直接爆
        from app.services.web_browser_service import MAX_VIEWPORT, clamp_viewport

        size = clamp_viewport(99999, 99999)
        assert size["width"] == MAX_VIEWPORT[0]
        assert size["height"] == MAX_VIEWPORT[1]

    @pytest.mark.parametrize("bad", [None, "abc", "", object(), float("nan")])
    def test_脏数据退回默认视口(self, bad):
        from app.services.web_browser_service import VIEWPORT, clamp_viewport

        # 前端传来脏值时不能让 set_viewport_size 收到非 int 而 500
        assert clamp_viewport(bad, bad) == VIEWPORT

    def test_结果恒为正整数(self):
        from app.services.web_browser_service import clamp_viewport

        for raw in (0, -1, 1.7, 1e9, "12", None):
            size = clamp_viewport(raw, raw)
            assert isinstance(size["width"], int)
            assert isinstance(size["height"], int)
            assert size["width"] > 0 and size["height"] > 0


# ----------------------------------------------------------------------
# 断线重连下的帧订阅生命周期
#
# 这组测试守的是实测 bug：CDP screencast 靠**逐帧 ack** 做流控，而旧实现是
# 「先 await on_frame（推 WebSocket）再 ack」。连接一断，推帧抛异常 → ack 被跳过
# → CDP 永久停止推帧 → 画布定格在旧尺寸，侧栏一展开画面不跟。
# 同样，旧实现的 stop_stream 无条件 stopScreencast，重连时旧连接的 finally 会把
# 新连接的画面一起掐掉。
# ----------------------------------------------------------------------


class _FakeCDP:
    def __init__(self):
        self.handlers = []
        self.sent = []  # (method, params)

    def on(self, event, handler):
        self.handlers.append((event, handler))

    async def send(self, method, params=None):
        self.sent.append((method, params))


class _FakePage:
    """只提供 stop/start_stream 会碰到的那点接口；evaluate 必然抛，模拟「没有真页面」。"""

    url = "about:blank"

    def __init__(self):
        self.handlers = []

    def on(self, event, handler):
        self.handlers.append((event, handler))

    async def title(self):
        return "fake"

    async def evaluate(self, *_args, **_kwargs):
        raise RuntimeError("no real page")


async def _noop_state(_state):
    return None


class TestStreamSubscriberLifecycle:
    def _svc(self, cdp=None):
        from app.services.web_browser_service import BrowserSession, WebBrowserService

        svc = WebBrowserService()
        sess = BrowserSession(session_id="s1")
        sess.page = _FakePage()
        sess.cdp = cdp or _FakeCDP()
        svc._sessions["s1"] = sess
        return svc, sess

    def test_重连期间旧连接退订不会掐断新连接(self):
        """核心回归：旧连接的 finally 绝不能 stopScreencast（新连接还在看）。"""
        import asyncio

        def _conn():
            # 每条 WS 连接在 handler 里各自定义 on_frame/on_state —— 必须造**不同**
            # 的函数对象，否则会被订阅去重逻辑合并，测不出真实场景
            async def f(_d, _m):
                return None

            async def s(_st):
                return None

            return f, s

        async def main():
            svc, sess = self._svc()
            old_f, old_s = _conn()
            new_f, new_s = _conn()
            await svc.start_stream("s1", old_f, old_s)  # 旧连接
            await svc.start_stream("s1", new_f, new_s)  # 重连（新连接已建立）
            await svc.stop_stream("s1", old_f, old_s)  # 旧连接 finally

            def _stops():
                return [m for m, _ in sess.cdp.sent if m == "Page.stopScreencast"]

            assert _stops() == [], "还有订阅者在，不能停 screencast"
            assert sess.streaming is True
            assert len(sess.frame_subs) == 1 and sess.frame_subs[0] is new_f

            await svc.stop_stream("s1", new_f, new_s)
            assert len(_stops()) == 1, "最后一个订阅者离开才停"

        asyncio.run(main())

    def test_不传回调时无条件关停(self):
        """关会话/关停服务的路径不传回调，必须能真正停掉。"""
        import asyncio

        async def main():
            svc, sess = self._svc()

            async def f(_d, _m):
                return None

            async def s(_st):
                return None

            await svc.start_stream("s1", f, s)
            await svc.stop_stream("s1")
            assert sess.streaming is False
            assert sess.frame_subs == [] and sess.state_subs == []
            assert [m for m, _ in sess.cdp.sent if m == "Page.stopScreencast"] == [
                "Page.stopScreencast"
            ]

        asyncio.run(main())

    def test_订阅者抛异常也照样ack(self):
        """**最要害的一条**：推帧失败不能吞掉 ack，否则 CDP 断流、画面永久定格。"""
        import asyncio

        async def boom(_data, _meta):
            raise RuntimeError("WebSocket is already closing")

        async def main():
            svc, sess = self._svc()
            await svc.start_stream("s1", boom, _noop_state)
            handlers = [h for e, h in sess.cdp.handlers if e == "Page.screencastFrame"]
            assert len(handlers) == 1
            await handlers[0](
                {"data": "data:image/jpeg;base64,AAA", "metadata": {"deviceWidth": 7}, "sessionId": 77}
            )
            # ack 是 fire-and-forget（create_task），需要让事件循环跑一圈才落地
            await asyncio.sleep(0)
            assert ("Page.screencastFrameAck", {"sessionId": 77}) in sess.cdp.sent, (
                "订阅者抛异常把 ack 跳过了 —— CDP 会从此不再推帧"
            )

        asyncio.run(main())

    def test_一条订阅者断了不影响别的订阅者(self):
        import asyncio

        got = []

        async def boom(_data, _meta):
            raise RuntimeError("dead socket")

        async def ok(data, _meta):
            got.append(data)

        async def main():
            svc, sess = self._svc()
            await svc.start_stream("s1", boom, _noop_state)
            await svc.start_stream("s1", ok, _noop_state)
            handler = [h for e, h in sess.cdp.handlers if e == "Page.screencastFrame"][0]
            await handler({"data": "frame1", "metadata": {}, "sessionId": 1})
            assert got == ["frame1"], "死连接不该连累还活着的订阅者"

        asyncio.run(main())

    def test_CDP与page的handler只挂一次(self):
        """重复挂会累积：旧 handler 闭包里是已断开的回调，还会重复推帧。"""
        import asyncio

        def _conn():
            async def f(_d, _m):
                return None

            async def s(_st):
                return None

            return f, s

        async def main():
            svc, sess = self._svc()
            conns = [_conn() for _ in range(3)]
            for f, s in conns:
                await svc.start_stream("s1", f, s)

            def _count(event, handlers):
                return sum(1 for e, _ in handlers if e == event)

            assert _count("Page.screencastFrame", sess.cdp.handlers) == 1
            assert _count("load", sess.page.handlers) == 1
            assert _count("framenavigated", sess.page.handlers) == 1
            assert len(sess.frame_subs) == 3, "三条连接各一个订阅者"

        asyncio.run(main())

    def test_重复startScreencast不当失败(self):
        """重连空窗期两条 WS 并存，CDP 对第二次启动是**报错**的。

        不吞掉它，API 层就会把新连接当失败 close(1011)，用户看到闪错误后重连。
        """
        import asyncio

        class _AlreadyActiveCDP(_FakeCDP):
            async def send(self, method, params=None):
                self.sent.append((method, params))
                if method == "Page.startScreencast" and self._started:
                    raise RuntimeError(
                        "Protocol error (Page.startScreencast): Screencast is already active"
                    )
                if method == "Page.startScreencast":
                    self._started = True

        cdp = _AlreadyActiveCDP()
        cdp._started = False

        async def main():
            svc, sess = self._svc(cdp=cdp)

            def _conn():
                async def f(_d, _m):
                    return None

                async def s(_st):
                    return None

                return f, s

            await svc.start_stream("s1", *_conn())
            await svc.start_stream("s1", *_conn())  # 第二次：CDP 会抛 already active
            assert sess.streaming is True
            assert len(sess.frame_subs) == 2, "第二条连接的订阅者必须留下"

        asyncio.run(main())

    def test_非already_active的启动错误仍然抛出去(self):
        """吞错只针对 already active；真起不来必须让 API 层知道。"""
        import asyncio

        class _BrokenCDP(_FakeCDP):
            async def send(self, method, params=None):
                self.sent.append((method, params))
                if method == "Page.startScreencast":
                    raise RuntimeError("Failed to load Chrome DLL")

        async def main():
            svc, _sess = self._svc(cdp=_BrokenCDP())

            async def f(_d, _m):
                return None

            async def s(_st):
                return None

            with pytest.raises(RuntimeError, match="Chrome DLL"):
                await svc.start_stream("s1", f, s)

        asyncio.run(main())


class TestDiscoverChromiumBrowsers:
    """用户不用 Chrome/Edge 时靠扫盘 —— 这是「别的浏览器」问题的正路。"""

    def test_环境变量指定的exe排第一(self, monkeypatch, tmp_path):
        from app.services import web_browser_service as wbs

        fake = tmp_path / "chrome.exe"
        fake.write_bytes(b"MZ")
        monkeypatch.setenv(wbs.BROWSER_EXE_ENV, str(fake))
        found = wbs.discover_chromium_browsers()
        assert found, "环境变量指定了 exe 就必须出现在结果里"
        assert found[0] == str(fake)

    def test_不存在的环境变量路径不会被返回(self, monkeypatch, tmp_path):
        from app.services import web_browser_service as wbs

        monkeypatch.setenv(wbs.BROWSER_EXE_ENV, str(tmp_path / "nope.exe"))
        found = wbs.discover_chromium_browsers()
        assert all("nope.exe" not in p for p in found)

    def test_只返回真实存在的文件(self, monkeypatch):
        """glob 通配到目录也算命中会启动失败，必须 isfile 过滤。"""
        from app.services import web_browser_service as wbs

        monkeypatch.delenv(wbs.BROWSER_EXE_ENV, raising=False)
        for p in wbs.discover_chromium_browsers():
            import os

            assert os.path.isfile(p), p

    def test_结果去重(self, monkeypatch, tmp_path):
        from app.services import web_browser_service as wbs

        fake = tmp_path / "chrome.exe"
        fake.write_bytes(b"MZ")
        monkeypatch.setenv(wbs.BROWSER_EXE_ENV, str(fake))
        found = wbs.discover_chromium_browsers()
        normcased = [p.lower() for p in found]
        assert len(normcased) == len(set(normcased))

    def test_候选清单覆盖非ChromeEdge的主流内核(self):
        """回归：清单一旦被误删，用户装 Brave/Opera 就又回到「启动失败」。"""
        from app.services.web_browser_service import _BROWSER_GLOBS

        blob = " ".join(_BROWSER_GLOBS).lower()
        for key in ("brave", "opera", "vivaldi", "chromium", "360", "qqbrowser", "sogou"):
            assert key in blob, f"候选清单里没有 {key}"

    def test_环境变量名是对外契约(self):
        from app.services.web_browser_service import BROWSER_EXE_ENV

        assert BROWSER_EXE_ENV == "NOVEL_BROWSER_EXE"


# ----------------------------------------------------------------------
# 视口隔离 + 输入合并（交互流畅度的两条硬约束）
#
# 这一组守的是两个实测 bug：
#   1) 同一 context 下所有页共享一个浏览器窗口，`page.set_viewport_size` 会去动
#      那个共享窗口，把别的标签页渲染表面一起改掉。改成 CDP 页面级
#      `Emulation.setDeviceMetricsOverride`，只改本页。
#   2) 每次 CDP 注入实测 ~16ms（正好一帧），前端 60Hz 发 move+wheel（120 条/秒）
#      串行 await 会让队列按 2 倍速堆积。改成「只留最新状态」的合并模型，由唯一
#      一个输入泵消费。
# ----------------------------------------------------------------------


class _FakeMouse:
    """Playwright `page.mouse` 的最小替身，记录调用序列。"""

    def __init__(self):
        self.calls = []

    async def move(self, x, y):
        self.calls.append(("move", x, y))

    async def down(self):
        self.calls.append(("down",))

    async def up(self):
        self.calls.append(("up",))

    async def click(self, x, y, click_count=1):
        self.calls.append(("click", x, y, click_count))

    async def dblclick(self, x, y):
        self.calls.append(("dblclick", x, y))

    async def wheel(self, dx, dy):
        self.calls.append(("wheel", dx, dy))


class _InputFakePage(_FakePage):
    def __init__(self):
        super().__init__()
        self.mouse = _FakeMouse()


def _input_svc(direct: bool = True):
    """造一个带输入泵的会话：page/cdp 都是假的，只验证注入路由。

    direct=True 时给服务挂上 `_cdp_ws_url`，让 `_dispatch_pointer` 走 CDP
    `Input.dispatchMouseEvent` 直连分支（真实路径）。
    """
    from app.services.web_browser_service import BrowserSession, WebBrowserService

    svc = WebBrowserService()
    sess = BrowserSession(session_id="s1")
    sess.page = _InputFakePage()
    sess.cdp = _FakeCDP()
    if direct:
        svc._cdp_ws_url = "ws://direct-test"
    svc._sessions["s1"] = sess
    return svc, sess


async def _drain(svc):
    """等输入泵把挂起事件全部派发完。"""
    assert await svc.wait_input_idle("s1") is True, "输入泵没在超时前排空"


async def _stop_pump(sess):
    """停掉输入泵，免得 asyncio.run 关闭事件循环时留下 pending 任务告警。"""
    pump = sess.input_pump
    if pump is not None and not pump.done():
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass


def _mouse_events(sess, etype):
    return [
        p
        for m, p in sess.cdp.sent
        if m == "Input.dispatchMouseEvent" and p.get("type") == etype
    ]


class TestViewportIsolation:
    """标签页之间的视口必须互不干扰 —— 走 CDP 页面级覆盖。"""

    def test_拖拽改视口走CDP页面级覆盖(self):
        async def main():
            svc, sess = _input_svc()
            await svc.input_event("s1", {"type": "move_resize", "width": 1000, "height": 640})
            await _drain(svc)
            await _stop_pump(sess)

            overrides = [
                p for m, p in sess.cdp.sent if m == "Emulation.setDeviceMetricsOverride"
            ]
            assert overrides == [
                {
                    "width": 1000,
                    "height": 640,
                    "deviceScaleFactor": svc.render_scale,
                    "mobile": False,
                }
            ]
            assert (sess.viewport_w, sess.viewport_h) == (1000, 640)

        asyncio.run(main())

    def test_同尺寸重复resize被去重(self):
        """拖动侧栏时前端连发几十次，尺寸没变就重设只会白烧 CPU + 闪帧。"""

        async def main():
            svc, sess = _input_svc()
            await svc.input_event("s1", {"type": "move_resize", "width": 1000, "height": 640})
            await _drain(svc)
            await svc.input_event("s1", {"type": "move_resize", "width": 1000, "height": 640})
            await _drain(svc)
            await _stop_pump(sess)

            overrides = [
                p for m, p in sess.cdp.sent if m == "Emulation.setDeviceMetricsOverride"
            ]
            assert len(overrides) == 1, "尺寸没变不该重复覆盖视口"

        asyncio.run(main())

    def test_脏尺寸收敛到下限(self):
        """侧栏折叠到极致时容器报 0×0，不能把 0 喂给 setDeviceMetricsOverride。"""

        async def main():
            from app.services.web_browser_service import MIN_VIEWPORT

            svc, sess = _input_svc()
            await svc.input_event("s1", {"type": "move_resize", "width": 0, "height": 0})
            await _drain(svc)
            await _stop_pump(sess)

            overrides = [
                p for m, p in sess.cdp.sent if m == "Emulation.setDeviceMetricsOverride"
            ]
            assert overrides[0]["width"] == MIN_VIEWPORT[0]
            assert overrides[0]["height"] == MIN_VIEWPORT[1]

        asyncio.run(main())


class TestWheelTargetsPointer:
    """滚轮必须作用在指针位置 —— CDP 的 mouseWheel 自带坐标。"""

    def test_滚轮自带坐标直接作用在该点(self):
        async def main():
            svc, sess = _input_svc()
            await svc.input_event("s1", {"type": "wheel", "dx": 0, "dy": 120, "x": 300, "y": 400})
            await _drain(svc)
            await _stop_pump(sess)

            wheels = _mouse_events(sess, "mouseWheel")
            assert len(wheels) == 1
            assert (wheels[0]["x"], wheels[0]["y"]) == (300, 400)
            assert wheels[0]["deltaY"] == 120
            assert sess.last_pointer == (300, 400)

        asyncio.run(main())

    def test_滚轮缺坐标退回上次指针(self):
        """前端漏发坐标时，滚轮要落在光标所在处（否则「怎么滚都不动」）。"""

        async def main():
            svc, sess = _input_svc()
            await svc.input_event("s1", {"type": "move", "x": 50, "y": 60})
            await _drain(svc)
            await svc.input_event("s1", {"type": "wheel", "dx": 0, "dy": 100})
            await _drain(svc)
            await _stop_pump(sess)

            wheels = _mouse_events(sess, "mouseWheel")
            assert (wheels[0]["x"], wheels[0]["y"]) == (50, 60)

        asyncio.run(main())

    def test_滚轮缺坐标且无历史时用视口中心(self):
        async def main():
            svc, sess = _input_svc()
            sess.viewport_w, sess.viewport_h = 800, 600
            await svc.input_event("s1", {"type": "wheel", "dx": 0, "dy": 100})
            await _drain(svc)
            await _stop_pump(sess)

            wheels = _mouse_events(sess, "mouseWheel")
            assert (wheels[0]["x"], wheels[0]["y"]) == (400, 300)

        asyncio.run(main())


class TestInputCoalescing:
    """合并模型：move 只留最新、wheel 累加位移、离散事件保序。"""

    def test_连续move只保留最新坐标(self):
        async def main():
            svc, sess = _input_svc()
            # 三次入队之间不让出事件循环 → 泵只会看到最后一帧坐标
            await svc.input_event("s1", {"type": "move", "x": 1, "y": 1})
            await svc.input_event("s1", {"type": "move", "x": 2, "y": 2})
            await svc.input_event("s1", {"type": "move", "x": 3, "y": 3})
            await _drain(svc)
            await _stop_pump(sess)

            moves = _mouse_events(sess, "mouseMoved")
            assert len(moves) == 1, "中间坐标对最终落点没意义，只该发最新一条"
            assert (moves[0]["x"], moves[0]["y"]) == (3, 3)

        asyncio.run(main())

    def test_离散事件把挂起的移动先固化再排队(self):
        """点击不能插到更早的移动之前，否则点偏。"""

        async def main():
            svc, sess = _input_svc()
            await svc.input_event("s1", {"type": "move", "x": 5, "y": 5})
            await svc.input_event("s1", {"type": "click", "x": 9, "y": 9})
            await _drain(svc)
            await _stop_pump(sess)

            events = [
                p for m, p in sess.cdp.sent if m == "Input.dispatchMouseEvent"
            ]
            assert events[0]["type"] == "mouseMoved"
            assert (events[0]["x"], events[0]["y"]) == (5, 5), "挂起的移动没被先固化"
            assert events[-1]["type"] == "mouseReleased"
            assert (events[-1]["x"], events[-1]["y"]) == (9, 9)

        asyncio.run(main())


class TestRenderDensityPolicy:
    """渲染密度 = 屏幕 DPR，且画质没有用户开关（设置已于 2026-10-07 删除）。

    这条不变量同时锁住「超清」与「流畅」，别改回 1x/2x 两档、别给画质加回开关：
      · 密度 > DPR：位图比屏幕能显示的像素多 → 显示时降采样把文字抹糊，
                    还白渲染多倍像素。本机 DPR=1.25 的屏跑 2x：2546×1280 压回
                    1592×800 显示，实测 27.7fps —— 正是用户「清晰度很低」的成因。
      · 密度 < DPR：位图比屏幕像素少 → 放大直接发虚。
      · 密度 = DPR：位图与屏幕像素 1:1，最清晰且每帧最省，实测 59.4fps。
    """

    def test_密度等于屏幕DPR(self):
        """DPR 是小数（Windows 125% 缩放 = 1.25），必须原样当密度用。"""
        from app.services.web_browser_service import resolve_render_scale

        assert resolve_render_scale(1.25) == 1.25
        assert resolve_render_scale(1.5) == 1.5
        assert resolve_render_scale(2.0) == 2.0
        assert resolve_render_scale(1) == 1

    def test_没上报过退回出厂值(self):
        """前端还没上报时用 1.0：位图 = CSS 尺寸，标准屏 1:1 不亏。"""
        from app.services.web_browser_service import resolve_render_scale

        for raw in (0, 0.0, -1.5, None, "", "abc"):
            assert resolve_render_scale(raw) == 1.0, f"{raw!r} 应退回 1.0"

    def test_越界截断(self):
        """低于 1 是把位图缩到 CSS 尺寸以下（必糊）；高于 3 一帧 11MP 软件光栅扛不住。"""
        from app.services.web_browser_service import (
            MAX_RENDER_SCALE,
            MIN_RENDER_SCALE,
            resolve_render_scale,
        )

        assert resolve_render_scale(0.5) == MIN_RENDER_SCALE
        assert resolve_render_scale(0.75) == MIN_RENDER_SCALE
        assert resolve_render_scale(9.0) == MAX_RENDER_SCALE

    def test_质量是单一常量且不低于85(self):
        """锁质量下限：曾把 2x 档调到 55，那正是「清晰度很低」的自造回归。

        本机实测（密度 1.25 / 1592×800 / 裸 CDP 直连 / 滚动 5s）：
        q85 → 59.4fps，q90 → 35.3fps，q95 → 34.4fps。85→90 之间有断崖，
        所以下限锁在 85，且**不许再按密度分档**（分档逼着高密度档降质量）。
        """
        from app.services.web_browser_service import SCREENCAST_QUALITY

        assert isinstance(SCREENCAST_QUALITY, int), "质量应是单一常量，不再按密度分档"
        assert SCREENCAST_QUALITY >= 85

    def test_状态不再暴露画质开关(self):
        """画质设置已从设置页删除，诊断状态里不该再残留可切换的偏好字段。"""
        from app.services.web_browser_service import get_web_browser_service

        st = get_web_browser_service().scale_status()
        assert "setting" not in st, "画质设置已删，不该再上报 preference"
        assert {"current", "dpr", "pending", "restart_required", "active_sessions"} <= set(st)


class TestLosslessStill:
    """停顿后的无损静帧 —— 「分辨率已经 1:1 却仍然看着糊」的解药。

    屏幕流必须是 JPEG：滚动要 52fps，而 WebP 实测掉到 15fps。代价是 JPEG 的 8×8 DCT
    在黑字白底的锐边上必然留下振铃/蚊噪。所以分两段：滚动走 JPEG 流（运动掩盖伪影），
    停顿后补一张 PNG，阅读时看到的就是像素级原图。
    实测（1580×957，同一页）：PNG **72KB / 84ms**，比 JPEG q90（128KB / 72ms）更小
    且完全无损 —— 界面截图大片纯色，PNG 的滤波 + deflate 比 DCT 高效得多。
    """

    def test_不存在的标签页报错(self):
        from app.services.web_browser_service import get_web_browser_service

        def main():
            async def run():
                with pytest.raises(ValueError):
                    await get_web_browser_service().capture_still("__no_such_session__")

            asyncio.run(run())

        main()

    def test_请求PNG且返回解码后的原始字节(self, monkeypatch):
        """锁两件事：格式必须 **png**（无损），返回必须是解码后的裸字节。

        格式这条是回归高发点 —— 改回 jpeg 就等于把静帧的意义删掉（用户看到的
        仍然会是振铃后的文字）；而忘记 base64 解码会让前端把 base64 文本当图
        喂给 createImageBitmap，静帧静默失效、退回 JPEG 帧。
        """
        import base64 as b64

        from app.services.web_browser_service import get_web_browser_service

        payload = b64.b64encode(b"\x89PNG-not-a-real-file").decode()
        sent = []

        class FakeCdp:
            async def send(self, method, params=None):
                sent.append((method, params))
                return {"data": payload}

        async def fake_get(_sid):
            return object()

        async def fake_ensure_cdp(_sess):
            return FakeCdp()

        svc = get_web_browser_service()
        monkeypatch.setattr(svc, "get", fake_get)
        monkeypatch.setattr(svc, "_ensure_cdp", fake_ensure_cdp)

        got = asyncio.run(svc.capture_still("sid-1"))
        assert got == b"\x89PNG-not-a-real-file", "应返回解码后的原始字节，不是 base64 文本"

        method, params = sent[0]
        assert method == "Page.captureScreenshot"
        assert params["format"] == "png", "静帧必须是无损 PNG，改回 jpeg 会把文字振铃带回来"

    def test_路由挂在browser域下(self):
        """规则 A：静帧属于既有 /api/browser 域，不新增独立前缀。"""
        from app.api.web_browser import router

        paths = {getattr(r, "path", "") for r in router.routes}
        assert "/browser/sessions/{session_id}/still" in paths
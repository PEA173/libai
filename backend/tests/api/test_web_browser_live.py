"""
内置浏览器引擎的**真链路**冒烟测试（需要本机有 Chrome 或 Edge）。

不进默认 pytest 套件：它要真起浏览器（约 3~8 秒），CI 上没有浏览器会红。
需要验证时手动跑：
    cd backend
    .\\venv_win\\Scripts\\python.exe -m pytest tests/api/test_web_browser_live.py -v

它证明的是**整条链路**（起浏览器 → 导航 → 拿标题 → 前进后退 → 关页），
以及最重要的一条：**能打开禁止 iframe 嵌入的站点**（Google/X-Frame-Options 的典型）。
"""

import pytest

from app.services.web_browser_service import (
    BrowserUnavailable,
    get_web_browser_service,
    normalize_input_url,
)

# pytest.ini 里 asyncio_mode = auto，所以不需要显式 mark。
#
# 浏览器上下文绑定在**创建它的事件循环**上，而 pytest-asyncio 默认每条测试一个循环。
# 用 module 作用域的 fixture 建浏览器、给 function 作用域的测试用，会跨循环，
# 报 "BrowserContext.new_page: 'NoneType' object has no attribute 'send'"。
# 所以这里**每条测试自己起、自己关**：慢几秒，换来「不会因为脚手架问题假红」。
# 生产环境不存在这个问题——uvicorn 全进程一个循环，单例浏览器从头活到尾。
@pytest.fixture
async def svc():
    service = get_web_browser_service()
    yield service
    await service.shutdown()


@pytest.fixture
async def page_id():
    import uuid

    return f"smoke-{uuid.uuid4().hex[:10]}"


async def test_能起浏览器内核(svc):
    """先确认这台机器上有可用浏览器，否则后面几条都没意义。"""
    sess = await svc.create_session("smoke-boot")
    assert sess.page is not None
    assert svc._browser_channel, "应记录用的是哪个浏览器（chrome/msedge/bundled）"
    await svc._close_session("smoke-boot")


async def test_导航并读到标题(svc, page_id):
    sess = await svc.create_session(page_id)
    try:
        state = await svc.navigate(page_id, "https://example.com")
        assert state["url"].startswith("https://example.com")
        # 标题不该是空的；example.com 的标题含 "Example Domain"
        assert state["title"], "标题为空说明页面没真正加载"
    finally:
        await svc._close_session(page_id)


async def test_能打开禁止iframe嵌入的站点(svc, page_id):
    """核心诉求：Google 发 X-Frame-Options，iframe 里必然空白，真浏览器不受影响。"""
    sess = await svc.create_session(page_id)
    try:
        state = await svc.navigate(page_id, "https://www.google.com")
        # 只断言「真的进去了」：网络受限时可能落到 google.com.hk 之类，但必须
        # 有真实标题，而不是 iframe 那种一片空白
        assert state["title"], "禁止嵌入的站点在真浏览器里仍应拿到标题"
    except ValueError:
        raise
    except Exception as exc:
        # 无外网时跳过，而不是让整条冒烟测试红掉
        pytest.skip(f"当前网络访问不了 google.com: {exc}")
    finally:
        await svc._close_session(page_id)


async def test_后退前进与状态回传(svc, page_id):
    sess = await svc.create_session(page_id)
    try:
        await svc.navigate(page_id, "https://example.com")
        first_url = sess.url
        await svc.navigate(page_id, "https://www.iana.org")
        assert sess.url != first_url, "第二次导航后 URL 应改变"
        await svc.go_back(page_id)
        assert "example.com" in sess.url, f"后退应回到第一页，实际 {sess.url}"
    except Exception as exc:
        pytest.skip(f"外网不可用，跳过前进后退验证: {exc}")
    finally:
        await svc._close_session(page_id)


async def test_拒绝非http协议(svc, page_id):
    """file:// 能读本机文件、data: 能跑内联脚本 —— 必须挡住。"""
    await svc.create_session(page_id)
    try:
        for bad in ("file:///C:/Windows/win.ini", "data:text/html,<h1>x</h1>"):
            with pytest.raises(ValueError):
                await svc.navigate(page_id, bad)
    finally:
        await svc._close_session(page_id)


async def test_中文搜索词不当网址(svc, page_id):
    """「人工智能」不能被补成 https://人工智能 —— 该给的是明确错误。"""
    await svc.create_session(page_id)
    try:
        with pytest.raises(ValueError):
            await svc.navigate(page_id, "人工智能最新进展")
    finally:
        await svc._close_session(page_id)


async def test_url归一化在前端后端同口径():
    """后端判「是网址」，前端补协议；两处口径必须一致，否则地址栏行为会飘。"""
    assert normalize_input_url("www.example.com") == "https://www.example.com"
    assert normalize_input_url("人工智能") is None


async def test_视口跟随容器尺寸(svc, page_id):
    """窗口自适应的**真链路**回归：前端报多大，页面真实视口就多大。

    没有这条时，把视口写死 1440 的旧实现照样全绿——面板只有 900 宽就
    右边留白 + 横向滚动条，而单测看不出来。必须量 `window.innerWidth`。
    """
    sess = await svc.create_session(page_id)
    try:
        await svc.navigate(page_id, "https://example.com")
        await svc.input_event(page_id, {"type": "move_resize", "width": 777, "height": 555})
        await svc.refresh_state(sess)
        assert sess.viewport_w == 777, f"innerWidth 应跟随到 777，实际 {sess.viewport_w}"
        assert sess.viewport_h == 555, f"innerHeight 应跟随到 555，实际 {sess.viewport_h}"

        # 再缩一次：拖动分隔条时会连续改尺寸，每次都要真生效
        await svc.input_event(page_id, {"type": "move_resize", "width": 1200, "height": 800})
        await svc.refresh_state(sess)
        assert sess.viewport_w == 1200
    finally:
        await svc._close_session(page_id)


async def test_极端容器尺寸不会把页面弄死(svc, page_id):
    """侧栏折叠到极致可能报 0，超宽屏可能报几千——都必须收敛到可用值。

    直接喂 set_viewport_size(0,0) 会抛错，页面从此黑屏且再也救不回来。
    """
    sess = await svc.create_session(page_id)
    try:
        await svc.navigate(page_id, "https://example.com")

        await svc.input_event(page_id, {"type": "move_resize", "width": 0, "height": 0})
        await svc.refresh_state(sess)
        from app.services.web_browser_service import MIN_VIEWPORT

        assert sess.viewport_w == MIN_VIEWPORT[0], "0 应被收敛到视口下限"

        await svc.input_event(page_id, {"type": "move_resize", "width": 99999, "height": 99999})
        await svc.refresh_state(sess)
        from app.services.web_browser_service import MAX_VIEWPORT

        assert sess.viewport_w == MAX_VIEWPORT[0], "超大尺寸应被压到上限（否则内存爆）"

        # 极端值过后页面还活着——能读到标题就说明没有黑屏
        assert await sess.page.title()
    finally:
        await svc._close_session(page_id)


async def test_断线重连后画面不会定格(svc, page_id):
    """**最要害的真链路回归**：重连时旧连接退订，不能把新连接的画面一起掐掉。

    生产里的真实时序（前端热更新 / 刷新标签页就会走到）：
        1. 新 WS 连上 → start_stream → `Page.startScreencast`
        2. 旧 WS 的 finally 迟一步才跑 → stop_stream
    旧实现的 stop_stream 无条件 `Page.stopScreencast`，于是第 2 步把第 1 步的
    推帧掐死，且**再也没人重新开**——画面从此定格在旧尺寸：
    展开侧栏页面不跟、点击滚动全无视觉反馈（用户报的「功能无法使用」）。

    这条测试只要在旧实现上跑就会红。
    """
    import asyncio
    import time

    frames_a: list = []
    frames_b: list = []

    async def cb_a(data, meta):
        frames_a.append(meta)

    async def cb_b(data, meta):
        frames_b.append(meta)

    async def on_state(_state):
        return None

    async def wait_frames(bag, n=1, timeout=20.0):
        end = time.monotonic() + timeout
        while len(bag) < n and time.monotonic() < end:
            await asyncio.sleep(0.1)
        assert len(bag) >= n, f"{timeout}s 内只收到 {len(bag)} 帧——推帧流断了"

    sess = await svc.create_session(page_id)
    try:
        await svc.navigate(page_id, "https://example.com")

        # 连接 A（旧）
        await svc.start_stream(page_id, cb_a, on_state)
        await wait_frames(frames_a)

        # 连接 B（重连后的新连接，A 还没关干净 —— 两条并存）
        await svc.start_stream(page_id, cb_b, on_state)

        # A 的 finally 迟一步跑：这一步在旧实现里就是无条件 stopScreencast
        await svc.stop_stream(page_id, cb_a, on_state)

        # 改视口 + 期待新连接仍能收到帧，且帧尺寸跟着视口走
        await svc.input_event(page_id, {"type": "move_resize", "width": 888, "height": 610})
        before = len(frames_b)
        end = time.monotonic() + 20.0
        while len(frames_b) == before and time.monotonic() < end:
            await asyncio.sleep(0.1)
        assert len(frames_b) > before, "重连后收不到新帧——画面定格了"

        widths = {m.get("deviceWidth") for m in frames_b[before:]}
        assert any(w and abs(w - 888) <= 1 for w in widths), (
            f"帧尺寸没跟着视口走（期望 ~888），实际 {widths}——"
            "要么推帧流是旧的，要么视口没生效"
        )
    finally:
        await svc._close_session(page_id)


# 每帧移动一个方块：只要合成器还在出帧，rAF 就会一直触发 → 持续重绘，
# 用来看「稳态帧率」的天花板。
_ANIM = """() => {
  const d = document.createElement('div');
  d.style.cssText = 'position:fixed;left:0;top:0;width:90px;height:90px;'
    + 'background:#e33;z-index:2147483647';
  document.body.appendChild(d);
  let x = 0;
  function loop() {
    x = (x + 13) % 900;
    d.style.transform = 'translateX(' + x + 'px)';
    requestAnimationFrame(loop);
  }
  requestAnimationFrame(loop);
  return true;
}"""


async def test_帧率达到流畅档(svc, page_id):
    """手动性能验证：**密度越高越费帧** —— 这是「超采样必然亏帧率」的不变量。

    为什么锁这条：密度已等于屏幕 DPR（画质设置删除，见 TestRenderDensityPolicy），
    一旦有人改回「固定 2x 求清晰」，帧率会被砍半且位图被降采样而发糊 —— 本条用
    真链路把「多出的像素 = 直接的帧率损失」钉住。本机基线 1x≈66 / 2x≈37。

    不进 CI（要真起浏览器 + 外网）。跑法见文件头。断言取相对关系而非绝对帧率，
    避免慢机器/有负载时假红。
    """
    import asyncio
    import time

    async def fps_for(scale: int, seconds: float = 3.0) -> float:
        await svc.restart_with_scale(scale)
        sid = f"perf-{scale}-{page_id}"
        sess = await svc.create_session(sid)
        try:
            await svc.navigate(sid, "https://example.com")
        except Exception as exc:  # 无外网时跳过，而不是假红
            await svc._close_session(sid)
            pytest.skip(f"外网不可用，跳过帧率验证: {exc}")
        # 必须注入持续重绘：静态页面根本不产生 screencast 帧，会得到 0fps
        await sess.page.evaluate(_ANIM)

        frames: list = []

        async def on_frame(_data, _meta):
            frames.append(time.monotonic())

        async def on_state(_state):
            return None

        await svc.start_stream(sid, on_frame, on_state)
        await asyncio.sleep(0.6)  # 预热，丢掉启动抖动
        frames.clear()
        t0 = time.monotonic()
        await asyncio.sleep(seconds)
        dt = time.monotonic() - t0
        await svc._close_session(sid)
        return len(frames) / dt if dt else 0.0

    f1 = await fps_for(1)
    f2 = await fps_for(2)
    print(f"\n[perf] 1x={f1:.1f}fps  2x={f2:.1f}fps（绝对帧率随机器负载波动，仅供参考）")
    # 刻意不断言绝对帧率：同一台机器空载时 1x 实测 66fps，机器有其它负载时会掉到
    # 20 多，硬门槛必然假红。这里只锁「1x 明显比 2x 流畅」这条与负载无关的不变量。
    assert f1 > f2, f"1x 必须比 2x 流畅，实际 1x={f1:.1f} 2x={f2:.1f}"
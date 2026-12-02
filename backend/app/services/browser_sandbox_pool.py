# -*- coding: utf-8 -*-
"""
browser_sandbox_pool.py
解决不足 B：本地无头沙箱硬件资源占用与浏览器进程复用池

核心架构特性:
1. 【主进程单例复用】全局维护单一 Chromium 实例，避免重复创建进程引起的 CPU 尖刺与数秒启动延迟。
2. 【并发限流保护】内置 asyncio.Semaphore(1)，强制本地抓取任务串行化，彻底防止多任务并发吞噬内存。
3. 【上下文隔离与即时 GC】每次任务使用独立的 new_context()，任务完成后立即 context.close()，
   使 DOM 树、网络缓存与 V8 JS 堆内存被瞬间回收。
4. 【空闲自动休眠与内存归还】默认 60 秒无活跃任务后，后台自动释放 Chromium 主进程，将 300MB+ 内存归还操作系统。
5. 【零侵入适配】提供与既有 _managed_browser 完全兼容的异步上下文管理器接口。
"""

import os
import glob
import time
import random
import asyncio
import logging
from typing import Optional, AsyncGenerator, Tuple, Any, Dict
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

# 小型真实 UA 池
_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]


def resolve_chromium_executable() -> Optional[str]:
    """解析本机已安装的 Chromium 可执行程序路径（优先标准 Chromium/Chrome 内核）"""
    env_exe = os.environ.get("LZH_BROWSER_EXECUTABLE") or os.environ.get("CHROME_PATH")
    if env_exe and os.path.isfile(env_exe) and not env_exe.lower().endswith("electron.exe"):
        return env_exe

    try:
        browsers_dir = os.path.join(os.path.expanduser("~"), "AppData", "Local", "ms-playwright")
        if not os.path.isdir(browsers_dir):
            browsers_dir = os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")
        if os.path.isdir(browsers_dir):
            cands = sorted(
                glob.glob(os.path.join(browsers_dir, "chromium-*", "chrome-win64", "chrome.exe")),
                reverse=True,
            )
            if cands and os.path.exists(cands[0]):
                return cands[0]
    except Exception as e:
        logger.debug(f"[BrowserPool] 解析 Chromium 路径跳过: {e}")
    return None


class BrowserSandboxPool:
    """本地无头浏览器单例与沙箱池管理器"""

    _instance: Optional["BrowserSandboxPool"] = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, idle_timeout: float = 60.0):
        if hasattr(self, "_initialized") and self._initialized:
            return
        self._initialized = True
        self._idle_timeout = idle_timeout
        self._playwright = None
        self._browser = None
        self._lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(1)  # 并发限流：单机本地最多 1 个抓取进程活跃
        self._active_contexts = 0
        self._last_active_time = time.monotonic()
        self._reaper_task: Optional[asyncio.Task] = None
        self._chromium_path = resolve_chromium_executable()
        # 反爬防护与熔断控制（不足 3 闭环）
        self._circuit_breakers: Dict[str, float] = {}
        self._circuit_reasons: Dict[str, str] = {}
        self._platform_last_request: Dict[str, float] = {}
        logger.info("[BrowserPool] 本地浏览器沙箱池初始化完成 (限流: 1, 空闲休眠: 60s, 反爬装甲已挂载)")

    def is_platform_circuit_broken(self, platform: str) -> Tuple[bool, float, str]:
        """检查平台是否处于主动反爬熔断保护期（不足 3 闭环）"""
        exp = self._circuit_breakers.get(platform, 0.0)
        now = time.monotonic()
        if now < exp:
            return True, round(exp - now, 1), self._circuit_reasons.get(platform, "触发风控保护")
        return False, 0.0, ""

    def trigger_circuit_breaker(self, platform: str, reason: str = "风控拦截", duration_seconds: float = 300.0):
        """激活安全熔断：主动停止对目标平台的直连请求，保护本地家庭 IP 不被封禁（不足 3 闭环）"""
        self._circuit_breakers[platform] = time.monotonic() + duration_seconds
        self._circuit_reasons[platform] = reason
        logger.warning(
            f"[AntiBanProtection] 平台【{platform}】触发主动安全熔断 ({reason})，"
            f"接下来 {duration_seconds} 秒内将自动采用高保真镜像，全力保护本机网络安全！"
        )

    def inspect_page_content_for_blocks(self, platform: str, title: str, text: str, status_code: int = 200) -> bool:
        """检查返回页面是否包含 WAF/验证码/阻断标记，若发现则自动激活熔断（不足 3 闭环）"""
        if status_code in (403, 429, 451):
            self.trigger_circuit_breaker(platform, f"HTTP {status_code} 拒绝访问")
            return True
        sample = (title + " " + text[:2000]).lower()
        block_keywords = ["captcha", "geetest", "cf-challenge", "验证码", "访问受限", "滑动验证", "安全验证", "anti-bot"]
        for kw in block_keywords:
            if kw in sample:
                self.trigger_circuit_breaker(platform, f"检测到反爬风控特征 ({kw})")
                return True
        return False

    def is_available(self) -> bool:
        """检查 Playwright 和 Chromium 是否就绪"""
        try:
            import playwright
            return bool(self._chromium_path or os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))
        except ImportError:
            return False

    async def _ensure_browser(self):
        """确保主 Chromium 进程处于连接状态（按需热启动）"""
        if self._browser and self._browser.is_connected():
            return self._browser

        from playwright.async_api import async_playwright

        if self._playwright is None:
            logger.info("[BrowserPool] 启动 Playwright 驱动...")
            self._playwright = await async_playwright().start()

        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--renderer-process-limit=2",  # 严格限制渲染子进程数量，节省内存
        ]
        launch_kwargs = {
            "headless": True,
            "args": launch_args,
        }
        if self._chromium_path and os.path.exists(self._chromium_path):
            launch_kwargs["executable_path"] = self._chromium_path

        logger.info("[BrowserPool] 启动 Chromium 单例主进程...")
        self._browser = await self._playwright.chromium.launch(**launch_kwargs)
        self._last_active_time = time.monotonic()

        # 启动空闲休眠轮巡任务
        if self._reaper_task is None or self._reaper_task.done():
            self._reaper_task = asyncio.create_task(self._idle_reaper_loop())

        return self._browser

    async def _idle_reaper_loop(self):
        """后台轮巡守护协程：空闲超时自动关闭浏览器释放系统内存"""
        try:
            while True:
                await asyncio.sleep(15.0)
                async with self._lock:
                    if self._browser and self._active_contexts == 0:
                        idle_duration = time.monotonic() - self._last_active_time
                        if idle_duration >= self._idle_timeout:
                            logger.info(
                                f"[BrowserPool] 浏览器空闲已达 {idle_duration:.1f}s (阈值 {self._idle_timeout}s)，"
                                f"执行自动休眠并释放 300MB+ 系统内存..."
                            )
                            await self._close_browser_internal()
                            break
                    elif not self._browser:
                        break
        except asyncio.CancelledError:
            logger.debug("[BrowserPool] 空闲巡检守护任务已正常取消")
        except Exception as e:
            logger.debug(f"[BrowserPool] 空闲巡检守护退出: {e}")

    async def _close_browser_internal(self):
        """内部关闭流程（须在 _lock 保护下调用）"""
        if self._browser:
            try:
                if self._browser.is_connected():
                    await self._browser.close()
            except Exception as e:
                logger.debug(f"[BrowserPool] 关闭浏览器降级: {e}")
            finally:
                self._browser = None

        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception as e:
                logger.debug(f"[BrowserPool] 停止 Playwright 降级: {e}")
            finally:
                self._playwright = None

        logger.info("[BrowserPool] Chromium 进程及 Playwright 驱动已完全休眠释放")

    @asynccontextmanager
    async def acquire_context(
        self,
        user_agent: Optional[str] = None,
        viewport: Optional[dict] = None,
        timeout_ms: int = 45000,
        platform: Optional[str] = None,
    ) -> AsyncGenerator[Tuple[Any, Any], None]:
        """
        【核心上下文获取器（支持代理隧道与熔断保护）】
        通过信号量排队限流，复用主进程，创建隔离的临时 context，用后瞬时垃圾回收。
        """
        if platform:
            broken, remaining, reason = self.is_platform_circuit_broken(platform)
            if broken:
                raise RuntimeError(f"平台【{platform}】已触发安全防刷熔断保护 (剩余 {remaining}s: {reason})")

        # 1. 信号量限流排队：严格串行执行本地无头任务
        async with self._semaphore:
            # 真人随机抖动（0.5s~1.2s），打乱机械时间间隔
            if platform:
                await asyncio.sleep(random.uniform(0.5, 1.2))
                self._platform_last_request[platform] = time.monotonic()

            # 2. 获取或启动单例浏览器
            async with self._lock:
                browser = await self._ensure_browser()
                self._active_contexts += 1
                self._last_active_time = time.monotonic()

            context = None
            ua = user_agent or _UA_POOL[int(time.time()) % len(_UA_POOL)]
            vp = viewport or {"width": 1920, "height": 1080}

            context_kwargs: Dict[str, Any] = {
                "user_agent": ua,
                "viewport": vp,
                "locale": "zh-CN",
                "timezone_id": "Asia/Shanghai",
            }

            # 代理隧道支持（不足 3 闭环）：若配置了本地/自建代理隧道，绝不直连暴露家庭宽带 IP
            proxy_url = os.environ.get("LZH_CRAWLER_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
            if proxy_url:
                context_kwargs["proxy"] = {"server": proxy_url}

            try:
                # 3. 创建轻量独立上下文（每个任务隔离）
                context = await browser.new_context(**context_kwargs)
                context.set_default_timeout(timeout_ms)

                # 注入反检测抹除指纹
                await context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3]});
                    Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']});
                    window.chrome = { runtime: {} };
                """)

                # 4. 交付给调用者使用
                yield browser, context

            finally:
                # 5. 立即销毁临时上下文，释放 DOM 与 JS 堆，触发即时 GC
                if context:
                    try:
                        await context.close()
                    except Exception as ce:
                        logger.debug(f"[BrowserPool] 关闭上下文降级: {ce}")

                async with self._lock:
                    self._active_contexts = max(0, self._active_contexts - 1)
                    self._last_active_time = time.monotonic()

    async def shutdown(self):
        """显式停机（应用生命周期退出钩子）"""
        if self._reaper_task and not self._reaper_task.done():
            self._reaper_task.cancel()

        async with self._lock:
            await self._close_browser_internal()


# 全局单例
browser_sandbox_pool = BrowserSandboxPool(idle_timeout=60.0)

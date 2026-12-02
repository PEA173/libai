"""
番茄小说API无头浏览器代理服务

通过Playwright维护一个持久化的浏览器页面，在fanqienovel.com页面上下文中
调用搜索API，自动绕过msToken+a_bogus反爬机制。

V18.8: 改用 sync_playwright + run_in_executor，
绕过 Windows SelectorEventLoop 不支持子进程创建的问题。
"""
import asyncio
import logging
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

logger = logging.getLogger(__name__)

# 专用单线程执行器：Playwright sync API 基于 greenlet，必须始终在同一线程执行
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="playwright")


class FanqieBrowserProxy:
    """番茄小说API无头浏览器代理（sync_playwright + 线程池）"""

    _instance: Optional["FanqieBrowserProxy"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._playwright = None   # sync_playwright 实例
        self._browser = None
        self._page = None
        self._api_lock = asyncio.Lock()
        self._ready = False

    # ------------------------------------------------------------------
    # 内部同步方法（在线程池中执行）
    # ------------------------------------------------------------------

    def _ensure_browser_sync(self):
        """同步版本：确保浏览器和页面已启动"""
        if self._ready and self._page and not self._page.is_closed():
            return

        from playwright.sync_api import sync_playwright

        if self._playwright is None:
            self._playwright = sync_playwright().start()

        if self._browser is None or not self._browser.is_connected():
            launch_args = ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]
            b = None
            try:
                b = self._playwright.chromium.launch(headless=True, args=launch_args)
            except Exception as e_default:
                logger.debug(f"[FanqieProxy] 默认 Chromium 启动失败: {e_default}")
            if not b:
                for ch in ("msedge", "chrome"):
                    try:
                        b = self._playwright.chromium.launch(channel=ch, headless=True, args=launch_args)
                        if b:
                            break
                    except Exception as e_chan:
                        logger.debug(f"[FanqieProxy] 尝试渠道 {ch} 启动失败: {e_chan}")
            if not b:
                raise RuntimeError("未检测到可用的 Chromium 内核浏览器")
            self._browser = b

        if self._page is None or self._page.is_closed():
            self._page = self._browser.new_page(
                viewport={"width": 1920, "height": 1080},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
            )

            # ===== 注入登录 cookie：登录态可获取更完整的数据，减少 PUA 加密 =====
            try:
                from app.services.cookie_manager import CookieManager
                cm = CookieManager()
                cookies = cm.load_cookies()
                if cookies:
                    cookie_list = []
                    for name, value in cookies.items():
                        cookie_list.append({
                            "name": name,
                            "value": str(value),
                            "domain": ".fanqienovel.com",
                            "path": "/",
                        })
                    if cookie_list:
                        self._browser_context = self._browser.new_context()
                        self._page = self._browser_context.new_page(
                            viewport={"width": 1920, "height": 1080},
                            user_agent=(
                                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 (KHTML, like Gecko) "
                                "Chrome/125.0.0.0 Safari/537.36"
                            ),
                        )
                        self._browser_context.add_cookies(cookie_list)
                        logger.info(f"[FanqieBrowserProxy] 注入 {len(cookie_list)} 个番茄 cookie")
                else:
                    logger.warning("[FanqieBrowserProxy] 未获取到番茄 cookie，使用未登录态")
            except Exception as e:
                logger.warning(f"[FanqieBrowserProxy] cookie 注入失败: {e}")

            logger.info("[FanqieBrowserProxy] 导航到 fanqienovel.com...")
            self._page.goto(
                "https://fanqienovel.com/",
                wait_until="domcontentloaded",
                timeout=30000,
            )

            # 等待页面 JS SDK 初始化 msToken
            import time
            time.sleep(3)

            # 验证 API 可用
            test_result = self._page.evaluate("""
                () => {
                    try {
                        var xhr = new XMLHttpRequest();
                        xhr.open('GET', 'https://fanqienovel.com/api/author/search/search_book/v1?filter=127,127,127,127&page_count=1&page_index=0&query_type=0&query_word=test', false);
                        xhr.send();
                        return { status: xhr.status, length: xhr.responseText.length };
                    } catch(e) {
                        return { error: e.message };
                    }
                }
            """)

            if test_result.get("status") == 200 and test_result.get("length", 0) > 10:
                logger.info(f"[FanqieBrowserProxy] 浏览器代理就绪 (测试响应: {test_result['length']} bytes)")
                self._ready = True
            else:
                logger.warning(f"[FanqieBrowserProxy] API测试异常: {test_result}")
                import time
                time.sleep(5)
                self._ready = True

    def _search_author_sync(self, author_name: str) -> dict:
        """同步版本：搜索作者"""
        self._ensure_browser_sync()
        try:
            result = self._page.evaluate(
                """(authorName) => {
                    try {
                        var xhr = new XMLHttpRequest();
                        var url = 'https://fanqienovel.com/api/author/search/search_book/v1'
                            + '?filter=127,127,127,127'
                            + '&page_count=10'
                            + '&page_index=0'
                            + '&query_type=0'
                            + '&query_word=' + encodeURIComponent(authorName);
                        xhr.open('GET', url, false);
                        xhr.send();
                        if (xhr.status === 200 && xhr.responseText.length > 0) {
                            return { success: true, data: JSON.parse(xhr.responseText) };
                        } else {
                            return { success: false, status: xhr.status, length: xhr.responseText.length };
                        }
                    } catch(e) {
                        return { success: false, error: e.message };
                    }
                }""",
                author_name,
            )

            if not result or not result.get("success"):
                logger.warning(f"[FanqieBrowserProxy] API调用失败: {result}")
                self._restart_sync()
                return {}

            return result.get("data", {})

        except Exception as e:
            logger.error(f"[FanqieBrowserProxy] 搜索异常: {e}")
            self._restart_sync()
            return {}

    def _fetch_book_abstract_sync(self, book_id: str) -> str:
        """同步版本：获取书籍简介"""
        self._ensure_browser_sync()
        try:
            result = self._page.evaluate(
                """(bookId) => {
                    try {
                        var xhr = new XMLHttpRequest();
                        xhr.open('GET', 'https://fanqienovel.com/page/' + bookId, false);
                        xhr.send();
                        if (xhr.status === 200) {
                            var html = xhr.responseText;
                            var div = document.createElement('div');
                            div.innerHTML = html;
                            var el = div.querySelector('.page-abstract-content');
                            if (el) {
                                return (el.textContent || el.innerText || '').trim();
                            }
                            return '';
                        }
                        return '';
                    } catch(e) {
                        return '';
                    }
                }""",
                book_id,
            )
            return (result or "").strip()
        except Exception as e:
            logger.warning(f"[FanqieBrowserProxy] 获取书籍简介失败 [{book_id}]: {e}")
            return ""

    def _fetch_author_introduction_sync(self, user_id: str) -> str:
        """同步版本：获取作者简介"""
        self._ensure_browser_sync()
        try:
            result = self._page.evaluate(
                """(userId) => {
                    try {
                        var xhr = new XMLHttpRequest();
                        xhr.open('GET', 'https://fanqienovel.com/author/' + userId, false);
                        xhr.send();
                        if (xhr.status === 200) {
                            var html = xhr.responseText;
                            var div = document.createElement('div');
                            div.innerHTML = html;
                            var selectors = [
                                '.page-abstract-content',
                                '.author-introduction-content',
                                '[class*="introduction"]',
                                '[class*="abstract"]'
                            ];
                            for (var i = 0; i < selectors.length; i++) {
                                var el = div.querySelector(selectors[i]);
                                if (el && (el.textContent || '').trim()) {
                                    return el.textContent.trim();
                                }
                            }
                            return '';
                        }
                        return '';
                    } catch(e) {
                        return '';
                    }
                }""",
                user_id,
            )
            return (result or "").strip()
        except Exception as e:
            logger.warning(f"[FanqieBrowserProxy] 获取作者简介失败 [{user_id}]: {e}")
            return ""

    def _restart_sync(self):
        """同步版本：重启浏览器"""
        logger.info("[FanqieBrowserProxy] 正在重启浏览器...")
        self._ready = False
        try:
            if self._page and not self._page.is_closed():
                self._page.close()
        except Exception as exc:
            logger.debug("[FanqieBrowserProxy] Suppressed: %s", exc)
        try:
            if self._browser and self._browser.is_connected():
                self._browser.close()
        except Exception as exc:
            logger.debug("[FanqieBrowserProxy] Suppressed: %s", exc)
        self._page = None
        self._browser = None

    # ------------------------------------------------------------------
    # 异步公开接口（通过 run_in_executor 调用同步方法）
    # ------------------------------------------------------------------

    async def _run_sync(self, func, *args):
        """将同步函数提交到线程池执行"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, func, *args)

    async def search_author(self, author_name: str) -> dict:
        """通过无头浏览器调用番茄API搜索作者"""
        async with self._api_lock:
            return await self._run_sync(self._search_author_sync, author_name)

    async def fetch_book_abstract(self, book_id: str) -> str:
        """从书籍详情页HTML提取简介"""
        async with self._api_lock:
            return await self._run_sync(self._fetch_book_abstract_sync, book_id)

    async def fetch_author_introduction(self, user_id: str) -> str:
        """从作者主页HTML提取简介"""
        async with self._api_lock:
            return await self._run_sync(self._fetch_author_introduction_sync, user_id)

    async def shutdown(self):
        """关闭浏览器（应用退出时调用）"""
        logger.info("[FanqieBrowserProxy] 正在关闭浏览器...")
        self._ready = False
        try:
            if self._page and not self._page.is_closed():
                self._page.close()
        except Exception as exc:
            logger.debug("[FanqieBrowserProxy] Suppressed: %s", exc)
        try:
            if self._browser and self._browser.is_connected():
                self._browser.close()
        except Exception as exc:
            logger.debug("[FanqieBrowserProxy] Suppressed: %s", exc)
        try:
            if self._playwright:
                self._playwright.stop()
        except Exception as exc:
            logger.debug("[FanqieBrowserProxy] Suppressed: %s", exc)
        self._page = None
        self._browser = None
        self._playwright = None


# 全局单例
fanqie_browser_proxy = FanqieBrowserProxy()

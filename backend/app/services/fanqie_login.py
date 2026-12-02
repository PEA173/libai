"""
Fanqie Login Service - 番茄小说创作者平台浏览器登录服务

使用 Playwright 打开可见的 Chromium 浏览器窗口，引导用户完成
番茄小说创作者平台（editor.fqnovel.com）的登录（扫码/手机验证），
登录成功后自动提取 Cookie 并通过 CookieManager 持久化保存。
"""

import asyncio
import threading
from typing import Optional

from loguru import logger

# 全局唯一 PC 浏览器指纹
PC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


class FanqieLoginService:
    """番茄小说创作者平台浏览器登录服务"""

    def __init__(self) -> None:
        self._status: dict = {"status": "idle", "message": ""}
        self._task: Optional[asyncio.Task] = None
        self._browser = None
        self._pw = None

    async def start_login(self) -> dict:
        """启动登录流程"""
        # 如果有旧任务且已完成/失败，重置状态
        if self._task and self._task.done():
            self._status = {"status": "idle", "message": ""}
            self._task = None
            self._browser = None

        # 检查是否已有进行中的登录
        if self._status.get("status") == "waiting":
            if self._task and not self._task.done():
                return {
                    "status": "waiting",
                    "message": "登录流程已在进行中，请在弹出的浏览器窗口中完成登录",
                }
            self._status = {"status": "idle", "message": ""}

        self._status = {"status": "waiting", "message": "正在启动浏览器..."}
        # 使用 to_thread 在独立线程中运行同步 Playwright，避免与 uvicorn 事件循环冲突
        self._task = asyncio.create_task(self._login_task())

        return {"status": "waiting", "message": "请在弹出的浏览器窗口中完成登录"}

    async def _login_task(self) -> None:
        """Playwright 浏览器登录流程（在独立线程中运行同步 Playwright）"""
        try:
            import playwright.sync_api  # noqa: F401
        except ImportError:
            self._status = {
                "status": "error",
                "message": "Playwright 未安装，请执行: pip install playwright && playwright install chromium",
            }
            return

        # 在独立线程中运行同步 Playwright
        try:
            await asyncio.to_thread(self._sync_login_flow)
        except asyncio.CancelledError:
            logger.info("[FanqieLogin] 登录任务被取消")
            self._status = {"status": "cancelled", "message": "登录流程已取消"}
        except Exception as e:
            error_msg = str(e)
            logger.error(f"[FanqieLogin] 登录流程异常: {error_msg}")
            if "Executable doesn't exist" in error_msg or "browserType.launch" in error_msg:
                self._status = {
                    "status": "error",
                    "message": "Chromium 浏览器未安装，请执行: playwright install chromium",
                }
            else:
                self._status = {"status": "error", "message": f"登录流程异常: {error_msg[:200]}"}

    def _sync_login_flow(self) -> None:
        """同步 Playwright 登录流程（在独立线程中执行）"""
        import time
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            try:
                # 自动适配屏幕尺寸
                try:
                    import ctypes
                    user32 = ctypes.windll.user32
                    screen_w = user32.GetSystemMetrics(0)
                    screen_h = user32.GetSystemMetrics(1)
                except Exception:
                    screen_w, screen_h = 1920, 1080
                win_w = min(int(screen_w * 0.7), 1100)
                win_h = min(int(screen_h * 0.65), 700)
                pos_x = max((screen_w - win_w) // 2, 0)
                pos_y = max((screen_h - win_h) // 2, 0)

                browser = None
                launch_args = [
                    f"--window-size={win_w},{win_h}",
                    f"--window-position={pos_x},{pos_y}",
                    # 兼容 VPN 代理 / TUN 虚拟网卡：禁用 QUIC 避免 UDP 丢包白屏，放行本机回环
                    "--disable-quic",
                    "--proxy-bypass-list=<-loopback>;localhost;127.0.0.1;[::1]",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-features=IsolateOrigins,site-per-process",
                ]
                # 1. 优先尝试系统已安装的 Edge / Chrome（加载快且原生同步 Windows 系统代理与证书库）
                for channel in ("msedge", "chrome"):
                    try:
                        browser = p.chromium.launch(channel=channel, headless=False, args=launch_args)
                        if browser:
                            logger.info(f"[FanqieLogin] 成功通过系统渠道 {channel} 启动登录窗口")
                            break
                    except Exception as e_chan:
                        logger.debug(f"[FanqieLogin] 尝试渠道 {channel} 失败: {e_chan}")

                # 2. 回退 Playwright 自带 Chromium
                if not browser:
                    try:
                        browser = p.chromium.launch(headless=False, args=launch_args)
                    except Exception as e_default:
                        logger.info(f"[FanqieLogin] 默认 Chromium 启动失败: {e_default}")

                if not browser:
                    raise RuntimeError("未检测到可用的 Chromium 浏览器，请确保系统已安装 Microsoft Edge 或 Chrome")
            except Exception as e:
                error_msg = str(e)
                logger.error(f"[FanqieLogin] 启动浏览器失败: {error_msg}")
                self._status = {
                    "status": "error",
                    "message": f"启动浏览器失败: {error_msg[:200]}",
                }
                return

            self._browser = browser
            context = browser.new_context(
                viewport={"width": win_w, "height": win_h - 80},
                user_agent=PC_USER_AGENT,
                ignore_https_errors=True,
            )
            page = context.new_page()

            logger.info("[FanqieLogin] 正在打开番茄小说作家登录页...")
            self._status = {
                "status": "waiting",
                "message": "请在弹出的浏览器窗口中完成登录（扫码或手机验证）",
            }

            try:
                # 使用 commit 而非 domcontentloaded：在 VPN/TUN 环境下第三方埋点脚本慢加载时不再白等或误杀窗口
                page.goto("https://fanqienovel.com/main/writer/login", wait_until="commit", timeout=60000)
                logger.info(f"[FanqieLogin] 页面已开始加载: {page.url}")
            except Exception as e:
                logger.warning(f"[FanqieLogin] 首次页面导航超时或受限，保留窗口等待用户继续: {e}")
                # 仅在窗口已关闭时报错退出，否则保留窗口让浏览器自行完成加载或允许用户手动刷新
                if page.is_closed():
                    self._status = {
                        "status": "error",
                        "message": f"页面导航失败: {str(e)[:200]}",
                    }
                    try:
                        browser.close()
                    except Exception as close_err:
                        logger.debug("[FanqieLogin] 关闭浏览器失败: %s", close_err)
                    self._browser = None
                    return

            # 轮询检测登录状态
            login_success = False
            for i in range(150):  # 最多 5 分钟
                time.sleep(2)

                # 检查是否被取消
                if self._status.get("status") == "cancelled":
                    logger.info("[FanqieLogin] 登录流程已被取消")
                    break

                try:
                    current_url = page.url
                    # 登录成功后会跳转到作家后台
                    if "writer" in current_url and "login" not in current_url:
                        login_success = True
                        break
                    if "/index" in current_url or "author" in current_url:
                        login_success = True
                        break

                    cookies = context.cookies()
                    for c in cookies:
                        if c["name"] == "sessionid" and c["value"]:
                            login_success = True
                            break
                    if login_success:
                        break
                except Exception as e:
                    logger.warning(f"[FanqieLogin] 轮询检测异常: {e}")
                    continue
            else:
                self._status = {
                    "status": "timeout",
                    "message": "登录超时（300秒），请重试",
                }
                logger.warning("[FanqieLogin] 登录超时")
                browser.close()
                self._browser = None
                return

            if self._status.get("status") == "cancelled":
                browser.close()
                self._browser = None
                return

            # 登录成功，提取 Cookie
            logger.info("[FanqieLogin] 检测到登录成功，正在提取 Cookie...")
            cookies = context.cookies()
            cookie_str = "; ".join(
                f"{c['name']}={c['value']}" for c in cookies if c["value"]
            )

            if not cookie_str:
                self._status = {
                    "status": "error",
                    "message": "登录似乎成功了，但未能提取到有效 Cookie",
                }
                browser.close()
                self._browser = None
                return

            from app.services.cookie_manager import cookie_manager
            cookie_manager.save_cookies(cookie_str)
            logger.info("[FanqieLogin] Cookie 已保存至 CookieManager")

            self._status = {
                "status": "success",
                "message": "登录成功，Cookie已自动保存",
            }

            time.sleep(1)
            browser.close()
            self._browser = None
            logger.info("[FanqieLogin] 浏览器已关闭，登录流程完成")

    def get_status(self) -> dict:
        """返回当前登录状态"""
        return dict(self._status)

    async def cancel(self) -> None:
        """取消登录流程（通知登录线程关闭浏览器）"""
        self._status = {"status": "cancelled", "message": "登录流程已取消"}
        logger.info("[FanqieLogin] 收到取消请求")

        if self._task and not self._task.done():
            # 登录循环每 2 秒检查一次 cancelled 状态并在同步线程内安全关闭 browser
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=3.5)
            except Exception as exc:
                logger.debug("[fanqie_login] 等待同步线程收尾超时，尝试取消任务: %s", exc)
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError as cancel_exc:
                    logger.debug("[fanqie_login] Suppressed: %s", cancel_exc)
            self._task = None
        self._browser = None


# 模块级单例
fanqie_login_service = FanqieLoginService()

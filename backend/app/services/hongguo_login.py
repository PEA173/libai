"""hongguo_login.py — 短剧创作者中心（shortdramas.com）官方登录服务（非桌面壳兜底）。

仿 fanqie_login 范式：Playwright 打开可见浏览器窗口到官方榜单页，
用户用站点官方方式登录（手机号验证码/密码，站点无二维码），
本服务轮询浏览器 context 的 shortdramas.com 会话并用
hongguo.verify_cookie 校验，校验通过才加密保存（hongguo.save_cookie）。

凭据纪律：会话内容、手机号、验证码、密码一律不进日志、不进状态文案；
状态只回 status/message。桌面壳内嵌登录走同一套加密存储与状态接口。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.services.ranking_sources import hongguo

logger = logging.getLogger(__name__)

LOGIN_URL = hongguo.LOGIN_URL
PC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)

VerifyFn = Callable[[str], Tuple[bool, str, int]]
SaveFn = Callable[[str], None]


def _default_verify(cookie: str) -> Tuple[bool, str, int]:
    return hongguo.verify_cookie(cookie)


def _default_save(cookie: str) -> None:
    # 保存前已 verify 通过，记 last_verified_at 并清 needs_relogin。
    hongguo.save_cookie(cookie, verified=True)


def extract_cookie_str(cookies: List[Dict[str, Any]]) -> str:
    """从 Playwright context cookies 里只取 shortdramas.com 域会话拼成请求头串。"""
    parts = []
    for c in cookies or []:
        if not isinstance(c, dict):
            continue
        domain = str(c.get("domain") or "").lstrip(".").lower()
        if domain != "shortdramas.com" and not domain.endswith(".shortdramas.com"):
            continue
        name = str(c.get("name") or "").strip()
        value = str(c.get("value") or "")
        if name and value:
            parts.append(f"{name}={value}")
    return "; ".join(parts)


class HongguoLoginService:
    """短剧创作者中心浏览器登录服务（状态机：idle/waiting/success/error/timeout/cancelled）。"""

    def __init__(
        self,
        *,
        verify_fn: Optional[VerifyFn] = None,
        save_fn: Optional[SaveFn] = None,
        poll_interval: float = 2.0,
        verify_interval: float = 5.0,
        timeout_seconds: float = 300.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._verify_fn = verify_fn or _default_verify
        self._save_fn = save_fn or _default_save
        self._poll_interval = poll_interval
        self._verify_interval = verify_interval
        self._timeout_seconds = timeout_seconds
        self._sleep_fn = sleep_fn
        self._clock = clock
        self._status: Dict[str, Any] = {"status": "idle", "message": ""}
        self._task: Optional[asyncio.Task] = None
        self._browser = None

    # ------------------------------------------------------------ 对外接口

    async def start_login(self) -> Dict[str, Any]:
        if self._task and self._task.done():
            self._status = {"status": "idle", "message": ""}
            self._task = None
            self._browser = None
        if self._status.get("status") == "waiting":
            if self._task and not self._task.done():
                return {
                    "status": "waiting",
                    "message": "登录流程已在进行中，请在弹出的浏览器窗口中登录短剧创作者中心",
                }
            self._status = {"status": "idle", "message": ""}

        self._status = {"status": "waiting", "message": "正在启动浏览器..."}
        self._task = asyncio.create_task(self._login_task())
        return {
            "status": "waiting",
            "message": "请在弹出的浏览器窗口中登录短剧创作者中心（手机号验证码或密码）",
        }

    def get_status(self) -> Dict[str, Any]:
        return dict(self._status)

    async def cancel(self) -> Dict[str, Any]:
        self._status = {"status": "cancelled", "message": "登录流程已取消"}
        logger.info("[HongguoLogin] 收到取消请求")
        if self._task and not self._task.done():
            # 轮询循环每 poll_interval 检查一次 cancelled 并在同步线程内关浏览器
            try:
                await asyncio.wait_for(
                    asyncio.shield(self._task), timeout=self._poll_interval + 1.5
                )
            except Exception as exc:  # noqa: BLE001 - 收尾超时再取消任务
                logger.debug("[HongguoLogin] 等待同步线程收尾超时: %s", type(exc).__name__)
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            self._task = None
        self._browser = None
        return dict(self._status)

    # ------------------------------------------------------------ 登录流程

    async def _login_task(self) -> None:
        try:
            import playwright.sync_api  # noqa: F401
        except ImportError:
            self._status = {
                "status": "error",
                "message": "Playwright 未安装，请执行: pip install playwright && playwright install chromium",
            }
            return
        try:
            await asyncio.to_thread(self._sync_login_flow)
        except asyncio.CancelledError:
            logger.info("[HongguoLogin] 登录任务被取消")
            self._status = {"status": "cancelled", "message": "登录流程已取消"}
        except Exception as exc:  # noqa: BLE001 - 状态机统一收口，不回显凭据
            error_msg = str(exc)
            logger.error("[HongguoLogin] 登录流程异常: %s", type(exc).__name__)
            if "Executable doesn't exist" in error_msg or "browserType.launch" in error_msg:
                self._status = {
                    "status": "error",
                    "message": "Chromium 浏览器未安装，请执行: playwright install chromium",
                }
            else:
                self._status = {"status": "error", "message": "登录流程异常，请重试"}

    def _sync_login_flow(self) -> None:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser, win_w, win_h = self._launch_browser(p)
            if browser is None:
                return
            self._browser = browser
            try:
                context = browser.new_context(
                    viewport={"width": win_w, "height": max(win_h - 80, 400)},
                    user_agent=PC_USER_AGENT,
                    ignore_https_errors=True,
                )
                page = context.new_page()
                self._status = {
                    "status": "waiting",
                    "message": "请在弹出的浏览器窗口中登录短剧创作者中心（手机号验证码或密码）",
                }
                try:
                    page.goto(LOGIN_URL, wait_until="commit", timeout=60000)
                except Exception as exc:  # noqa: BLE001 - 窗口未关则保留给用户继续
                    logger.warning("[HongguoLogin] 首次页面导航受限: %s", type(exc).__name__)
                    if page.is_closed():
                        self._status = {
                            "status": "error",
                            "message": "打开短剧创作者中心失败，请重试",
                        }
                        return
                self._poll_until_login(context, page)
            finally:
                try:
                    browser.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[HongguoLogin] 关闭浏览器失败: %s", type(exc).__name__)
                self._browser = None

    def _launch_browser(self, playwright: Any) -> Tuple[Optional[Any], int, int]:
        try:
            import ctypes

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            screen_w = user32.GetSystemMetrics(0)
            screen_h = user32.GetSystemMetrics(1)
        except Exception:  # noqa: BLE001 - 非 Windows/无桌面时用默认尺寸
            screen_w, screen_h = 1920, 1080
        win_w = min(int(screen_w * 0.7), 1100)
        win_h = min(int(screen_h * 0.65), 700)
        pos_x = max((screen_w - win_w) // 2, 0)
        pos_y = max((screen_h - win_h) // 2, 0)
        launch_args = [
            f"--window-size={win_w},{win_h}",
            f"--window-position={pos_x},{pos_y}",
            "--disable-quic",
            "--proxy-bypass-list=<-loopback>;localhost;127.0.0.1;[::1]",
            "--disable-blink-features=AutomationControlled",
            "--disable-features=IsolateOrigins,site-per-process",
        ]
        browser = None
        # 优先系统 Edge/Chrome（原生同步系统代理与证书库），回退自带 Chromium
        for channel in ("msedge", "chrome"):
            try:
                browser = playwright.chromium.launch(
                    channel=channel, headless=False, args=launch_args
                )
                if browser:
                    logger.info("[HongguoLogin] 已通过系统渠道 %s 启动登录窗口", channel)
                    break
            except Exception as exc:  # noqa: BLE001
                logger.debug("[HongguoLogin] 渠道 %s 启动失败: %s", channel, type(exc).__name__)
        if not browser:
            try:
                browser = playwright.chromium.launch(headless=False, args=launch_args)
            except Exception as exc:  # noqa: BLE001
                logger.info("[HongguoLogin] 默认 Chromium 启动失败: %s", type(exc).__name__)
        if not browser:
            self._status = {
                "status": "error",
                "message": "未检测到可用的浏览器，请确保系统已安装 Microsoft Edge 或 Chrome",
            }
            return None, win_w, win_h
        return browser, win_w, win_h

    def _poll_until_login(self, context: Any, page: Any) -> bool:
        """轮询 context 会话并 verify；通过才加密保存。返回是否登录成功。

        只在会话串变化且距上次校验达到 verify_interval 时才发校验请求，
        避免登录前匿名会话反复打上游。会话内容不进日志/状态。
        """
        deadline = self._clock() + self._timeout_seconds
        last_candidate = ""
        last_verify_at: Optional[float] = None
        while True:
            if self._status.get("status") == "cancelled":
                logger.info("[HongguoLogin] 登录流程已被取消")
                return False
            if self._clock() >= deadline:
                self._status = {
                    "status": "timeout",
                    "message": "登录超时，请登录短剧创作者中心后重试",
                }
                logger.warning("[HongguoLogin] 登录超时")
                return False
            try:
                if page.is_closed():
                    self._status = {
                        "status": "cancelled",
                        "message": "登录窗口已关闭，请登录短剧创作者中心后重试",
                    }
                    return False
                candidate = extract_cookie_str(context.cookies())
            except Exception as exc:  # noqa: BLE001 - 单轮异常继续轮询
                logger.warning("[HongguoLogin] 轮询检测异常: %s", type(exc).__name__)
                candidate = ""
            now = self._clock()
            if (
                candidate
                and candidate != last_candidate
                and (last_verify_at is None or now - last_verify_at >= self._verify_interval)
            ):
                last_candidate = candidate
                last_verify_at = now
                try:
                    ok, _msg, _count = self._verify_fn(candidate)
                except Exception as exc:  # noqa: BLE001 - 校验异常按未通过继续等
                    logger.warning("[HongguoLogin] 登录校验异常: %s", type(exc).__name__)
                    ok = False
                if ok:
                    self._save_fn(candidate)
                    self._status = {
                        "status": "success",
                        "message": "登录成功，已连通短剧创作者中心",
                    }
                    logger.info("[HongguoLogin] 登录成功，会话已加密保存")
                    return True
                # 校验未通过：用户可能还没登录完，继续等会话变化再验。
                # 若会话不再变化但已过 verify_interval，允许同串复验一次
                # （上游瞬时抖动场景），故清掉 last_candidate 记忆。
                last_candidate = ""
            self._sleep_fn(self._poll_interval)


# 模块级单例
hongguo_login_service = HongguoLoginService()

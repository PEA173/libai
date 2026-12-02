"""
Cookie Manager - 番茄小说平台 Cookie 管理服务

管理番茄小说平台的认证 Cookie，支持：
- Cookie 解析与持久化存储
- 自动保活（每15分钟低频请求）
- httpx 客户端工厂（自动注入 Cookie）
- Cookie 有效性验证
"""

import asyncio
import json
import os
import time
from datetime import datetime
from typing import Optional

import httpx
from loguru import logger

from app.core import paths as _paths

# 旧版相对路径落点（仅用于一次性迁移，打包版落在 resources/_internal/data 会被更新清空）
_LEGACY_COOKIE_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "data", "fanqie_cookies.json")
)


def _resolve_data_dir() -> str:
    """持久化数据目录（正式版走 LIZUI_DATA_DIR 即安装目录 data/，软件覆盖更新绝不清空）。"""
    env_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if env_dir:
        return env_dir
    return str(_paths.DATA_DIR)


def _resolve_cookie_file() -> str:
    return os.path.join(_resolve_data_dir(), "fanqie_cookies.json")


# 保留模块级常量别名以兼容既有测试与外部引用
_DATA_DIR = _resolve_data_dir()
_COOKIE_FILE = _resolve_cookie_file()

# 需要提取的关键 Cookie 字段
KEY_COOKIES = ["sessionid", "token", "passport_csrf_token", "install_id", "device_id"]

# 保活请求目标（使用主站验证 Cookie 有效性）
KEEP_ALIVE_URL = "https://fanqienovel.com/"
KEEP_ALIVE_INTERVAL = 15 * 60  # 15 分钟（秒）

# 通用请求头
_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fanqienovel.com/",
    "Accept": "application/json, text/plain, */*",
}

# 健康度分级阈值
_HEALTH_WINDOW = 30          # 滑动窗口大小（最近 N 次请求结果）
_DEGRADE_AFTER = 3           # 连续失败达到此值 → degraded（需退避）
_BLOCK_AFTER = 8             # 连续失败达到此值 → blocked（疑似失效，需重新登录）
_BACKOFF_BASE = 1.0          # 自适应退避基数（秒）
_BACKOFF_MAX = 20.0          # 退避上限（秒）


class CookieHealthTracker:
    """
    Cookie 健康度追踪器。

    通过「连续失败计数 + 滑动窗口失败率」评估 Cookie 健康度，并给出自适应退避建议。
    设计目标：平台风控限流时主动退避（做合格访客，不硬刚加深风控），
    Cookie 持续失效时给出清晰的「需重新登录」信号。

    注意：只有「网络/风控类失败」应调用 record_failure；「权限/章节锁定」类失败
    不属于 Cookie 健康问题，不应记入（由调用方区分）。
    """

    LEVEL_HEALTHY = "healthy"
    LEVEL_DEGRADED = "degraded"
    LEVEL_BLOCKED = "blocked"

    def __init__(self) -> None:
        import threading
        from collections import deque

        self._lock = threading.Lock()
        self._window: "deque[bool]" = deque(maxlen=_HEALTH_WINDOW)  # True=成功 False=失败
        self._consecutive_failures = 0

    def record_success(self) -> None:
        """记录一次成功请求，重置连续失败计数。"""
        with self._lock:
            self._window.append(True)
            self._consecutive_failures = 0

    def record_failure(self) -> None:
        """记录一次网络/风控失败，累加连续失败计数。"""
        with self._lock:
            self._window.append(False)
            self._consecutive_failures += 1

    def reset(self) -> None:
        """清空健康记录（如重新登录保存新 Cookie 后）。"""
        with self._lock:
            self._window.clear()
            self._consecutive_failures = 0

    def get_health(self) -> dict:
        """
        返回当前健康度快照。

        Returns:
            {
                "level": "healthy" | "degraded" | "blocked",
                "consecutive_failures": int,
                "recent_fail_rate": float,   # 滑动窗口失败率 0-1
                "recommended_delay": float,  # 建议退避秒数
            }
        """
        with self._lock:
            consec = self._consecutive_failures
            total = len(self._window)
            fails = sum(1 for ok in self._window if not ok)

        fail_rate = (fails / total) if total else 0.0

        if consec >= _BLOCK_AFTER:
            level = self.LEVEL_BLOCKED
        elif consec >= _DEGRADE_AFTER or fail_rate >= 0.6:
            level = self.LEVEL_DEGRADED
        else:
            level = self.LEVEL_HEALTHY

        # 自适应退避：随连续失败次数指数增长，封顶
        if consec <= 0:
            delay = 0.0
        else:
            delay = min(_BACKOFF_BASE * (2 ** (consec - 1)), _BACKOFF_MAX)

        return {
            "level": level,
            "consecutive_failures": consec,
            "recent_fail_rate": round(fail_rate, 3),
            "recommended_delay": round(delay, 2),
        }


class CookieManager:
    """番茄小说 Cookie 管理器（单例）"""

    _instance: Optional["CookieManager"] = None
    _initialized: bool = False

    def __new__(cls) -> "CookieManager":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True

        self._cookies: dict[str, str] = {}
        self._keep_alive_task: Optional[asyncio.Task] = None
        self._last_check_time: Optional[str] = None
        self._is_valid: bool = False
        self._health = CookieHealthTracker()

        # 确保持久化数据目录存在
        os.makedirs(_resolve_data_dir(), exist_ok=True)

        # 启动时尝试加载已有 Cookie（若正式版新目录为空则尝试从旧路径一次性迁移）
        self._cookies = self._read_cookie_file()
        if self._cookies:
            self._is_valid = True
            logger.info(f"[CookieManager] 已加载 {len(self._cookies)} 个 Cookie 字段 ({_resolve_cookie_file()})")
        else:
            logger.info(f"[CookieManager] 无已存储的 Cookie ({_resolve_cookie_file()})")

    def schedule_startup_validation(self) -> None:
        """
        启动后异步校验 Cookie 有效性（后台任务，不阻塞启动）。
        应在 FastAPI startup event 中调用。
        """
        if not self._cookies:
            return

        async def _bg_validate():
            # 延迟 2 秒，等待网络栈就绪
            await asyncio.sleep(2)
            try:
                result = await self.deep_validate()
                if result["valid"]:
                    logger.info("[CookieManager] 启动校验通过: Cookie 有效")
                else:
                    logger.warning("[CookieManager] 启动校验失败: Cookie 已失效")
            except Exception as e:
                logger.warning(f"[CookieManager] 启动校验异常: {e}")

        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(_bg_validate())
            else:
                loop.run_until_complete(_bg_validate())
        except RuntimeError:
            pass  # 无事件循环时跳过（如单元测试环境）

    # ------------------------------------------------------------------
    # 公开方法
    # ------------------------------------------------------------------

    def save_cookies(self, cookie_string: str) -> None:
        """
        解析原始 Cookie 字符串并持久化保存。

        参数:
            cookie_string: 浏览器控制台 copy(document.cookie) 得到的原始字符串，
                           格式如 "key1=value1; key2=value2; ..."
        """
        if not cookie_string or not cookie_string.strip():
            logger.warning("[CookieManager] 收到空的 Cookie 字符串，跳过保存")
            return

        parsed = self._parse_cookie_string(cookie_string)
        if not parsed:
            logger.warning("[CookieManager] 未能从字符串中解析出任何 Cookie")
            return

        self._cookies = parsed
        self._is_valid = True
        self._write_cookie_file(parsed)
        # 新 Cookie 以干净健康度开始
        self._health.reset()

        # 报告关键 Cookie 的提取情况
        found = [k for k in KEY_COOKIES if k in parsed]
        missing = [k for k in KEY_COOKIES if k not in parsed]
        logger.info(f"[CookieManager] Cookie 已保存，共 {len(parsed)} 个字段")
        if found:
            logger.info(f"[CookieManager] 关键 Cookie 已提取: {found}")
        if missing:
            logger.warning(f"[CookieManager] 缺少关键 Cookie: {missing}")

    def load_cookies(self) -> dict[str, str]:
        """加载已存储的 Cookie，返回字典。"""
        if not self._cookies:
            self._cookies = self._read_cookie_file()
        return dict(self._cookies)

    def get_client(self) -> httpx.AsyncClient:
        """
        获取注入了已存储 Cookie 的 httpx.AsyncClient 实例。

        调用方负责关闭客户端（推荐使用 async with）。
        """
        cookies = self.load_cookies()
        client = httpx.AsyncClient(
            headers=_DEFAULT_HEADERS,
            cookies=cookies,
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=30, keepalive_expiry=60.0),
        )
        logger.debug("[CookieManager] 已创建注入 Cookie 的 httpx 客户端")
        return client

    async def deep_validate(self) -> dict:
        """
        双重因果校验管线：
        阶段1: Cookie 特权探活（请求真实章节 API，检测风控拦截）
        阶段2: 字形哈希 100% 零误差校验（解析字体，碰撞本地字典）

        Returns:
            {
                "valid": bool,
                "report": {
                    "session_valid": bool,
                    "session_message": str,
                    "no_captcha": bool,
                    "font_engine_ready": bool,
                    "font_match_rate": float,  # 0-100
                    "font_total_glyphs": int,
                    "font_matched_glyphs": int,
                    "self_healed": int,  # number of glyphs auto-fixed via OCR
                }
            }
        """
        from app.services.fanqie_login import PC_USER_AGENT
        from app.services.glyph_hash_engine import get_glyph_hash_engine

        report = {
            "session_valid": False,
            "session_message": "",
            "no_captcha": True,
            "font_engine_ready": False,
            "font_match_rate": 0.0,
            "font_total_glyphs": 0,
            "font_matched_glyphs": 0,
            "self_healed": 0,
        }

        if not self._cookies:
            report["session_message"] = "无已存储的 Cookie，请先保存 Cookie"
            self._is_valid = False
            self._last_check_time = datetime.now().isoformat()
            return {"valid": False, "report": report}

        # ------------------------------------------------------------------
        # 阶段1: Cookie 特权探活
        # ------------------------------------------------------------------
        TEST_CHAPTER_URL = (
            "https://fanqienovel.com/api/reader/full"
            "?itemId=3564508064984498213"
        )
        headers = {
            "User-Agent": PC_USER_AGENT,
            "Referer": "https://fanqienovel.com/",
            "Accept": "application/json, text/plain, */*",
        }

        chapter_data = None
        try:
            async with httpx.AsyncClient(
                headers=headers,
                cookies=self._cookies,
                timeout=httpx.Timeout(30.0, connect=10.0),
                follow_redirects=False,
            ) as client:
                resp = await client.get(TEST_CHAPTER_URL)

                # 检测重定向（302 通常意味着被风控拦截到验证页）
                if resp.status_code in (301, 302, 303, 307, 308):
                    report["session_message"] = (
                        f"请求被重定向 (HTTP {resp.status_code})，疑似风控拦截"
                    )
                    report["no_captcha"] = False
                    self._is_valid = False
                    self._last_check_time = datetime.now().isoformat()
                    return {"valid": False, "report": report}

                if resp.status_code == 403:
                    report["session_message"] = "HTTP 403 Forbidden，Cookie 已失效或被封禁"
                    self._is_valid = False
                    self._last_check_time = datetime.now().isoformat()
                    return {"valid": False, "report": report}

                if resp.status_code != 200:
                    report["session_message"] = (
                        f"章节 API 返回异常状态码: {resp.status_code}"
                    )
                    self._is_valid = False
                    self._last_check_time = datetime.now().isoformat()
                    return {"valid": False, "report": report}

                # 解析 JSON 响应
                try:
                    chapter_data = resp.json()
                except Exception:
                    chapter_data = None

                # 检测风控/验证码关键词
                resp_text = resp.text[:2000].lower()
                captcha_indicators = ["captcha", "verify", "验证码", "risk_control", "sec_sdk"]
                if any(indicator in resp_text for indicator in captcha_indicators):
                    report["no_captcha"] = False
                    report["session_message"] = "响应中检测到风控/验证码拦截标识"
                    self._is_valid = False
                    self._last_check_time = datetime.now().isoformat()
                    return {"valid": False, "report": report}

                # 检查响应内容有效性
                if chapter_data and isinstance(chapter_data, dict):
                    content = chapter_data.get("data", {}).get("content", "")
                    if not content and isinstance(chapter_data.get("data"), dict):
                        # 有些接口返回格式不同，尝试其他字段
                        content = chapter_data.get("data", {}).get("novel_content", "")
                    if content:
                        report["session_valid"] = True
                        report["session_message"] = "章节 API 请求成功，内容有效"
                    else:
                        # 响应 200 但无内容，可能 Cookie 权限不足
                        report["session_valid"] = True
                        report["session_message"] = (
                            "章节 API 返回 200 但内容为空（可能需要有效会员 Cookie）"
                        )
                else:
                    # 非 JSON 或格式异常，回退到主站检测
                    report["session_valid"] = True
                    report["session_message"] = "章节 API 返回 200（非标准 JSON，已回退验证）"

        except httpx.TimeoutException:
            # 测试章节不可用时回退到主站探活
            logger.warning("[CookieManager] 章节 API 超时，回退到主站探活")
            try:
                async with httpx.AsyncClient(
                    headers=headers,
                    cookies=self._cookies,
                    timeout=httpx.Timeout(15.0, connect=8.0),
                    follow_redirects=True,
                ) as client:
                    fallback_resp = await client.get(KEEP_ALIVE_URL)
                    if fallback_resp.status_code == 200:
                        report["session_valid"] = True
                        report["session_message"] = "章节 API 不可达，主站探活通过"
                    else:
                        report["session_message"] = (
                            f"主站探活失败，状态码: {fallback_resp.status_code}"
                        )
                        self._is_valid = False
                        self._last_check_time = datetime.now().isoformat()
                        return {"valid": False, "report": report}
            except Exception as fallback_err:
                report["session_message"] = f"网络请求失败: {fallback_err}"
                self._is_valid = False
                self._last_check_time = datetime.now().isoformat()
                return {"valid": False, "report": report}

        except httpx.HTTPError as e:
            # 网络层错误，回退到主站探活
            logger.warning(f"[CookieManager] 章节 API 网络错误: {e}，回退到主站探活")
            try:
                async with httpx.AsyncClient(
                    headers=headers,
                    cookies=self._cookies,
                    timeout=httpx.Timeout(15.0, connect=8.0),
                    follow_redirects=True,
                ) as client:
                    fallback_resp = await client.get(KEEP_ALIVE_URL)
                    if fallback_resp.status_code == 200:
                        report["session_valid"] = True
                        report["session_message"] = f"章节 API 网络异常({e})，主站探活通过"
                    else:
                        report["session_message"] = (
                            f"主站探活失败，状态码: {fallback_resp.status_code}"
                        )
                        self._is_valid = False
                        self._last_check_time = datetime.now().isoformat()
                        return {"valid": False, "report": report}
            except Exception as fallback_err:
                report["session_message"] = f"网络请求失败: {fallback_err}"
                self._is_valid = False
                self._last_check_time = datetime.now().isoformat()
                return {"valid": False, "report": report}

        except Exception as e:
            report["session_message"] = f"阶段1未知错误: {e}"
            self._is_valid = False
            self._last_check_time = datetime.now().isoformat()
            return {"valid": False, "report": report}

        # 阶段1 未通过
        if not report["session_valid"]:
            self._is_valid = False
            self._last_check_time = datetime.now().isoformat()
            return {"valid": False, "report": report}

        logger.info("[CookieManager] 阶段1通过: Cookie 会话有效")

        # ------------------------------------------------------------------
        # 阶段2: 字形哈希零误差校验
        # ------------------------------------------------------------------
        font_url = None
        font_base64 = None

        # 尝试从章节响应中提取字体信息
        if chapter_data and isinstance(chapter_data, dict):
            data_block = chapter_data.get("data", {})
            if isinstance(data_block, dict):
                font_url = data_block.get("font_url") or data_block.get("fontUrl")
                font_base64 = data_block.get("font_base64") or data_block.get("fontBase64")

        if not font_url and not font_base64:
            # 无字体数据，标记为未测试但整体有效
            report["font_engine_ready"] = False
            report["font_match_rate"] = -1.0  # -1 表示未测试
            report["session_message"] += "；响应中无字体数据，字形校验跳过"
            self._is_valid = True
            self._last_check_time = datetime.now().isoformat()
            logger.info("[CookieManager] 阶段2跳过: 响应中无字体数据")
            return {"valid": True, "report": report}

        # 有字体数据，执行字形校验
        try:
            engine = get_glyph_hash_engine()

            # 获取字体二进制数据
            font_data = await engine._get_font_data(
                font_url=font_url, font_base64=font_base64
            )
            if font_data is None:
                report["font_engine_ready"] = False
                report["session_message"] += "；字体数据获取失败"
                # 字体获取失败不影响 Cookie 有效性判定
                self._is_valid = True
                self._last_check_time = datetime.now().isoformat()
                return {"valid": True, "report": report}

            # 解析字体，统计 PUA 字形总数
            from io import BytesIO
            try:
                from fontTools.ttLib import TTFont
                font_obj = TTFont(BytesIO(font_data))
                cmap = font_obj.getBestCmap()
                total_pua = 0
                if cmap:
                    for codepoint in cmap:
                        if 0xE000 <= codepoint <= 0xF8FF:
                            total_pua += 1
                font_obj.close()
            except Exception:
                total_pua = 0

            report["font_total_glyphs"] = total_pua

            # 构建映射（内部会走哈希字典 + OCR 回退）
            ocr_before = engine._ocr_fallback_count
            mapping = engine._build_mapping_from_font(font_data)
            ocr_after = engine._ocr_fallback_count
            self_healed = ocr_after - ocr_before

            matched = len(mapping)
            report["font_matched_glyphs"] = matched
            report["self_healed"] = self_healed
            report["font_engine_ready"] = True

            if total_pua > 0:
                report["font_match_rate"] = round((matched / total_pua) * 100, 2)
            else:
                report["font_match_rate"] = 100.0 if matched > 0 else 0.0

            logger.info(
                f"[CookieManager] 阶段2完成: "
                f"{matched}/{total_pua} 字形已映射 "
                f"(匹配率 {report['font_match_rate']}%, "
                f"OCR自愈 {self_healed} 个)"
            )

        except Exception as e:
            logger.error(f"[CookieManager] 阶段2字形校验异常: {e}")
            report["font_engine_ready"] = False
            report["session_message"] += f"；字形校验异常: {e}"
            # 字形校验异常不影响 Cookie 有效性
            self._is_valid = True
            self._last_check_time = datetime.now().isoformat()
            return {"valid": True, "report": report}

        # 最终判定
        self._is_valid = True
        self._last_check_time = datetime.now().isoformat()
        return {"valid": True, "report": report}

    async def validate_cookies(self) -> bool:
        """
        验证当前 Cookie 是否仍然有效（简化接口）。

        内部调用 deep_validate() 并仅返回布尔结果。
        """
        result = await self.deep_validate()
        return result["valid"]

    def start_keep_alive(self) -> None:
        """启动 Cookie 保活后台任务（每 15 分钟一次低频请求）。"""
        if self._keep_alive_task is not None and not self._keep_alive_task.done():
            logger.info("[CookieManager] 保活任务已在运行中，跳过重复启动")
            return

        self._keep_alive_task = asyncio.create_task(self._keep_alive_loop())
        logger.info(
            f"[CookieManager] 保活任务已启动（间隔 {KEEP_ALIVE_INTERVAL // 60} 分钟）"
        )

    def stop_keep_alive(self) -> None:
        """停止 Cookie 保活后台任务。"""
        if self._keep_alive_task is None:
            logger.info("[CookieManager] 无运行中的保活任务")
            return

        if not self._keep_alive_task.done():
            self._keep_alive_task.cancel()
            logger.info("[CookieManager] 保活任务已取消")
        self._keep_alive_task = None

    def record_success(self) -> None:
        """记录一次成功请求（健康度恢复）。"""
        self._health.record_success()

    def record_failure(self) -> None:
        """记录一次网络/风控失败（健康度下降）。权限/锁定类失败不应调用此方法。"""
        self._health.record_failure()

    def get_health(self) -> dict:
        """返回当前 Cookie 健康度快照（level/consecutive_failures/recent_fail_rate/recommended_delay）。"""
        return self._health.get_health()

    def get_status(self) -> dict:
        """
        返回当前 Cookie 状态摘要。

        返回:
            {
                "has_cookies": bool,
                "is_valid": bool,
                "last_check_time": str | None,
                "cookie_count": int,
                "key_cookies_found": list[str],
                "key_cookies_missing": list[str],
                "keep_alive_running": bool,
                "health": dict,  # 健康度快照
            }
        """
        cookies = self.load_cookies()
        return {
            "has_cookies": bool(cookies),
            "is_valid": self._is_valid,
            "last_check_time": self._last_check_time,
            "cookie_count": len(cookies),
            "key_cookies_found": [k for k in KEY_COOKIES if k in cookies],
            "key_cookies_missing": [k for k in KEY_COOKIES if k not in cookies],
            "keep_alive_running": (
                self._keep_alive_task is not None and not self._keep_alive_task.done()
            ),
            "health": self._health.get_health(),
        }

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_cookie_string(cookie_string: str) -> dict[str, str]:
        """
        将原始 Cookie 字符串解析为字典。

        支持格式: "key1=value1; key2=value2; key3=value3"
        """
        cookies: dict[str, str] = {}
        for pair in cookie_string.split(";"):
            pair = pair.strip()
            if not pair or "=" not in pair:
                continue
            key, _, value = pair.partition("=")
            key = key.strip()
            value = value.strip()
            if key:
                cookies[key] = value
        return cookies

    def _read_cookie_file(self) -> dict[str, str]:
        """从持久化 JSON 文件读取 Cookie；若目标不存在且旧路径存在则自动迁移。"""
        cookie_file = _resolve_cookie_file()
        source_file = cookie_file
        migrated = False
        if not os.path.exists(cookie_file):
            if (
                os.path.abspath(_LEGACY_COOKIE_FILE) != os.path.abspath(cookie_file)
                and os.path.exists(_LEGACY_COOKIE_FILE)
            ):
                source_file = _LEGACY_COOKIE_FILE
                migrated = True
            else:
                return {}
        try:
            with open(source_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cookies = {str(k): str(v) for k, v in data.items() if k and v}
                if migrated and cookies:
                    self._write_cookie_file(cookies)
                    logger.info(f"[CookieManager] 已从旧目录迁移 {len(cookies)} 个 Cookie 至 {cookie_file}")
                return cookies
            logger.warning("[CookieManager] Cookie 文件格式异常，已忽略")
            return {}
        except (json.JSONDecodeError, OSError) as e:
            logger.error(f"[CookieManager] 读取 Cookie 文件失败: {e}")
            return {}

    def _write_cookie_file(self, cookies: dict[str, str]) -> None:
        """原子写入 Cookie JSON（写临时文件后替换，防软件更新或异常退出截断损坏）。"""
        cookie_file = _resolve_cookie_file()
        tmp_file = f"{cookie_file}.tmp"
        try:
            os.makedirs(os.path.dirname(cookie_file), exist_ok=True)
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_file, cookie_file)
            logger.debug(f"[CookieManager] Cookie 已原子写入 {cookie_file}")
        except OSError as e:
            logger.error(f"[CookieManager] 写入 Cookie 文件失败: {e}")
            try:
                if os.path.exists(tmp_file):
                    os.remove(tmp_file)
            except OSError as clean_err:
                logger.debug(f"[CookieManager] 清理临时 Cookie 文件失败: {clean_err}")

    async def _keep_alive_loop(self) -> None:
        """保活循环：每 15 分钟发送一次低频请求以维持会话。"""
        logger.info("[CookieManager] 保活循环开始运行")
        try:
            while True:
                await asyncio.sleep(KEEP_ALIVE_INTERVAL)
                await self._do_keep_alive_request()
        except asyncio.CancelledError:
            logger.info("[CookieManager] 保活循环已被取消")
        except Exception as e:
            logger.error(f"[CookieManager] 保活循环异常退出: {e}")

    async def _do_keep_alive_request(self) -> None:
        """执行一次保活请求，并捕获 Set-Cookie 更新存储。"""
        try:
            async with self.get_client() as client:
                resp = await client.get(KEEP_ALIVE_URL)

                if resp.status_code == 200:
                    logger.debug("[CookieManager] 保活请求成功")
                    self._is_valid = True
                else:
                    logger.warning(
                        f"[CookieManager] 保活请求返回非 200: {resp.status_code}"
                    )
                    self._is_valid = False

                # 捕获 Set-Cookie 头，更新本地 Cookie
                self._update_from_response_cookies(resp)

        except httpx.HTTPError as e:
            logger.warning(f"[CookieManager] 保活请求网络异常: {e}")
        except Exception as e:
            logger.error(f"[CookieManager] 保活请求未知错误: {e}")

        self._last_check_time = datetime.now().isoformat()

    def _update_from_response_cookies(self, resp: httpx.Response) -> None:
        """从响应的 Set-Cookie 头中提取并更新 Cookie。"""
        updated = False
        # httpx 会将 Set-Cookie 解析到 resp.cookies 中
        if resp.cookies:
            for key, value in resp.cookies.items():
                if key and value and self._cookies.get(key) != value:
                    self._cookies[key] = value
                    updated = True
                    logger.debug(f"[CookieManager] Cookie 已更新: {key}")

        if updated:
            self._write_cookie_file(self._cookies)
            logger.info("[CookieManager] 保活响应中的新 Cookie 已同步保存")


# 模块级单例访问
cookie_manager = CookieManager()

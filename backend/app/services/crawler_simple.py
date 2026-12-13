"""
小说平台爬虫服务 - Playwright 真实浏览器拦截 + HTTP 降级双通道
主通道: Playwright 无头浏览器拦截，绕过 a_bogus 加密和反爬
降级通道: HTTP 请求 + __INITIAL_STATE__ SSR 解析
"""

import asyncio
import json
import os
import random
import re
import ssl
import time
from typing import List, Dict, Optional
from dataclasses import dataclass
from datetime import datetime
from app.models.ranking import _parse_human_readable_number, split_sub_category_and_last_chapter

import httpx
from loguru import logger
from contextlib import asynccontextmanager
import glob

# 启动提速：Windows 上 httpx 每个默认新建的 client 都会加载一次证书库
# （load_verify_locations 实测约 400ms/次），本模块 5 个爬虫 + 多处临时
# client 累计 45 次 ≈ 18s（cProfile 实测），是 import 阶段最大瓶颈。
# H1 各 client 共享一个 SSLContext（与 httpx 默认一致用 certifi 证书库），
# 证书只加载一次；verify_mode/check_hostname 默认值与 httpx 相同。
# 注意：不能给 http2=True 的 _SHARED_API_CLIENT 共享——httpcore 每次连接前
# 会按 client 的 http2 设置改写 context 的 ALPN，h1/h2 共用会在 TLS 握手
# 窗口内互相覆盖 ALPN，h1 client 可能被误协商成 h2 导致协议错误。
import certifi
_SHARED_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


# V22.6: 小型 UA 池随机选择，避免固定 UA 指纹被识别
_UA_POOL = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
]


def _pick_ua() -> str:
    """V22.6: 随机选择一个 UA（打破固定指纹）。"""
    return random.choice(_UA_POOL)


def _resolve_chromium_executable() -> Optional[str]:
    """
    V22.5 / D-24: 解析可用的 Chromium 可执行文件路径。
    优先检查显式环境变量指定的 Chromium 路径，随后扫描 Playwright 本地缓存及 Chromium 安装路径。
    注意：Electron 可执行文件不同于标准无头 Chromium（其主进程协议不支持纯 CDP createBrowserContext），
    故独立无头爬虫优先取标准 chrome.exe。
    """
    env_exe = os.environ.get("LZH_BROWSER_EXECUTABLE") or os.environ.get("CHROME_PATH")
    if env_exe and os.path.isfile(env_exe) and not env_exe.lower().endswith("electron.exe"):
        return env_exe

    try:
        from playwright._impl._driver import compute_driver_executable
        _browsers = os.path.join(os.path.expanduser("~"), "AppData", "Local", "ms-playwright")
        if not os.path.isdir(_browsers):
            _browsers = os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")
        if os.path.isdir(_browsers):
            cands = sorted(
                glob.glob(os.path.join(_browsers, "chromium-*", "chrome-win64", "chrome.exe")),
                reverse=True,
            )
            if cands and os.path.exists(cands[0]):
                return cands[0]
    except Exception as _suppressed_err:
        logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
    return None


_CHROMIUM_EXECUTABLE = _resolve_chromium_executable()


@asynccontextmanager
async def _managed_browser(headless: bool = True, timeout_ms: int = 60000, platform: Optional[str] = None):
    """
    不足 B / 不足 3 闭环升级：委托给 BrowserSandboxPool 单例沙箱池
    - 代理隧道模式支持，支持 LZH_CRAWLER_PROXY 环境变量，保护用户本地 IP
    - 主动安全防刷熔断器，遇 WAF / 滑块验证码立刻切流至离线高保真快照
    - 内置 Semaphore(1) 并发限流与随机抖动延时，杜绝机械封号
    - 60 秒空闲自动休眠释放 300MB+ 系统内存
    """
    from app.services.browser_sandbox_pool import browser_sandbox_pool
    async with browser_sandbox_pool.acquire_context(timeout_ms=timeout_ms, platform=platform) as (browser, context):
        yield browser, context


# ============================================================
# Playwright 真实浏览器拦截抓取（主通道）
# ============================================================

def _json_from_response(resp) -> dict:
    """把榜单接口响应解成 dict：显式按 UTF-8，gzip/deflate 兜底。

    T-202 为什么要单独一个函数（实测 2026-10-29）：
    1) 控制台里书名/作者是乱码，但**字节不是乱码**——乱的是 GBK 控制台 + PUA 混淆字体，
       落库要的是 UTF-8 真字节，所以这里显式 utf-8 解码，绝不让 httpx 按 header 缺失
       时的 latin-1 兜底去猜（猜错就是整批书名变问号，且不可逆）；
    2) 站点偶尔回 gzip 而 header 里没有 content-encoding，httpx 就不会自动解压，
       现象是 json() 抛 JSONDecodeError → 整类被判"没数据"。这里按魔数(\x1f\x8b)再解一次。
    """
    raw = resp.content or b""
    encoding = (resp.encoding or "").lower()
    if encoding not in ("utf-8", "utf-8-sig"):
        resp.encoding = "utf-8"

    candidates = []
    # a) 原始字节（httpx 已按 content-encoding 解压过的话这里就是明文）
    candidates.append(raw)
    # b) 没被自动解压的 gzip
    if raw[:2] == b"\x1f\x8b":
        try:
            import gzip as _gzip
            candidates.append(_gzip.decompress(raw))
        except OSError as exc:
            logger.warning(f"[榜单接口] gzip 解压失败: {exc}")

    last_error = None
    for body in candidates:
        for enc in ("utf-8", "utf-8-sig"):
            try:
                return json.loads(body.decode(enc))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                last_error = exc
    raise ValueError(f"榜单接口响应无法解析为 JSON: {last_error}")


async def async_scrape_fanqie_ranking(
    rank_type: str = "阅读榜",
    gender: str = "male",
    category: str = "玄幻脑洞",
    timeout_ms: int = 30000,
    shared_context=None,
    limit: int = 30,
) -> Optional[Dict]:
    """
    使用 Playwright 无头浏览器拦截番茄小说榜单数据。

    工作原理:
    1. 启动无头 Chromium，配置真实的 UA 和视口
    2. 注册网络响应监听器 (page.on("response", ...))，截获包含 rank/score_list 的 JSON
    3. 同时通过 page.evaluate() 直接读取 window.__INITIAL_STATE__
    4. 双通道取数据: XHR 拦截优先, SSR 解析兜底
    5. 一旦拿到数据，立即关闭浏览器并返回 Python Dict

    V22.1: 支持 shared_context 参数，批量同步时复用浏览器上下文，避免重复创建

    T-202: limit 只为「指纹探测」服务——探测只要头部 5 本，不必为比对指纹拉 30 本。
    仅 API 直连通道认这个参数；Playwright 兜底通道仍按页面 30 本取（页面不接受该参数），
    调用方按返回条数自己判断够不够。

    返回:
        成功 → {"book_list": [...], "source": "playwright_xhr" 或 "playwright_ssr"}
        失败 → None
    """
    # v9.8 浏览器由 _managed_browser Context Manager 管理

    # 参数映射 (与 FanqieCrawler 保持一致)
    GENDER_MAP = {"male": "1", "female": "0"}
    RANK_MOLD_MAP = {"新书榜": "1", "阅读榜": "2"}
    CATEGORY_MAP_MALE = {
        "西方奇幻": 1141, "东方仙侠": 1140, "科幻末世": 8,
        "都市日常": 261, "都市修真": 124, "都市高武": 1014,
        "历史古代": 273, "战神赘婿": 27, "都市种田": 263,
        "传统玄幻": 258, "历史脑洞": 272, "悬疑脑洞": 539,
        "都市脑洞": 262, "玄幻脑洞": 257, "悬疑灵异": 751,
        "抗战谍战": 504, "游戏体育": 746, "动漫衍生": 718,
        "男频衍生": 1016,
    }
    CATEGORY_MAP_FEMALE = {
        "古风世情": 1139, "科幻末世": 8, "游戏体育": 746,
        "女频衍生": 1015, "玄幻言情": 248, "种田": 23,
        "年代": 79, "现言脑洞": 267, "宫斗宅斗": 246,
        "悬疑脑洞": 539, "古言脑洞": 253, "快穿": 24,
        "青春甜宠": 749, "星光璀璨": 745, "女频悬疑": 747,
        "职场婚恋": 750, "豪门总裁": 748, "民国言情": 1017,
    }

    gender_code = GENDER_MAP.get(gender, "1")
    rank_mold = RANK_MOLD_MAP.get(rank_type, "2")
    cat_map = CATEGORY_MAP_MALE if gender == "male" else CATEGORY_MAP_FEMALE
    category_id = cat_map.get(category, 257)

    url = f"https://fanqienovel.com/rank/{gender_code}_{rank_mold}_{category_id}?limit=30"




    # ===== V26.8: 榜单 API 直连通道（用户要求全量同步 ≤30 秒）=====
    # /api/rank/category/list 校验规则 = a_bogus 签名 或 Cookie（二选一，实证 2026-09-19：
    #   页面内无签名 fetch+Cookie → 30 本成功；httpx 无签名无 Cookie → 骨架页）。
    # 后端有完整 Cookie（cookie_manager）→ httpx+Cookie 直连，每分类 3 请求 <1 秒。
    # 失败 → 落入下方 Playwright 兜底。
    # V22.9（2026-10-02 提速）：全量同步有 148 个任务 × 3 次请求 = 444 次 HTTP，
    #   原先每次都新建 AsyncClient（重复 TCP+TLS 握手）并重新读 Cookie 文件——
    #   改为共享连接池 + Cookie 缓存（TTL 300s），省掉握手与文件 IO 开销。
    try:
        import httpx as _httpx

        _api_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://fanqienovel.com/",
            "Accept": "application/json, text/plain, */*",
        }
        _cookies: dict = _load_api_cookies_cached()

        _t0 = asyncio.get_event_loop().time()
        _converted: list = []
        _client = _get_shared_api_client(_api_headers, _cookies)
        if True:
            # V23.0（2026-10-02 提速）：实测 API 支持 limit=30 —— 原本
            # offset 0/10/20 三次请求（各 10 本）合并成**一次**请求。
            # 全量同步的请求数 444 → 148（降 67%）：请求更少 = 限流风险更低，
            # 同时总耗时大幅下降（不靠提高并发，靠减少请求）。
            # 拿不满 30 本时回退三次分页，保证数据与旧逻辑一致。
            # T-202: limit=5 的探测只发一次请求；limit=30 走「一次拿满 + 三条 10 本」的老计划
            _plans = ((0, 30), (0, 10), (10, 10), (20, 10)) if limit >= 30 else ((0, max(int(limit or 1), 1)),)
            for _plan in _plans:
                _off, _limit = _plan
                if _limit == 10 and len(_converted) >= 30:
                    break
                _api_url = (
                    f"https://fanqienovel.com/api/rank/category/list"
                    f"?app_id=2503&rank_list_type=3&offset={_off}&limit={_limit}"
                    f"&category_id={category_id}&rank_version=&gender={gender_code}&rankMold={rank_mold}"
                )
                _r = await _client.get(_api_url)
                if _r.status_code != 200:
                    if _limit == 30:
                        continue  # limit=30 被拒 → 回退老的分页方式
                    break
                _bl = ((_json_from_response(_r).get("data") or {}).get("book_list")) or []
                for _it in _bl:
                    # V22.10：原始 item **整体透传** + 归一化别名。
                    # 原来的白名单只留 8 个键，把 read_count / currentPos /
                    # rankPosDiff / lastChapterTitle 全丢了，下游按这些键读 →
                    # heat 恒 0、排名差恒 0、连载状态恒"已完结"
                    # （2026-10-02 探针实证：接口确实回了 read_count="1637496"，
                    #  而同名的 readCount 恒为 "0"，两者不是同一个量）。
                    _converted.append(
                        {
                            **_it,
                            "bookId": str(_it.get("bookId", "")),
                            "bookName": str(_it.get("bookName", "")),
                            "author": str(_it.get("author", "")),
                            "thumbUri": _it.get("thumbUri", ""),
                            "description": _it.get("abstract", "") or "",
                            "category": _it.get("category", category),
                            "wordNumber": _it.get("wordNumber", ""),
                            "creationStatus": _it.get("creationStatus", ""),
                            # snake_case 别名：下游两条同步通道都按 read_count 取热度
                            "read_count": _it.get("read_count", "") or _it.get("readCount", ""),
                            "creation_status": _it.get("creationStatus", ""),
                            "rank_pos_diff": _it.get("rankPosDiff", 0),
                            "current_pos": _it.get("currentPos", 0),
                        }
                    )
                if len(_bl) >= _limit:
                    break  # 一次拿满，无需分页
                if _limit == 10 and len(_bl) < 10:
                    break

        _elapsed = asyncio.get_event_loop().time() - _t0
        if _converted:
            _seen: set = set()
            _unique = []
            for _b in _converted:
                if _b["bookId"] not in _seen:
                    _seen.add(_b["bookId"])
                    _unique.append(_b)
            logger.info(
                f"[API 直连通道] {category}（{gender}/{rank_type}）→ {len(_unique)} 本（{_elapsed:.2f}s）"
            )
            return {"book_list": _unique, "source": "api_direct"}
        logger.warning("[API 直连通道] 无数据，降级 Playwright")
    except Exception as _api_err:
        logger.warning(f"[API 直连通道] 异常（降级 Playwright）: {_api_err}")

    logger.info(f"[Playwright] 启动无头浏览器抓取: {url}")

    intercepted_data: Dict = {"book_list": None, "source": None}
    intercepted_responses: list = []

    async def handle_response(response):
        """网络响应监听器 — 截获包含榜单数据的 JSON"""
        try:
            ct = response.headers.get("content-type", "")
            if "json" not in ct:
                return
            resp_url = response.url
            # 拦截包含 rank、book_list、score_list 等关键词的 API
            keywords = ["rank", "book_list", "score_list", "ranking", "category"]
            if any(kw in resp_url.lower() for kw in keywords):
                try:
                    body = await response.json()
                    # 检查是否有 book_list 结构
                    if isinstance(body, dict):
                        # 可能的结构: {data: {book_list: [...]}} 或 {rank: {book_list: [...]}}
                        book_list = None
                        if "data" in body and isinstance(body["data"], dict):
                            book_list = body["data"].get("book_list")
                        if not book_list and "rank" in body and isinstance(body["rank"], dict):
                            book_list = body["rank"].get("book_list")
                        if not book_list and "book_list" in body:
                            book_list = body["book_list"]
                        if book_list and isinstance(book_list, list) and len(book_list) > 0:
                            # ===== 累积模式：多次 XHR 响应合并，确保抓取完整 30 本 =====
                            if intercepted_data["book_list"] is None:
                                intercepted_data["book_list"] = []
                            # 按 bookId 去重合并
                            existing_ids = {b.get("bookId") for b in intercepted_data["book_list"]}
                            new_books = [b for b in book_list if b.get("bookId") not in existing_ids]
                            intercepted_data["book_list"].extend(new_books)
                            intercepted_data["source"] = "playwright_xhr"
                            logger.info(f"[Playwright] XHR 拦截成功! 本次 +{len(new_books)} 本，累计 {len(intercepted_data['book_list'])} 本 ({resp_url[:80]})")
                except Exception as _suppressed_err:
                    logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
        except Exception as _suppressed_err:
            logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

    # ===== V22.1: 核心抓取逻辑（提取为内联函数，支持共享上下文） =====
    async def _do_scrape(page):
        """在给定 page 上执行抓取逻辑"""
        page.on("response", handle_response)

        # 导航到排行榜页面
        # V22.7 提速: domcontentloaded 比 networkidle 早数秒返回，
        # 榜单 XHR 数据由下方有界轮询捕获（networkidle 会空等全部静态资源 ≈8s）
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

        def _captured_count() -> int:
            return len(intercepted_data["book_list"] or [])

        # ===== V22.7 提速: 有界轮询 + 停滞滚动触发懒加载（替换原固定 sleep 循环） =====
        # 榜单分 3 批到达：XHR offset=0/10（各 10 本，滚动触发）+ SSR __INITIAL_STATE__
        # （页面前十名兜底）。每 0.3s 检查一次，数据 1.2s 无增长即滚动触发下一批；
        # 滚动 2 次仍无增长 → 立即收尾交给下方 SSR/HTML 兜底（实测第 3 批 XHR 不会到来，
        # 继续滚动纯属空等）。抓够 30 本或超时同样立即收尾。
        # 原实现 networkidle + 固定 sleep（1.0s + 5×0.6s + 1.0s）→ 单页 ≈18s，
        # 现实现数据一到即返回，静默期不再空等。
        _poll_deadline = time.monotonic() + 16.0
        _last_count = _captured_count()
        _stall_started = time.monotonic()
        _fruitless_scrolls = 0
        while _captured_count() < 30 and time.monotonic() < _poll_deadline:
            await asyncio.sleep(0.3)
            _cnt = _captured_count()
            if _cnt != _last_count:
                _last_count = _cnt
                _stall_started = time.monotonic()
                _fruitless_scrolls = 0
            elif time.monotonic() - _stall_started >= 1.2:
                # 已拿到 ≥20 本（XHR offset=0/10 两批）时滚动 2 次仍无增长
                # → 立即收尾交给下方 SSR 兜底（实测第 3 批 XHR 不会到来）；
                # 不足 20 本则继续等/滚动（第 2 批 XHR 可能晚到数秒，不能提前放弃）
                if _cnt >= 20 and _fruitless_scrolls >= 2:
                    break
                _fruitless_scrolls += 1
                logger.info(f"[Playwright] 滚动触发懒加载（当前 {_cnt} 本）...")
                try:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                except Exception as _suppressed_err:
                    logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
                _stall_started = time.monotonic()

        # ===== SSR 补充: 始终尝试从 __INITIAL_STATE__ 获取完整数据，与 XHR 合并 =====
        xhr_count = len(intercepted_data["book_list"]) if intercepted_data["book_list"] else 0
        if xhr_count < 30:
            logger.info(f"[Playwright] XHR 仅获取 {xhr_count} 本，尝试 SSR 补充完整数据...")
            try:
                initial_state = await page.evaluate("() => window.__INITIAL_STATE__")
                if initial_state and isinstance(initial_state, dict):
                    ssr_book_list = initial_state.get("rank", {}).get("book_list", [])
                    if not ssr_book_list:
                        for k in ('readRankList', 'newRankList', 'score_list', 'top_list'):
                            alt_list = initial_state.get("rank", {}).get(k, [])
                            if alt_list and isinstance(alt_list, list):
                                ssr_book_list = alt_list
                                break
                    if ssr_book_list:
                        if not intercepted_data["book_list"]:
                            intercepted_data["book_list"] = []
                            intercepted_data["source"] = "playwright_ssr"
                        existing_ids = {b.get("bookId") for b in intercepted_data["book_list"]}
                        new_books = [b for b in ssr_book_list if b.get("bookId") not in existing_ids]
                        if new_books:
                            intercepted_data["book_list"].extend(new_books)
                            logger.info(f"[Playwright] SSR 补充 +{len(new_books)} 本（前十名），累计 {len(intercepted_data['book_list'])} 本")
                        else:
                            logger.info(f"[Playwright] SSR 无新增数据（XHR 已覆盖全部）")
            except Exception as e:
                logger.warning(f"[Playwright] SSR 解析失败: {e}")

        # ===== 最终兜底: 从页面 HTML 提取 __INITIAL_STATE__ =====
        if not intercepted_data["book_list"] or len(intercepted_data["book_list"]) < 10:
            logger.info(f"[Playwright] 当前仅 {len(intercepted_data['book_list'] or [])} 本，尝试 HTML 正则提取...")
            try:
                html = await page.content()
                start_marker = '__INITIAL_STATE__='
                start_idx = html.find(start_marker)
                if start_idx != -1:
                    json_start = start_idx + len(start_marker)
                    while json_start < len(html) and html[json_start] in ' \t\n\r':
                        json_start += 1
                    if json_start < len(html) and html[json_start] == '{':
                        depth = 0
                        in_string = False
                        escape_next = False
                        json_end = json_start
                        for i in range(json_start, len(html)):
                            char = html[i]
                            if escape_next:
                                escape_next = False
                                continue
                            if char == '\\' and in_string:
                                escape_next = True
                                continue
                            if char == '"' and not escape_next:
                                in_string = not in_string
                                continue
                            if in_string:
                                continue
                            if char == '{':
                                depth += 1
                            elif char == '}':
                                depth -= 1
                                if depth == 0:
                                    json_end = i + 1
                                    break
                        html_json = html[json_start:json_end]
                        import re as _re
                        html_json = _re.sub(r'(?<=:)\s*undefined(?=[,\}\]])', ' null', html_json)
                        data = json.loads(html_json)
                        book_list = data.get('rank', {}).get('book_list', [])
                        if book_list:
                            if not intercepted_data["book_list"]:
                                intercepted_data["book_list"] = []
                                intercepted_data["source"] = "playwright_html"
                            existing_ids = {b.get("bookId") for b in intercepted_data["book_list"]}
                            new_books = [b for b in book_list if b.get("bookId") not in existing_ids]
                            if new_books:
                                intercepted_data["book_list"].extend(new_books)
                                logger.info(f"[Playwright] HTML 正则补充 +{len(new_books)} 本，累计 {len(intercepted_data['book_list'])} 本")
            except Exception as e:
                logger.warning(f"[Playwright] HTML 正则提取失败: {e}")

    # ===== V22.1: 支持共享上下文（批量同步时复用浏览器） =====
    if shared_context is not None:
        # 共享上下文模式：复用浏览器上下文，仅创建新页面
        try:
            page = await shared_context.new_page()
            await _do_scrape(page)
            await page.close()
        except Exception as e:
            logger.error(f"[Playwright] 共享上下文抓取异常: {e}")
            try:
                await page.close()
            except Exception as _suppressed_err:
                logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
            return None
    else:
        # 独立浏览器模式：创建新浏览器（原有逻辑）
        try:
            async with _managed_browser() as (browser, context):
                page = await context.new_page()
                await _do_scrape(page)
        except Exception as e:
            logger.error(f"[Playwright] 浏览器抓取异常: {e}")
            return None

    if intercepted_data["book_list"]:
        logger.info(f"[Playwright] ✅ 抓取成功 ({intercepted_data['source']}), 共 {len(intercepted_data['book_list'])} 本书")
        return intercepted_data
    else:
        logger.warning("[Playwright] ❌ 所有通道均未获取到数据")
        return None


# ----------------------------------------------------------------------
# T-106：源头的"诚实值"约定
#   平台给了原值就透传原值；没给就写 None（未知）。
#   **禁止**用名次、倍数、除法、100 上限凑一个"看起来合理"的数。
#   落库时由 RankingBook 的数值解析器把 None 归一成 0（列是 INTEGER DEFAULT 0），
#   api/ranking.py 对外也按 0 发，界面据此显示"平台未提供"。
# ----------------------------------------------------------------------
UNKNOWN_STATUS = "未知"


def _status_from_raw(raw) -> str:
    """平台连载状态原值 → 本项目状态词。

    番茄 creationStatus："1"=连载中 / "0"=已完结（2026-10-02 探针实测）。
    原值缺失或认不出来 → UNKNOWN_STATUS。

    以前两处这么写：`"连载中" if raw == "1" else "已完结"` —— 缺值会被判成
    "已完结"（默认值臆断）；更早还有按榜单位次编状态（idx>10 即完本）。
    """
    value = str(raw).strip() if raw is not None else ""
    if value == "1":
        return "连载中"
    if value == "0":
        return "已完结"
    return UNKNOWN_STATUS


def _rating_from_raw(raw) -> Optional[float]:
    """平台给的评分原值 → float；没给或解析不了 → None。

    原来四处写的是「固定基础分 + (20 - 榜单位次) × 步长」这一类：评分完全由
    名次决定，名次越靠前分越高——那不是评分，是排名的另一种写法。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        logger.warning(f"评分字段无法解析，按未知处理（不再按名次换算）: {raw!r}")
        return None



@dataclass
class BookInfo:
    """书籍信息数据类（T-106：平台没给的数一律 None，不许凑）"""
    id: str
    rank: int
    name: str
    author: str
    category: str
    sub_category: Optional[str]
    words: int
    # T-106：状态只有三种诚实取值 —— "连载中"/"已完结"/UNKNOWN_STATUS。
    # 平台没给就是 UNKNOWN_STATUS，不许按名次猜、也不许默认"已完结"。
    status: str
    platform: str
    # T-106：None = 平台没给这个数（未知）。别拿名次/倍数/除法填。
    heat: Optional[int]
    heat_trend: Optional[str]
    # T-104：平台榜单响应里**没有**"周点击"这个键（T-100 已用键名清单证明），
    # 所以宁可写 None（未知），也不许拿在读/热度顶替，更不许乘个系数编出来。
    # 口径与 api/ranking.py 的 weeklyClicks=None 一致；落库时由 RankingBook 的
    # 数值解析器归一成 0（列是 INTEGER DEFAULT 0）。
    weekly_clicks: Optional[int]
    collection_count: Optional[int]
    rating: Optional[float]
    tags: List[str]
    description: Optional[str]
    cover_url: Optional[str]
    # V22.10: 接口回的榜单涨跌幅度（rankPosDiff）。heat_trend 只有方向，
    # 幅度以前在这一步被丢掉，于是界面永远显示 rankChange=0。
    rank_pos_diff: int = 0
    # T-104：最后章节有它自己的字段，不许再塞进 sub_category（字段名叫"子分类"）。
    # 注意：ranking_books 的 base schema 没有 last_chapter_title 列（只在
    # v1/ranking_search.py 的增量 ALTER 里出现过），本任务不动库结构，所以它只活在
    # 内存里、落库时被丢弃——这些行会失去"最后章节"，但不会再冒充满子分类。
    last_chapter_title: Optional[str] = None


class NovelCrawler:
    """小说平台爬虫基类"""
    
    def __init__(self):
        self.client = httpx.AsyncClient(
            verify=_SHARED_SSL_CONTEXT,
            timeout=30.0,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            }
        )
    
    async def fetch_page(self, url: str) -> Optional[str]:
        """异步抓取页面 HTML"""
        try:
            response = await self.client.get(url)
            response.raise_for_status()
            return response.text
        except Exception as e:
            logger.error(f"抓取失败 {url}: {e}")
            return None

    async def search_by_query(self, query: str, search_type: str = "mixed") -> list[dict]:
        """双轨检索接口：搜索书名或作者名

        子类应实现该方法，返回统一格式的书籍卡片列表。
        search_type: "mixed"(混合) / "book"(书名) / "author"(作者)
        返回: [{title, author, platform_book_id, status, word_count, current_rank, category, cover_url, synopsis}]
        """
        raise NotImplementedError



# 起点 / 晋江 / 飞卢 / 七猫：反爬没攻破，没有真采集实现，产品面不提供这四家的榜单。
# 要上线就照 FanqieCrawler 的路子写真请求 + 真解析，不要再塞一份写死的「模拟」书单。
class FanqieCrawler(NovelCrawler):
    """番茄小说爬虫 - 真实爬取版"""

    PLATFORM = "fanqie"
    BASE_URL = "https://fanqienovel.com"

    # 分类ID映射
    CATEGORY_MAP = {
        "male": {
            "西方奇幻": 1141, "东方仙侠": 1140, "科幻末世": 8,
            "都市日常": 261, "都市修真": 124, "都市高武": 1014,
            "历史古代": 273, "战神赘婿": 27, "都市种田": 263,
            "传统玄幻": 258, "历史脑洞": 272, "悬疑脑洞": 539,
            "都市脑洞": 262, "玄幻脑洞": 257, "悬疑灵异": 751,
            "抗战谍战": 504, "游戏体育": 746, "动漫衍生": 718,
            "男频衍生": 1016,
        },
        "female": {
            "古风世情": 1139, "科幻末世": 8, "游戏体育": 746,
            "女频衍生": 1015, "玄幻言情": 248, "种田": 23,
            "年代": 79, "现言脑洞": 267, "宫斗宅斗": 246,
            "悬疑脑洞": 539, "古言脑洞": 253, "快穿": 24,
            "青春甜宠": 749, "星光璀璨": 745, "女频悬疑": 747,
            "职场婚恋": 750, "豪门总裁": 748, "民国言情": 1017,
        },
    }

    # 榜单类型映射
    RANK_MOLD_MAP = {
        "新书榜": "1",
        "阅读榜": "2",
    }

    # 性别映射
    GENDER_MAP = {
        "male": "1",
        "female": "0",
    }

    def __init__(self):
        super().__init__()
        # ===== Cookie 注入：番茄请求需要登录态才能获取正确数据 =====
        try:
            from app.services.cookie_manager import CookieManager
            self._cookie_manager = CookieManager()
        except Exception:
            self._cookie_manager = None

        # ===== 启动时加载映射表（不再清除旧缓存） =====
        self._static_mapping = self._load_pua_mapping()  # 静态映射（fallback）
        self._pua_mapping = dict(self._static_mapping)     # 当前使用的映射表
        # 启动时加载缓存的动态映射
        dynamic_mapping = self._load_dynamic_mapping()
        if dynamic_mapping:
            # 动态映射（实时构建）优先于静态映射（可能过时）
            self._pua_mapping = {**self._static_mapping, **dynamic_mapping}
            # V26.8: 锁定映射最高优先——用户确认的正确字符永不被自动学习/字体重建冲掉
            locked = self._load_locked_mapping()
            if locked:
                self._pua_mapping.update(locked)
                self._locked_mapping = locked
                logger.info(f"锁定映射表已应用（最高优先），共 {len(locked)} 个人工确认字符")
            logger.info(f"合并静态+动态映射表，共 {len(self._pua_mapping)} 个映射（动态优先）")

        # 字体变更检测标记（避免重复触发重建）
        self._font_change_detected = False
        self._last_font_check_time = 0
        # V22.4: 动态表 vs 当前字体解析的差异键（供详情页采样裁决）
        self._mapping_suspects = set()
        self._last_adjudicate_time = 0
        # V22.5: Playwright 明文锚点采集节流（成本高，默认 30 分钟一次）
        self._last_plaintext_harvest_ts = 0.0

    def _get_fanqie_cookies(self) -> Optional[Dict[str, str]]:
        """获取番茄登录 cookie"""
        if not self._cookie_manager:
            return None
        try:
            return self._cookie_manager.load_cookies()
        except Exception:
            return None

    def _get_fanqie_headers(self, extra: Optional[Dict] = None) -> Dict[str, str]:
        """获取番茄请求头（含 cookie）"""
        headers = {
            # V22.6: 随机 UA，避免固定指纹
            'User-Agent': _pick_ua(),
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-User': '?1',
        }
        cookies = self._get_fanqie_cookies()
        if cookies:
            cookie_str = '; '.join(f'{k}={v}' for k, v in cookies.items())
            headers['Cookie'] = cookie_str
            logger.debug(f"注入番茄 cookie: {len(cookies)} 个字段")
        else:
            logger.warning("未获取到番茄 cookie，将使用未登录态请求（可能被限流）")
        if extra:
            headers.update(extra)
        return headers

    # ------------------------------------------------------------------
    # V22.6: 风控感知反馈 + 退避（接线 CookieHealthTracker）
    # ------------------------------------------------------------------
    def _risk_feedback(self, status_code: int, body_ok: bool = True) -> None:
        """
        V22.6: 把一次请求结果反馈给 CookieManager 健康度追踪器。

        风控特征（429 限流、403 拒绝、302 验证页重定向、200 空 body）记失败，
        其余记成功。健康度连续失败达到阈值后，_risk_backoff 会执行退避休眠。
        """
        if not self._cookie_manager:
            return
        try:
            _risk = (
                status_code in (429, 403, 407)
                or status_code in (301, 302, 303, 307, 308)
                or not body_ok
            )
            if _risk:
                self._cookie_manager.record_failure()
            else:
                self._cookie_manager.record_success()
        except Exception as _suppressed_err:
            logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

    async def _risk_backoff(self) -> None:
        """
        V22.6: 请求前检查 Cookie 健康度，degraded/blocked 时按建议延迟休眠。

        只做减法：健康时零开销，连续失败时主动降速（指数退避，上限 20s），
        让平台的风控窗口自行消散，而不是硬刚加深风控。
        """
        if not self._cookie_manager:
            return
        try:
            _h = self._cookie_manager.get_health()
            _d = _h.get("recommended_delay", 0) or 0
            if _d >= 1.0:
                logger.warning(
                    f"[风控退避] Cookie 健康度 {_h.get('level')}, "
                    f"连续失败 {_h.get('consecutive_failures')} 次, 休眠 {_d:.1f}s"
                )
                await asyncio.sleep(min(_d, 20.0))
        except Exception as _suppressed_err:
            logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

    def _load_pua_mapping(self) -> Dict[str, str]:
        """加载 PUA 字体映射表（静态 + 动态合并）"""
        mapping = {}

        # 1. 尝试加载静态映射表（pua_mapping_cache.json）
        try:
            pua_path = os.path.normpath(
                os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_cache.json')
            )
            with open(pua_path, 'r', encoding='utf-8') as f:
                static = json.load(f)
            mapping.update(static)
            logger.info(f"PUA 静态映射表加载成功，共 {len(static)} 个字符映射")
        except Exception as _suppressed_err:
            logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

        # 2. 尝试加载动态映射表（pua_mapping_dynamic.json）并合并
        # 同时检查两个可能的位置：项目根目录和 backend 目录
        try:
            dyn_paths = [
                os.path.normpath(
                    os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
                ),
                os.path.normpath(
                    os.path.join(os.path.dirname(__file__), '..', '..', 'pua_mapping_dynamic.json')
                ),
            ]
            dynamic = {}
            for dyn_path in dyn_paths:
                if os.path.exists(dyn_path):
                    with open(dyn_path, 'r', encoding='utf-8') as f:
                        loaded = json.load(f)
                    dynamic.update(loaded)
                    logger.info(f"PUA 动态映射表加载成功（{dyn_path}），共 {len(loaded)} 个字符映射")
                    break
            if dynamic:
                mapping.update(dynamic)
                logger.info(f"PUA 映射表合并完成（静态+动态），共 {len(mapping)} 个字符映射")
            else:
                logger.warning("PUA 动态映射表未找到（检查了所有候选路径）")
        except Exception as e:
            logger.warning(f"加载动态映射表失败: {e}")

        if not mapping:
            logger.warning("PUA 映射表为空（静态+动态均未找到），将使用原始文本")
        return mapping

    def _save_dynamic_mapping(self, mapping: dict):
        """将动态映射表缓存到文件（V26.8: 自动学习不覆盖用户锁定项）"""
        # 锁定表：用户确认过的正确映射，自动学习永不覆盖（防「改对了又被冲掉」）
        locked = self._load_locked_mapping()
        if locked:
            conflicts = {k: v for k, v in mapping.items() if k in locked and locked[k] != v}
            if conflicts:
                logger.info(
                    f"[PUA] 锁定保护：{len(conflicts)} 个映射与锁定表冲突，已保留锁定值不覆盖"
                )
            mapping = {**mapping, **locked}

        # 保存到与静态映射相同的目录（项目根目录）
        cache_path = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
        )
        try:
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(mapping, f, ensure_ascii=False, indent=2)
            logger.info(f"动态映射表已保存到 {cache_path}")
        except Exception as e:
            logger.warning(f"保存动态映射表失败: {e}")

    def _load_locked_mapping(self) -> Dict[str, str]:
        """加载用户锁定映射表（pua_mapping_locked.json）——最高优先级，永不被自动学习覆盖。

        用户确认的正确字符写入此文件（前端「字符映射锁定」或人工编辑），
        自动学习的错误映射不会再冲掉人工修正（历史痛点根治）。
        """
        for p in [
            os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_locked.json')),
            os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..', 'pua_mapping_locked.json')),
        ]:
            try:
                if os.path.exists(p):
                    with open(p, 'r', encoding='utf-8') as f:
                        locked = json.load(f)
                    if isinstance(locked, dict) and locked:
                        return locked
            except Exception as _suppressed_err:
                logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
        return {}

    def _load_dynamic_mapping(self) -> dict:
        """从缓存文件加载动态映射表（兼容正式版 LIZUI_DATA_DIR 与 PyInstaller bundled_data）"""
        import sys
        cache_paths = []
        env_data_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
        if env_data_dir:
            cache_paths.append(os.path.join(env_data_dir, "pua_mapping_dynamic.json"))
        cache_paths.extend([
            os.path.normpath(
                os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
            ),
            os.path.normpath(
                os.path.join(os.path.dirname(__file__), '..', '..', 'pua_mapping_dynamic.json')
            ),
        ])
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cache_paths.append(os.path.join(meipass, "bundled_data", "pua_mapping_dynamic.json"))
        for cache_path in cache_paths:
            try:
                if os.path.exists(cache_path):
                    with open(cache_path, 'r', encoding='utf-8') as f:
                        mapping = json.load(f)
                    logger.info(f"已加载动态映射表（{cache_path}），共 {len(mapping)} 个映射")
                    return mapping
            except Exception as e:
                logger.warning(f"加载动态映射表失败（{cache_path}）: {e}")
        return {}

    def _clear_polluted_dynamic_cache(self):
        """验证动态映射缓存的有效性（不再删除，仅校验）"""
        cache_path = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
        )
        try:
            if os.path.exists(cache_path):
                with open(cache_path, 'r', encoding='utf-8') as f:
                    mapping = json.load(f)
                if not isinstance(mapping, dict) or len(mapping) == 0:
                    logger.warning(f"[自愈] 动态映射缓存为空或格式异常，将忽略: {cache_path}")
                    os.remove(cache_path)
                else:
                    logger.info(f"[自愈] 动态映射缓存校验通过: {cache_path}，共 {len(mapping)} 个映射")
        except (json.JSONDecodeError, Exception) as e:
            logger.warning(f"[自愈] 动态映射缓存读取失败: {e}，将忽略")
            try:
                os.remove(cache_path)
            except Exception as _suppressed_err:
                logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

    async def _build_dynamic_mapping(self, book_list: list) -> dict:
        """通过对比加密文本和明文API，动态生成PUA映射表"""
        mapping = {}
        # ===== 使用注入 cookie 的请求头（登录态可避免限流，获取完整 SSR HTML）=====
        headers = self._get_fanqie_headers({
            'Sec-Fetch-Site': 'none',  # 直接访问详情页
            'Referer': 'https://fanqienovel.com/',
        })

        # 处理全部书籍以最大化映射覆盖率（旧版只处理前15本，导致大量PUA字符未映射）
        # V11.4: 从 30 本提升到 50 本，进一步覆盖罕见 PUA 字符
        books_to_process = book_list[:50]
        PUA_START, PUA_END = 0xE000, 0xF8FF

        for book in books_to_process:
            book_id = book.get('bookId', '')
            encrypted_name = book.get('bookName', '')
            encrypted_author = book.get('author', '')
            encrypted_abstract = book.get('abstract', '')

            if not book_id or not encrypted_name:
                continue

            # 跳过没有 PUA 字符的书籍（不需要映射）
            has_pua = any(PUA_START <= ord(c) <= PUA_END for c in encrypted_name + encrypted_author + encrypted_abstract)
            if not has_pua:
                continue

            try:
                # 请求书籍详情页获取明文
                async with httpx.AsyncClient(verify=_SHARED_SSL_CONTEXT) as client:
                    resp = await client.get(
                        f'https://fanqienovel.com/page/{book_id}',
                        headers=headers,
                        follow_redirects=True,
                        timeout=10
                    )

                if resp.status_code != 200:
                    continue

                html = resp.text

                # ===== 从 ld+json 提取明文书名、作者和简介 =====
                plain_name = ''
                plain_author = ''
                plain_description = ''

                ld_matches = re.findall(
                    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
                    html, re.DOTALL
                )
                for ld_raw in ld_matches:
                    try:
                        ld_data = json.loads(ld_raw)
                        # 书名：尝试 name, headline, title 多种字段
                        if not plain_name:
                            raw_name = ld_data.get('name', '') or ld_data.get('headline', '') or ld_data.get('title', '')
                            if raw_name:
                                # 清理后缀：完整版在线免费阅读_...小说_番茄小说官网
                                plain_name = re.split(r'完整版|在线免费阅读|_番茄', raw_name)[0].strip()
                        # 作者
                        if not plain_author:
                            authors = ld_data.get('author', [])
                            if authors and isinstance(authors, list):
                                if isinstance(authors[0], dict):
                                    plain_author = authors[0].get('name', '')
                                elif isinstance(authors[0], str):
                                    plain_author = authors[0]
                        # 简介
                        if not plain_description:
                            desc = ld_data.get('description', '')
                            if desc:
                                # 清理前缀：番茄小说提供...完整版在线免费阅读，精彩小说尽在番茄小说网。
                                plain_description = re.sub(r'^番茄小说提供.*?在线免费阅读[，,]\s*精彩小说尽在番茄小说网。\s*', '', desc)
                    except Exception as _suppressed_err:
                        logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

                # 降级：从 title/og:title 提取书名
                if not plain_name:
                    title_match = re.search(r'<title>([^<]+)</title>', html)
                    if title_match:
                        title_text = title_match.group(1)
                        plain_name = re.split(r'完整版|在线免费阅读', title_text)[0].strip()

                # 降级：从 og:description 提取简介
                if not plain_description:
                    og_desc = re.search(r'<meta[^>]*property="og:description"[^>]*content="([^"]*)"', html)
                    if og_desc:
                        plain_description = og_desc.group(1)

                # 逐字符对比建立映射
                if plain_name:
                    self._compare_and_map(encrypted_name, plain_name, mapping, self._font_change_detected)
                if encrypted_author and plain_author:
                    self._compare_and_map(encrypted_author, plain_author, mapping, self._font_change_detected)
                # 简介文本更长，包含更多 PUA 字符，是映射的重要来源
                if encrypted_abstract and plain_description:
                    self._compare_and_map(encrypted_abstract, plain_description, mapping, self._font_change_detected)

                # 请求间隔（随机化延迟，降低反爬检测概率）
                import random
                await asyncio.sleep(random.uniform(0.8, 2.0))

            except Exception as e:
                logger.warning(f"获取书籍 {book_id} 明文失败: {e}")
                continue

        # V18.8/V21.0: 过滤掉可疑的 ASCII 字母映射（中文文本中不应出现拉丁字母映射）
        # V21.0: 白名单码点豁免——VERIFIED_PUA_MAP 中的 ASCII 映射经详情页明文比对确认，
        # 在网文语境下合法（配对分隔x/X、等级F/A/B、幸运e），不得删除。
        # V22.5: 裁决键（ADJUDICATED_PUA_MAP）同样豁免——E408 'o'、E45A 'S'、
        # E496 's'、E3E8 'D' 等经详情页明文证实，删除后会被哈希字典错值顶替。
        suspicious_keys = [
            k for k, v in mapping.items()
            if len(v) == 1 and v.isascii() and v.isalpha()
            and k not in FanqieCrawler.VERIFIED_PUA_MAP
            and k not in FanqieCrawler.ADJUDICATED_PUA_MAP
        ]
        for k in suspicious_keys:
            del mapping[k]
        if suspicious_keys:
            logger.info(f"[PUA映射] 过滤 {len(suspicious_keys)} 个可疑 ASCII 字母映射")

        logger.info(f"[PUA映射] 动态映射构建完成: {len(mapping)} 个映射，来自 {len(books_to_process)} 本书")
        return mapping

    def _compare_and_map(self, encrypted: str, plain: str, mapping: dict, force_override: bool = False):
        """对比加密文本和明文，建立PUA映射（V19.0 多锚点对齐）

        支持两种对齐模式：
        1. 严格对齐：len(encrypted) == len(plain)，逐字符对应
        2. 多锚点对齐：用所有非PUA字符段作为锚点，在plain中按序定位，
           然后在锚点之间映射PUA字符（比单锚点扩展更鲁棒）
        """
        if not encrypted or not plain:
            return

        PUA_START = 0xE000
        PUA_END = 0xF8FF

        pua_count = sum(1 for c in encrypted if PUA_START <= ord(c) <= PUA_END)
        if pua_count == 0:
            return

        # 模式1: 严格对齐（长度相同 → 1:1 对应）
        if len(encrypted) == len(plain):
            self._compare_strict(encrypted, plain, mapping, PUA_START, PUA_END, force_override)
            return

        # 模式2: 多锚点对齐
        # 提取 encrypted 中所有非PUA字符段（作为锚点）
        segments = []  # [(enc_start_pos, segment_text), ...]
        seg_start = None
        seg_chars = []
        for i, c in enumerate(encrypted):
            if PUA_START <= ord(c) <= PUA_END:
                if seg_chars:
                    segments.append((seg_start, ''.join(seg_chars)))
                    seg_chars = []
                    seg_start = None
            else:
                if seg_start is None:
                    seg_start = i
                seg_chars.append(c)
        if seg_chars:
            segments.append((seg_start, ''.join(seg_chars)))

        # 优先使用 >=2 字符的锚点段（更可靠），不足时降级到单字符
        long_segs = [(p, t) for p, t in segments if len(t) >= 2]
        use_segs = long_segs if long_segs else [(p, t) for p, t in segments if len(t) >= 1]
        if not use_segs:
            return

        # 在 plain 中按序查找每个锚点（不重叠）
        anchors = []  # [(enc_pos, plain_pos, seg_len), ...]
        search_from = 0
        for enc_pos, seg_text in use_segs:
            pos = plain.find(seg_text, search_from)
            if pos != -1:
                anchors.append((enc_pos, pos, len(seg_text)))
                search_from = pos + len(seg_text)

        if not anchors:
            return

        # 在相邻锚点之间映射 PUA 字符
        def _map_between(enc_slice: str, plain_slice: str):
            """将 enc_slice 中的 PUA 字符映射到 plain_slice 中对应的字符"""
            if not enc_slice or not plain_slice:
                return
            # 统计 enc_slice 中 PUA 和非 PUA 字符
            pua_in_slice = [c for c in enc_slice if PUA_START <= ord(c) <= PUA_END]
            if not pua_in_slice:
                return
            # 非PUA字符在 plain_slice 中应能匹配，PUA字符填充剩余位置
            # 使用双指针：遍历 enc_slice，非PUA字符匹配 plain_slice 中的相同字符，PUA字符取 plain_slice 中当前位置
            pi = 0
            for c in enc_slice:
                if pi >= len(plain_slice):
                    break
                if PUA_START <= ord(c) <= PUA_END:
                    # V22.3: 字体轮换时允许覆盖旧汉字映射
                    if force_override and existing_char and existing_char != new_char:
                        mapping[c] = new_char
                        continue
                    # 安全保护：不覆盖已有的中文字符映射
                    new_char = plain_slice[pi]
                    existing_char = mapping.get(c)
                    if existing_char and len(existing_char) == 1 and '\u4e00' <= existing_char <= '\u9fff':
                        if existing_char != new_char:
                            logger.debug(
                                f"[PUA多锚点] 保留已有映射 U+{ord(c):04X} "
                                f"-> '{existing_char}'（对比法建议 '{new_char}'）"
                            )
                    else:
                        mapping[c] = new_char
                    pi += 1
                else:
                    # 非PUA字符：尝试在 plain_slice 中找到匹配
                    if plain_slice[pi] == c:
                        pi += 1
                    else:
                        # 向前搜索匹配位置（最多跳3个字符）
                        found = False
                        for skip in range(1, min(4, len(plain_slice) - pi + 1)):
                            if pi + skip < len(plain_slice) and plain_slice[pi + skip] == c:
                                pi += skip + 1
                                found = True
                                break
                        if not found:
                            pi += 1  # 跳过不匹配的字符

        # 处理第一个锚点之前的区域
        first_enc, first_plain, _ = anchors[0]
        if first_enc > 0 and first_plain > 0:
            _map_between(encrypted[:first_enc], plain[:first_plain])

        # 处理相邻锚点之间的区域
        for idx in range(len(anchors) - 1):
            a_enc, a_plain, a_len = anchors[idx]
            b_enc, b_plain, _ = anchors[idx + 1]
            enc_between = encrypted[a_enc + a_len: b_enc]
            plain_between = plain[a_plain + a_len: b_plain]
            _map_between(enc_between, plain_between)

        # 处理最后一个锚点之后的区域
        last_enc, last_plain, last_len = anchors[-1]
        enc_after = encrypted[last_enc + last_len:]
        plain_after = plain[last_plain + last_len:]
        if enc_after and plain_after:
            _map_between(enc_after, plain_after)

    def _compare_strict(self, encrypted: str, plain: str, mapping: dict, pua_start: int, pua_end: int, force_override: bool = False):
        """严格对齐模式：逐字符对比（长度相同）
        V19.0: 移除跳跃逻辑，避免对齐偏移导致错误映射。
        非PUA字符不匹配时停止映射（宁可少映射，不可错映射）。
        """
        enc_idx = 0
        plain_idx = 0
        mismatch_count = 0

        while enc_idx < len(encrypted) and plain_idx < len(plain):
            enc_char = encrypted[enc_idx]

            if pua_start <= ord(enc_char) <= pua_end:
                # PUA 字符 → 映射到对应明文字符
                new_char = plain[plain_idx]
                existing_char = mapping.get(enc_char)
                # V22.3: 字体轮换（force_override）时旧映射作废，允许覆盖
                if force_override and existing_char and existing_char != new_char:
                    mapping[enc_char] = new_char
                    enc_idx += 1
                    plain_idx += 1
                    continue
                # 安全保护：不覆盖已有的中文字符映射（防止对比法对齐偏移导致错误覆盖）
                if existing_char and len(existing_char) == 1 and '\u4e00' <= existing_char <= '\u9fff':
                    # 已有中文字符映射，不覆盖
                    if existing_char != new_char:
                        logger.debug(
                            f"[PUA严格对齐] 保留已有映射 U+{ord(enc_char):04X} "
                            f"-> '{existing_char}'（对比法建议 '{new_char}'，可能是对齐偏移）"
                        )
                else:
                    mapping[enc_char] = new_char
                enc_idx += 1
                plain_idx += 1
            elif enc_char == plain[plain_idx]:
                # 非PUA字符匹配 → 继续
                enc_idx += 1
                plain_idx += 1
                mismatch_count = 0  # 重置不匹配计数
            else:
                # 非PUA字符不匹配 → 对齐可能已偏移
                mismatch_count += 1
                if mismatch_count >= 2:
                    # 连续2次不匹配，对齐已失效，停止映射
                    logger.debug(f"[PUA严格对齐] 连续不匹配，停止映射 (enc_idx={enc_idx})")
                    break
                # 单次不匹配：尝试跳过（可能是全角/半角差异等）
                enc_idx += 1
                plain_idx += 1

    @staticmethod
    def _sanitize_decrypted_text(text: str) -> str:
        """
        清洗 PUA 解密后的文本，纠正字体反爬导致的常见字符映射错误。
        在 _decrypt_text 之后调用，作为数据清洗的最后一道防线。
        """
        if not text:
            return text

        # 字对纠偏字典：错误片段 → 正确片段
        # V23.1: 扩展清洗字典——覆盖"文字和笔画拼接"导致的形近字误判
        # 已移除 "己的→自己的"（会误伤 "知己的" 等合法用法）
        _CORRECTIONS = {
            "属干": "属于",
            "干他": "于他",
            "干她": "于她",
            "干此": "于此",
            "干是": "于是",
            "干这": "于这",
            "干那": "于那",
            "战十": "战士",
            "战十级": "战士级",
            "战十的": "战士的",
            # 番茄字体反爬已知误映射：E535“老”与 E4C4“者”在部分页面串码
            "神通老": "神通者",
            "身具骨老": "身具骨者",
        }
        for wrong, correct in _CORRECTIONS.items():
            if wrong in text:
                text = text.replace(wrong, correct)
        # V23.1: 二次清洗——单字形近纠错（士/十、N/O 等笔画拼接混淆）
        _SINGLE_CHAR_FIXES = [
            ("战十", "战士"),
        ]
        for wrong, correct in _SINGLE_CHAR_FIXES:
            if wrong in text:
                text = text.replace(wrong, correct)
        return text

    def _decrypt_text(self, text: str) -> str:
        """
        使用合并后的映射表（静态 + 动态）解密文本（v9.6 安全加固 + V18.8 上下文验证）

        核心防护:
        1. 映射表完整性校验：动态映射 < 100 条时强制重载静态表
        2. 双重过滤：仅解密处于 PUA 区间字符 (\uE000-\uF8FF)
        3. 不污染任何正常 CJK / ASCII 字符
        4. 后置清洗：纠正字体反爬导致的常见字符映射错误
        5. V18.8: 上下文验证 — 如果 PUA 字符两侧都是 CJK 字符，
           但映射值是纯 ASCII（如拉丁字母），则跳过该映射（保留原字符）
        """
        if not text:
            return text or ""

        # ===== 映射表完整性校验 =====
        if not self._pua_mapping or len(self._pua_mapping) < 100:
            # 映射表异常（太小或为空），强制重载静态安全表
            logger.warning(f"[PUA防护] 映射表异常 (size={len(self._pua_mapping) if self._pua_mapping else 0}), 强制重载静态表")
            self._pua_mapping = dict(self._static_mapping)

        # ===== 双重过滤：仅解密 PUA 区间字符 (\uE000-\uF8FF) =====
        PUA_START = 0xE000
        PUA_END = 0xF8FF
        result = []
        unmapped_count = 0
        for i, char in enumerate(text):
            cp = ord(char)
            if PUA_START <= cp <= PUA_END:
                mapped = self._pua_mapping.get(char)
                if mapped is None or mapped == char:
                    # V11.4: PUA 字符不在映射表中 → 尝试静态硬编码表降级
                    from app.services.novel_downloader import decode_pua_char
                    fallback = decode_pua_char(cp)
                    if fallback != char:
                        mapped = fallback
                    else:
                        # 仍无法映射 → 替换为可见占位符，避免无声丢失
                        unmapped_count += 1
                        mapped = '□'
                    result.append(mapped)
                else:
                    # V18.8: 上下文验证 — 防止拉丁字母映射污染中文文本
                    if self._is_suspicious_mapping(text, i, mapped):
                        # 映射值可疑（ASCII 字母在中文上下文中），保留原字符
                        result.append(char)
                    else:
                        result.append(mapped)
            else:
                # 非 PUA 字符（正常 CJK / ASCII / 标点）：原样输出
                result.append(char)
        decoded = "".join(result)

        if unmapped_count > 0:
            logger.debug(
                f"[PUA解密] {unmapped_count} 个字符无法映射，已替换为占位符□"
            )

        # ===== 后置清洗：纠正字体反爬导致的常见字符映射错误 =====
        return self._sanitize_decrypted_text(decoded)

    async def ensure_mapping_fresh(self, max_age_seconds: int = 300) -> Dict:
        """
        V22.3: 同步前统一字体变更检测 + 映射重建（手动/自动同步的必经入口）。

        番茄小说不定时轮换 PUA 混淆字体。本方法在每次同步（手动 sync/now、
        定时 sync_ranking_job、后台 sync/trigger）前调用，保证解密使用最新映射：

        流程:
          1. 拉取一个排行榜页，提取当前字体 URL 与指纹
          2. 与 backend/data/font_fingerprint.json 缓存对比
          3. 字体变更 → 下载新字体 → 字形哈希+OCR 重建映射
             （force_override=True 允许覆盖旧汉字映射，这是修复的关键）
          4. 更新内存 _pua_mapping + 持久化动态映射 + 刷新存量 ranking_books

        节流: max_age_seconds 秒内不重复检测（一次同步 74 个分类只检测一次）。

        返回:
            {"changed": bool, "rebuilt": bool, "mapping_count": int, "detail": str}
        """
        import time as _time
        now = _time.time()
        if now - self._last_font_check_time < max_age_seconds:
            return {"changed": False, "rebuilt": False,
                    "mapping_count": len(self._pua_mapping), "detail": "节流跳过"}
        self._last_font_check_time = now
        try:
            from app.services.font_detector import font_detector as _fd
            # 1. 提取当前字体指纹（零成本：复用排行榜页 HTML 的字体 URL）
            font_check = await _fd.check_font_change()
            if font_check.get("error"):
                return {"changed": False, "rebuilt": False,
                        "mapping_count": len(self._pua_mapping),
                        "detail": f"字体检测失败: {font_check['error']}"}
            changed = bool(font_check.get("changed"))
            font_urls = font_check.get("font_urls", [])
            if not changed:
                # V22.4: 字体未轮换 ≠ 映射正确。历史缺陷：动态表被渲染解析的
                # 形近字误判（电/申、太/大、x/X）污染后，本分支直接返回，
                # 每次同步都用错误映射解密，错误永不修复。
                # 现在：
                #   1) 白名单自检：动态表白名单键 ≠ 白名单值 → 强制恢复
                #      （白名单来自详情页明文比对，跨字体稳定，优先于渲染解析）
                #   2) 差异检测：动态表 vs 当前字体解析的差异键登记到
                #      self._mapping_suspects，供同步后详情页采样裁决
                _restored = await self._restore_whitelist_mapping()
                _suspects = await self._collect_mapping_suspects()
                _detail = "字体未变更"
                if _restored:
                    _detail += f"，白名单强制恢复 {_restored} 键"
                if _suspects:
                    _detail += f"，{_suspects} 个差异键待详情页裁决"
                return {"changed": False, "rebuilt": False,
                        "mapping_count": len(self._pua_mapping), "detail": _detail}

            logger.warning(f"[V22.3] ⚠️ 检测到番茄字体轮换! 旧:{font_check.get('old_hash','')[:16]} "
                           f"新:{font_check.get('new_hash','')[:16]}，开始重建映射...")
            if not font_urls:
                return {"changed": True, "rebuilt": False,
                        "mapping_count": len(self._pua_mapping),
                        "detail": "字体变更但未提取到字体URL"}

            # 2. 下载新字体并解析（force_override=True 允许覆盖旧汉字映射）
            from app.services.glyph_hash_engine import GlyphHashEngine
            engine = GlyphHashEngine()
            new_mapping = {}
            for _fu in font_urls[:2]:
                font_data = await engine._download_font(_fu)
                if not font_data:
                    continue
                try:
                    # V22.8: 字形解析含逐字形渲染验证（纯 CPU 数分钟），投线程池避免阻塞事件循环
                    _m = await asyncio.to_thread(
                        engine._build_mapping_from_font, font_data, True
                    )
                    if _m:
                        new_mapping.update(_m)
                except Exception as _e:
                    logger.warning(f"[V22.3] 字形解析失败 {_fu}: {_e}")
            if not new_mapping:
                # 字形解析失败 → 降级对比法（也从最新页面构建）
                from app.services.font_detector import mapping_rebuilder as _rb
                result = await _rb.rebuild_via_comparison(max_books=30, force_override=True)
                if result.get("success") and result.get("new_mappings", 0) > 0:
                    new_mapping = result.get("mapping", {}) or {}
            if not new_mapping:
                return {"changed": True, "rebuilt": False,
                        "mapping_count": len(self._pua_mapping),
                        "detail": "字形解析与对比法均未产出映射"}

            # 3. 更新内存映射（新字体映射优先）
            self._static_mapping = self._load_pua_mapping()
            _dm = self._load_dynamic_mapping()
            self._pua_mapping = {**self._static_mapping, **_dm}
            self._font_change_detected = True
            logger.info(f"[V22.3] 字体轮换重建完成，映射 {len(self._pua_mapping)} 个"
                        f"（新字形 {len(new_mapping)}）")

            # 4. 刷新存量 ranking_books 中的残余 PUA
            try:
                await self._refresh_ranking_books_pua(self._pua_mapping)
            except Exception as _r_e:
                logger.warning(f"[V22.3] 存量刷新失败(非致命): {_r_e}")

            return {"changed": True, "rebuilt": True,
                    "mapping_count": len(self._pua_mapping),
                    "detail": f"字体轮换，重建 {len(new_mapping)} 个字形映射"}
        except Exception as e:
            logger.warning(f"[V22.3] 字体变更检测异常（非致命）: {e}")
            return {"changed": False, "rebuilt": False,
                    "mapping_count": len(self._pua_mapping), "detail": f"异常: {e}"}

    async def _restore_whitelist_mapping(self) -> int:
        """
        V22.4: 白名单自检 — 强制恢复白名单码点在动态表中的正确值。

        白名单映射来自详情页明文比对（跨字体稳定，比字形渲染相似度更可信）。
        历史缺陷：渲染解析的形近误判（E492 'x'→'v'、E497 'X'→'x'、E543 'e'→'。'）
        曾覆盖白名单值。本方法在每次同步前校验并恢复。

        V22.5: 同时恢复裁决键（ADJUDICATED_PUA_MAP）。裁决键的证据等级：
        详情页明文 > 哈希字典（ASCII 字形碰撞率极低）> 渲染相似度。
        E408/E45A/E496 的哈希字典候选（'c'/'s'/'c'）被详情页证明错误，
        渲染解析每次同步都会用它覆盖裁决值，本方法负责自愈恢复。

        Returns: 恢复的键数
        """
        restored = 0
        try:
            _dyn = self._load_dynamic_mapping()
            _dirty = False
            _targets = dict(FanqieCrawler.VERIFIED_PUA_MAP)
            _targets.update(FanqieCrawler.ADJUDICATED_PUA_MAP)
            for _pua, _want in _targets.items():
                _cur = _dyn.get(_pua)
                if _cur != _want:
                    if _cur is not None:
                        logger.warning(
                            f"[V22.5] 裁决键自检: U+{ord(_pua):04X} "
                            f"'{_cur}' -> '{_want}'（渲染误判已覆盖裁决值，强制恢复）"
                        )
                    _dyn[_pua] = _want
                    _dirty = True
                    restored += 1
            if _dirty:
                self._save_dynamic_mapping(_dyn)
                # 刷新内存映射
                self._pua_mapping = {**self._static_mapping, **_dyn}
        except Exception as e:
            logger.warning(f"[V22.4] 白名单自检异常（非致命）: {e}")
        return restored

    async def _collect_mapping_suspects(self) -> int:
        """
        V22.4: 差异检测 — 对比动态表与当前字体的渲染解析映射，
        将不一致的键登记到 self._mapping_suspects，供同步后详情页采样裁决。

        注意：差异 ≠ 动态表错误。渲染解析本身存在形近字误判
        （如 电/申、太/大，相似度≥0.80 即通过），所以差异键只触发
        "详情页明文采样裁决"，绝不直接按解析值覆盖。

        Returns: 差异键数量（0 表示一致或无法检测）
        """
        try:
            _dyn = self._load_dynamic_mapping()
            _font_map = await self._get_cached_font_mapping()
            if not _font_map:
                return 0
            _suspects = {
                _k for _k, _v in _font_map.items()
                if _k in _dyn and _dyn[_k] != _v
            }
            # 白名单键由 _restore_whitelist_mapping 维护，不计入差异
            _suspects -= set(FanqieCrawler.VERIFIED_PUA_MAP.keys())
            self._mapping_suspects = _suspects
            if _suspects:
                _hex_list = sorted(f"{ord(_k):04X}" for _k in _suspects)
                logger.warning(
                    f"[V22.4] 动态表与当前字体解析存在 {len(_suspects)} 个差异键: "
                    f"{','.join(_hex_list[:20])}{'...' if len(_hex_list) > 20 else ''} "
                    f"（待详情页采样裁决）"
                )
            return len(_suspects)
        except Exception as e:
            logger.warning(f"[V22.4] 差异检测异常（非致命）: {e}")
            return 0

    async def _get_cached_font_mapping(self) -> dict:
        """
        V22.4: 获取当前字体的渲染解析映射（文件缓存，按字体指纹分片）。
        渲染解析（字形哈希+渲染验证）约需 2 分钟，仅在字体指纹变化时重算。
        返回 {pua_char: real_char}；失败返回空 dict。
        """
        import hashlib as _hashlib
        import os as _os
        try:
            from app.services.font_detector import font_detector as _fd
            _fp = _fd.get_font_fingerprint() if hasattr(_fd, "get_font_fingerprint") else None
            if not _fp:
                # 直接读指纹文件
                _fp_path = _os.path.join(
                    _os.path.dirname(__file__), '..', '..', 'data', 'font_fingerprint.json'
                )
                if not _os.path.exists(_fp_path):
                    return {}
                with open(_fp_path, 'r', encoding='utf-8') as _f:
                    _fp = json.load(_f)
            _font_hash = _fp.get("font_hash", "")
            if not _font_hash:
                return {}
            _cache_path = _os.path.join(
                _os.path.dirname(__file__), '..', '..', 'data',
                f'font_mapping_cache_{_font_hash}.json'
            )
            if _os.path.exists(_cache_path):
                with open(_cache_path, 'r', encoding='utf-8') as _f:
                    return json.load(_f)
            # 无缓存 → 下载字体并解析（渲染验证慢，仅首次）
            _urls = _fp.get("font_urls") or []
            if not _urls:
                return {}
            from app.services.glyph_hash_engine import GlyphHashEngine
            _engine = GlyphHashEngine()
            _mapping = {}
            for _fu in _urls[:2]:
                _data = await _engine._download_font(_fu)
                if not _data:
                    continue
                # V22.8: 渲染验证为纯 CPU（PIL 逐字形比较 ~0.4s/字，363 字形 ≈ 2.5min），
                # 同步执行会阻塞事件循环导致整个服务冻结。改投线程池。
                _m = await asyncio.to_thread(_engine._parse_font, _data, False)
                if _m:
                    _mapping.update(_m)
                    break
            if not _mapping:
                return {}
            with open(_cache_path, 'w', encoding='utf-8') as _f:
                json.dump(_mapping, _f, ensure_ascii=False)
            logger.info(f"[V22.4] 字体解析映射缓存已写入 {_cache_path} ({len(_mapping)} 条)")
            return _mapping
        except Exception as e:
            logger.warning(f"[V22.4] 字体映射缓存读取异常（非致命）: {e}")
            return {}

    async def _adjudicate_mapping_suspects(self, raw_books: list) -> int:
        """
        V22.4: 详情页采样裁决 — 对含差异键的原始 PUA 书名抓详情页明文，
        逐位比对裁决差异键的真实值，修正动态表。

        为什么需要：渲染解析对形近字（电/申、太/大、三/二、于/干）误判率
        高（相似度≥0.80 即通过），字体轮换时不能盲目信任解析值。详情页
        title 是服务端渲染明文，是映射正确性的最终裁决者。

        Args:
            raw_books: [(book_id, raw_name), ...] 本次抓取的原始 PUA 书名

        Returns: 修正的动态表键数
        """
        if not raw_books or not getattr(self, "_mapping_suspects", None):
            return 0
        # 节流：每轮同步最多采样一次（600s），且每轮最多 6 本（防风控）
        import time as _time
        _now = _time.time()
        if _now - getattr(self, "_last_adjudicate_time", 0) < 600:
            return 0
        self._last_adjudicate_time = _now

        _suspects = self._mapping_suspects
        _samples = []
        for _bid, _raw in raw_books:
            if any(_c in _suspects for _c in _raw if 0xE000 <= ord(_c) <= 0xF8FF):
                _samples.append((_bid, _raw))
            if len(_samples) >= 6:
                break
        if not _samples:
            return 0
        logger.info(f"[V22.4] 详情页采样裁决: {len(_samples)} 本含差异键的书，"
                    f"待裁决键 {len(_suspects)} 个")
        try:
            import html as _html
            _TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)
            _dyn = self._load_dynamic_mapping()
            _changed = set()
            async with httpx.AsyncClient(
                verify=_SHARED_SSL_CONTEXT,
                timeout=httpx.Timeout(20, connect=8), follow_redirects=True
            ) as _client:
                for _bid, _raw in _samples:
                    _real = None
                    try:
                        _resp = await _client.get(
                            f"https://fanqienovel.com/page/{_bid.replace('fanqie_', '')}",
                            headers={
                                "User-Agent": (
                                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                                    "Chrome/120.0.0.0 Safari/537.36"
                                ),
                            },
                        )
                        if _resp.status_code == 200 and _resp.text:
                            _m = _TITLE_RE.search(_resp.text)
                            if _m:
                                _t = _html.unescape(_m.group(1).strip())
                                for _sep in ("完整版", "小说_番茄", "_番茄", " - 番茄", "_免费阅读"):
                                    _idx = _t.find(_sep)
                                    if _idx > 0:
                                        _t = _t[:_idx].strip()
                                        break
                                _real = _t
                    except Exception:
                        _real = None
                    if not _real or len(_real) != len(_raw):
                        continue
                    for _i, _ch in enumerate(_raw):
                        if 0xE000 <= ord(_ch) <= 0xF8FF and _ch in _suspects:
                            _want = _real[_i]
                            _cur = _dyn.get(_ch)
                            if _cur != _want:
                                if _want and _want != _ch:
                                    _dyn[_ch] = _want
                                    _changed.add(_ch)
                                    logger.warning(
                                        f"[V22.4] 详情页裁决 U+{ord(_ch):04X}: "
                                        f"'{_cur}' -> '{_want}'（{_real!r}）"
                                    )
            if _changed:
                self._save_dynamic_mapping(_dyn)
                # 刷新内存映射
                self._pua_mapping = {**self._static_mapping, **_dyn}
                logger.info(f"[V22.4] 详情页裁决修正 {len(_changed)} 个映射键")
                # 刷新存量库中的残余 PUA（用新映射重新解码）
                try:
                    await self._refresh_ranking_books_pua(self._pua_mapping)
                except Exception as _re:
                    logger.warning(f"[V22.4] 裁决后存量刷新失败(非致命): {_re}")
            return len(_changed)
        except Exception as e:
            logger.warning(f"[V22.4] 详情页采样裁决异常（非致命）: {e}")
            return 0

    async def _post_sync_pua_fix(self):
        """
        V18.9→V22.3: 同步后自动字体重建+存量修正。
        每次同步完成后调用，确保 ranking_books 100% 无 PUA 残余。
        流程：检测字体 → 若轮换则下载新字体 → 解析字形映射（允许覆盖旧值）
              → 更新内存+文件 → 修正存量数据。

        V22.3 修复：原实现硬编码 reader URL
        (https://fanqienovel.com/reader/7361654302949311038) 提取字体，
        该书详情页已 404，字体来源随时可能失效；且未用 force_override，
        字体轮换后旧汉字映射会被"保护"逻辑拒写，错误映射无法修正。
        现改为从 font_detector.check_font_change()（实时抓取排行榜页）
        获取字体 URL 与变更状态，字形解析使用 force_override=True。
        """
        try:
            from app.services.font_detector import font_detector as _fd
            # 1. 获取当前字体 URL + 变更状态（实时抓取排行榜页，无硬编码依赖）
            font_check = await _fd.check_font_change()
            if font_check.get("error"):
                logger.warning(f"[V18.9 post-fix] 字体检测失败: {font_check['error']}")
                return
            font_urls = font_check.get("font_urls", [])
            if not font_urls:
                logger.warning("[V18.9 post-fix] 未找到字体URL")
                return
            changed = bool(font_check.get("changed"))
            if changed:
                logger.warning(f"[V18.9 post-fix] 检测到字体轮换: "
                               f"{font_check.get('old_hash','')[:16]} -> {font_check.get('new_hash','')[:16]}")

            # 2. 获取当前字体的字形解析映射
            if changed:
                # 轮换 → 下载新字体并解析（force_override=True：轮换后新映射必须覆盖旧值）
                from app.services.glyph_hash_engine import GlyphHashEngine
                engine = GlyphHashEngine()
                new_mapping = {}
                for _fu in font_urls[:2]:
                    font_data = await engine._download_font(_fu)
                    if not font_data:
                        continue
                    try:
                        # V22.8: 字形解析含逐字形渲染验证（纯 CPU 数分钟），投线程池避免阻塞事件循环
                        _m = await asyncio.to_thread(
                            engine._build_mapping_from_font, font_data, True
                        )
                        if _m:
                            new_mapping.update(_m)
                    except Exception as _e:
                        logger.warning(f"[V18.9 post-fix] 字形解析失败 {_fu}: {_e}")
                if not new_mapping:
                    logger.warning("[V18.9 post-fix] 字体解析失败")
                    return
            else:
                # V22.8: 字体未轮换 → 复用按字体指纹分片的解析缓存（与重解析同源，
                # 避免每次同步后白烧约 2.5 分钟渲染验证）。缓存缺失时 _get_cached_font_mapping
                # 内部会解析一次并落缓存（已在 to_thread 中执行，不阻塞事件循环）。
                new_mapping = await self._get_cached_font_mapping()
                if not new_mapping:
                    logger.warning("[V18.9 post-fix] 无当前字体解析缓存，跳过增量修正")
                    return

            # 3. 更新内存映射（新映射优先；key 兼容 char/str(code)/hex(code)）
            # V22.4: 白名单键跳过（值由 _restore_whitelist_mapping 维护，渲染误判不得入内存）
            # V22.5: 裁决键同样跳过——未轮换时渲染解析（哈希字典错值如 E408 'c'）
            # 不得覆盖详情页裁决值（'o'）；轮换时由详情页采样裁决重新确认。
            from app.services.glyph_hash_engine import VERIFIED_PUA_MAP as _WL2
            from app.services.glyph_hash_engine import ADJUDICATED_PUA_MAP as _ADJ2
            _protect = set(_WL2) | set(_ADJ2)
            for char, decoded in new_mapping.items():
                if len(char) == 1 and char in _protect:
                    continue
                code = ord(char) if len(char) == 1 else 0
                if 0xE000 <= code <= 0xF8FF:
                    self._pua_mapping[char] = decoded
                    self._pua_mapping[str(code)] = decoded
                    self._pua_mapping[hex(code)] = decoded

            # 4. 持久化（动态映射文件，静态表保留兜底）
            # V22.4: 原实现 `_dyn.update(new_mapping)` 无条件覆盖，渲染解析的
            # 形近字误判（电/申、太/大、三/二、x/X 等，渲染相似度≥0.80 即通过）
            # 会在每次同步后污染动态表。现改为受控覆盖：
            #   - 白名单键（详情页明文证实）永不写入，由 _restore_whitelist_mapping 维护
            #   - 字体轮换（changed=True）时新字体解析覆盖旧值（旧字体映射整体作废）
            #   - 字体未轮换（changed=False）时仅补充动态表缺失的键，已有键保持
            _dyn = self._load_dynamic_mapping()
            from app.services.glyph_hash_engine import VERIFIED_PUA_MAP as _WHITELIST
            from app.services.glyph_hash_engine import ADJUDICATED_PUA_MAP as _ADJUDICATED
            _merge_candidates = {
                k: v for k, v in new_mapping.items()
                if len(k) == 1 and k not in _WHITELIST
            }
            if not changed:
                # 字体未轮换：仅补充动态表缺失的键。裁决键（详情页明文/多源
                # 证据）即使缺失也由 _restore_whitelist_mapping 补入裁决值，
                # 解析候选不得写入，防止 E408 'o' 被哈希错值 'c' 覆盖。
                _merge_candidates = {
                    k: v for k, v in _merge_candidates.items()
                    if k not in _dyn and k not in _ADJUDICATED
                }
            if _merge_candidates:
                _dyn.update(_merge_candidates)
                self._save_dynamic_mapping(_dyn)
            logger.info(f"[V18.9 post-fix] 映射更新完成: 解析 {len(new_mapping)} 字形, "
                        f"写入 {len(_merge_candidates)} 个"
                        f"{'（字体轮换覆盖）' if changed else '（未轮换仅补充）'}")

            # 5. 修正存量数据
            await self._refresh_ranking_books_pua(self._pua_mapping)

        except Exception as e:
            logger.error(f"[V18.9 post-fix] 异常: {e}")

    async def _refresh_ranking_books_pua(self, mapping: dict):
        """
        V18.9: 映射重建后，自动扫描 ranking_books 表中的残余 PUA 字符并重新解码。
        仅处理含 PUA 字符的行，避免全表扫描开销。
        """
        import aiosqlite
        from app.core.paths import CRAWLER_DB_PATH

        try:
            async with aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=30.0) as db:
                db.row_factory = aiosqlite.Row
                # 只查含 PUA 字符的行（U+E000-U+F8FF 在 UTF-8 中是 3 字节 EE 80-BF 开头）
                cursor = await db.execute(
                    "SELECT book_id, name, author, description FROM ranking_books "
                    "WHERE name GLOB '*[\ue000-\uf8ff]*' "
                    "OR author GLOB '*[\ue000-\uf8ff]*' "
                    "OR description GLOB '*[\ue000-\uf8ff]*'"
                )
                rows = await cursor.fetchall()
                if not rows:
                    return

                updates = []
                for r in rows:
                    new_name = self._decode_stored_pua(r["name"] or "", mapping)
                    new_author = self._decode_stored_pua(r["author"] or "", mapping)
                    new_desc = self._decode_stored_pua(r["description"] or "", mapping)
                    if new_name != (r["name"] or "") or new_author != (r["author"] or "") or new_desc != (r["description"] or ""):
                        updates.append((new_name, new_author, new_desc, r["book_id"]))

                if updates:
                    await db.executemany(
                        "UPDATE ranking_books SET name=?, author=?, description=? WHERE book_id=?",
                        updates
                    )
                    await db.commit()
                    logger.info(f"[V18.9] 存量数据自动刷新: {len(updates)} 本书PUA重解码完成")
        except Exception as e:
            logger.warning(f"[V18.9] 存量数据刷新失败(非致命): {e}")

    @staticmethod
    def _decode_stored_pua(text: str, mapping: dict) -> str:
        """对已存储文本中的残余PUA字符重新解码"""
        if not text:
            return text
        result = []
        for c in text:
            code = ord(c)
            if 0xE000 <= code <= 0xF8FF:
                decoded = mapping.get(c) or mapping.get(str(code)) or mapping.get(hex(code)) or mapping.get(f'U+{code:04X}')
                if decoded:
                    result.append(decoded if isinstance(decoded, str) else chr(int(decoded)))
                else:
                    result.append(c)
            else:
                result.append(c)
        return ''.join(result)

    # V21.0: 经过详情页明文逐本比对确认的硬编码映射白名单。
    # 这些码点在番茄网文语境下确实就是 ASCII 字母/分隔符（配对x/X、等级F/A/B、幸运e），
    # 即使被 CJK 字符包围也必然正确，禁止被上下文判定拦截。
    # 来源：22 本残留 PUA 书详情页 ld+json/渲染区明文逐本比对（2026-08-17 验证一致）。
    VERIFIED_PUA_MAP = {
        '\ue40d': 'F',  # 双F级废柴（兽世监狱长）
        '\ue492': 'x',  # 配对分隔符（小怂包x读心腹黑，13本书一致）
        '\ue493': 'A',  # 超A输出狂魔
        '\ue497': 'X',  # 配对分隔符（校霸X清冷美人，5本书一致）
        '\ue540': 'B',  # 大佬B竟派陈浩南（港片）
        '\ue543': 'e',  # 上辈子幸运e（幸运的意思）
    }

    # V22.5: 详情页明文/多源裁决的映射表（与 glyph_hash_engine.ADJUDICATED_PUA_MAP 同源，
    # 改动须同步两处）。与 VERIFIED_PUA_MAP 的区别：白名单跨字体稳定无条件保护；
    # 裁决键仅字体轮换（force_override=True）时允许被新字体解析覆盖，
    # 覆盖后由 _adjudicate_mapping_suspects 详情页采样裁决重新确认。
    # 背景：E408/E45A/E496 的哈希字典候选（'c'/'s'/'c'）被证实错误，
    # 渲染解析每次同步都会用它覆盖详情页裁决值（'o'/'S'/'s'），导致
    # 用户实测"所有字符映射了但大量错误"——同一码点在不同同步轮次出现不同值。
    ADJUDICATED_PUA_MAP = {
        '\ue3e8': 'D',  # 上轮详情页明文证实（英文大写 D）
        '\ue3f5': '和',  # 上轮详情页明文证实
        '\ue3fa': 'g',  # 三源一致（哈希/解析缓存/修正前备份）
        '\ue403': '3',  # 四源一致（静态表/哈希/解析缓存/备份）
        '\ue408': 'o',  # 上轮详情页明文证实（哈希字典被错值 'c' 污染）
        '\ue444': '着',  # 上轮详情页明文证实
        '\ue45a': 'S',  # 上轮详情页明文证实（哈希字典被错值 's' 污染）
        '\ue46c': '电',  # 上轮详情页明文证实（哈希碰撞 '申'）
        '\ue479': '第',  # 上轮详情页明文证实
        '\ue496': 's',  # 上轮详情页明文证实（哈希字典被错值 'c' 污染）
        '\ue49e': '回',  # 上轮详情页明文证实
        '\ue4aa': '三',  # 上轮详情页明文证实（哈希碰撞 '二'）
        '\ue4c7': '满',  # 上轮详情页明文证实
        '\ue4ed': '于',  # 上轮详情页明文证实（哈希碰撞 '干'）
        '\ue4f8': '进',  # 上轮详情页明文证实
        '\ue52e': '0',  # 2026-10-24 修正：哈希/备份/详情页证据均为 0；旧值 o 造成 1oo/归o
        '\ue536': '2',  # 三源一致（哈希/解析缓存/备份）
        '\ue53d': '前',  # 上轮详情页明文证实
        '\ue542': '太',  # 上轮详情页明文证实（哈希碰撞 '大'）
    }

    @staticmethod
    def _is_suspicious_mapping(text: str, pos: int, mapped_value: str) -> bool:
        """
        V18.8→V21.0: 检测可疑的 PUA 映射（三层上下文感知校验）
        
        规则：
        1. 白名单豁免：已验证的合法ASCII映射值（经原文比对确认）
        2. 网文常见模式识别：UP主、PK赛、CP文、SS级等是合法用法
        3. 位置启发式：ASCII在书名开头更可能是正确的（如英文前缀）
        4. 邻居字符类型：ASCII被CJK包围 → 可疑；被ASCII/数字包围 → 正常
        
        V18.9: 已验证的合法ASCII映射（经原文比对确认）加入白名单，永不拦截。
        V20.1: 增强模式识别和位置启发式，减少误判。
        V21.0: 新增 VERIFIED_PUA_MAP 硬编码白名单（详情页明文比对验证），
               修复 x/X/F/A/B/e 等合法 ASCII 映射被误杀导致的 PUA 残留问题。
        """
        # ===== 规则0: 硬编码白名单豁免（V21.0 新增） =====
        # 命中白名单且映射值匹配 → 必然正确，永不拦截
        if pos < len(text):
            pua_char = text[pos]
            if pua_char in FanqieCrawler.VERIFIED_PUA_MAP and mapped_value == FanqieCrawler.VERIFIED_PUA_MAP[pua_char]:
                return False
            # V22.5: 裁决键同样豁免——E408 'o'、E45A 'S'、E496 's'、E3E8 'D'
            # 经详情页明文证实，与白名单同等级信任，防止被上下文验证误杀
            # 导致 PUA 残留或映射被反向替换。
            if pua_char in FanqieCrawler.ADJUDICATED_PUA_MAP and mapped_value == FanqieCrawler.ADJUDICATED_PUA_MAP[pua_char]:
                return False

        if not mapped_value or len(mapped_value) != 1:
            return False
        
        # 映射值不是 ASCII 字母/数字 → 不可疑
        if not mapped_value.isascii() or not mapped_value.isalpha():
            return False
        
        mapped_upper = mapped_value.upper()
        
        # ===== 规则1: 白名单豁免 =====
        # V11.4 修复: 原白名单包含所有 ASCII 字母，导致可疑映射检查完全失效。
        # 现在只豁免网文常见英文缩写中的字母（在规则2中处理），
        # 不再无条件放行所有 ASCII 字母。
        
        # ===== 规则2: 网文常见模式识别 =====
        # 检查 PUA 字符周围的上下文是否构成网文常见的英文缩写模式
        # 例如: "UP主", "PK赛", "CP文", "SS级", "NB", "BUFF", "B级", "N＋"
        if not FanqieCrawler._is_suspicious_mapping.__dict__.get('_patterns_initialized'):
            FanqieCrawler._init_suspicious_patterns()
        
        _patterns = FanqieCrawler._is_suspicious_mapping.__dict__.get('_webnovel_patterns', set())
        
        # 提取以 mapped_value 为中心的 2-3 字符片段
        left = text[pos - 1] if pos > 0 else ''
        right = text[pos + 1] if pos < len(text) - 1 else ''
        left2 = text[pos - 2] if pos > 1 else ''
        right2 = text[pos + 2] if pos < len(text) - 2 else ''
        
        # 检查常见模式
        bigram_lr = (mapped_upper + (right if right else '')).upper()
        bigram_rl = ((left if left else '') + mapped_upper).upper()
        trigram = ((left2 + left + mapped_upper + right + right2).strip()).upper()
        
        for pattern in _patterns:
            if pattern in bigram_lr or pattern in bigram_rl or pattern in trigram:
                return False  # 匹配到网文常见模式，不可疑
        
        # ===== 规则3: 位置启发式 =====
        # 书名开头位置（前3个字符内）的 ASCII 更可能是正确的
        # 例如: "BUFF永久化，开局随身带泉水" 中的 B/U/F/F
        if pos <= 2:
            # 开头位置：检查是否有连续 ASCII（如 "BUFF", "NB", "SS"）
            # 连续 ASCII 是英文缩写/术语的特征
            consecutive_ascii = 0
            for i in range(max(0, pos - 2), min(len(text), pos + 3)):
                if i != pos:
                    ch = text[i]
                    if ch.isascii() and ch.isalpha():
                        consecutive_ascii += 1
            if consecutive_ascii >= 2:
                return False  # 连续 ASCII 在开头 → 很可能是英文术语
        
        # ===== 规则4: 邻居类型判断 =====
        def is_cjk(c: str) -> bool:
            if not c:
                return False
            cp = ord(c)
            return (
                (0x4E00 <= cp <= 0x9FFF) or   # CJK 基本区
                (0x3400 <= cp <= 0x4DBF) or   # CJK 扩展A
                (0x3000 <= cp <= 0x303F) or   # CJK 标点
                (0xFF00 <= cp <= 0xFFEF)      # 全角字符
            )
        
        def is_pua(c: str) -> bool:
            if not c:
                return False
            cp = ord(c)
            return 0xE000 <= cp <= 0xF8FF
        
        left_cjk = is_cjk(left)
        right_cjk = is_cjk(right)
        left_pua = is_pua(left)
        right_pua = is_pua(right)
        
        # 如果左右邻居都是 PUA（未解密），暂时放行
        # 这些字符还没被解密，上下文不完整，无法准确判断
        if left_pua or right_pua:
            return False
        
        # 如果至少一侧是 ASCII 或数字，说明可能是英文术语的一部分 → 不可疑
        if left and (left.isascii() and (left.isalpha() or left.isdigit())):
            return False
        if right and (right.isascii() and (right.isalpha() or right.isdigit())):
            return False
        
        # 如果左右都是 CJK 字符，但映射值是 ASCII 字母 → 可疑
        if (left_cjk or not left) and (right_cjk or not right) and (left or right):
            return True
        
        return False

    @staticmethod
    def _init_suspicious_patterns():
        """V20.1: 初始化网文常见英文缩写模式"""
        _patterns = {
            # 常见网文英文术语/缩写
            'UP', 'PK', 'CP', 'SS', 'NB', 'BUFF', 'BU', 'FF',
            'HP', 'MP', 'SP', 'XP', 'LV', 'PVP', 'PVE', 'NPC',
            'GM', 'VIP', 'ID', 'IP', 'AI', 'VR', 'AR',
            # 等级/评级相关
            'S级', 'A级', 'B级', 'C级', 'D级', 'E级', 'F级',
            'SS级', 'SSS级', 'R级', 'N级', 'H级',
            'S＋', 'A＋', 'B＋', 'C＋', 'N＋', 'H＋',
            'S+', 'A+', 'B+', 'C+', 'N+', 'H+',
            # 其他常见组合
            'CG', 'BGM', 'OP', 'ED', 'OVA', 'SP',
            'TNT', 'DNA', 'CPU', 'GPS', 'APP',
            'UP主', 'PK赛', 'CP文', 'CP粉',
        }
        FanqieCrawler._is_suspicious_mapping.__dict__['_webnovel_patterns'] = _patterns
        FanqieCrawler._is_suspicious_mapping.__dict__['_patterns_initialized'] = True

    async def _verify_titles_post_decrypt(self, books: list):
        """
        V20.1: 解密后书名验证 — 三层防御体系的第二层。
        
        在所有修正（JSON API + 对比法 + snssdk）完成后，
        对仍含可疑字符的书名进行实际页面验证。
        
        策略：
        1. 识别含可疑映射的书（ASCII 字母在中文上下文中）
        2. 用 TitleVerifier 访问实际页面获取明文
        3. 不匹配时自动修正书名/作者
        4. 验证通过时提升 pending 映射到权威映射表
        """
        if not books:
            return

        _PUA_S, _PUA_E = 0xE000, 0xF8FF

        # 识别需要验证的书：含 PUA 残留 或 含可疑 ASCII 映射
        _verify_candidates = []
        for b in books:
            name = b.name or ""
            author = b.author or ""
            # 条件1: 仍有 PUA 字符（说明前面所有修正都失败了）
            has_pua = any(_PUA_S <= ord(c) <= _PUA_E for c in name + author)
            # 条件2: 含可疑 ASCII 在中文上下文中
            has_suspicious = False
            for i, ch in enumerate(name):
                if ch.isascii() and ch.isalpha():
                    # 检查左右邻居是否至少有一个是 CJK
                    left = name[i - 1] if i > 0 else ''
                    right = name[i + 1] if i < len(name) - 1 else ''
                    if (left and '\u4e00' <= left <= '\u9fff') or (right and '\u4e00' <= right <= '\u9fff'):
                        has_suspicious = True
                        break
            if has_pua or has_suspicious:
                _verify_candidates.append(b)

        if not _verify_candidates:
            logger.debug("[V20.1] 无待验证书名，跳过")
            return

        # 限制验证数量（最多10本，避免过多请求）
        _verify_candidates = _verify_candidates[:10]
        logger.info(
            f"[V20.1] 启动书名验证: {len(_verify_candidates)} 本候选"
            f"（共 {len(books)} 本）"
        )

        try:
            from app.services.title_verifier import get_title_verifier
            verifier = get_title_verifier()

            # 准备验证数据
            verify_data = [
                (b.id, b.name, b.author)
                for b in _verify_candidates
            ]

            results = await verifier.verify_batch(verify_data)

            # 处理验证结果
            _corrected = 0
            _verified_pua_chars = set()

            for b in _verify_candidates:
                result = results.get(b.id)
                if not result or result.get("match") is None:
                    continue  # 验证失败，跳过

                if result["match"]:
                    # 验证通过：书名解密正确
                    # 收集涉及的 PUA 字符，准备提升 pending 映射
                    _verified_pua_chars.update(
                        c for c in (b.name + b.author)
                        if _PUA_S <= ord(c) <= _PUA_E
                    )
                else:
                    # 验证不通过：书名解密错误！
                    page_name = result.get("page_name", "")
                    page_author = result.get("page_author", "")
                    logger.warning(
                        f"[V20.1] 书名修正! "
                        f"'{b.name}' / '{b.author}' → "
                        f"'{page_name}' / '{page_author}' "
                        f"(book_id={b.id})"
                    )
                    if page_name:
                        b.name = page_name
                    if page_author:
                        b.author = page_author
                    _corrected += 1

            if _corrected > 0:
                logger.info(f"[V20.1] 书名验证完成: 修正 {_corrected} 本")

            # 提升已验证的 pending 映射到权威映射表
            if _verified_pua_chars:
                try:
                    from app.services.glyph_hash_engine import GlyphHashEngine
                    engine = GlyphHashEngine()
                    promoted = engine.verify_and_promote_pending(
                        _verified_pua_chars, force_override=self._font_change_detected
                    )
                    if promoted > 0:
                        logger.info(f"[V20.1] 已提升 {promoted} 个 pending 映射到权威表")
                        # 刷新内存中的映射表
                        self._pua_mapping = {
                            **self._static_mapping,
                            **self._load_dynamic_mapping(),
                        }
                except Exception as e:
                    logger.warning(f"[V20.1] 提升映射失败: {e}")

        except ImportError:
            logger.debug("[V20.1] TitleVerifier 模块不可用，跳过验证")
        except Exception as e:
            logger.warning(f"[V20.1] 书名验证异常（非致命）: {e}")

    # ===== V20.0: snssdk HTTP API 常量 =====
    # V21.3 修复：使用 Web 平台参数，确保返回与 fanqienovel.com 一致的榜单数据
    SNSSDK_BASE = "https://novel.snssdk.com"
    SNSSDK_COMMON_PARAMS = {
        "aid": "13",
        "device_platform": "web",
        "app_name": "novel_web",
        "language": "zh",
    }

    async def _fetch_ranking_via_snssdk_api(
        self, gender: str, rank_mold: str, category_id: int, category_name: str,
        rank_list_type: Optional[str] = None,
    ) -> Optional[List[BookInfo]]:
        """
        V20.0 新增 / V21.1 增强：通过 snssdk HTTP API 获取榜单数据（明文，零 PUA）
        无需 Cookie、无需 Playwright、无需签名，纯 HTTP GET 即可。
        返回的书名/简介全部是正确 UTF-8 明文。
        分页拉取 3 页 × 10 本 = 30 本，并通过搜索 API 补充 author 字段。
        作为最高优先级通道，替代 Playwright 拦截。

        V21.1: 新增 rank_list_type 参数，支持区分阅读榜/新书榜。
        """
        api_url = f"{self.SNSSDK_BASE}/api/novel/channel/homepage/new_category/book_list/v1/"
        base_params = {
            **self.SNSSDK_COMMON_PARAMS,
            "gender": gender,
            "category_id": str(category_id),
            "count": "10",
        }
        # V21.1: 传递榜单类型（阅读榜/新书榜），snssdk API 可能支持此参数
        if rank_list_type:
            base_params["rank_list_type"] = rank_list_type

        try:
            # ===== 分页拉取 30 本（3 页 × 10） =====
            book_items = []
            for offset in (0, 10, 20):
                params = {**base_params, "offset": str(offset)}
                response = await self.client.get(api_url, params=params, timeout=10)
                if response.status_code != 200:
                    logger.warning(f"[snssdk] 状态码异常: {response.status_code}, 分类: {category_name}, offset={offset}")
                    break
                data = response.json()
                if data.get("code") != 0:
                    break
                page_data = data.get("data", {})
                items = page_data.get("data", [])
                book_items.extend(items)
                if page_data.get("has_more", "0") == "0":
                    break

            if not book_items:
                logger.info(f"[snssdk] 返回空列表 【{category_name}】")
                return None

            # ===== 批量补充 author（搜索 API 返回明文 author） =====
            author_map = await self._batch_fetch_authors_snssdk(
                [str(item.get("book_id", "")) for item in book_items],
                [item.get("book_name", "") for item in book_items],
            )

            # ===== 构建 BookInfo 列表 =====
            books = []
            for rank, item in enumerate(book_items, 1):
                try:
                    book_id = str(item.get("book_id", ""))
                    title = item.get("book_name", "")
                    abstract = item.get("abstract", "")
                    cover = item.get("thumb_url", "")
                    # T-106：原来是 int(item.get("read_count", 0) or 0)——遇 "34.1万"
                    # 直接 ValueError，被单本 except 吞掉，表现为"这个分类莫名少了几本"
                    # 且用户看不到任何提示。改走容错解析器：读不出来按未知处理，
                    # **整本书不许因为一个字段而消失**。
                    read_count = _parse_human_readable_number(item.get("read_count"))
                    # T-106：状态只认平台给的 creation_status；缺值 = 未知。
                    # 原来 `"连载中" if raw == "1" else "已完结"` 把缺值判成"已完结"。
                    status = _status_from_raw(item.get("creation_status"))
                    # T-106：分类优先样本自带值（请求参数只在样本没给时兜底）。
                    item_category = (item.get("category") or "").strip() if isinstance(item.get("category"), str) else ""
                    # T-106：评分只取平台给的 score；缺分就是未知，
                    # 不再按名次换算一个 8.0 + (20 - rank) * 0.05。
                    rating = _rating_from_raw(item.get("score"))
                    author = author_map.get(book_id, "")

                    # V21.1: 提取字数（snssdk 响应可能包含 word_count 或嵌套 novel_data）
                    words = 0
                    raw_words = item.get("word_count") or item.get("word_number")
                    if raw_words:
                        words = int(re.sub(r'[^\d]', '', str(raw_words)) or 0)
                    elif isinstance(item.get("novel_data"), dict):
                        raw_words = item["novel_data"].get("word_number", 0)
                        words = int(re.sub(r'[^\d]', '', str(raw_words)) or 0)

                    if not title or not book_id:
                        continue

                    books.append(BookInfo(
                        id=f"fanqie_{book_id}",
                        rank=rank,
                        name=title,
                        author=author,
                        # T-106：样本自带的分类优先；请求参数只是兜底
                        category=item_category or category_name,
                        # T-106：样本只给一个分类，它已经进了 category，
                        # 不许再把它同时塞进"子分类"（平台没给子分类就是 None）
                        sub_category=None,
                        words=words,
                        status=status,
                        platform=self.PLATFORM,
                        heat=read_count,
                        # 这条通道没给涨跌幅度：schema 只有 up/down/stable，留"无信号"的 stable
                        heat_trend="stable",
                        # T-104：read_count 是**在读**，不是周点击（平台不给周点击）
                        weekly_clicks=None,
                        # T-106：接口没有收藏字段 → 未知（不许乘一个倍数出来）
                        collection_count=None,
                        rating=rating,
                        # T-106：标签跟着真实分类走（样本分类优先）
                        tags=[item_category or category_name],
                        description=abstract[:200] if abstract else None,
                        cover_url=cover if cover else None,
                    ))
                except Exception as item_err:
                    logger.warning(f"[snssdk] 第 {rank} 本书解析失败: {item_err}")
                    continue

            if books:
                logger.info(f"[snssdk] ✅ 获取 【{category_name}】 {len(books)} 本书（明文，零PUA）")
            return books if books else None

        except Exception as e:
            logger.error(f"[snssdk] 请求异常 【{category_name}】: {e}")
            return None

    # ------------------------------------------------------------------
    # V21.2: 轻量级字数补充通道（仅获取 book_id → word_count 映射）
    # ------------------------------------------------------------------
    async def fetch_word_counts_json_api(
        self, gender: str, rank_mold: str, category_id: int, category_name: str
    ) -> Dict[str, int]:
        """
        V21.2 字数补充通道：通过 fanqienovel JSON API 仅获取字数映射。
        返回 {book_id: word_count} 字典。
        
        设计原则:
        - 只提取字数，不提取书名/作者（避免 PUA 风险）
        - 字数本身是纯数字，不受 PUA 字体影响
        - 作为 snssdk API 的补充通道
        """
        api_url = f"{self.BASE_URL}/api/rank/category/list"
        params = {
            "app_id": "1967",
            "rank_list_type": rank_mold,
            "category_id": category_id,
            "gender": gender,
            "limit": 30,
            "offset": 0,
        }
        headers = self._get_fanqie_headers({
            "Referer": f"{self.BASE_URL}/rank/{gender}_{rank_mold}_{category_id}",
            "Accept": "application/json",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        })

        try:
            response = await self.client.get(api_url, params=params, headers=headers, timeout=15)
            if response.status_code != 200:
                logger.debug(f"[字数补充] 状态码异常: {response.status_code}")
                return {}

            data = response.json()
            if data.get("code") != 0 and data.get("status") != "ok":
                if "data" not in data:
                    return {}

            # 提取书籍列表
            book_items = []
            if isinstance(data.get("data"), dict):
                book_items = data["data"].get("rank_list", data["data"].get("book_list", []))
            elif isinstance(data.get("data"), list):
                book_items = data["data"]

            if not book_items:
                return {}

            # 只提取 book_id → word_count 映射
            word_count_map: Dict[str, int] = {}
            for item in book_items:
                try:
                    book_id = str(item.get("book_id", item.get("id", "")))
                    if not book_id:
                        continue
                    words = item.get("word_count", item.get("words", item.get("word_number", item.get("wordNumber", 0))))
                    if isinstance(words, str):
                        words = int(re.sub(r'[^\d]', '', words) or 0)
                    elif isinstance(words, (int, float)):
                        words = int(words)
                    else:
                        words = 0
                    if book_id and words > 0:
                        word_count_map[book_id] = words
                except Exception:
                    continue

            if word_count_map:
                logger.info(f"[字数补充] 【{category_name}】获取到 {len(word_count_map)} 本书的字数")
            return word_count_map

        except Exception as e:
            logger.debug(f"[字数补充] 请求异常 【{category_name}】: {e}")
            return {}

    async def _batch_fetch_authors_snssdk(
        self, book_ids: List[str], book_names: List[str]
    ) -> Dict[str, str]:
        """
        V20.0: 通过 snssdk 搜索 API 批量获取 author（明文）
        搜索 API 按书名精确匹配，返回 author 字段。
        使用 semaphore 限制并发为 5，避免触发风控。
        """
        search_url = f"{self.SNSSDK_BASE}/api/novel/channel/homepage/search/search/v1/"
        author_map: Dict[str, str] = {}
        sem = asyncio.Semaphore(5)

        async def _search_one(book_id: str, book_name: str):
            if not book_name:
                return
            async with sem:
                try:
                    params = {**self.SNSSDK_COMMON_PARAMS, "q": book_name}
                    resp = await self.client.get(search_url, params=params, timeout=8)
                    if resp.status_code != 200:
                        return
                    data = resp.json()
                    ret_data = data.get("data", {}).get("ret_data", [])
                    for item in ret_data:
                        if str(item.get("book_id", "")) == book_id:
                            author = item.get("author", "")
                            if author:
                                author_map[book_id] = author
                            return
                    # 精确 book_id 未匹配，取第一个结果的 author（书名搜索通常第一个就是）
                    # V21.1: 搜索 API 返回的 author 可能含 HTML 标签，需清理
                    if ret_data:
                        author = ret_data[0].get("author", "")
                        if author:
                            author = re.sub(r'<[^>]+>', '', author).strip()
                            author_map[book_id] = author
                except Exception as _suppressed_err:
                    logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

        tasks = [_search_one(bid, bname) for bid, bname in zip(book_ids, book_names)]
        await asyncio.gather(*tasks, return_exceptions=True)
        if author_map:
            logger.debug(f"[snssdk] 批量获取 author: {len(author_map)}/{len(book_ids)} 本")
        return author_map

    async def _fetch_directory_via_web_api(self, book_id: str) -> Optional[List[dict]]:
        """
        V20.0 新增：通过 fanqienovel.com Web API 获取章节目录（明文标题）
        返回: [{"itemId": "...", "title": "第001章 xxx", "needPay": 0}, ...]
        V22.6: 注入登录 Cookie——目录 API 属风控严格的数据接口（reader 域），
        裸请求（无 Cookie）大概率 200 空 body，且是风控触发源。
        """
        api_url = f"{self.BASE_URL}/api/reader/directory/detail"
        params = {"bookId": book_id}
        headers = self._get_fanqie_headers({
            "Referer": f"{self.BASE_URL}/page/{book_id}",
            "Accept": "application/json",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        })
        try:
            await self._risk_backoff()
            response = await self.client.get(api_url, params=params, headers=headers, timeout=10)
            self._risk_feedback(response.status_code, body_ok=bool(response.text))
            if response.status_code != 200 or not response.text:
                return None
            data = response.json()
            chapter_list = data.get("data", {}).get("chapterListWithVolume", [])
            if not chapter_list:
                return None
            # 展平多卷结构
            all_chapters = []
            for volume in chapter_list:
                if isinstance(volume, list):
                    all_chapters.extend(volume)
            return all_chapters if all_chapters else None
        except Exception as e:
            logger.debug(f"[directory] 获取目录失败 book_id={book_id}: {e}")
            return None

    async def _fetch_chapter_plaintext_via_playwright(
        self, book_id: str, start_item_id: Optional[str] = None, max_chapters: int = 10
    ) -> Optional[List[dict]]:
        """
        V22.7: Playwright 真实浏览器获取完整前 N 章明文锚点（修复跳号）。

        背景：番茄数据接口（reader/full、directory/detail）对 httpx 返回
        200 空 body（TLS/指纹风控 + a_bogus 签名），仅真实浏览器可拿数据。
        阅读页 chapterData 是绝佳锚点：bookName/author/title 为**明文**，
        content 为**加密正文**（PUA 码点与明文汉字混排）。

        V22.7 关键修复（实测证实）：导航 ?itemId=X 时阅读器前端并不请求
        X 章本身，而是**预加载 X 的前后章**（请求 X.preItemId 与
        X.nextItemId，即返回 X-1 与 X+1 两章）。旧实现沿返回 chapterData
        的 nextItemId 链翻页，每次恰好取到间隔章（2→4→6→8…），漏掉奇数章。
        新实现：从第 1 章起逐步导航（目标 = 已收集章节 order 的下一个），
        收集每次预加载返回的 pre/next 章，按 order 排序去重 → 完整前 N 章。

        Returns: [{itemId, bookId, bookName, author, title, content, needPay, order}, ...]
                 （按 order 升序，最多 max_chapters 章）
                 或 None（无 cookie / 无起始章 / 浏览器不可用 / 全程失败）
        """
        chapters: List[dict] = []
        try:
            from app.services.cookie_manager import cookie_manager as _cm

            _cookies = _cm.load_cookies()
            if not _cookies:
                logger.warning("[Playwright明文] 无登录 Cookie，无法获取章节明文")
                return None
            if not start_item_id:
                logger.warning("[Playwright明文] 无起始章 itemId，无法定位第 1 章")
                return None
            _pw_cookies = [
                {"name": k, "value": v, "domain": ".fanqienovel.com", "path": "/"}
                for k, v in _cookies.items()
            ]

            async with _managed_browser(headless=True, timeout_ms=30000) as (browser, context):
                await context.add_cookies(_pw_cookies)
                page = await context.new_page()

                # collected: itemId -> 章数据（去重）
                _collected: Dict[str, dict] = {}
                _target_item = start_item_id
                _target_order = 1
                _nav_count = 0
                _max_nav = max_chapters + 4  # 每章导航一次 + 余量

                while _nav_count < _max_nav:
                    _nav_count += 1
                    _url = f"https://fanqienovel.com/reader/{book_id}"
                    if _target_item:
                        _url += f"?itemId={_target_item}"

                    # 捕获本次导航触发的全部 reader/full 响应（pre/next 预加载）
                    _batch: List[dict] = []

                    async def _on_resp(_resp):
                        if "api/reader/full" not in _resp.url:
                            return
                        try:
                            _b = await _resp.text()
                        except Exception:
                            return
                        if not _b or len(_b) < 200:
                            return
                        try:
                            _cd = (json.loads(_b).get("data", {}) or {}).get("chapterData", {}) or {}
                        except Exception:
                            return
                        if _cd:
                            _batch.append(_cd)

                    page.on("response", _on_resp)
                    try:
                        async with page.expect_response(
                            lambda r: "api/reader/full" in r.url,
                            timeout=25000,
                        ) as _ri:
                            await page.goto(_url, wait_until="domcontentloaded", timeout=25000)
                        await _ri.value
                        # 等待 pre/next 预加载请求全部到达
                        await asyncio.sleep(3.0)
                    except Exception as _e:
                        logger.warning(f"[Playwright明文] 第{_nav_count}次导航失败: {_e}")
                        await asyncio.sleep(1.0)
                    page.remove_listener("response", _on_resp)

                    # 合并本次捕获
                    for _cd in _batch:
                        _cid = _cd.get("itemId")
                        if not _cid or _cid in _collected:
                            continue
                        # order 字段可能是字符串（'2'）或数字，统一归一化
                        try:
                            _order = int(_cd.get("order") or _cd.get("realChapterOrder") or 0)
                        except (TypeError, ValueError):
                            _order = 0
                        _collected[_cid] = {
                            "itemId": _cid,
                            "bookId": _cd.get("bookId", book_id),
                            "bookName": _cd.get("bookName", ""),
                            "author": _cd.get("author", ""),
                            "title": _cd.get("title", ""),
                            "content": _cd.get("content", ""),
                            "needPay": _cd.get("needPay"),
                            "order": _order,
                        }

                    # 检查是否收集齐 1..max_chapters
                    _orders = {c["order"] for c in _collected.values()}
                    if all(o in _orders for o in range(1, max_chapters + 1)):
                        logger.info(
                            f"[Playwright明文] 前{max_chapters}章已收集齐（第{_nav_count}次导航）"
                        )
                        break

                    # 更新导航目标：order == 目标+1 的章（保持逐章前进）
                    _next_order = _target_order + 1
                    _cand = [c for c in _collected.values() if c["order"] == _next_order]
                    if not _cand:
                        logger.info(
                            f"[Playwright明文] 无 order={_next_order} 章节，"
                            f"链终止（第{_nav_count}次导航）"
                        )
                        break
                    _next_ch = _cand[0]
                    if _next_ch["needPay"] in (1, "1", True):
                        logger.info(f"[Playwright明文] order={_next_order} 章付费，停止")
                        break
                    _target_item = _next_ch["itemId"]
                    _target_order = _next_order

                    # V22.6: 模拟真实阅读节奏——滚动 + 随机停留
                    try:
                        for _s in range(random.randint(1, 2)):
                            await page.mouse.wheel(0, random.randint(300, 900))
                            await asyncio.sleep(random.uniform(0.3, 0.8))
                    except Exception as _suppressed_err:
                        logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
                    await asyncio.sleep(random.uniform(1.0, 2.5))

                # 按 order 排序，取前 max_chapters 章
                chapters = sorted(_collected.values(), key=lambda c: c["order"])
                chapters = chapters[:max_chapters]
                for _i, _ch in enumerate(chapters, 1):
                    logger.info(
                        f"[Playwright明文] #{_i} order={_ch['order']} itemId={_ch['itemId']} "
                        f"书名={_ch['bookName'][:15]!r} 章名={_ch['title'][:20]!r} "
                        f"content={len(_ch['content'])}字符 needPay={_ch['needPay']}"
                    )
        except Exception as _e:
            logger.error(f"[Playwright明文] 抓取失败 book_id={book_id}: {_e}")
            return None
        return chapters or None

    async def _harvest_plaintext_anchors_via_playwright(
        self, max_books: int = 2, max_chapters: int = 10
    ) -> Dict:
        """
        V22.5: Playwright 明文锚点采集 → 精确映射（前十章免费章节明文）。

        证据链：chapterData 的 bookName/author/title 是页面明文（与详情页
        <title> 同级证据，但篇幅更大），与榜单加密文本（bookName/author）
        对比即可精确定位每个 PUA 码点的真实字符——不受字形哈希碰撞、
        渲染形近误判影响。这是字体轮换后重建映射的**精确锚点**。

        步骤：
          1. 带 cookie 榜单 JSON API 拿前 N 本书（加密 bookName/author + firstChapterItemId）
          2. 每本 Playwright 拿前十章明文（_fetch_chapter_plaintext_via_playwright）
          3. 明文 vs 加密对比建映射（_compare_and_map）
          4. 合并进动态表：白名单永不覆盖；裁决键一致跳过/不一致告警保留裁决值；
             其他键明文证据强度最高，允许覆盖旧映射
          5. 用明文 bookName 校验现有映射正确性（解密 vs 明文，统计错误码点）

        Returns:
            {"books": n, "chapters": n, "new_mappings": n,
             "mismatch": n, "conflicts": [{"pua": code, "plain": ch, "adjudicated": ch}, ...]}
        """
        _stats: Dict = {"books": 0, "chapters": 0, "new_mappings": 0, "mismatch": 0, "conflicts": []}
        try:
            # V22.5: 节流——Playwright 成本高，两次采集至少间隔 30 分钟
            _elapsed = time.time() - getattr(self, "_last_plaintext_harvest_ts", 0.0)
            if self._last_plaintext_harvest_ts > 0 and _elapsed < 1800:
                logger.info(
                    f"[明文锚点] 距上次采集 {_elapsed / 60:.0f} 分钟，节流跳过（<30 分钟）"
                )
                return _stats
            self._last_plaintext_harvest_ts = time.time()

            from app.services.glyph_hash_engine import (
                VERIFIED_PUA_MAP as _WL,
                ADJUDICATED_PUA_MAP as _ADJ,
            )

            # ---- 1. 榜单 JSON API：拿原始字段（含 firstChapterItemId） ----
            _raw_books: List[dict] = []
            for _gm, _rm, _cat in (("1", "2", "257"), ("1", "2", "261")):
                _api_url = f"{self.BASE_URL}/api/rank/category/list"
                _params = {
                    "app_id": "2503", "rank_list_type": "3", "category_id": _cat,
                    "gender": _gm, "limit": "10", "offset": "0",
                    "rank_version": "", "rankMold": _rm,
                }
                _headers = self._get_fanqie_headers({
                    "Referer": f"{self.BASE_URL}/rank/{_gm}_{_rm}_{_cat}",
                    "Accept": "application/json",
                })
                async with httpx.AsyncClient(timeout=20.0, verify=_SHARED_SSL_CONTEXT) as _c:
                    _r = await _c.get(_api_url, params=_params, headers=_headers)
                if _r.status_code == 200 and _r.text:
                    _bl = _r.json().get("data", {}).get("book_list", []) or []
                    _raw_books.extend(_bl)
                if len(_raw_books) >= max_books * 2:
                    break
            if not _raw_books:
                logger.warning("[明文锚点] 榜单 JSON API 无数据，跳过明文采集")
                return _stats

            # ---- 2+3. 逐本 Playwright 明文 + 对比建映射 ----
            for _b in _raw_books[:max_books]:
                _book_id = str(_b.get("bookId", ""))
                _enc_name = _b.get("bookName", "")
                _enc_author = _b.get("author", "")
                _first_item = _b.get("firstChapterItemId") or None
                if not _book_id or not _enc_name:
                    continue
                _chapters = await self._fetch_chapter_plaintext_via_playwright(
                    _book_id, start_item_id=_first_item, max_chapters=max_chapters
                )
                if not _chapters:
                    continue
                _stats["books"] += 1
                _stats["chapters"] += len(_chapters)

                _plain_name = _chapters[0].get("bookName", "")
                _plain_author = _chapters[0].get("author", "")
                _mapping: Dict[str, str] = {}
                if _plain_name:
                    self._compare_and_map(_enc_name, _plain_name, _mapping, force_override=True)
                if _plain_author and _enc_author:
                    self._compare_and_map(_enc_author, _plain_author, _mapping, force_override=True)

                # ---- 4. 合并进动态表（保护语义与 _post_sync_pua_fix 一致） ----
                _dyn = self._load_dynamic_mapping()
                _written = 0
                for _pua, _val in _mapping.items():
                    if len(_pua) != 1 or _pua in _WL:
                        continue
                    if _pua in _ADJ:
                        if _dyn.get(_pua) == _val:
                            continue
                        # 明文锚点与裁决值冲突：裁决同为明文证据，冲突极少见，
                        # 保守保留裁决值并告警（若持续冲突说明字体轮换，走轮换流程）
                        _stats["conflicts"].append({
                            "pua": f"U+{ord(_pua):04X}", "plain": _val,
                            "adjudicated": _ADJ[_pua],
                        })
                        continue
                    if _dyn.get(_pua) != _val:
                        _dyn[_pua] = _val
                        _written += 1
                if _written:
                    self._save_dynamic_mapping(_dyn)
                _stats["new_mappings"] += _written

                # ---- 5. 明文 bookName 校验现有映射正确性 ----
                _decoded = self._decrypt_text(_enc_name)
                if _plain_name and _decoded != _plain_name:
                    _mm = 0
                    for _i, _ch in enumerate(_plain_name):
                        _ec = _enc_name[_i] if _i < len(_enc_name) else ""
                        if _ec and _ec != _ch and 0xE000 <= ord(_ec) <= 0xF8FF:
                            _mm += 1
                    _stats["mismatch"] += _mm
                    logger.warning(
                        f"[明文锚点] {_book_id} 解密书名 {_decoded!r} != 明文 {_plain_name!r} "
                        f"（{_mm} 个 PUA 码点不一致，已由对比法修正 {_written} 个）"
                    )
                logger.info(
                    f"[明文锚点] {_book_id} {_plain_name[:12]!r}: "
                    f"{len(_chapters)} 章, 建映射 {len(_mapping)}, 写库 {_written}"
                )
        except Exception as _e:
            logger.error(f"[明文锚点] 采集异常: {_e}")
        return _stats

    async def _fetch_ranking_via_json_api(
        self, gender: str, rank_mold: str, category_id: int, category_name: str
    ) -> Optional[List[BookInfo]]:
        """
        V22.0 重构：使用 Web 端验证过的 API 参数，确保 100% 与 fanqienovel.com 页面数据一致。
        - 参数对齐: app_id=2503, rank_list_type=3, rankMold=2(阅读)/1(新书)
        - 分页拉取: offset 0/10/20, limit 10, 共 30 本
        - 作为唯一主通道，替代 snssdk（返回移动端数据，与 Web 端不一致）
        """
        api_url = f"{self.BASE_URL}/api/rank/category/list"
        # V22.0: 使用 Web 端验证过的参数，确保与 fanqienovel.com 页面数据 100% 一致
        # app_id=2503, rank_list_type=3 (固定), rankMold 区分榜单类型
        base_params = {
            "app_id": "2503",
            "rank_list_type": "3",
            "category_id": category_id,
            "gender": gender,
            "limit": "10",
            "rank_version": "",
            "rankMold": rank_mold,
        }
        # ===== 注入 cookie：登录态获取完整数据，避免 PUA 加密字符 =====
        headers = self._get_fanqie_headers({
            "Referer": f"{self.BASE_URL}/rank/{gender}_{rank_mold}_{category_id}",
            "Accept": "application/json",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        })

        try:
            # ===== 分页拉取 30 本（3 页 × 10） =====
            book_items = []
            for offset in (0, 10, 20):
                # V22.6: 风控退避——连续失败时按健康度延迟休眠
                await self._risk_backoff()
                params = {**base_params, "offset": str(offset)}
                response = await self.client.get(api_url, params=params, headers=headers, timeout=15)
                _body_ok = bool(response.text and len(response.text) > 100)
                self._risk_feedback(response.status_code, body_ok=_body_ok)
                if response.status_code != 200:
                    logger.warning(f"[JSON API] 状态码异常: {response.status_code}, offset={offset}")
                    break

                data = response.json()
                if data.get("code") != 0:
                    if offset == 0:
                        logger.warning(f"[JSON API] 返回 code!=0: {str(data)[:200]}")
                    break

                # 提取书籍列表
                page_data = data.get("data", {})
                items = page_data.get("book_list", []) if isinstance(page_data, dict) else []
                if not items:
                    break
                book_items.extend(items)
                if len(items) < 10:
                    break
                # V22.6: 分页间随机间隔（0.6-1.5s），打破固定频率
                await asyncio.sleep(random.uniform(0.6, 1.5))

            if not book_items:
                logger.warning(f"[JSON API] 返回空书籍列表 【{category_name}】")
                return None

            # 截断为 30 本（避免共享分类返回超量数据）
            book_items = book_items[:30]

            books = []
            for rank, item in enumerate(book_items, 1):
                try:
                    # V18.9: JSON API 在 Cookie 过期时仍返回 PUA 加密文本
                    # 必须经过 _decrypt_text 解码（对明文是安全的 no-op）
                    book_id = str(item.get("bookId", item.get("book_id", item.get("id", ""))))
                    title = self._decrypt_text(item.get("bookName", item.get("book_name", item.get("title", ""))))
                    author = self._decrypt_text(item.get("author", item.get("author_name", "")))
                    cover = item.get("thumbUri", item.get("thumb_url", item.get("cover", "")))
                    words = item.get("wordNumber", item.get("word_count", item.get("words", 0)))
                    popularity = item.get("read_count", item.get("popularity", ""))
                    rank_pos = item.get("currentPos", rank)
                    # V23.x: 简介必须从 abstract 字段提取（lastChapterTitle 是章节标题，不得写入 description）
                    abstract = self._decrypt_text(
                        item.get("abstract", "") or item.get("intro", "") or item.get("book_abstract", "")
                    )
                    last_chapter = item.get("lastChapterTitle") or item.get("last_chapter") or ""
                    # V22.10: 连载状态/排名差接口都有，只是键名是 camelCase。
                    # 原注释"JSON API 不直接返回状态"是错的（2026-10-02 探针实证
                    # 返回 creationStatus="1"、rankPosDiff），据此把全部书硬标成
                    # "连载中"、把涨跌硬标成 "stable"。
                    status_raw = item.get("creationStatus") or item.get("creation_status")
                    # T-106：分类优先样本自带值（请求参数只是兜底）
                    item_category = item.get("category") or item.get("category_name") or ""
                    item_category = item_category.strip() if isinstance(item_category, str) else ""
                    try:
                        rank_diff = int(item.get("rankPosDiff") or item.get("rank_pos_diff") or 0)
                    except (TypeError, ValueError):
                        rank_diff = 0

                    # V18.9: 不因解码失败跳过书籍——保留原始PUA文本，后处理修正
                    raw_title = item.get("bookName", item.get("book_name", item.get("title", "")))
                    if not title and not raw_title:
                        continue
                    if not title and raw_title:
                        title = raw_title

                    # 数值清洗（V22.10: 走统一的"人读数值"解析器，
                    # re.sub(r'[^\d]') 会把 "16.5万" 读成 165）
                    words = _parse_human_readable_number(words)
                    heat_val = _parse_human_readable_number(popularity)

                    books.append(BookInfo(
                        id=f"fanqie_{book_id}",
                        rank=rank_pos,
                        name=title,
                        author=author,
                        # T-106：样本自带的分类优先；请求参数只是兜底
                        category=item_category or category_name,
                        # T-104：章名不是子分类——它有自己的字段
                        sub_category=None,
                        last_chapter_title=last_chapter or None,
                        words=words,
                        # T-106：状态只认平台原值；缺值=未知（原来缺值被判成"已完结"）
                        status=_status_from_raw(status_raw),
                        platform=self.PLATFORM,
                        heat=heat_val,
                        heat_trend="up" if rank_diff > 0 else ("down" if rank_diff < 0 else "stable"),
                        rank_pos_diff=rank_diff,
                        # T-104：heat_val 是**在读**，不是周点击（平台不给周点击）
                        weekly_clicks=None,
                        # V22.10 去编造：接口没有收藏/评分字段（见上）
                        collection_count=0,
                        rating=0.0,
                        # T-106：标签跟着真实分类走（样本分类优先）
                        tags=[item_category or category_name],
                        description=abstract[:200] if abstract else None,
                        cover_url=cover if cover else None,
                    ))
                except Exception as item_err:
                    logger.warning(f"[JSON API] 第 {rank} 本书解析失败，跳过: {item_err}")
                    continue

            return books if books else None

        except Exception as e:
            logger.error(f"[JSON API] 请求异常 【{category_name}】: {e}")
            return None

    async def _fetch_ranking_page(self, gender: str, rank_mold: str, category_id: int) -> Optional[str]:
        """抓取番茄小说榜单 SSR 页面"""
        # 添加 limit=30 参数获取完整30本书（默认只返回10本）
        url = f"{self.BASE_URL}/rank/{gender}_{rank_mold}_{category_id}?limit=30"
        logger.info(f"正在抓取番茄榜单: {url}")
        try:
            # ===== 注入 cookie：登录态获取完整 SSR HTML =====
            headers = self._get_fanqie_headers({
                "Referer": f"{self.BASE_URL}/",
                "Sec-Fetch-Site": "same-origin",
            })
            response = await self.client.get(url, headers=headers)
            response.raise_for_status()
            return response.text
        except Exception as e:
            logger.error(f"抓取番茄榜单页面失败 {url}: {e}")
            return None

    def _parse_ranking_data(self, html: str) -> Optional[list]:
        """从 SSR 页面中解析榜单数据"""
        try:
            # 找到 __INITIAL_STATE__ 的起始位置
            start_marker = '__INITIAL_STATE__='
            start_idx = html.find(start_marker)
            if start_idx == -1:
                logger.error("未找到 window.__INITIAL_STATE__ 数据")
                return None

            json_start = start_idx + len(start_marker)
            # 跳过可能的空白字符
            while json_start < len(html) and html[json_start] in ' \t\n\r':
                json_start += 1

            # JSON 以 { 开始，找到匹配的 } 结束位置
            if json_start >= len(html) or html[json_start] != '{':
                logger.error("__INITIAL_STATE__ 后未找到 JSON 起始 {")
                return None

            # 使用括号匹配找到完整的 JSON 对象
            depth = 0
            in_string = False
            escape_next = False
            json_end = json_start

            for i in range(json_start, len(html)):
                char = html[i]
                if escape_next:
                    escape_next = False
                    continue
                if char == '\\' and in_string:
                    escape_next = True
                    continue
                if char == '"' and not escape_next:
                    in_string = not in_string
                    continue
                if in_string:
                    continue
                if char == '{':
                    depth += 1
                elif char == '}':
                    depth -= 1
                    if depth == 0:
                        json_end = i + 1
                        break

            json_str = html[json_start:json_end]
            # 修复 JavaScript undefined 值（Python json 不支持）
            # 例如 "pos_category_id":undefined → "pos_category_id":null
            import re as _re
            json_str = _re.sub(r'(?<=:)\s*undefined(?=[,\}\]])', ' null', json_str)
            data = json.loads(json_str)
            book_list = data.get('rank', {}).get('book_list', [])
            if not book_list:
                # 尝试其他可能的键名
                rank_data = data.get('rank', {})
                for k in ('readRankList', 'newRankList', 'score_list', 'top_list'):
                    alt_list = rank_data.get(k, [])
                    if alt_list and isinstance(alt_list, list):
                        logger.info(f"[SSR解析] book_list 为空，从 rank.{k} 获取到 {len(alt_list)} 本书")
                        book_list = alt_list
                        break
            return book_list
        except json.JSONDecodeError as e:
            logger.error(f"解析 JSON 数据失败: {e}")
            return None
        except Exception as e:
            logger.error(f"解析榜单数据失败: {e}")
            return None

    async def get_ranking(
        self,
        rank_type: str = "阅读榜",
        gender: str = "male",
        category: str = "玄幻脑洞",
    ) -> List[BookInfo]:
        """
        获取番茄小说榜单（双通道: Playwright 主通道 + HTTP 降级）

        参数:
            rank_type: 榜单类型 ("阅读榜" 或 "新书榜")
            gender: 性别频道 ("male" 或 "female")
            category: 分类名称 (如 "玄幻脑洞", "西方奇幻" 等)
        """
        # 参数映射
        gender_code = self.GENDER_MAP.get(gender, "1")
        rank_mold = self.RANK_MOLD_MAP.get(rank_type, "2")

        # 获取分类ID
        category_map = self.CATEGORY_MAP.get(gender, self.CATEGORY_MAP["male"])
        category_id = category_map.get(category)
        if category_id is None:
            logger.warning(f"[榜单] ❌ 未知分类: {gender}/{category}，使用默认分类 257 (玄幻脑洞)")
            category_id = 257
            category = "玄幻脑洞"

        # V18.1 增强日志：打印完整请求 URL 便于排查分类映射问题
        rank_url = f"https://fanqienovel.com/rank/{gender_code}_{rank_mold}_{category_id}"
        logger.info(f"[榜单] 🔍 开始抓取 【{gender}/{category}】 (ID: {category_id}), URL: {rank_url}")

        # ============ 主通道: Playwright 真实浏览器拦截（唯一能获取正确排名的通道） ============
        book_list = None
        html = None

        try:
            pw_result = await async_scrape_fanqie_ranking(
                rank_type=rank_type,
                gender=gender,
                category=category,
                timeout_ms=60000,
            )
            if pw_result and pw_result.get("book_list"):
                book_list = pw_result["book_list"]
                logger.info(f"[Playwright → get_ranking] 主通道成功, 来源: {pw_result['source']}, 书籍数: {len(book_list)}")
            else:
                logger.warning(f"[Playwright → get_ranking] 返回空数据, 【{category}】")
        except Exception as e:
            logger.warning(f"[Playwright → get_ranking] 主通道异常: {e}")

        # ============ V18.5c: JSON API 明文数据补充 ============
        _json_api_names = {}  # bookId → plain_text_name
        _json_api_books = None  # 保存 JSON API 的 BookInfo 列表
        try:
            api_books = await self._fetch_ranking_via_json_api(gender_code, rank_mold, category_id, category)
            if api_books:
                _json_api_books = api_books
                for ab in api_books:
                    _bid = ab.book_id if hasattr(ab, 'book_id') else ''
                    _bname = ab.title if hasattr(ab, 'title') else ''
                    if _bid and _bname:
                        _json_api_names[_bid] = _bname
                logger.info(f"[V18.5c] JSON API 获取 【{category}】 {len(_json_api_books)} 本书（明文名）")
        except Exception as e:
            logger.warning(f"[V18.5c] JSON API 异常: {e}")

        # ============ 降级通道: HTTP 请求 + SSR 解析 ============
        if not book_list:
            logger.info(f"[HTTP 降级] 前两个通道均未获取数据, 回退到 HTTP 抓取...")
            html = await self._fetch_ranking_page(gender_code, rank_mold, category_id)
            if not html:
                logger.warning(f"[HTTP] ❌ 全部通道失败 【{category}】(URL: {rank_url})，回退到模拟数据")
                return self._get_fallback_data(rank_type, gender, category)

        # ====== V22.3 统一字体变更检测（含 Playwright 主通道） ======
        # 原缺陷：字体检测仅在 `if html:` 分支运行，Playwright 主通道成功时
        # html 为 None，检测永不触发 → 主通道永远用旧映射解密。
        # 现在先调用统一入口（300s 节流），字体轮换时强制重建。
        try:
            await self.ensure_mapping_fresh(max_age_seconds=300)
        except Exception as _ef_e:
            logger.debug(f"[V18.3] 统一字体检测跳过: {_ef_e}")

        # ====== V18.3 零开销字体变更检测（HTTP 降级路径补充） ======
        # 从已获取的 ranking HTML 中提取字体 hash（零额外 HTTP 请求，~1ms）
        # 与缓存指纹比较，字体变了才重建映射，保证 100% 准确性
        _font_changed = False
        try:
            if html:
                import re as _re
                _font_urls = _re.findall(
                    r'(https://[^/]+/obj/awesome-font/c/[a-f0-9]+\.woff2)',
                    html
                )
                if _font_urls:
                    from app.services.font_detector import font_detector as _fd
                    _current_hash = await _fd.extract_font_fingerprint(html)
                    _cached_hash = _fd._last_fingerprint.get('font_hash', '')
                    if _cached_hash and _current_hash != _cached_hash:
                        _font_changed = True
                        logger.warning(f"[V18.3] 字体变更! 旧:{_cached_hash[:16]}... 新:{_current_hash[:16]}...")
                        from app.services.font_detector import mapping_rebuilder as _rb
                        _result = await _rb.rebuild_via_font_ocr(_font_urls[:2])
                        if _result.get("success"):
                            self._static_mapping = self._load_pua_mapping()
                            _dm = self._load_dynamic_mapping()
                            # 动态映射优先于静态映射（动态是实时构建的，静态可能过时）
                            self._pua_mapping = {**self._static_mapping, **_dm}
                            logger.info(f"[V18.3] 映射重建完成，共 {len(self._pua_mapping)} 个")
                            # V18.9: 映射重建后自动刷新 ranking_books 存量数据
                            asyncio.get_event_loop().call_soon(
                                lambda: asyncio.ensure_future(
                                    self._refresh_ranking_books_pua(self._pua_mapping)
                                )
                            )
                        _fd._last_fingerprint = {"font_hash": _current_hash}
                        _fd._save_fingerprint({"font_hash": _current_hash, "font_urls": list(set(_font_urls)), "check_time": __import__('datetime').datetime.now().isoformat()})
                    elif not _cached_hash:
                        _fd._last_fingerprint = {"font_hash": _current_hash}
                        _fd._save_fingerprint({"font_hash": _current_hash, "font_urls": list(set(_font_urls)), "check_time": __import__('datetime').datetime.now().isoformat()})
        except Exception as _e:
            logger.debug(f"[V18.3] 字体内联检测跳过: {_e}")

        # 解析数据 (仅当 Playwright 未获取到数据时才从 HTML 解析)
        if not book_list:
            book_list = self._parse_ranking_data(html)
            if not book_list:
                logger.warning("解析榜单数据失败，回退到模拟数据")
                return self._get_fallback_data(rank_type, gender, category)

        # V18.3 性能优化：字体未变 且 映射充足 且 无未映射PUA字符 → 跳过重建
        # V19.0 增强：检查当前 book_list 中是否存在未映射的 PUA 字符
        _PUA_S, _PUA_E = 0xE000, 0xF8FF
        _unmapped_pua_count = 0
        _total_pua_count = 0
        for _bk in book_list[:10]:  # 抽样检查前10本
            for _field in ('bookName', 'author', 'abstract'):
                _txt = _bk.get(_field, '')
                for _ch in _txt:
                    if _PUA_S <= ord(_ch) <= _PUA_E:
                        _total_pua_count += 1
                        if _ch not in self._pua_mapping:
                            _unmapped_pua_count += 1

        # 动态映射文件是否存在（不存在说明从未成功构建过）
        _dyn_exists = bool(self._load_dynamic_mapping())

        _skip_rebuild = (
            (not _font_changed)
            and len(self._pua_mapping) > 200
            and _unmapped_pua_count == 0
            and _dyn_exists
        )
        if _skip_rebuild:
            logger.debug(f"[PUA映射] 字体未变+映射充足({len(self._pua_mapping)}个)+无未映射PUA，跳过重建")
        else:
            _reasons = []
            if _font_changed:
                _reasons.append("字体变更")
            if len(self._pua_mapping) <= 200:
                _reasons.append(f"映射不足({len(self._pua_mapping)}个)")
            if _unmapped_pua_count > 0:
                _reasons.append(f"{_unmapped_pua_count}/{_total_pua_count}个PUA未映射")
            if not _dyn_exists:
                _reasons.append("动态映射文件缺失")
            logger.info(f"[PUA映射] 需要重建: {', '.join(_reasons)}")

        if not _skip_rebuild:
            # 动态生成映射表
            logger.info(f"开始生成动态PUA映射表，共 {len(book_list)} 本书...")
            try:
                dynamic_mapping = await self._build_dynamic_mapping(book_list)
                logger.info(f"动态映射表生成完成，共 {len(dynamic_mapping)} 个映射")

                # v9.7 双缓冲原子更新：先在副本上完成所有计算，再一次性替换指针
                # 防止 _decrypt_text 在映射表更新过程中读到不完整的状态

                # 合并已有的动态映射（跨分类累积），而非覆盖
                # 同步多个分类时，每个分类的书籍包含不同的 PUA 字符，必须累积
                # 安全保护：不覆盖已有的中文字符映射（防止对比法对齐偏移导致错误覆盖）
                existing_dynamic = self._load_dynamic_mapping()
                merged_dynamic = dict(existing_dynamic)  # 以已有映射为基础
                for k, v in dynamic_mapping.items():
                    existing_v = merged_dynamic.get(k)
                    if existing_v and len(existing_v) == 1 and '一' <= existing_v <= '鿿':
                        # 已有中文字符映射
                        if self._font_change_detected:
                            # V22.3: 字体已轮换，旧映射作废，直接覆盖
                            if existing_v != v:
                                logger.debug(
                                    f"[PUA映射合并] 字体轮换覆盖映射 U+{ord(k):04X} "
                                    f"-> '{v}'（旧值 '{existing_v}' 已作废）"
                                )
                            merged_dynamic[k] = v
                        elif existing_v != v:
                            # 字体未变：保留旧值，防止对比法对齐偏移误覆盖
                            logger.debug(
                                f"[PUA映射合并] 保留已有映射 U+{ord(k):04X} "
                                f"-> '{existing_v}'（新映射建议 '{v}'）"
                            )
                    else:
                        # V22.5: 裁决键（ASCII 裁决值如 E408 'o'）字体未变时
                        # 不得被 _build_dynamic_mapping 的新映射覆盖——对比法/OCR
                        # 结果可能含哈希字典错值（E408 'c'、E45A 's'、E496 'c'）。
                        # 裁决值由 _restore_whitelist_mapping 自愈维护。
                        if (
                            not self._font_change_detected
                            and k in FanqieCrawler.ADJUDICATED_PUA_MAP
                            and existing_v != FanqieCrawler.ADJUDICATED_PUA_MAP[k]
                        ):
                            logger.debug(
                                f"[PUA映射合并] 裁决键保留 U+{ord(k):04X} "
                                f"'{existing_v}'（新映射建议 '{v}'）"
                            )
                            continue
                        merged_dynamic[k] = v
                if len(merged_dynamic) > len(existing_dynamic):
                    logger.info(f"[PUA映射] 跨分类累积: {len(existing_dynamic)} → {len(merged_dynamic)} (新增 {len(merged_dynamic) - len(existing_dynamic)})")

                new_mapping = {**self._static_mapping, **merged_dynamic}
                self._pua_mapping = new_mapping  # 原子化指针替换（Python GIL 保证）

                # 缓存合并后的动态映射到文件
                if merged_dynamic:
                    self._save_dynamic_mapping(merged_dynamic)
            except Exception as e:
                logger.warning(f"动态映射表生成失败，使用已有映射: {e}")

        # 转换为 BookInfo
        books = []
        if _json_api_books and len(_json_api_books) >= len(book_list or []):
            # V18.5b→V18.9: JSON API 数量 >= Playwright 时才使用（防止不完整数据覆盖完整数据）
            books = _json_api_books
            logger.info(f"[V18.9] 使用 JSON API BookInfo {len(books)} 本（>= Playwright {len(book_list or [])} 本）")
        else:
            # 仅当 JSON API 不可用时才使用 Playwright 解密数据
            for _pos, item in enumerate(book_list, 1):
                try:
                    book_id = str(item.get('bookId', ''))
                    book_name = self._decrypt_text(item.get('bookName', ''))
                    author = self._decrypt_text(item.get('author', ''))
                    cover_url = item.get('thumbUri', '')
                    if cover_url and not cover_url.startswith('http'):
                        cover_url = f"https://p3-sign.toutiaoimg.com/tos-cn-i-0000/{cover_url}~tplv-tt-cs0:640:360.jpeg"
                    description = self._decrypt_text(item.get('abstract', ''))
                    words = _parse_human_readable_number(item.get('wordNumber', '0'))
                    # V22.10: 走容错解析器而不是 int()——透传后 read_count 可能是
                    # ""（接口偶尔不给），int("") 会抛并被单本 except 吞掉，
                    # 表现为"这个分类莫名其妙少了几本"。
                    heat = _parse_human_readable_number(
                        item.get('read_count') or item.get('readCount') or 0
                    )
                    status_raw = item.get('creationStatus') or item.get('creation_status')
                    # T-106：状态只认平台原值；缺值=未知（原来 str(... or '0') 把缺值
                    # 变成 "0" → 判成"已完结"，属凭空断言）
                    status = _status_from_raw(status_raw)
                    last_chapter = item.get('lastChapterTitle', '')
                    rank = _parse_human_readable_number(item.get('currentPos', 0)) or _pos
                    try:
                        rank_change = int(item.get('rankPosDiff') or item.get('rank_pos_diff') or 0)
                    except (TypeError, ValueError):
                        rank_change = 0

                    if rank_change > 0:
                        heat_trend = "up"
                    elif rank_change < 0:
                        heat_trend = "down"
                    else:
                        heat_trend = "stable"

                    # T-104：last_chapter 是章名，不是子分类
                    _sub_cat, _last_ch = split_sub_category_and_last_chapter(None, last_chapter)
                    book = BookInfo(
                        id=f"fanqie_{book_id}",
                        rank=rank,
                        name=book_name,
                        author=author,
                        category=category,
                        sub_category=_sub_cat,
                        last_chapter_title=_last_ch,
                        words=words,
                        status=status,
                        platform=self.PLATFORM,
                        heat=heat,
                        heat_trend=heat_trend,
                        rank_pos_diff=rank_change,
                        # T-104：heat 是**在读**，不是周点击
                        weekly_clicks=None,
                        # V22.10 去编造：番茄榜单接口既不给收藏也不给评分，
                        # 原来这里写 heat//2 与 8.0+(20-名次)*0.05，等于把名次
                        # 换算成"评分"给用户看。现在一律留空(0)，界面显示"平台未提供"。
                        collection_count=0,
                        rating=0.0,
                        tags=[category],
                        description=description[:200] if description else None,
                        cover_url=cover_url if cover_url else None,
                    )
                    books.append(book)
                except Exception as e:
                    logger.warning(f"解析单本书籍数据失败: {e}")
                    continue

        # ===== V18.5 准确性兜底：用 JSON API 明文名修正解密结果 =====
        _fixed_count = 0
        if _json_api_names:
            for b in books:
                _bid = b.id.replace('fanqie_', '')
                if _bid in _json_api_names:
                    if b.name != _json_api_names[_bid]:
                        b.name = _json_api_names[_bid]
                        _fixed_count += 1
            if _fixed_count:
                logger.info(f"[V18.5] JSON API 修正 {_fixed_count} 本书名")
        
        # ===== V18.4 准确性兜底：对比法校验映射 =====
        # 检测两类错误：
        #   1. 未映射 PUA 字符（解密后仍为 PUA）
        #   2. 错误映射（解密后为错误汉字，如"国"→"金"、"花"→"方"）
        # 通过书籍详情页明文对比来修正映射，100% 准确
        _PUA_START, _PUA_END = 0xE000, 0xF8FF
        _needs_rebuild = False
        
        # 检测1: 未映射 PUA 字符
        for b in books:
            for ch in b.name:
                if _PUA_START <= ord(ch) <= _PUA_END:
                    _needs_rebuild = True
                    break
            if _needs_rebuild:
                break
        
        # 检测2: 错误映射（通过对比法校验）
        # 从 book_list 中取几本书，对比解密结果与详情页明文
        # V18.4b: 对比法校验（去掉 _has_pua 条件，因为所有 PUA 字符可能已被错误映射）
        if not _needs_rebuild and book_list and len(book_list) >= 3:
            try:
                import httpx as _httpx
                _sample_items = book_list[:5]
                _mismatch_found = False
                async with _httpx.AsyncClient(timeout=10.0, verify=_SHARED_SSL_CONTEXT) as _client:
                    for _item in _sample_items:
                        _bid = str(_item.get('bookId', ''))
                        _enc_name = _item.get('bookName', '')
                        _dec_name = self._decrypt_text(_enc_name)
                        if not _bid or not _enc_name:
                            continue
                        # V18.4b: 不再检查 _has_pua，直接对比解密结果与明文
                        try:
                            _detail = await _client.get(
                                f"https://fanqienovel.com/page/{_bid}",
                                headers={'User-Agent': 'Mozilla/5.0'},
                                follow_redirects=True, timeout=8
                            )
                            if _detail.status_code != 200:
                                continue
                            # 从 ld+json 提取明文书名
                            import re as _re2
                            _ld_matches = _re2.findall(
                                r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
                                _detail.text, _re2.DOTALL
                            )
                            for _ld_raw in _ld_matches:
                                try:
                                    _ld_data = __import__('json').loads(_ld_raw)
                                    _plain = _ld_data.get('name', '') or _ld_data.get('headline', '')
                                    if _plain:
                                        _plain = _plain.split('完整版')[0].split('在线免费阅读')[0].split('_番茄')[0].strip()
                                        # 对比：解密名 vs 明文名（允许长度不同，取较短的对比）
                                        if _plain and _dec_name != _plain:
                                            _cmp_len = min(len(_dec_name), len(_plain))
                                            if _cmp_len >= 3:  # 至少对比3个字符
                                                for _dc, _pc in zip(_dec_name[:_cmp_len], _plain[:_cmp_len]):
                                                    if _dc != _pc and _pc not in '·×' and _dc not in '·×':
                                                        _mismatch_found = True
                                                        logger.warning(f"[V18.4b] 映射错误! 解密:'{_dec_name[:10]}' vs 明文:'{_plain[:10]}'")
                                                        break
                                        break
                                except Exception as _suppressed_err:
                                    logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)
                            if _mismatch_found:
                                break
                        except:
                            continue
                if _mismatch_found:
                    _needs_rebuild = True
                    logger.warning(f"[V18.4b] 对比法检测到映射错误！触发对比法重建...")
            except Exception as _e:
                logger.debug(f"[V18.4b] 对比法校验跳过: {_e}")
        
        if _needs_rebuild:
            try:
                from app.services.font_detector import mapping_rebuilder as _rb
                # 优先使用对比法（100% 准确），降级到 OCR 法
                _result = await _rb.rebuild_via_comparison(max_books=30)
                if _result.get("success") and _result.get("new_mappings", 0) > 0:
                    self._static_mapping = self._load_pua_mapping()
                    _dm = self._load_dynamic_mapping()
                    # 动态映射优先于静态映射
                    self._pua_mapping = {**self._static_mapping, **_dm}
                    # 重新解密所有书籍
                    for b in books:
                        for _item in book_list:
                            if str(_item.get('bookId', '')) == b.id.replace('fanqie_', ''):
                                b.name = self._decrypt_text(_item.get('bookName', ''))
                                b.author = self._decrypt_text(_item.get('author', ''))
                                break
                    logger.info(f"[V18.4] 对比法重建完成，新增 {_result['new_mappings']} 个映射")
                else:
                    logger.warning(f"[V18.4] 对比法重建未产生新映射")
            except Exception as _e:
                logger.warning(f"[V18.4] 对比法重建失败，尝试 OCR 法: {_e}")
                try:
                    _extra = await self._build_dynamic_mapping(book_list)
                    if _extra:
                        _existing = self._load_dynamic_mapping()
                        # V22.5: OCR 法合并不得覆盖裁决键（详情页明文/多源证据
                        # 优先于 OCR 识别），防止 OCR 误判覆盖 E408 'o' 等裁决值。
                        from app.services.glyph_hash_engine import (
                            ADJUDICATED_PUA_MAP as _ADJ_OCR,
                            VERIFIED_PUA_MAP as _WL_OCR,
                        )
                        _ocr_protect = set(_ADJ_OCR) | set(_WL_OCR)
                        _extra = {k: v for k, v in _extra.items() if k not in _ocr_protect}
                        _merged = {**_existing, **_extra}
                        # 动态映射优先于静态映射
                        self._pua_mapping = {**self._static_mapping, **_merged}
                        self._save_dynamic_mapping(_merged)
                except Exception as _suppressed_err:
                    logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

        # ===== V20.0 最终修正：snssdk 搜索 API 明文兜底 =====
        # 经过 Playwright + PUA 解码 + JSON API 修正后，仍可能有残余 PUA 或错误映射
        # snssdk 搜索 API 返回明文，用书名搜索 + book_id 精确匹配修正
        _PUA_S2, _PUA_E2 = 0xE000, 0xF8FF
        _pua_books = [b for b in books if any(_PUA_S2 <= ord(c) <= _PUA_E2 for c in (b.name + b.author))]
        if _pua_books:
            logger.info(f"[V20.0] 检测到 {len(_pua_books)} 本书仍含 PUA 字符，启动 snssdk 明文修正")
            try:
                _search_url = f"{self.SNSSDK_BASE}/api/novel/channel/homepage/search/search/v1/"
                _sem2 = asyncio.Semaphore(5)

                def _strip_pua(text: str) -> str:
                    """去除 PUA 字符，保留可读部分作为搜索词"""
                    return ''.join(c for c in text if not (_PUA_S2 <= ord(c) <= _PUA_E2)).strip()

                async def _fix_one(book: 'BookInfo'):
                    bid = book.id.replace('fanqie_', '')
                    # 用去 PUA 后的书名搜索（snssdk 不支持 book_id 查询）
                    query = _strip_pua(book.name)
                    if len(query) < 2:
                        # 书名几乎全是 PUA，尝试用 author 搜索
                        query = _strip_pua(book.author)
                    if len(query) < 2:
                        return
                    async with _sem2:
                        try:
                            params = {**self.SNSSDK_COMMON_PARAMS, "q": query}
                            resp = await self.client.get(_search_url, params=params, timeout=8)
                            if resp.status_code != 200:
                                return
                            data = resp.json()
                            ret_data = data.get("data", {}).get("ret_data", [])
                            # 精确匹配 book_id
                            for item in ret_data:
                                if str(item.get("book_id", "")) == bid:
                                    plain_name = item.get("title", "").replace("<em>", "").replace("</em>", "")
                                    plain_author = item.get("author", "")
                                    if plain_name:
                                        book.name = plain_name
                                    if plain_author:
                                        book.author = plain_author
                                    return
                            # book_id 未匹配，取第一个结果（书名搜索通常第一个就是）
                            if ret_data:
                                plain_name = ret_data[0].get("title", "").replace("<em>", "").replace("</em>", "")
                                plain_author = ret_data[0].get("author", "")
                                if plain_name and not any(_PUA_S2 <= ord(c) <= _PUA_E2 for c in plain_name):
                                    book.name = plain_name
                                if plain_author:
                                    book.author = plain_author
                        except Exception as _suppressed_err:
                            logger.debug('[CrawlerSimple] Suppressed Exception: %s', _suppressed_err)

                await asyncio.gather(*[_fix_one(b) for b in _pua_books], return_exceptions=True)
                _still_pua = sum(1 for b in _pua_books if any(_PUA_S2 <= ord(c) <= _PUA_E2 for c in (b.name + b.author)))
                logger.info(f"[V20.0] snssdk 修正完成，剩余 PUA: {_still_pua}/{len(_pua_books)}")
            except Exception as _e20:
                logger.warning(f"[V20.0] snssdk 修正异常: {_e20}")

        # ===== V20.1: 解密后验证 — TitleVerifier 交叉校验 =====
        # 在所有修正（JSON API + 对比法 + snssdk）完成后，
        # 对仍含可疑字符（ASCII 在中文上下文中）的书名进行实际页面验证
        await self._verify_titles_post_decrypt(books)

        # ===== V20.2: 词汇级解密验证（仅书名） =====
        # 在所有修正完成后，对书名进行词汇合法性检测
        # 只检测书名，不检测作者名（作者名不需要遵循词汇逻辑）
        try:
            from app.services.vocabulary_validator import get_vocabulary_validator
            validator = get_vocabulary_validator()
            validation_results = validator.validate_books(books)
            if validation_results:
                validator.log_warnings(validation_results)
        except Exception as e:
            logger.warning(f"[V20.2] 词汇验证异常（非致命）: {e}")

        # V18.2: 去掉分类间延迟，Semaphore(20) 已控制并发节奏
        logger.info(f"番茄 {rank_type} ({gender}/{category}) 真实爬取完成，共 {len(books)} 本")
        return books

    async def get_ranking_fast(
        self,
        rank_type: str = "阅读榜",
        gender: str = "male",
        category: str = "玄幻脑洞",
        shared_context=None,
    ) -> Optional[List[BookInfo]]:
        """
        V22.1 重构：废弃 snssdk（返回移动端数据，与 Web 端不一致），
        统一使用 Playwright 浏览器内抓取，确保 100% 与 fanqienovel.com 页面数据一致。

        通道:
          1. Playwright 浏览器内抓取 — 拦截 XHR + 提取 SSR + 滚动加载，100% Web 端数据
          2. 失败 → 返回 None，由调用方处理

        V22.2: 支持 shared_context（批量同步时复用共享浏览器，避免每分类启动独立 Chromium）。
        """
        # ===== V22.1: 统一使用 Playwright（100% Web 端数据） =====
        # snssdk API 返回移动端数据，与 Web 端不一致 → 已废弃
        # JSON API 需要 msToken + a_bogus 反爬参数 → 后端无法获取
        # Playwright 浏览器内抓取是唯一能保证 100% 匹配的方案
        # ===== V22.3: 解密前强制字体变更检测 =====
        # 原缺陷：本方法（主同步通道）完全没有字体变更检测，解密用的
        # 是启动时加载的旧映射。番茄轮换字体后同步结果必然错误。
        # 现在解密前先 ensure_mapping_fresh（带 300s 节流，74 分类只检测一次）。
        try:
            await self.ensure_mapping_fresh(max_age_seconds=300)
        except Exception as _mf_e:
            logger.warning(f"[快速通道] 字体检测跳过（非致命）: {_mf_e}")
        try:
            pw_result = await async_scrape_fanqie_ranking(
                rank_type=rank_type,
                gender=gender,
                category=category,
                timeout_ms=60000,
                shared_context=shared_context,
            )
            if pw_result and pw_result.get("book_list"):
                book_list = pw_result["book_list"]
                logger.info(f"[快速通道] 【{category}】Playwright 成功, 来源: {pw_result['source']}, {len(book_list)} 本")

                # 转换为 BookInfo 列表
                books = []
                _raw_books = []  # V22.4: (book_id, 原始PUA书名) 供详情页采样裁决
                for rank, item in enumerate(book_list, 1):
                    try:
                        book_id = str(item.get("bookId", item.get("book_id", item.get("id", ""))))
                        raw_title = item.get("bookName", item.get("book_name", item.get("title", "")))
                        title = self._decrypt_text(raw_title)
                        author = self._decrypt_text(item.get("author", item.get("author_name", "")))
                        cover = item.get("thumbUri", item.get("thumb_url", item.get("cover", "")))
                        words = item.get("wordNumber", item.get("word_count", item.get("words", 0)))
                        # V22.10 双写法兼容：接口原文是 read_count（明文数字），
                        # 同名 readCount 恒为 "0"，两者不是同一个量，顺序不能反。
                        popularity = (item.get("read_count") or item.get("popularity")
                                      or item.get("readCount") or "")
                        rank_pos = item.get("currentPos") or item.get("current_pos") or rank
                        rank_diff_raw = (item.get("rankPosDiff") if item.get("rankPosDiff") is not None
                                         else item.get("rank_pos_diff", 0))
                        status_raw = item.get("creation_status") or item.get("creationStatus")

                        # V22.4: 保留含 PUA 的原始书名（裁决差异键用）
                        if book_id and raw_title and any(
                            0xE000 <= ord(c) <= 0xF8FF for c in raw_title
                        ):
                            _raw_books.append((book_id, raw_title))

                        if not title:
                            if raw_title:
                                title = raw_title
                        if not title:
                            continue

                        # V22.10: 字数/在读统一走"人读数值"解析器。
                        # 原来的 re.sub(r'[^\d]') 会把 "16.5万" 读成 165。
                        words = _parse_human_readable_number(words)
                        heat_val = _parse_human_readable_number(popularity)

                        # V22.10: heat_trend 的类型契约是 up/down/stable
                        # （rankingApi.ts:32、DB 默认 'stable'），
                        # 原来直接 str(rank_pos_diff) 会把 "-2" 写进这一列。
                        try:
                            rank_diff = int(rank_diff_raw or 0)
                        except (TypeError, ValueError):
                            rank_diff = 0
                        heat_trend = "up" if rank_diff > 0 else ("down" if rank_diff < 0 else "stable")

                        # T-104：sub_category 只装真·子分类；章名进 last_chapter_title
                        _sub_cat, _last_ch = split_sub_category_and_last_chapter(
                            item.get("sub_category"), item.get("lastChapterTitle")
                        )
                        books.append(BookInfo(
                            id=f"fanqie_{book_id}",
                            rank=rank_pos,
                            name=title,
                            author=author,
                            category=category,
                            sub_category=_sub_cat,
                            last_chapter_title=_last_ch,
                            words=words,
                            # T-106：状态只认平台原值；缺值=未知（不默认"已完结"）
                            status=_status_from_raw(status_raw),
                            platform=self.PLATFORM,
                            heat=heat_val,
                            heat_trend=heat_trend,
                            rank_pos_diff=rank_diff,
                            # T-104：heat_val 是**在读**，不是周点击
                            # （原来拿它顶替，等于把在读当周点击写进库）
                            weekly_clicks=None,
                            collection_count=0,
                            # T-106：评分只取平台给的 score；没有/解析不了就是未知。
                            # 这条通道的输出也可能被直接塞进 RankingBook（rating 列非空），
                            # 所以未知在这里落成 0.0（界面显示「平台未提供」，不是 0 分）。
                            rating=_rating_from_raw(item.get("score")) or 0.0,
                            # 番茄这条通道不给标签，但 category 本身就是平台真实分类。
                            # 早先写 []，导致库里 1080/1110 本阅读榜标签为空，
                            # 题材胶囊只能回退到分类——从源头补上，别让下游猜。
                            tags=[category] if category else [],
                            description=self._decrypt_text(item.get("abstract") or item.get("description") or ""),
                            cover_url=cover,
                        ))
                    except Exception as e:
                        logger.warning(f"[快速通道] 解析书籍异常: {e}")
                        continue

                if books:
                    # V22.4: 详情页采样裁决差异键（含形近字误判的键）
                    try:
                        await self._adjudicate_mapping_suspects(_raw_books)
                    except Exception as _aj_e:
                        logger.warning(f"[快速通道] 详情页裁决跳过（非致命）: {_aj_e}")
                    logger.info(f"[快速通道] 【{category}】Playwright 转换成功, {len(books)} 本")
                    return books
                return None
            else:
                logger.warning(f"[快速通道] 【{category}】Playwright 返回空数据")
                return None
        except Exception as e:
            logger.warning(f"[快速通道] 【{category}】Playwright 异常: {e}")
            return None

    async def search_by_query(self, query: str, search_type: str = "mixed") -> list[dict]:
        """番茄双轨检索：优先使用 JSON API 明文数据，降级到 HTML 解析 + PUA 解密

        V18.6: 优先使用 FanqieBrowserProxy 调用搜索 API 获取明文数据（100%准确）
        网络异常或解析失败时返回空列表，绝不抛出。
        """
        if not query:
            return []
        
        # ============ V18.6: 优先使用 JSON API 明文数据 ============
        try:
            from app.services.fanqie_browser_proxy import fanqie_browser_proxy
            api_data = await fanqie_browser_proxy.search_author(query)
            
            if api_data and api_data.get('code') == 0:
                data = api_data.get('data', {})
                # 解析作者数据和书籍数据
                author_list = data.get('search_author_data_list', []) or []
                book_list = data.get('search_book_data_list', []) or []
                
                results: list[dict] = []
                
                # 处理作者信息
                for author_item in author_list:
                    try:
                        user_id = str(author_item.get('user_id', ''))
                        # V18.7: JSON API 仍含 PUA 字符，需解密
                        author_name = self._decrypt_text(author_item.get('author_name', ''))
                        if not user_id or not author_name:
                            continue
                        
                        # 获取该作者的作品列表
                        works = author_item.get('works', []) or []
                        for work in works:
                            book_id = str(work.get('book_id', '') or work.get('bookId', ''))
                            title = self._decrypt_text(work.get('book_name', '') or work.get('title', ''))
                            synopsis = self._decrypt_text(work.get('abstract', '') or work.get('intro', ''))
                            cover_url = work.get('thumb_url', '') or work.get('cover', '') or ''
                            if cover_url and not cover_url.startswith('http'):
                                cover_url = f"https://p3-sign.toutiaoimg.com/tos-cn-i-0000/{cover_url}~tplv-tt-cs0:640:360.jpeg"
                            word_count = int(work.get('word_number', 0) or work.get('wordNumber', 0) or 0)
                            status_raw = work.get('creation_status') or work.get('creationStatus')
                            # T-106：缺值=未知，不再默认"已完结"
                            status = _status_from_raw(status_raw)
                            category = self._decrypt_text(work.get('category_name', '') or '')
                            
                            results.append({
                                "title": title,
                                "author": author_name,
                                "platform_book_id": book_id,
                                "status": status,
                                "word_count": word_count,
                                # T-107：搜索接口不返回榜位，未知就是 None（原来是 999 哨兵）
                                "current_rank": None,
                                "category": category,
                                "cover_url": cover_url,
                                "synopsis": synopsis,
                            })
                    except Exception as e:
                        logger.warning(f"[V18.6] 解析作者作品失败: {e}")
                        continue
                
                # 处理独立书籍搜索结果
                for book_item in book_list:
                    try:
                        book_id = str(book_item.get('book_id', '') or book_item.get('bookId', ''))
                        # V18.7: JSON API 仍含 PUA 字符，需解密
                        title = self._decrypt_text(book_item.get('book_name', '') or book_item.get('title', ''))
                        author = self._decrypt_text(book_item.get('author', ''))
                        synopsis = self._decrypt_text(book_item.get('abstract', '') or book_item.get('intro', ''))
                        cover_url = book_item.get('thumb_url', '') or book_item.get('cover', '') or ''
                        if cover_url and not cover_url.startswith('http'):
                            cover_url = f"https://p3-sign.toutiaoimg.com/tos-cn-i-0000/{cover_url}~tplv-tt-cs0:640:360.jpeg"
                        word_count = int(book_item.get('word_number', 0) or book_item.get('wordNumber', 0) or 0)
                        status_raw = book_item.get('creation_status') or book_item.get('creationStatus')
                        # T-106：缺值=未知，不再默认"已完结"
                        status = _status_from_raw(status_raw)
                        category = self._decrypt_text(book_item.get('category_name', '') or '')
                        
                        results.append({
                            "title": title,
                            "author": author,
                            "platform_book_id": book_id,
                            "status": status,
                            "word_count": word_count,
                            # T-107：搜索接口不返回榜位，未知就是 None（原来是 999 哨兵）
                            "current_rank": None,
                            "category": category,
                            "cover_url": cover_url,
                            "synopsis": synopsis,
                        })
                    except Exception as e:
                        logger.warning(f"[V18.6] 解析书籍数据失败: {e}")
                        continue
                
                if results:
                    logger.info(f"[V18.6] 番茄搜索 [{query}] 使用 JSON API 明文数据，共 {len(results)} 条")
                    return results
        except Exception as e:
            logger.warning(f"[V18.6] JSON API 搜索失败，降级到 HTML 解析: {e}")
        
        # ============ 降级通道: HTML 解析 + PUA 解密 ============
        try:
            import urllib.parse
            url = f"{self.BASE_URL}/search/{urllib.parse.quote(query)}"
            html = await self.fetch_page(url)
            if not html:
                return []
            book_list = self._parse_search_data(html) or []
            results: list[dict] = []
            for item in book_list:
                try:
                    if not isinstance(item, dict):
                        continue
                    book_id = str(item.get('bookId', '') or item.get('book_id', '') or '')
                    title = self._decrypt_text(item.get('bookName', '') or item.get('book_name', ''))
                    author = self._decrypt_text(item.get('author', '') or '')
                    synopsis = self._decrypt_text(item.get('abstract', '') or item.get('intro', ''))
                    category = self._decrypt_text(item.get('category', '') or item.get('category_name', ''))
                    cover_url = item.get('thumbUri', '') or item.get('cover', '') or ''
                    if cover_url and not cover_url.startswith('http'):
                        cover_url = f"https://p3-sign.toutiaoimg.com/tos-cn-i-0000/{cover_url}~tplv-tt-cs0:640:360.jpeg"
                    word_count = int(item.get('wordNumber', '0') or item.get('word_count', '0') or 0)
                    status_raw = item.get('creationStatus') or item.get('status')
                    # T-106：缺值=未知，不再默认"已完结"
                    status = _status_from_raw(status_raw)
                    # T-107：只认平台真给的位次；没有就是 None（原来是 999 哨兵）→ 界面显示"未知"
                    _pos = item.get('currentPos') or item.get('rank')
                    current_rank = int(_pos) if str(_pos or "").strip().isdigit() else None
                    results.append({
                        "title": title,
                        "author": author,
                        "platform_book_id": book_id,
                        "status": status,
                        "word_count": word_count,
                        "current_rank": current_rank,
                        "category": category,
                        "cover_url": cover_url,
                        "synopsis": synopsis,
                    })
                except Exception as e:
                    logger.warning(f"番茄搜索结果解析单条失败: {e}")
                    continue
            logger.info(f"番茄搜索 [{query}] 使用 HTML 降级，共 {len(results)} 条")
            return results
        except Exception as e:
            logger.error(f"番茄搜索失败 [{query}]: {e}")
            return []

    def _parse_search_data(self, html: str) -> Optional[list]:
        """从番茄搜索 SSR 页面中解析 __INITIAL_STATE__ 中的书籍列表"""
        try:
            start_marker = '__INITIAL_STATE__='
            start_idx = html.find(start_marker)
            if start_idx == -1:
                logger.warning("番茄搜索页未找到 __INITIAL_STATE__ 数据")
                return None
            json_start = start_idx + len(start_marker)
            while json_start < len(html) and html[json_start] in ' \t\n\r':
                json_start += 1
            if json_start >= len(html) or html[json_start] != '{':
                return None
            # 括号匹配找完整 JSON 对象
            depth = 0
            in_string = False
            escape_next = False
            json_end = json_start
            for i in range(json_start, len(html)):
                char = html[i]
                if escape_next:
                    escape_next = False
                    continue
                if char == '\\' and in_string:
                    escape_next = True
                    continue
                if char == '"' and not escape_next:
                    in_string = not in_string
                    continue
                if in_string:
                    continue
                if char == '{':
                    depth += 1
                elif char == '}':
                    depth -= 1
                    if depth == 0:
                        json_end = i + 1
                        break
            json_str = html[json_start:json_end]
            # 修复 JS undefined（Python json 不支持）
            json_str = re.sub(r'(?<=:)\s*undefined(?=[,\}\]])', ' null', json_str)
            data = json.loads(json_str)
            search_data = data.get('search', {}) if isinstance(data, dict) else {}
            book_list = search_data.get('book_list', []) or search_data.get('searchBookList', []) or search_data.get('bookList', [])
            if not book_list:
                for k in ('book_list', 'searchBookList', 'bookList', 'list'):
                    v = search_data.get(k, [])
                    if v and isinstance(v, list):
                        book_list = v
                        break
            return book_list if isinstance(book_list, list) else []
        except Exception as e:
            logger.warning(f"番茄搜索 __INITIAL_STATE__ 解析失败: {e}")
            return None

    def _get_fallback_data(self, rank_type: str, gender: str, category: str) -> List[BookInfo]:
        """回退数据：从 fanqieRealData.json 加载高保真番茄真实数据"""
        logger.info(f"使用番茄 {rank_type} 高保真降级数据 (fanqieRealData.json)")
        try:
            from app.services.ranking_service import RankingService
            fallback_data = RankingService._load_fanqie_real_data(rank_type, gender, category)
            if not fallback_data:
                logger.warning(f"fanqieRealData.json 中无 {rank_type}/{gender}/{category} 数据")
                return []

            books = []
            for item in fallback_data:
                try:
                    book_id = str(item.get('id', ''))
                    book_name = item.get('name', '')
                    author = item.get('author', '')
                    cover_url = item.get('coverUrl', '')
                    description = item.get('description', '')
                    words = RankingService._parse_word_count(item.get('wordCount', '0'))
                    heat = RankingService._parse_read_count(item.get('readCount', '0'))
                    # T-106：快照里没有状态就是未知，不默认"连载中"
                    status = item.get('status') or UNKNOWN_STATUS
                    rank = item.get('rank', 0)
                    rank_change = item.get('rankChange', 0)
                    last_chapter = item.get('lastChapter', '')

                    heat_trend = "up" if rank_change > 0 else ("down" if rank_change < 0 else "stable")

                    # T-104：last_chapter 是章名，不是子分类
                    _sub_cat, _last_ch = split_sub_category_and_last_chapter(None, last_chapter)
                    book = BookInfo(
                        id=f"fanqie_{book_id}",
                        rank=rank,
                        name=book_name,
                        author=author,
                        category=category,
                        sub_category=_sub_cat,
                        last_chapter_title=_last_ch,
                        words=words,
                        status=status,
                        platform=self.PLATFORM,
                        heat=heat,
                        heat_trend=heat_trend,
                        rank_pos_diff=rank_change,
                        # T-104：heat 是**在读**，不是周点击
                        weekly_clicks=None,
                        # V22.10 去编造：番茄榜单接口既不给收藏也不给评分，
                        # 原来这里写 heat//2 与 8.0+(20-名次)*0.05，等于把名次
                        # 换算成"评分"给用户看。现在一律留空(0)，界面显示"平台未提供"。
                        collection_count=0,
                        rating=0.0,
                        tags=[category],
                        description=description[:200] if description else None,
                        cover_url=cover_url if cover_url else None,
                    )
                    books.append(book)
                except Exception as e:
                    logger.warning(f"转换降级数据失败: {e}")
                    continue

            logger.info(f"从 fanqieRealData.json 加载 {len(books)} 本高保真番茄数据")
            return books
        except Exception as e:
            logger.error(f"加载 fanqieRealData.json 失败: {e}")
            return []

    @classmethod
    def get_categories(cls, gender: str = "male") -> Dict[str, int]:
        """获取指定性别的分类列表"""
        return cls.CATEGORY_MAP.get(gender, cls.CATEGORY_MAP["male"])


class CrawlerManager:
    """爬虫管理器"""
    
    def __init__(self):
        # 用户裁定（2026-11-11）：只留真采集的番茄；模拟/编造数据严格禁止
        self.crawlers = {
            "fanqie": FanqieCrawler(),
        }
    
    async def get_ranking(self, platform: str, rank_type: str, **kwargs) -> List[BookInfo]:
        """获取指定平台榜单"""
        crawler = self.crawlers.get(platform)
        if not crawler:
            logger.error(f"未知平台: {platform}")
            return []
        
        return await crawler.get_ranking(rank_type, **kwargs)
    
    async def get_all_platforms(self) -> Dict[str, List[BookInfo]]:
        """获取所有平台榜单（一键采集：只有真采集的番茄一个）"""
        results: Dict[str, List[BookInfo]] = {}
        for platform, crawler in self.crawlers.items():
            try:
                results[platform] = await crawler.get_ranking(
                    "阅读榜", gender="male", category="玄幻脑洞"
                )
            except Exception as e:
                logger.error(f"抓取 {platform} 失败: {e}")
                results[platform] = []
        return results

    async def search_by_query(self, platform: str, query: str, search_type: str = "mixed") -> list[dict]:
        """双轨检索：根据平台调度对应爬虫的 search_by_query

        平台不支持或检索异常时返回空列表，绝不抛出。
        """
        crawler = self.crawlers.get(platform)
        if not crawler or not hasattr(crawler, 'search_by_query'):
            logger.warning(f"平台 {platform} 不支持双轨检索")
            return []
        try:
            return await crawler.search_by_query(query, search_type)
        except Exception as e:
            logger.error(f"CrawlerManager.search_by_query 调度失败 [{platform}/{query}]: {e}")
            return []

    def decrypt_text(self, platform: str, text: str) -> str:
        """
        使用指定平台的字体反混淆映射表解密文本。

        统一入口：搜索功能和扫榜功能共用同一套PUA映射表，
        避免维护两套独立的反混淆模块。

        Args:
            platform: 平台标识（如 "fanqie"）
            text: 可能包含PUA字符的文本

        Returns:
            反混淆后的文本
        """
        crawler = self.crawlers.get(platform)
        if not crawler or not hasattr(crawler, '_decrypt_text'):
            return text or ""
        try:
            return crawler._decrypt_text(text or "")
        except Exception as e:
            logger.warning(f"CrawlerManager.decrypt_text 失败 [{platform}]: {e}")
            return text or ""


# 全局爬虫管理器实例
crawler_manager = CrawlerManager()


# ===== V22.9 共享 HTTP 连接池 + Cookie 缓存（全量同步 444 次请求握手开销优化）=====
_SHARED_API_CLIENT = None
_COOKIE_CACHE = {"ts": 0.0, "cookies": {}}


def _get_shared_api_client(headers: dict | None = None, cookies: dict | None = None):
    """复用的 httpx 客户端：连接池保持 keep-alive，避免 444 次请求重复握手。

    headers/cookies 走**实例级**（httpx 已废弃 per-request cookies=，会告警），
    每次调用把最新值刷到实例上，连接池本身不动。
    V22.10 修正：d9e8921 提速时把 headers/cookies 两个实参丢了，
    这条通道变成匿名请求（探针实测番茄当前仍回全字段，但这是运气不是设计）。
    """
    global _SHARED_API_CLIENT
    import httpx as _httpx
    if _SHARED_API_CLIENT is None or getattr(_SHARED_API_CLIENT, "is_closed", False):
        # 懒创建 + 独立 SSL context：http2=True 的 ALPN 需求与 H1 共享池不同，
        # 不能共用 _SHARED_SSL_CONTEXT（httpcore 会在连接前改写 context 的 ALPN）
        _SHARED_API_CLIENT = _httpx.AsyncClient(
            headers=headers or {}, cookies=cookies or {},
            timeout=15, follow_redirects=True, trust_env=False,
            # HTTP/2 多路复用：单个连接并发多流，连接数更少、吞吐更高，
            # 且服务器侧不会看到大量新建连接（限流判定更友好）
            http2=True,
                        # 连接数贴近原并发 10：共享连接省握手，但不把单 IP 的并发压力抬高
            # （实测并发/连接过高会被番茄站限流，整轮同步反而从 42s 拖到 300s）
            limits=_httpx.Limits(max_connections=12, max_keepalive_connections=10),
        )
    else:
        if headers:
            _SHARED_API_CLIENT.headers.update(headers)
        if cookies is not None:
            _SHARED_API_CLIENT.cookies.clear()
            for _ck, _cv in cookies.items():
                _SHARED_API_CLIENT.cookies.set(_ck, str(_cv))
    return _SHARED_API_CLIENT


def _load_api_cookies_cached(ttl: float = 300.0) -> dict:
    """Cookie 缓存 5 分钟：原实现每次请求都读一次 Cookie 文件（含解密），
    全量同步下是 444 次无谓的文件 IO。"""
    import time
    if time.time() - _COOKIE_CACHE["ts"] < ttl and _COOKIE_CACHE["cookies"]:
        return _COOKIE_CACHE["cookies"]
    cookies: dict = {}
    try:
        from app.services.cookie_manager import cookie_manager as _cm
        _raw = _cm.load_cookies()
        if isinstance(_raw, dict):
            cookies = _raw
    except Exception:
        cookies = {}
    _COOKIE_CACHE["ts"] = time.time()
    _COOKIE_CACHE["cookies"] = cookies
    return cookies

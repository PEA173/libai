"""
T-421 番茄**全站搜索**（不是榜单）：直接问番茄"有没有这本书"。

用户原话：「这个搜索要包含番茄所有小说，不仅仅是榜单上的」。
改造前融合源选书只在「已拉取的榜单数据」里做本地过滤（FusionBookPicker 的 visible useMemo），
榜单外的书永远搜不到 —— 这就是"搜不到就是 0 结果"的根因。

为什么走搜索页而不是直连 /api/author/search/search_book/v1（2026-11-03 真机实测）：
    · 裸 XHR 打该接口 → HTTP 200 + **0 字节**（缺 a_bogus 签名，站点静默拒绝）；
    · 站内搜索页 /search/<关键词> 由站点自己签名请求 → 返回完整 JSON。
    所以本服务打开搜索页，只接管它自己发出的那次签名响应：
    数据来源与用户手动搜索完全一致，我们不做任何伪造。

字段来源（同样是真机实测，别想当然）：
    · 搜索结果 JSON 里的 book_name / book_abstract 带 PUA 字体混淆（"死亡游戏"会被写成 "K亡游戏"），
      直接用会显示成错字 —— 所以书名/作者/简介以**详情页明文**为准（<title>、ld+json、meta description），
      详情页是被搜索引擎收录的公开页面，字符是明文。
    · 章节数取详情页的 chapterTotal；状态取搜索结果 JSON 的 creation_status（0=完本, 1=连载中）。
"""
from __future__ import annotations

import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

SEARCH_PAGE_URL = "https://fanqienovel.com/search/{keyword}"
BOOK_PAGE_URL = "https://fanqienovel.com/page/{book_id}"
SEARCH_API_MARK = "/api/author/search/search_book/v1"

# Playwright sync API 基于 greenlet，必须始终在同一线程执行（与 fanqie_browser_proxy 同一套约束）
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fanqie-site-search")

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

# 失败态错误码：前端据此显示"搜索暂时不可用"，绝不显示成"没有找到"
ERR_TIMEOUT = "timeout"
ERR_REJECTED = "rejected"
ERR_PARSE = "parse_failed"
ERR_BROWSER = "browser_unavailable"

NEUTRAL_ERROR_MESSAGE = "搜索暂时不可用，请稍后再试"

# 半角标点 → 番茄搜索认的全角等价写法。
# 真机实测：搜「死亡游戏:开局欺诈师,假扮神明」（半角）→ 0 条；同一串换成全角「：，」→ 300 条。
# 所以原样传搜不到时，只做这一次"标点全半角等价"重试，不动字词、不删标点。
_HALF_TO_FULL = {":": "：", ",": "，", "!": "！", "?": "？", ";": "；", "(": "（", ")": "）"}

_CHAPTER_TOTAL_RE = re.compile(r"chapterTotal\D{0,4}(\d+)")


@dataclass
class FanqieSearchItem:
    """一条全站搜索结果（字段全部来自番茄，缺值就是 None，不编）"""

    book_id: str
    title: str
    author: str = ""
    description: str = ""
    cover_url: str = ""
    chapter_count: Optional[int] = None
    status: str = ""
    category: str = ""
    word_count: Optional[int] = None
    read_count: Optional[int] = None
    source_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "book_id": self.book_id,
            "title": self.title,
            "author": self.author,
            "description": self.description,
            "cover_url": self.cover_url,
            "chapter_count": self.chapter_count,
            "status": self.status,
            "category": self.category,
            "word_count": self.word_count,
            "read_count": self.read_count,
            "source_url": self.source_url,
        }


@dataclass
class FanqieSearchResult:
    """一次搜索的结果信封：**必须能区分"真没搜到"和"搜索失败"**"""

    ok: bool
    keyword: str
    page: int = 0
    page_size: int = 10
    items: list[FanqieSearchItem] = field(default_factory=list)
    total: Optional[int] = None
    has_more: bool = False
    effective_keyword: str = ""
    error: Optional[str] = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "keyword": self.keyword,
            "effective_keyword": self.effective_keyword or self.keyword,
            "page": self.page,
            "page_size": self.page_size,
            "total": self.total,
            "has_more": self.has_more,
            "items": [it.to_dict() for it in self.items],
            "error": self.error,
            "message": self.message,
        }


# ============================================================
# 纯函数（可单测，不碰浏览器）
# ============================================================

def build_search_url(keyword: str) -> str:
    """关键词原样进 URL（含 : , ？ 等标点，不做任何清洗）"""
    return SEARCH_PAGE_URL.format(keyword=quote(keyword, safe=""))


def width_compat_keyword(keyword: str) -> Optional[str]:
    """半角标点 → 全角等价写法；没有可换的标点就返回 None（不做无意义重试）"""
    converted = "".join(_HALF_TO_FULL.get(ch, ch) for ch in keyword)
    return converted if converted != keyword else None


def _default_browsers_dir() -> str:
    """Playwright 自己的默认内核目录（软件目录里没装时用它兜底）"""
    import os as _os

    if _os.name == "nt":
        base = _os.environ.get("LOCALAPPDATA") or _os.path.expanduser("~")
        return _os.path.join(base, "ms-playwright")
    return _os.path.expanduser("~/.cache/ms-playwright")


def _has_chromium(browsers_dir: str) -> bool:
    """目录里到底有没有可用的 Chromium 内核（没有就别把 PLAYWRIGHT_BROWSERS_PATH 指过去）"""
    import os as _os

    if not browsers_dir or not _os.path.isdir(browsers_dir):
        return False
    for name in _os.listdir(browsers_dir):
        if not name.startswith("chromium"):
            continue
        candidate = _os.path.join(browsers_dir, name)
        for root, _dirs, files in _os.walk(candidate):
            for f in files:
                if f.lower() in ("chrome.exe", "chrome", "chrome-headless-shell.exe", "chrome-headless-shell"):
                    return True
    return False


def _prepare_browser_path() -> None:
    """把 Playwright 内核目录指向**真实存在**的那一份。

    本项目 D-25 规定第三方内核装在软件目录内（paths.PLAYWRIGHT_BROWSERS_DIR），
    但这台机器上软件目录里没装（locality 只在启动日志里提示要装），
    而系统默认目录里有 —— 不兜底的话搜索会直接"不可用"。
    """
    import os as _os

    configured = _os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and _has_chromium(configured):
        return
    fallback = _default_browsers_dir()
    if _has_chromium(fallback):
        logger.warning(
            "[FanqieSiteSearch] 软件目录内没有 Playwright 内核，改用系统已有的 Chromium: %s", fallback
        )
        _os.environ["PLAYWRIGHT_BROWSERS_PATH"] = fallback

def _strip_book_suffix(raw_title: str) -> str:
    """详情页 <title> 是「书名完整版在线免费阅读_书名小说_番茄小说官网」，取书名"""
    text = (raw_title or "").strip()
    for mark in ("完整版在线免费阅读", "小说_番茄小说官网", "_番茄小说"):
        idx = text.find(mark)
        if idx > 0:
            text = text[:idx]
            break
    return text.strip()


def parse_search_payload(text: str) -> tuple[Optional[dict], Optional[str]]:
    """解析搜索接口响应。

    返回 (payload, error)。error 非空 = 这次搜索**失败**（不能当成"没搜到"）：
    番茄在签名被拒时回的是 HTTP 200 + 0 字节，这种"空"是故障，不是没有结果。
    """
    import json

    if not text or not text.strip():
        return None, ERR_REJECTED
    try:
        data = json.loads(text)
    except Exception as exc:  # noqa: BLE001 - 上游给什么脏数据都可能
        logger.warning(f"[FanqieSiteSearch] 响应不是 JSON: {exc}")
        return None, ERR_PARSE
    if not isinstance(data, dict):
        return None, ERR_PARSE
    if data.get("code") not in (0, "0", None):
        logger.warning(f"[FanqieSiteSearch] 接口返回错误码: {data.get('code')} {data.get('message')}")
        return None, ERR_REJECTED
    inner = data.get("data")
    if not isinstance(inner, dict):
        return None, ERR_PARSE
    return inner, None


def has_more_pages(page: int, page_size: int, total: Optional[int], returned: int) -> bool:
    """是否还有下一页：有 total 按 total 算；没有 total 就看这一页是否装满"""
    if total is not None:
        return (page + 1) * page_size < total
    return returned >= page_size


def status_text(creation_status: Any) -> str:
    """番茄 creation_status: 0=完本, 1=连载中；缺值就空着（不默认"已完结"）"""
    if creation_status in (0, "0"):
        return "完本"
    if creation_status in (1, "1"):
        return "连载中"
    return ""


def build_item(book_id: str, enriched: Optional[dict], raw: dict) -> FanqieSearchItem:
    """合并"搜索结果 JSON（含 PUA 混淆）"和"详情页明文"，明文字段优先"""
    info = enriched or {}
    title = (info.get("title") or "").strip()
    if not title:
        # 详情页没拿到：退回接口原值（可能带 PUA 字形），不编书名
        title = str(raw.get("book_name") or "").strip()
    chapters: Optional[int] = None
    if info.get("chapter_total") is not None:
        try:
            chapters = int(info["chapter_total"])
        except (TypeError, ValueError):
            chapters = None
    word_count: Optional[int] = None
    for key in ("word_count", "word_number"):
        if raw.get(key) not in (None, ""):
            try:
                word_count = int(raw[key])
                break
            except (TypeError, ValueError):
                continue
    read_count: Optional[int] = None
    if raw.get("read_count") not in (None, ""):
        try:
            read_count = int(raw["read_count"])
        except (TypeError, ValueError):
            read_count = None
    # 明文优先，但 raw 回退可能带 PUA/错解：统一过共享清洗真源
    from app.services.pua_mapping import clean_ranking_text as _clean

    return FanqieSearchItem(
        book_id=book_id,
        title=_clean(title),
        author=_clean((info.get("author") or "").strip()),
        description=_clean((info.get("description") or "").strip()),
        cover_url=(info.get("cover") or raw.get("thumb_url") or "").strip(),
        chapter_count=chapters,
        status=status_text(raw.get("creation_status")),
        category=_clean(str(raw.get("category") or "").strip()),
        word_count=word_count,
        read_count=read_count,
        source_url=BOOK_PAGE_URL.format(book_id=book_id) if book_id else "",
    )


# ============================================================
# 浏览器侧（sync Playwright，单线程执行器里跑）
# ============================================================

_ENRICH_JS = r"""async (ids) => {
    const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
    const stripTitle = (t) => {
        let s = clean(t);
        for (const m of ['完整版在线免费阅读', '小说_番茄小说官网', '_番茄小说']) {
            const i = s.indexOf(m);
            if (i > 0) { s = s.slice(0, i); break; }
        }
        return s.trim();
    };
    const stripDesc = (d) => {
        let s = clean(d);
        const i = s.indexOf('精彩小说尽在番茄小说网。');
        if (i >= 0) s = s.slice(i + '精彩小说尽在番茄小说网。'.length);
        return s.trim();
    };
    const one = async (id) => {
        try {
            const r = await fetch('https://fanqienovel.com/page/' + id, { credentials: 'include' });
            const h = await r.text();
            const title = stripTitle((h.match(/<title>([\s\S]*?)<\/title>/) || [])[1] || '');
            let author = '';
            let cover = '';
            const ld = h.match(/<script[^>]*application\/ld\+json[^>]*>([\s\S]*?)<\/script>/);
            if (ld) {
                try {
                    const j = JSON.parse(ld[1]);
                    const a = Array.isArray(j.author) ? j.author[0] : j.author;
                    author = (a && a.name) || '';
                    cover = (Array.isArray(j.image) ? j.image[0] : j.image) || '';
                } catch (e) { /* ld+json 缺了不影响书名 */ }
            }
            const desc = stripDesc((h.match(/<meta name="description" content="([^"]*)"/) || [])[1] || '');
            const ct = (h.match(/chapterTotal\D{0,4}(\d+)/) || [])[1];
            return { book_id: id, title, author, cover, description: desc.slice(0, 200), chapter_total: ct || null };
        } catch (e) {
            return { book_id: id, error: String(e) };
        }
    };
    return await Promise.all(ids.map(one));
}"""


class FanqieSiteSearch:
    """单例：一个浏览器页面反复用，避免每次搜索都冷启动"""

    _instance: Optional["FanqieSiteSearch"] = None

    def __new__(cls) -> "FanqieSiteSearch":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._responses: list[tuple[str, str]] = []
        self._lock = asyncio.Lock()

    # ---------- 浏览器生命周期 ----------

    def _ensure_page_sync(self):
        from playwright.sync_api import sync_playwright

        if self._page is not None and not self._page.is_closed():
            return self._page
        _prepare_browser_path()
        if self._playwright is None:
            self._playwright = sync_playwright().start()
        if self._browser is None or not self._browser.is_connected():
            self._browser = self._playwright.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
            )
        if self._context is None:
            # viewport / user_agent 属于 new_context，不是 new_page —— 写错会直接抛异常
            self._context = self._browser.new_context(
                viewport={"width": 1600, "height": 900},
                user_agent=_UA,
                locale="zh-CN",
            )
        self._page = self._context.new_page()
        self._responses: list[tuple[str, str]] = []
        self._page.on("response", self._on_response)
        return self._page

    # 站内搜索页会**多次**发同一个 page_index 的请求：先来一次可能被签名/初始化拦住（HTTP 200 + 0 字节），
    # 随后 SDK 就绪后再发一次带 a_bogus 的才是真数据。所以不能取"第一次响应"，要等"第一份非空响应"。
    def _on_response(self, response) -> None:
        try:
            if SEARCH_API_MARK not in response.url:
                return
            text = ""
            try:
                text = response.text()
            except Exception:  # noqa: BLE001 - body 已被丢弃时退回 body()
                try:
                    raw = response.body()
                    text = raw.decode("utf-8", "replace") if raw else ""
                except Exception:  # noqa: BLE001
                    text = ""
            self._responses.append((response.url, text))
        except Exception as exc:  # noqa: BLE001 - 观察者异常不能打断页面
            logger.debug(f"[FanqieSiteSearch] 响应观察失败: {exc}")

    def _wait_search_response_sync(self, page, expected_page: int, timeout_ms: int = 20000) -> Optional[str]:
        """触发一次搜索请求，然后等这一页的**非空**响应体（空体是拒绝，不是"0 条"）"""
        marker = f"page_index={expected_page}"
        self._responses = []
        try:
            if expected_page == 0:
                page.goto(build_search_url(self._current_keyword), wait_until="domcontentloaded", timeout=timeout_ms)
            else:
                if not self._click_next_page_sync(page, expected_page):
                    return None
        except Exception as exc:  # noqa: BLE001 - 超时/断连都归为"这次没拿到"
            logger.warning(f"[FanqieSiteSearch] 打开搜索页失败(page={expected_page}): {exc}")
            return None
        deadline = 12.0
        waited = 0.0
        while waited < deadline:
            for url, text in self._responses:
                if marker in url and text and text.strip():
                    return text
            page.wait_for_timeout(500)
            waited += 0.5
        logger.warning(f"[FanqieSiteSearch] 12s 内没有拿到非空搜索响应(page={expected_page})")
        return None

    def _click_next_page_sync(self, page, target_page: int) -> bool:
        """点站内分页控件翻到 target_page（0 起）。

        实测结构（2026-11-03）：
            <ul class="byte-pagination-list">
              <li class="byte-pagination-item byte-pagination-item-icon disabled">…箭头…</li>
              <li class="byte-pagination-item byte-pagination-item-active">1</li>
              <li class="byte-pagination-item">2</li> …
        页码是一个 <li>，没有 aria-label；必须派发冒泡的 MouseEvent 才会触发 React 的处理。
        """
        try:
            clicked = page.evaluate(
                """(targetLabel) => {
                    const items = [...document.querySelectorAll('.byte-pagination-item')];
                    const byNumber = items.find((e) => (e.textContent || '').trim() === String(targetLabel));
                    if (byNumber) {
                        byNumber.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                        return 'number';
                    }
                    const arrows = items.filter((e) => String(e.className || '').includes('byte-pagination-item-icon')
                        && !String(e.className || '').includes('disabled'));
                    if (arrows.length) {
                        arrows[arrows.length - 1].dispatchEvent(new MouseEvent('click', { bubbles: true }));
                        return 'arrow';
                    }
                    return '';
                }""",
                target_page + 1,
            )
            if not clicked:
                logger.info(f"[FanqieSiteSearch] 没有第 {target_page + 1} 页的控件，视为没有更多")
            return bool(clicked)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[FanqieSiteSearch] 点击下一页失败: {exc}")
            return False

    def _fetch_payload_sync(self, keyword: str, page_index: int, attempts: int = 3) -> tuple[Optional[dict], Optional[str]]:
        self._current_keyword = keyword
        last_error: Optional[str] = ERR_TIMEOUT
        for attempt in range(1, attempts + 1):
            try:
                page = self._ensure_page_sync()
            except Exception as exc:  # noqa: BLE001 - 浏览器起不来就是不可用
                logger.error(f"[FanqieSiteSearch] 浏览器不可用: {exc}")
                return None, ERR_BROWSER
            if page_index != 0:
                # 翻页要靠站内分页控件，先回到第一页再往后点
                self._goto_first_page_sync(page)
            text = self._wait_search_response_sync(page, page_index)
            payload, error = parse_search_payload(text or "")
            if payload is not None:
                return payload, None
            last_error = error or ERR_TIMEOUT
            logger.info(f"[FanqieSiteSearch] 第 {attempt} 次尝试被拒/超时（{last_error}），重试")
            try:
                page.wait_for_timeout(1200)
            except Exception:  # noqa: BLE001 - 页面已关就下一轮重建
                self._page = None
        return None, last_error

    def _goto_first_page_sync(self, page) -> None:
        try:
            page.goto(build_search_url(self._current_keyword), wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(2500)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[FanqieSiteSearch] 回到搜索首页失败: {exc}")

    def _enrich_sync(self, book_ids: list[str]) -> dict[str, dict]:
        if not book_ids:
            return {}
        try:
            page = self._ensure_page_sync()
            rows = page.evaluate(_ENRICH_JS, book_ids)
        except Exception as exc:  # noqa: BLE001 - 富化失败只影响书名明文，不影响"搜到没搜到"
            logger.warning(f"[FanqieSiteSearch] 详情页富化失败: {exc}")
            return {}
        out: dict[str, dict] = {}
        for row in rows or []:
            if isinstance(row, dict) and row.get("book_id") and not row.get("error"):
                out[str(row["book_id"])] = row
        return out

    def _search_sync(self, keyword: str, page_index: int, page_size: int) -> FanqieSearchResult:
        payload, error = self._fetch_payload_sync(keyword, page_index)
        if payload is None:
            return FanqieSearchResult(
                ok=False, keyword=keyword, page=page_index, page_size=page_size,
                error=error or ERR_TIMEOUT, message=NEUTRAL_ERROR_MESSAGE,
            )
        raw_books = payload.get("search_book_data_list") or []
        total = payload.get("total_count")
        try:
            total_int = int(total) if total is not None else None
        except (TypeError, ValueError):
            total_int = None
        ids = [str(b.get("book_id") or "") for b in raw_books if b.get("book_id")]
        enriched = self._enrich_sync(ids) if ids else {}
        items = [build_item(str(b.get("book_id") or ""), enriched.get(str(b.get("book_id") or "")), b) for b in raw_books]
        items = [it for it in items if it.book_id]
        return FanqieSearchResult(
            ok=True, keyword=keyword, page=page_index, page_size=page_size,
            items=items, total=total_int,
            has_more=has_more_pages(page_index, page_size, total_int, len(items)),
            effective_keyword=keyword,
        )

    # ---------- 对外异步接口 ----------

    async def search(self, keyword: str, page: int = 0, page_size: int = 10) -> FanqieSearchResult:
        """全站搜索。优先走番茄 App 端明文协议（毫秒级、零 PUA、免浏览器）；失败再回退 Playwright。"""
        kw = (keyword or "").strip()
        if not kw:
            return FanqieSearchResult(ok=True, keyword="", page=page, page_size=page_size)

        # 主通道：番茄 App 端协议
        try:
            from app.services.fanqie_app_client import fanqie_app_client
            app_books = await fanqie_app_client.search_books(kw, offset=page * page_size, limit=page_size)
            effective_kw = kw
            if not app_books and page == 0:
                variant = width_compat_keyword(kw)
                if variant:
                    app_books = await fanqie_app_client.search_books(variant, offset=0, limit=page_size)
                    if app_books:
                        effective_kw = variant
            if app_books is not None:
                from app.services.pua_mapping import clean_ranking_text as _clean

                items = [
                    FanqieSearchItem(
                        book_id=b["book_id"],
                        title=_clean(b["title"]),
                        author=_clean(b["author"]),
                        description=_clean(b.get("abstract", "")),
                        cover_url=b.get("cover_url", ""),
                        chapter_count=b.get("chapter_count") or None,
                        status=b.get("status", ""),
                        category=_clean(b.get("category", "")),
                        word_count=b.get("word_count") or None,
                        read_count=b.get("read_count") or None,
                        source_url=f"https://fanqienovel.com/page/{b['book_id']}",
                    )
                    for b in app_books
                ]
                return FanqieSearchResult(
                    ok=True,
                    keyword=kw,
                    effective_keyword=effective_kw,
                    page=page,
                    page_size=page_size,
                    items=items,
                    has_more=len(items) >= page_size,
                )
        except Exception as app_exc:
            logger.warning(f"[FanqieSiteSearch] App 端主通道异常，回退 Playwright [{kw}]: {app_exc}")

        async with self._lock:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(_executor, self._search_sync, kw, page, page_size)
            if result.ok and not result.items and page == 0:
                variant = width_compat_keyword(kw)
                if variant:
                    logger.info(f"[FanqieSiteSearch] 原样 0 条，按标点全半角等价重试: {variant}")
                    retry = await loop.run_in_executor(_executor, self._search_sync, variant, page, page_size)
                    if retry.ok and retry.items:
                        retry.keyword = kw
                        retry.effective_keyword = variant
                        return retry
                    if not retry.ok:
                        # 第二次是真故障：按故障上报，别把"没搜到"和"搜不了"混为一谈
                        return retry
            return result

    async def shutdown(self) -> None:
        def _close() -> None:
            try:
                if self._context is not None:
                    self._context.close()
                if self._browser is not None:
                    self._browser.close()
                if self._playwright is not None:
                    self._playwright.stop()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[FanqieSiteSearch] 关闭浏览器异常: {exc}")

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(_executor, _close)
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None


fanqie_site_search = FanqieSiteSearch()

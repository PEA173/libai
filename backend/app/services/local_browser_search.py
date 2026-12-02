"""
T-162 联网检索：用**本机系统自带的 Chromium 内核浏览器**无头导出搜索结果页，再在
Python 里把页面解析成结构化结果。

为什么不申请第三方搜索服务地址 / 密钥（用户裁定，2026-10-27）：
  · 原「服务地址 + 密钥」的设计要求用户去注册搜索服务，属商业层，删；
  · 原生 dsh 的联网搜索走的是它自己的搜索引擎（厂商专属通道），同样不保留。

用的是**软件内置的浏览器引擎**（Playwright 自带的那一份 Chromium，
ms-playwright/chromium-*/chrome-win64/chrome.exe），与「内置浏览器」共用同一个内核、
同一份启动参数（直接复用 crawler_simple._managed_browser 与 _resolve_chromium_executable）：
  · 不另起一套 Chromium 分发，避免两份内核版本漂移；
  · **不使用系统 Edge、不使用用户自己装的 Chrome**，也不让用户下载任何浏览器；
  · 内核缺失（换机器/没装这份内核）→ 原因码 engine_missing + 中性文案「暂时无法联网检索」。

三条失败分层（内部原因码不同，用户文案统一中性）：
  · browser_unavailable —— 一个 Chromium 内核都启动不了
  · structure_changed   —— 页面拿到了，但按选择器抽不到结果（页面改版）
  · challenge           —— 撞验证码 / 人机校验
  · timeout             —— 浏览器起来了但导出超时（不当成"没结果"）

如实性：解析到 0 条就返回空数组 + 「没有找到结果」，绝不返回样例/占位/模型自编内容；
每条结果都要在页面 HTML 里找得到自己的标题（见 _drop_fabricated），否则丢弃。
"""
from __future__ import annotations

import asyncio
import html as html_lib
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote_plus, urljoin, urlparse
from html.parser import HTMLParser

logger = logging.getLogger(__name__)

# ============================================================
# 失败分层：原因码 + 中性文案（文案里不出现浏览器名/厂商名/内部码/开关名）
# ============================================================
CODE_OK = "ok"
#: 引擎不可用（壳内 Chromium 与开发用内核都起不来）—— 不用系统浏览器、不让用户下载
CODE_ENGINE_UNAVAILABLE = "engine_unavailable"
#: 旧名保留为同义常量（语义就是"引擎不可用"），避免调用方按旧名写死
CODE_ENGINE_MISSING = CODE_ENGINE_UNAVAILABLE
CODE_BROWSER_UNAVAILABLE = CODE_ENGINE_UNAVAILABLE
CODE_STRUCTURE_CHANGED = "structure_changed"
CODE_CHALLENGE = "challenge"
CODE_TIMEOUT = "timeout"
CODE_DISABLED = "disabled"
CODE_INVALID_ARGUMENT = "invalid_argument"

#: 用户会看到的唯一一句话（中性、不解释内部历史）
USER_TEXT: Dict[str, str] = {
    CODE_OK: "",
    CODE_ENGINE_UNAVAILABLE: "暂时无法联网检索",
    CODE_STRUCTURE_CHANGED: "没有找到结果",
    CODE_CHALLENGE: "搜索被拦截，请稍后再试",
    CODE_TIMEOUT: "临时无法联网检索，请稍后再试",
    CODE_DISABLED: "联网检索已关闭",
    CODE_INVALID_ARGUMENT: "检索条件不正确",
}

#: 上限：同时最多开 2 个无头内核，单次导出封顶 40 秒
MAX_CONCURRENCY = 2
DEFAULT_TIMEOUT = 25.0
MAX_TIMEOUT = 40.0
DEFAULT_MAX_RESULTS = 5
HARD_MAX_RESULTS = 20

_semaphore: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    """进程级并发闸门（惰性创建：必须在事件循环里建，不能在 import 期建）。"""
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    return _semaphore


# ============================================================
# 选择器集中处 —— **页面改版只改这里**（一个配置对象，别处不许写选择器）
# ============================================================
@dataclass(frozen=True)
class EngineConfig:
    """一个搜索引擎：地址模板 + 抽取选择器 + 验证码特征。"""

    label: str                     # 内部名（不进界面）
    url_template: str              # {q} 由查询串填充
    base_url: str
    item: str                      # 每条结果的容器
    title: str                     # 容器内的标题节点（取文本）
    link: str                      # 容器内的链接节点（取 href）
    snippet: str                   # 容器内的摘要节点（取文本，取不到就空）
    challenge_markers: Tuple[str, ...] = ()
    challenge_selectors: Tuple[str, ...] = ()


#: 支持的选择器子集：#id / .class / tag / 空格后代 / > 子代 / [attr] / [attr=v]。
#: 够用即可 —— 配置就在隔壁，改版时按页面结构改这一处。
ENGINE_SELECTORS: Dict[str, EngineConfig] = {
    "bing": EngineConfig(
        label="bing",
        url_template="https://www.bing.com/search?q={q}&setlang=zh-Hans",
        base_url="https://www.bing.com/",
        item="#b_results > li.b_algo",
        title="h2 a",
        link="h2 a",
        snippet=".b_caption p, p.b_lineclamp4, .b_algoSlug",
        challenge_markers=("unusual traffic", "verify you are human", "人机验证",
                           "请输入验证码", "captcha", "checking your browser"),
        challenge_selectors=("#captcha", "iframe[src=captcha]", "#challenge-form"),
    ),
    "baidu": EngineConfig(
        label="baidu",
        url_template="https://www.baidu.com/s?wd={q}",
        base_url="https://www.baidu.com/",
        item="#content_left > div.result, #content_left > div.c-container",
        title="h3 a",
        link="h3 a",
        snippet=".c-abstract, .content-right_8Zs40, span.content-right",
        challenge_markers=("百度安全验证", "请输入验证码", "网络不给力", "wappass"),
        challenge_selectors=("#captcha", "div.passMod", "iframe[src=verify]"),
    ),
    "google": EngineConfig(
        label="google",
        url_template="https://www.google.com/search?q={q}&num=10&hl=zh-CN",
        base_url="https://www.google.com/",
        item="#search div.g, #rso div.g",
        title="h3",
        link="a[href=http]",
        snippet="div.VwiC3b, div.IsZvec, span.aCOpRe",
        challenge_markers=("unusual traffic", "our systems have detected", "recaptcha",
                           "人机验证", "automated queries"),
        challenge_selectors=("#captcha-form", "iframe[src=recaptcha]"),
    ),
}

DEFAULT_ENGINE = "bing"
ENGINE_KEYS: Tuple[str, ...] = tuple(ENGINE_SELECTORS)


# ============================================================
# 极简 DOM（stdlib html.parser，不引第三方解析库）
# ============================================================
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent", "texts")

    def __init__(self, tag: str, attrs: Dict[str, str], parent: Optional["_Node"] = None):
        self.tag = tag
        self.attrs = attrs
        self.children: List["_Node"] = []
        self.parent = parent
        self.texts: List[str] = []

    def text(self) -> str:
        """自身及全部后代的可见文本（压缩空白）。"""
        parts: List[str] = list(self.texts)
        for child in self.children:
            parts.append(child.text())
        return re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip()

    def walk(self) -> Iterable["_Node"]:
        yield self
        for child in self.children:
            yield from child.walk()


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document", {})
        self._stack: List[_Node] = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, {k: (v or "") for k, v in attrs}, self._stack[-1])
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = _Node(tag, {k: (v or "") for k, v in attrs}, self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                del self._stack[i:]
                return

    def handle_data(self, data):
        if data.strip():
            self._stack[-1].texts.append(data)


def _parse_html(html: str) -> _Node:
    builder = _TreeBuilder()
    try:
        builder.feed(html)
        builder.close()
    except Exception as exc:  # 解析器自身不该崩；崩了就当空文档（= 结构变化）
        logger.warning("[LocalBrowserSearch] HTML 解析异常: %s", exc)
        return _Node("#document", {})
    return builder.root


_COMPOUND_RE = re.compile(r"^([a-zA-Z][\w-]*|\*)?((?:[.#][\w-]+)*)((?:\[[^\]]+\])*)$")


def _parse_compound(token: str) -> Optional[Dict[str, Any]]:
    m = _COMPOUND_RE.match(token)
    if not m:
        return None
    tag, classes_ids, attrs_raw = m.group(1) or "", m.group(2) or "", m.group(3) or ""
    classes = [c[1:] for c in re.findall(r"\.[\w-]+", classes_ids)]
    ids = [c[1:] for c in re.findall(r"#[\w-]+", classes_ids)]
    attrs: List[Tuple[str, Optional[str]]] = []
    for raw in re.findall(r"\[([^\]]+)\]", attrs_raw):
        if "=" in raw:
            k, v = raw.split("=", 1)
            attrs.append((k.strip(), v.strip().strip("'\"")))
        else:
            attrs.append((raw.strip(), None))
    return {"tag": tag, "classes": classes, "ids": ids, "attrs": attrs}


def _match_compound(node: _Node, comp: Dict[str, Any]) -> bool:
    if node.tag in ("#document", "#text"):
        return False
    if comp["tag"] not in ("", "*") and node.tag != comp["tag"]:
        return False
    if comp["ids"] and node.attrs.get("id") not in comp["ids"]:
        return False
    if comp["classes"]:
        have = set((node.attrs.get("class") or "").split())
        if not set(comp["classes"]).issubset(have):
            return False
    for key, want in comp["attrs"]:
        if key not in node.attrs:
            return False
        if want is not None and want not in node.attrs.get(key, ""):
            return False
    return True


def _parse_selector(selector: str) -> List[Tuple[str, Dict[str, Any]]]:
    """把选择器拆成 [(组合符, 复合条件)]；组合符是 '' / ' ' / '>'。

    不做通用 CSS 引擎：只认本配置里用到的写法（后代、子代、标签、类、id、属性）。
    """
    out: List[Tuple[str, Dict[str, Any]]] = []
    pending = ""
    for token in re.findall(r"[^\s>]+|>", selector.strip()):
        if token == ">":
            pending = ">"
            continue
        comp = _parse_compound(token)
        if comp is None:
            return []
        out.append((pending, comp))
        pending = " "
    return out


def _select(root: _Node, selector: str) -> List[_Node]:
    """在 root 子树内做选择器匹配（支持 'a > b' 与 'a b' 两种组合）。"""
    steps = _parse_selector(selector)
    if not steps:
        return []
    out: List[_Node] = []

    def _match_at(node: _Node, idx: int) -> bool:
        if not _match_compound(node, steps[idx][1]):
            return False
        if idx == 0:
            return True
        comb = steps[idx][0]
        parent = node.parent
        if comb == ">":
            return parent is not None and _match_at(parent, idx - 1)
        while parent is not None:
            if _match_at(parent, idx - 1):
                return True
            parent = parent.parent
        return False

    for node in root.walk():
        if _match_at(node, len(steps) - 1):
            out.append(node)
    return out


def _select_all(root: _Node, selector: str) -> List[_Node]:
    """逗号分隔的多选择器并集（按文档顺序去重）。"""
    seen: Dict[int, _Node] = {}
    for part in selector.split(","):
        part = part.strip()
        if not part:
            continue
        for node in _select(root, part):
            seen.setdefault(id(node), node)
    order = {id(n): i for i, n in enumerate(root.walk())}
    return sorted(seen.values(), key=lambda n: order.get(id(n), 0))


# ============================================================
# 解析：页面 → 结构化结果
# ============================================================
@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    source: str
    fetched_at: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "source": self.source,
            "fetched_at": self.fetched_at,
        }


@dataclass
class SearchOutcome:
    reason_code: str
    engine: str
    query: str
    results: List[Dict[str, str]] = field(default_factory=list)
    raw_count: int = 0
    dropped: int = 0
    duration_ms: int = 0
    fetched_at: str = ""

    @property
    def ok(self) -> bool:
        return self.reason_code == CODE_OK and bool(self.results)

    @property
    def user_message(self) -> str:
        if self.reason_code == CODE_OK:
            return "" if self.results else USER_TEXT[CODE_STRUCTURE_CHANGED]
        return USER_TEXT.get(self.reason_code, USER_TEXT[CODE_STRUCTURE_CHANGED])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "results": list(self.results),
            "count": len(self.results),
            "reason_code": self.reason_code,
            "message": self.user_message,
            "query": self.query,
            "engine": self.engine,
            "fetched_at": self.fetched_at,
            "duration_ms": self.duration_ms,
            "dropped": self.dropped,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def looks_like_challenge(html: str, engine: EngineConfig) -> bool:
    """撞验证码 / 人机校验的判定（先看结构特征，再看文案特征）。"""
    root = _parse_html(html)
    for selector in engine.challenge_selectors:
        if _select_all(root, selector):
            return True
    lowered = html_lib.unescape(html).lower()
    return any(marker.lower() in lowered for marker in engine.challenge_markers)


def _absolute(href: str, base: str) -> Optional[str]:
    if not href:
        return None
    href = href.strip()
    if href.startswith(("javascript:", "#", "mailto:", "tel:")):
        return None
    try:
        absolute = urljoin(base, href)
    except ValueError:
        return None
    parsed = urlparse(absolute)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return absolute


def _flatten_text(html: str) -> str:
    """把 HTML 压成"可见文字的一整条"：去标签、反转义、压空白。

    不能直接拿原文比对：搜索结果的标题里常夹匹配高亮标签（如 strong），
    原文里标题被标签切断，会被误判成"页面里没有"而丢掉真结果。
    """
    stripped = re.sub(r"<[^>]*>", "", html_lib.unescape(html))
    return re.sub(r"\s+", " ", stripped)


def _probe(text: str, size: int = 16) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(text or "")).strip()[:size]


def _drop_fabricated(hits: Sequence[SearchHit], html: str) -> Tuple[List[SearchHit], int]:
    """如实性断言：标题必须在页面可见文字里真的出现过，否则丢弃（不编）。"""
    flat = _flatten_text(html)
    kept: List[SearchHit] = []
    dropped = 0
    for hit in hits:
        probe = _probe(hit.title)
        if not probe or probe not in flat:
            dropped += 1
            continue
        snippet_probe = _probe(hit.snippet)
        snippet = hit.snippet if snippet_probe and snippet_probe in flat else ""
        kept.append(SearchHit(hit.title, hit.url, snippet, hit.source, hit.fetched_at))
    if dropped:
        logger.warning("[LocalBrowserSearch] 丢弃 %d 条无法在页面中溯源的结果", dropped)
    return kept, dropped


def parse_results(
    html: str,
    engine_name: str = DEFAULT_ENGINE,
    *,
    limit: int = DEFAULT_MAX_RESULTS,
    fetched_at: Optional[str] = None,
) -> List[SearchHit]:
    """把搜索结果页解析成结构化结果（纯函数：不启动浏览器、不发请求）。"""
    engine = ENGINE_SELECTORS.get(engine_name)
    if engine is None or not html:
        return []
    root = _parse_html(html)
    stamp = fetched_at or _now_iso()
    hits: List[SearchHit] = []
    for item in _select_all(root, engine.item):
        title_nodes = _select_all(item, engine.title)
        title = title_nodes[0].text() if title_nodes else ""
        if not title:
            continue
        link_nodes = _select_all(item, engine.link)
        href = link_nodes[0].attrs.get("href", "") if link_nodes else ""
        url = _absolute(href, engine.base_url)
        if not url:
            continue
        snippet_nodes = _select_all(item, engine.snippet)
        snippet = snippet_nodes[0].text() if snippet_nodes else ""
        hits.append(SearchHit(
            title=title,
            url=url,
            snippet=snippet[:400],
            source=engine.label,
            fetched_at=stamp,
        ))
        if len(hits) >= max(1, limit):
            break
    kept, _dropped = _drop_fabricated(hits, html)
    return kept


# ============================================================
# 引擎接入层（可替换）：产品主路径 = 桌面壳里的 Electron Chromium
# ============================================================
# 接口只有四个成员，换引擎不影响解析与失败分层：
#     name / available() / open(url, timeout) -> html|None / close()
#
# 两个实现：
#   · electron-cdp   产品主路径。连桌面壳里 Electron 自带 Chromium 暴露的调试端口
#                    （trae / qoder 同类做法：网页能力用壳内 Chromium，不借用户浏览器）。
#                    壳侧要提供什么：docs/audit/T-162-壳侧接口需求.md
#   · local-chromium 开发/测试用，**非产品主路径**。Playwright 客户端 + 可指定路径的内核文件。
#
# 两条禁令（用户裁定 D-24）：不依赖系统 Edge / 用户装的 Chrome；不把 ms-playwright
# 当产品主路径。内核文件也不许落在 %LOCALAPPDATA% —— 打包时用程序目录内那份。
RENDER_SETTLE_MS = 1200
ENGINE_EXE_ENV = "LZH_SEARCH_ENGINE_EXE"
ELECTRON_CDP_ENV = "LZH_ELECTRON_CDP"
BUNDLED_RELATIVE = ("resources", "chromium", "chrome.exe")


class SearchEngine:
    """引擎接口：实现方只需这四个成员。"""

    name = "engine"

    def available(self) -> bool:
        return False

    async def open(self, url: str, timeout: float) -> Optional[str]:  # noqa: A003 - 接口名固定
        raise NotImplementedError

    async def close(self) -> None:
        return None


class ElectronCdpEngine(SearchEngine):
    """产品主路径：连桌面壳 Electron 的 Chromium 调试端口取渲染后的 HTML。

    壳侧把端口写进环境变量 LZH_ELECTRON_CDP（形如 http://127.0.0.1:9222）即可；
    连的是**壳自己的 Chromium**，因此不需要任何独立内核文件。
    """

    name = "electron-cdp"

    def __init__(self) -> None:
        self.endpoint = (os.environ.get(ELECTRON_CDP_ENV) or "").strip()

    def available(self) -> bool:
        return bool(self.endpoint)

    async def open(self, url: str, timeout: float) -> Optional[str]:  # noqa: A003
        if not self.endpoint:
            return None
        try:
            from playwright.async_api import async_playwright
        except Exception as exc:
            logger.warning("[LocalBrowserSearch] CDP 客户端不可用: %s", exc)
            return None
        pw = None
        try:
            pw = await async_playwright().start()
            browser = await pw.chromium.connect_over_cdp(self.endpoint)
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            page = await context.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                await page.wait_for_timeout(RENDER_SETTLE_MS)
                return await page.content()
            finally:
                await page.close()
        except asyncio.TimeoutError:
            raise
        except Exception as exc:
            logger.warning("[LocalBrowserSearch] 壳内 Chromium 打开页面失败: %s", exc)
            return None
        finally:
            if pw is not None:
                try:
                    await pw.stop()  # 只断开客户端连接，不动壳里的浏览器
                except Exception as exc:
                    logger.debug("[LocalBrowserSearch] 断开 CDP 客户端异常: %s", exc)


def local_engine_exe() -> Optional[str]:
    """内核文件定位（顺序固定）：环境变量 → 程序目录内 → ms-playwright（仅开发）。

    程序目录内的那份是产品打包位置；ms-playwright 那条只为开发/测试能跑，
    绝不写进产品主路径。
    """
    env = (os.environ.get(ENGINE_EXE_ENV) or "").strip()
    if env:
        return env if os.path.isfile(env) else None
    try:
        from app.core.paths import ROOT_DIR

        bundled = os.path.join(str(ROOT_DIR), *BUNDLED_RELATIVE)
        if os.path.isfile(bundled):
            return bundled
    except Exception as exc:
        logger.debug("[LocalBrowserSearch] 程序目录内核路径不可用: %s", exc)
    try:
        from app.services.crawler_simple import _resolve_chromium_executable

        return _resolve_chromium_executable()
    except Exception as exc:
        logger.warning("[LocalBrowserSearch] 解析开发用内核失败: %s", exc)
        return None


#: 兼容旧名（内部/测试用过）
bundled_engine_exe = local_engine_exe


class LocalChromiumEngine(SearchEngine):
    """开发/测试用实现（**非产品主路径**）：Playwright 客户端驱动本机上的内核文件。

    两条取页路子，都复用仓库既有代码，不另造浏览器分发：
      ① crawler_simple._managed_browser —— 内核 exe + 启动参数 + 反检测上下文同源；
      ② web_browser_service 的标签页池 —— 内核①被杀软隔离时借内置浏览器的引擎
         （只接 http/https）。
    """

    name = "local-chromium"

    def available(self) -> bool:
        if bool(local_engine_exe()):
            return True
        try:
            from app.services.web_browser_service import discover_chromium_browsers
            return bool(discover_chromium_browsers())
        except Exception as exc:
            logger.debug("[LocalBrowserSearch] 探测系统 Chromium 浏览器失败: %s", exc)
            return False

    async def open(self, url: str, timeout: float) -> Optional[str]:  # noqa: A003
        exe = local_engine_exe()
        if exe:
            html = await self._open_managed(url, timeout)
            if html is not None:
                return html
        return await self._open_shared_browser(url, timeout)

    async def _open_managed(self, url: str, timeout: float) -> Optional[str]:
        try:
            from app.services.crawler_simple import _managed_browser
        except Exception as exc:
            logger.warning("[LocalBrowserSearch] 开发用内核启动器不可用: %s", exc)
            return None
        try:
            async with _managed_browser(headless=True) as (_browser, context):
                page = await context.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                await page.wait_for_timeout(RENDER_SETTLE_MS)
                return await page.content()
        except asyncio.TimeoutError:
            raise
        except Exception as exc:
            logger.warning("[LocalBrowserSearch] 开发用内核打开页面失败: %s", exc)
            return None

    async def _open_shared_browser(self, url: str, timeout: float) -> Optional[str]:
        if not url.lower().startswith(("http://", "https://")):
            return None
        try:
            from app.services.web_browser_service import get_web_browser_service

            service = get_web_browser_service()
        except Exception as exc:
            logger.warning("[LocalBrowserSearch] 内置浏览器服务不可用: %s", exc)
            return None
        session_id = "web-search-" + uuid.uuid4().hex[:12]
        try:
            sess = await service.create_session(session_id, "", 1280, 900)
            await asyncio.wait_for(service.navigate(session_id, url), timeout=timeout)
            if sess.page is None:
                return None
            await sess.page.wait_for_timeout(RENDER_SETTLE_MS)
            return await sess.page.content()
        except asyncio.TimeoutError:
            raise
        except Exception as exc:
            logger.warning("[LocalBrowserSearch] 内置浏览器取页失败: %s", exc)
            return None
        finally:
            try:
                await service._close_session(session_id)
            except Exception as exc:
                logger.debug("[LocalBrowserSearch] 关闭检索标签页异常: %s", exc)


def _engines() -> List[SearchEngine]:
    """引擎优先级：产品主路径在前，开发/测试实现兜底。"""
    return [ElectronCdpEngine(), LocalChromiumEngine()]


def select_engine() -> Optional[SearchEngine]:
    for engine in _engines():
        if engine.available():
            return engine
    return None


def discover_search_browser() -> List[str]:
    """可用引擎名（空列表 = engine_unavailable）。

    留着"列表"形状只为让调用方与测试只桩一个点：只报**软件自己的引擎**，
    不扫系统浏览器、不找用户自己装的 Chrome。
    """
    engine = select_engine()
    return [engine.name] if engine else []


def build_search_url(query: str, engine_name: str) -> str:
    engine = ENGINE_SELECTORS[engine_name]
    return engine.url_template.format(q=quote_plus(query))


async def fetch_rendered_html(url: str, timeout: float = DEFAULT_TIMEOUT) -> Optional[str]:
    """按引擎优先级取渲染后的 HTML；返回 None = 这次没拿到页面。"""
    engine = select_engine()
    if engine is None:
        return None
    try:
        return await engine.open(url, timeout)
    finally:
        await engine.close()


# ============================================================
# 设置（设置页三项：开关 / 搜索引擎 / 结果条数上限）
# ============================================================
SETTING_ENABLED = "web_search_enabled"
SETTING_ENGINE = "web_search_engine"
SETTING_MAX_RESULTS = "web_search_max_results"
SETTING_CATEGORY = "web_search"


@dataclass(frozen=True)
class SearchSettings:
    enabled: bool = True
    engine: str = DEFAULT_ENGINE
    max_results: int = DEFAULT_MAX_RESULTS

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "engine": self.engine,
            "max_results": self.max_results,
        }


def normalize_settings(raw: Dict[str, Any]) -> SearchSettings:
    """把（可能来自 DB 的字符串）设置归一成合法值；非法一律回默认，不猜。"""
    enabled_raw = raw.get(SETTING_ENABLED, raw.get("enabled", 1))
    if isinstance(enabled_raw, str):
        enabled = enabled_raw.strip().lower() not in ("0", "false", "off", "no", "")
    else:
        enabled = bool(enabled_raw)
    engine = str(raw.get(SETTING_ENGINE, raw.get("engine", DEFAULT_ENGINE)) or DEFAULT_ENGINE).strip().lower()
    if engine not in ENGINE_SELECTORS:
        engine = DEFAULT_ENGINE
    try:
        limit = int(raw.get(SETTING_MAX_RESULTS, raw.get("max_results", DEFAULT_MAX_RESULTS)))
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_RESULTS
    limit = max(1, min(HARD_MAX_RESULTS, limit))
    return SearchSettings(enabled=enabled, engine=engine, max_results=limit)


async def load_settings() -> SearchSettings:
    try:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT key, value FROM settings WHERE category = ?", (SETTING_CATEGORY,)
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
    except Exception as exc:  # 没库/没表 → 用默认（开关打开、必应、5 条）
        logger.debug("[LocalBrowserSearch] 读设置失败，用默认值: %s", exc)
        return SearchSettings()
    return normalize_settings({row[0]: row[1] for row in rows})


# ============================================================
# 对外入口
# ============================================================
async def search_local(
    query: str,
    *,
    engine: Optional[str] = None,
    max_results: Optional[int] = None,
    settings: Optional[SearchSettings] = None,
    page_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> SearchOutcome:
    """联网检索：开关 → 起本机内核 → 导出 DOM → 解析。全程真有页面，没有就空。"""
    started = time.monotonic()
    cfg = settings or await load_settings()
    engine_name = (engine or cfg.engine or DEFAULT_ENGINE).strip().lower()
    if engine_name not in ENGINE_SELECTORS:
        return SearchOutcome(reason_code=CODE_INVALID_ARGUMENT, engine=engine_name,
                             query=query, fetched_at=_now_iso())
    limit = cfg.max_results if max_results is None else max_results
    limit = max(1, min(HARD_MAX_RESULTS, int(limit)))
    fetched_at = _now_iso()

    if not cfg.enabled:
        return SearchOutcome(reason_code=CODE_DISABLED, engine=engine_name,
                             query=query, fetched_at=fetched_at)
    if not (query or "").strip() and not page_url:
        return SearchOutcome(reason_code=CODE_STRUCTURE_CHANGED, engine=engine_name,
                             query=query, fetched_at=fetched_at)

    url = page_url or build_search_url(query.strip(), engine_name)
    engine_cfg = ENGINE_SELECTORS[engine_name]
    timeout = max(1.0, min(MAX_TIMEOUT, float(timeout)))

    if not discover_search_browser():
        logger.warning("[LocalBrowserSearch] 内置内核缺失，无法联网检索")
        return SearchOutcome(reason_code=CODE_ENGINE_MISSING, engine=engine_name,
                             query=query, fetched_at=fetched_at,
                             duration_ms=int((time.monotonic() - started) * 1000))

    html: Optional[str] = None
    async with _get_semaphore():
        try:
            # 服务层自己兜一层硬期限：启动器实现怎么变都超不出这个预算
            html = await asyncio.wait_for(
                fetch_rendered_html(url, timeout=timeout), timeout=timeout + 1.0
            )
        except asyncio.TimeoutError:
            return SearchOutcome(reason_code=CODE_TIMEOUT, engine=engine_name,
                                 query=query, fetched_at=fetched_at,
                                 duration_ms=int((time.monotonic() - started) * 1000))
    if html is not None and "<html" not in html.lower():
        html = None

    elapsed = int((time.monotonic() - started) * 1000)
    if not html:
        return SearchOutcome(reason_code=CODE_ENGINE_MISSING, engine=engine_name,
                             query=query, fetched_at=fetched_at, duration_ms=elapsed)

    if looks_like_challenge(html, engine_cfg):
        return SearchOutcome(reason_code=CODE_CHALLENGE, engine=engine_name,
                             query=query, fetched_at=fetched_at, duration_ms=elapsed)

    hits = parse_results(html, engine_name, limit=limit, fetched_at=fetched_at)
    raw_count = len(_select_all(_parse_html(html), engine_cfg.item))
    if not hits:
        # 页面拿到了但一条都抽不到 → 结构变化；如实空结果，绝不填充任何"样例"
        return SearchOutcome(reason_code=CODE_STRUCTURE_CHANGED, engine=engine_name,
                             query=query, fetched_at=fetched_at, duration_ms=elapsed,
                             raw_count=raw_count)
    results = [hit.to_dict() for hit in hits[:limit]]
    # 断言：返回的每一条都必须有标题与可访问链接，否则宁可不返回
    assert all(r["title"] and r["url"] for r in results), "检索结果字段不完整，拒绝返回"
    return SearchOutcome(reason_code=CODE_OK, engine=engine_name, query=query,
                         results=results, raw_count=raw_count, duration_ms=elapsed,
                         fetched_at=fetched_at)


async def web_search_payload(
    query: str,
    *,
    engine: Optional[str] = None,
    max_results: Optional[int] = None,
    page_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Agent 工具用的返回体：结构化结果 + 原因码 + **一句中性文案**。"""
    outcome = await search_local(query, engine=engine, max_results=max_results,
                                 page_url=page_url, timeout=timeout)
    payload = outcome.to_dict()
    payload["note"] = "联网检索（真实页面抽取），不是本地数据库查询"
    return payload

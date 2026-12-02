# -*- coding: utf-8 -*-
"""
TXT 全本站书源通道（速读谷 shudugu.org 等）。

背景：
    章节级通道（Cookie/规则书源/rain 网关）拿到的正文是删减版（每章只有前 ~1/3），
    而 TXT 全本站提供完整明文分段打包下载（每包 ≤500 章，几秒一个包）。

设计：
    - 站点注册表：backend/data/txt_sites.json，可通过 API 增删管理
    - 下载链路：作者页/搜索 → 详情页 → TXT 下载页 → 分段 TXT 直链
    - 对齐策略：TXT 站可能用自定义编排（实证：速读谷前 27 章编号与番茄官方不同），
      因此入库前用「官方目录章标题」做对齐锚——对不上的章节宁可不补，绝不错位写入。
    - 解耦：本模块不直接写下载进度，通过 progress_cb 回调由调用方上报。

速读谷 URL 模式（2026-09 实测）：
    作者页    GET {base}/zuozhe/?tag={作者URL编码}       → <a href="/{book_id}/">书名</a>
    详情页    GET {base}/{book_id}/                      → 270.0万字 / 已完结 / 最新章节
    下载页    GET {base}/{book_id}/txt.html              → #list 内 <a href="/txt/?id=X&p=N">书名(N-M章).txt</a>
    分段直链  GET {base}/txt/?id={book_id}&p={N}         → application/octet-stream 纯文本
    TXT 格式  头部 4 行（书名/作者/来源/网址）+ 空行 + 「第N章 标题」行 + 正文
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Awaitable, Callable
from urllib.parse import quote

import httpx
import loguru

logger = loguru.logger

SITES_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data",
    "txt_sites.json",
)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# 内置站点（首次生成 txt_sites.json 时写入）
BUILTIN_SITES: list[dict] = [
    {
        "id": "shudugu",
        "name": "速读谷",
        "base_url": "https://www.suduguu.com",
        "enabled": True,
        "note": "TXT 分段打包下载，每包 500 章；搜索走作者页",
    },
]

# 站点广告/水印行：含 URL 或典型引流句式的行整行剔除。
# 注意必须用精确模式（URL/域名），「本站」「请记住」这类宽泛词会误杀正文
# （实证：法宝正文台词「请记住，在你身后，还有李家村修仙职业学院！」）
AD_LINE_RE = re.compile(
    r"https?://|www\.|更多精彩.{0,8}请访问|请记住本书首发|本书最新章节|首发于|\.org/|\.com/|速读谷"
)

# 站点章节页导航箭头等 HTML 实体泄漏。注意站点输出存在**无分号变体**
# （实证：末日简介「&183 多主题副本」，&#183 省略分号），正则必须兼容 ; 缺省。
# &larr;/&rarr;/&nbsp; 无正文价值直接删除；数字与命名实体解码回真实字符。
_HTML_ENTITY_RE = re.compile(
    r"&(larr|rarr|nbsp|middot|mdash|hellip|ldquo|rdquo|lsquo|rsquo);?"
    r"|&(gt|lt|quot);?"
    r"|&#(\d+);?"
)
_HTML_ENTITY_MAP = {
    "gt": ">", "lt": "<", "quot": '"',
    "middot": "·", "mdash": "—", "hellip": "…",
    "ldquo": "\u201c", "rdquo": "\u201d", "lsquo": "\u2018", "rsquo": "\u2019",
}


def clean_site_artifacts(t: str) -> str:
    """清除站点泄漏物：HTML 导航实体（含无分号/数字实体）+ 广告水印行。"""
    def _sub(m: re.Match) -> str:
        g1 = m.group(1)
        if g1:
            return _HTML_ENTITY_MAP.get(g1, "")
        g2 = m.group(2)
        if g2:
            return _HTML_ENTITY_MAP.get(g2, "")
        num = m.group(3)
        if num:
            try:
                code = int(num)
                # 只解码常见标点区（ASCII 与常用标点/符号块），
                # 避免把正文里的意外数字实体转成控制/生僻字符
                if 32 <= code <= 126 or 0x2000 <= code <= 0x2E7F:
                    return chr(code)
                return ""
            except (ValueError, OverflowError):
                return ""
        return ""
    return _HTML_ENTITY_RE.sub(_sub, t)


# 章节标题行：第1章 / 第一章 / 第1234章（阿拉伯与中文数字）
CHAPTER_HEAD_RE = re.compile(
    r"^\s*第\s*([0-9０-９]+|[零一二两三四五六七八九十百千万]+)\s*章\s*(.*)$"
)

# 下载页分段链接：<a href="/txt/?id=3331&p=1">书名(1-500章).txt</a>
SEGMENT_LINK_RE = re.compile(
    r'href="(/txt/\?id=(\d+)&p=(\d+))"[^>]*>([^<]+\.txt)</a>',
    re.IGNORECASE,
)

# 作者页书籍条目：<h3><a href="/3331/">书名</a></h3>
AUTHOR_BOOK_RE = re.compile(r'<h3><a href="/(\d+)/">([^<]+)</a></h3>')

# 详情页元数据：<i>270.0万字</i>
WORD_COUNT_RE = re.compile(r"<i>([\d.]+万?字)</i>")


# ---------- 站点注册表 ----------


def load_sites() -> list[dict]:
    """读取站点列表；文件不存在则用内置站点初始化。"""
    if os.path.exists(SITES_CONFIG_PATH):
        try:
            with open(SITES_CONFIG_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[TxtSite] 站点配置读取失败，使用内置站点: {e}")
    save_sites(BUILTIN_SITES)
    return list(BUILTIN_SITES)


def save_sites(sites: list[dict]) -> None:
    os.makedirs(os.path.dirname(SITES_CONFIG_PATH), exist_ok=True)
    with open(SITES_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(sites, f, ensure_ascii=False, indent=2)


def get_site(site_id: str) -> dict | None:
    for s in load_sites():
        if s.get("id") == site_id and s.get("enabled", True):
            return s
    return None


# ---------- 文本工具 ----------

_CN_NUM = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn2int(s: str) -> int:
    """中文数字 → 整数（支持 一/十二/三百零五/两千 等，拆书场景够用）。"""
    s = s.strip()
    if not s:
        return 0
    total, section, num = 0, 0, 0
    for ch in s:
        if ch in _CN_NUM:
            num = _CN_NUM[ch]
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            if unit == 10000:
                section = (section + num) * 10000
                total += section
                section, num = 0, 0
            else:
                section += (num if num else 1) * unit
                num = 0
    return total + section + num


_PUNCT_RE = re.compile(
    "[\\s，。！？…、；：\u201c\u201d\u2018\u2019「」『』（）()\\[\\]【】·~～\\-—_]+"
)


def normalize_title(t: str) -> str:
    """标题归一化：去空白、全半角统一、去标点。"""
    t = t.strip()
    # 全角 → 半角
    out = []
    for ch in t:
        code = ord(ch)
        if code == 0x3000:
            ch = " "
        elif 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - 0xFEE0)
        out.append(ch)
    return _PUNCT_RE.sub("", "".join(out))


_HEAD_STRIP_RE = re.compile(r"^第\s*[0-9０-９零一二两三四五六七八九十百千万]+\s*章\s*")


def title_match_ratio(a: str, b: str) -> float:
    """标题相似度（0-1）。比较前剥掉「第N章」前缀——公共前缀会贡献虚假相似度
    （实证：'第1章陨落的天才' vs '第1章厨神的起点' 因共享'第1章'达 0.47 而误配）。"""
    na = normalize_title(_HEAD_STRIP_RE.sub("", a))
    nb = normalize_title(_HEAD_STRIP_RE.sub("", b))
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.92
    return SequenceMatcher(None, na, nb).ratio()


# ---------- 章节切分 ----------


def split_txt_into_chapters(text: str) -> list[dict]:
    """
    把整包 TXT 切分为章节列表 [{no, title, content}]。

    - 剔除站点头部（书名/作者/来源/网址等非章节行）
    - 章节标题行「第N章 xxx」单独成行；中文数字章号自动转换
    - 标题与上一章结尾之间的广告行（"网站最新章节"等）随正文保留，由
      _sanitize_content 与后续流程兜底
    """
    chapters: list[dict] = []
    cur_no = 0
    cur_title = ""
    buf: list[str] = []

    def flush():
        nonlocal buf
        if cur_no > 0:
            content = "\n".join(buf).strip()
            if content:
                chapters.append({"no": cur_no, "title": cur_title, "content": content})
        buf = []

    for line in text.splitlines():
        # 速读谷 TXT 包里的章节标题常带站点 HTML 锚点：
        # <span ...>第818章 贵客请进</span> / 第818章 ...](章节字数:2058)
        # 直接对原始行 match 会把 818-823 整段并进上一章，必须先去标签再识别。
        heading_line = re.sub(r"<[^>]+>", "", line)
        heading_line = re.sub(r"\]\([^)]*\)", "", heading_line).strip()
        m = CHAPTER_HEAD_RE.match(heading_line)
        if m:
            num_raw = m.group(1)
            if re.fullmatch(r"[0-9０-９]+", num_raw):
                no = int(num_raw.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
            else:
                no = _cn2int(num_raw)
            if no <= 0:
                continue
            flush()
            cur_no = no
            cur_title = heading_line
        elif cur_no > 0:
            # 站点广告/水印行整行剔除（含 URL 的引流行，如包尾「更多精彩小说，
            # 请访问：速读谷 http://…」）
            if AD_LINE_RE.search(line):
                continue
            buf.append(clean_site_artifacts(line))
    flush()

    # 包尾夹带防御说明：不在切分阶段截断——站点数据本身存在错乱/重排段
    # （实证：295→286 倒退后仍是正主内容），一刀切会丢大量正章。
    # 混入的引流章节交由 heal_fill 的「官方标题相似度对齐」拦截：
    # 直采需 ratio>=0.45、模糊兜底需 ratio>=0.80（剥「第N章」前缀后），
    # 斗破「陨落的天才」vs 官方「厨神的起点」仅 0.44，无法混入。
    return chapters


# ---------- HTTP ----------


async def _get(client: httpx.AsyncClient, url: str, referer: str | None = None) -> str:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    resp = await client.get(url, headers=headers, timeout=30, follow_redirects=True)
    resp.raise_for_status()
    return resp.text


# ---------- 核心流程 ----------


@dataclass
class TxtSiteBook:
    site_id: str
    site_book_id: str
    title: str
    author: str = ""
    word_count: str = ""
    detail_url: str = ""


# 详情页简介区块（第一个 .des.bb 是书籍简介；后续同 class 是 TXT 下载说明，勿混）
BOOK_DESC_RE = re.compile(r'<div class="des bb">([\s\S]*?)</div>')


async def fetch_book_description(site: dict, site_book_id: str) -> str:
    """抓书籍详情页简介（第一个 des.bb 区块，去 HTML 标签）。失败返回空串。"""
    base = site["base_url"].rstrip("/")
    try:
        async with httpx.AsyncClient() as client:
            html = await _get(client, f"{base}/{site_book_id}/")
        m = BOOK_DESC_RE.search(html)
        if not m:
            return ""
        text = re.sub(r"<[^>]+>", "", m.group(1))
        return re.sub(r"\s+", " ", text).strip()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[TxtSite] 详情页简介抓取失败: {e}")
        return ""


async def find_book_by_author(site: dict, title: str, author: str) -> TxtSiteBook | None:
    """
    通过作者页定位书籍（速读谷无原生站内搜索 API）。
    匹配规则：作者页列出该作者全部作品 → 书名归一化后精确/高相似匹配。
    """
    base = site["base_url"].rstrip("/")
    if site.get("mode") == "direct_txt" and site.get("txt_url"):
        return TxtSiteBook(
            site_id=site.get("id", ""),
            site_book_id="direct",
            title=title,
            author=author,
            detail_url=site["txt_url"],
        )
    if not author:
        return None
    url = f"{base}/zuozhe/?tag={quote(author)}"
    async with httpx.AsyncClient() as client:
        html = await _get(client, url)
    matches = AUTHOR_BOOK_RE.findall(html)
    best: tuple[float, str] | None = None
    for book_id, name in matches:
        ratio = title_match_ratio(title, name)
        if best is None or ratio > best[0]:
            best = (ratio, book_id)
    if not best or best[0] < 0.60:
        logger.info(f"[TxtSite] 作者页无匹配: 《{title}》/{author} → 最佳 {best}，fallback 全站书目检索")
        # ── V26.8.2 fallback：作者页数据不全（实证：三九音域作者页只有 3 本，缺《我不是戏神》/617/）──
        # 遍历全站书目页（/all/ 含全量书目），按书名相似度匹配
        async with httpx.AsyncClient() as client:
            page = 1
            for _page_i in range(1, 11):  # 最多 10 页防失控
                page_url = f"{base}/all/?page={page}" if page > 1 else f"{base}/all/"
                page_html = await _get(client, page_url)
                page_matches = AUTHOR_BOOK_RE.findall(page_html)
                if not page_matches:
                    break
                for book_id, name in page_matches:
                    ratio = title_match_ratio(title, name)
                    if best is None or ratio > best[0]:
                        best = (ratio, book_id)
                if best and best[0] >= 0.60:
                    break
                # 分页推进探测：页面是否有下一页（若当前页书目与上页完全相同则停）
                page += 1
    if not best or best[0] < 0.60:
        logger.info(f"[TxtSite] 全站检索仍无匹配: 《{title}》/{author} → 最佳 {best}")
        return None
    return TxtSiteBook(
        site_id=site["id"],
        site_book_id=best[1],
        title=title,
        author=author,
        detail_url=f"{base}/{best[1]}/",
    )


async def fetch_segment_links(site: dict, site_book_id: str) -> list[str]:
    """抓 TXT 下载页，返回分段直链（相对路径转绝对）。"""
    base = site["base_url"].rstrip("/")
    page_url = f"{base}/{site_book_id}/txt.html"
    async with httpx.AsyncClient() as client:
        html = await _get(client, page_url, referer=f"{base}/{site_book_id}/")
    links: list[tuple[str, str]] = []  # (url, 站点原始文件名)
    for path, bid, _p, name in SEGMENT_LINK_RE.findall(html):
        # 关键过滤：下载页底部「相关小说」推荐区也有 /txt/?id=别的书&p=N 链接，
        # 不按 book_id 过滤会把其他书的正文包下载进来污染章节（实证：斗破混入）
        if bid == str(site_book_id):
            links.append((f"{base}{path}", name.strip()))
    # 按包序号排序
    links.sort(key=lambda u: int(re.search(r"p=(\d+)", u[0]).group(1)))
    return links


async def download_segments(
    site: dict,
    links: list[tuple[str, str]],
    progress: Callable[[str, int, int], Awaitable[None]] | None = None,
    expect_title: str = "",
    save_dir: str = "",
) -> list[str]:
    """**并行**下载全部分包（≤1 分钟全流程约束），返回文本列表。

    save_dir 非空时每个分包按站点原始文件名落盘（下载管理目录可见）。

    防盗链陷阱：速读谷对 Referer 不正确的请求返回**其他热门书的正文**
    （实证 2026-09：错误 Referer 拿到斗破苍穹内容），因此：
    1. Referer 必须是该书真实的下载页 {base}/{book_id}/txt.html
    2. 每包下载后校验头部书名行与期望书名匹配，不匹配立即报错丢弃
    """
    total = len(links)
    if save_dir:
        os.makedirs(save_dir, exist_ok=True)
    base = site["base_url"].rstrip("/")
    sem = asyncio.Semaphore(4)

    async def _one(i: int, url: str, filename: str) -> str:
        if progress:
            await progress(f"正在下载{expect_title}分包：{filename}", i - 1, total)
        m = re.search(r"[?&]id=(\d+)", url)
        referer = f"{base}/{m.group(1) if m else ''}/txt.html"
        raw = await _get(client, url, referer=referer)
        head = raw.splitlines()[0].strip() if raw else ""
        if expect_title and title_match_ratio(expect_title, head) < 0.5:
            raise RuntimeError(
                f"分包内容校验失败（疑似防盗链返回假内容）: 头行={head[:30]}"
            )
        if save_dir and filename:
            try:
                safe = re.sub(r'[\\/:*?"<>|]', "_", filename)
                with open(os.path.join(save_dir, safe), "w", encoding="utf-8") as f:
                    f.write(raw)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[TxtSite] 分包落盘失败（不影响入库）: {e}")
        if progress:
            await progress(f"分包下载完成：{filename}（{len(raw) // 1024} KB）", i, total)
        return raw

    async with httpx.AsyncClient() as client:
        # V26.9: 限并发 + 失败明细。原先一次性 gather 全部分包（全本常 10+ 个 30s
        # 长连接），而该站对 Referer/频率敏感（错误 Referer 会返回别的书的正文），
        # 并发轰击正是最容易触发假内容的场景；且不带 return_exceptions，
        # 任一包失败就让已下好的包全废，只留一行「站点失败」。
        async def _one_limited(i: int, url: str, filename: str) -> str:
            async with sem:
                return await _one(i, url, filename)

        results = await asyncio.gather(
            *[_one_limited(i, url, fn) for i, (url, fn) in enumerate(links, 1)],
            return_exceptions=True,
        )
    failed = [
        (links[i][1], r) for i, r in enumerate(results) if isinstance(r, BaseException)
    ]
    if failed:
        raise RuntimeError(
            f"{len(failed)}/{total} 个分包失败："
            + "；".join(
                f"{n}（{type(e).__name__}: {str(e)[:60]}）" for n, e in failed[:3]
            )
        )
    texts = [str(r) for r in results]
    if progress:
        await progress(f"分包全部下载完成（{total} 个）", total, total)
    return texts


async def fetch_full_book_chapters(
    site: dict, site_book_id: str,
    progress: Callable[[str, int, int], Awaitable[None]] | None = None,
    expect_title: str = "",
    save_dir: str = "",
) -> list[dict]:
    """下载全部分段并切分为章节列表 [{no, title, content}]。

    expect_title 用于防盗链内容校验；save_dir 非空时分包落盘（下载管理目录）。"""
    if site.get("mode") == "direct_txt" and site.get("txt_url"):
        import httpx
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            text = await _get(client, site["txt_url"])
        chapters = split_txt_into_chapters(text)
        by_no: dict[int, dict] = {}
        for ch in chapters:
            if ch["no"] not in by_no:
                by_no[ch["no"]] = ch
        if progress:
            await progress("直接 TXT 已下载并切章完成", len(by_no), len(by_no))
        return [by_no[k] for k in sorted(by_no)]

    links = await fetch_segment_links(site, site_book_id)
    if not links:
        raise RuntimeError("TXT 下载页未解析到分段链接（站点结构可能已变更）")
    # V26.9: total 必须在 if progress 之外赋值——原先写成 `total := len(links)` 藏在
    # progress 分支里，progress=None 调用直接 UnboundLocalError（已复现）
    total = len(links)
    texts = await download_segments(
        site, links, progress, expect_title=expect_title, save_dir=save_dir
    )
    if progress:
        await progress("正在进行内容清洗（剔除水印/导航实体/夹带章节）…", total, total)
    chapters: list[dict] = []
    for t in texts:
        chapters.extend(split_txt_into_chapters(t))
    if progress:
        await progress("分包内容全部清洗完成", total, total)
    # 按章号去重：首次出现优先（正主章节先出现，包尾夹带/边界重叠的重复章在后，
    # 不能用「字数多者胜」——引流广告章节往往比正主更长，会反向污染）
    by_no: dict[int, dict] = {}
    for ch in chapters:
        if ch["no"] not in by_no:
            by_no[ch["no"]] = ch
    return [by_no[k] for k in sorted(by_no)]


# 分包文件名形态：站点 anchor 原文，如「我不是戏神(1-500章).txt」
_PKG_NAME_RE = re.compile(r"^(?P<stem>.+?)\((?P<lo>\d+)-(?P<hi>\d+)章\)\.txt$")


def find_book_packages(save_dir: str, book_name: str) -> list[tuple[str, int, int]]:
    """列出属于本书的分包 [(文件名, 起始章, 结束章)]。

    落盘名用的是站点 anchor 原文，常带书名号/繁体/后缀（实证：
    《我不是戏神》(1-500章).txt、我不是戲神(501-1000章).txt），
    原先只用 startswith(番茄书名) 判定会漏删、在目录里留下几十 MB 冗余。
    这里用与内容校验同一把尺子（title_match_ratio）识别，
    供「覆盖度闸门」与「删包」共用同一份匹配结果。
    """
    out: list[tuple[str, int, int]] = []
    try:
        names = os.listdir(save_dir)
    except OSError:
        return out
    for fn in names:
        m = _PKG_NAME_RE.match(fn)
        if not m:
            continue
        stem = m.group("stem").strip("《》〈〉 \t")
        if stem == book_name or title_match_ratio(book_name, stem) >= 0.6:
            out.append((fn, int(m.group("lo")), int(m.group("hi"))))
    return out


def export_merged_txt(
    save_dir: str,
    book_name: str,
    author: str,
    description: str,
    chapters: list[dict],
    progress: Callable[[str], None] | None = None,
) -> str:
    """
    合并全本为单个 {书名}.txt（下载管理目录最终交付物）：
    《书名》 / 作者 / 简介：… / 各章正文；标题行与正文同样清除水印行与 HTML 导航实体；
    合并成功后删除该书的分包文件（已被合并版替代）。

    V26.9 覆盖度闸门：合并版字节数不足分包总量一半时**保留分包**——
    实证过 chapters=[] 时会写出 54 字节空壳并把两个 3 万字分包删掉，
    销毁的是唯一完整的原始数据，重下才能恢复。

    Returns:
        合并文件路径；无可导出章节时返回 ""（不写文件、不动分包）
    """
    def _p(msg: str) -> None:
        if progress:
            progress(msg)

    pkgs = find_book_packages(save_dir, book_name)
    pkg_bytes = 0
    for fn, _lo, _hi in pkgs:
        try:
            pkg_bytes += os.path.getsize(os.path.join(save_dir, fn))
        except OSError as exc:
            logger.debug("[txt_site_source] Suppressed: %s", exc)

    if not chapters:
        _p(f"《{book_name}》无可导出章节 → 跳过合并，保留 {len(pkgs)} 个分包")
        logger.warning(
            f"[TxtSite] 《{book_name}》对齐结果为空，跳过合并导出（分包已保留）"
        )
        return ""

    _p(f"正在合并导出《{book_name}》…")
    os.makedirs(save_dir, exist_ok=True)
    safe_title = re.sub(r'[\\/:*?"<>|]', "_", book_name).strip() or "未命名"
    parts: list[str] = [f"《{book_name}》", f"作者：{author or '佚名'}", ""]
    desc = clean_site_artifacts((description or "").strip())
    if desc:
        parts.append("简介：" + desc)
        parts.append("")
    for ch in chapters:
        # 标题行同样要清洗：split_txt_into_chapters 的 title 取的是站点原始行
        parts.append(clean_site_artifacts(str(ch.get("title") or "")))
        parts.append(clean_site_artifacts(str(ch.get("content") or "")))
        parts.append("")
    out = os.path.join(save_dir, f"{safe_title}.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(parts).strip() + "\n")
    _p(f"《{book_name}》导出成功")

    merged_bytes = os.path.getsize(out)
    # 阈值 0.5 的校准依据（2026-09-21 实测《我不是戏神》4 包 12.47MB / 1920 章）：
    #   全本 1920 章 → 0.988（删包）｜前 500 章 → 0.255｜前 100 章 → 0.054｜前 20 章 → 0.011（均保留）
    # 完整导出与任何部分导出之间存在数量级空档，0.5 两侧各有约 2 倍余量。
    if pkg_bytes and merged_bytes < pkg_bytes * 0.5:
        _p(
            f"合并版 {merged_bytes // 1024} KB 不足分包总量 {pkg_bytes // 1024} KB 的一半"
            f"（本次仅导出 {len(chapters)} 章）→ 保留 {len(pkgs)} 个分包，不删更完整的原始数据"
        )
        logger.warning(
            f"[TxtSite] 《{book_name}》合并版覆盖不足"
            f"（{merged_bytes}/{pkg_bytes} 字节，{len(chapters)} 章），分包已保留"
        )
        return out

    _p(f"正在删除《{book_name}》分包…")
    removed = 0
    for fn, _lo, _hi in pkgs:
        try:
            os.remove(os.path.join(save_dir, fn))
            removed += 1
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[TxtSite] 分包清理失败（忽略）: {fn} - {e}")
    _p(f"分包删除完成（{removed} 个）")
    logger.info(f"[TxtSite] 合并版已导出: {out}（清理分包 {removed} 个）")
    return out


async def heal_fill_from_txt_sites(
    book_name: str,
    author: str,
    needed_numbers: list[int] | None,
    official_titles: dict[int, str],
    progress: Callable[[str, int, int], Awaitable[None]] | None = None,
    save_dir: str = "",
) -> tuple[dict[int, dict], str]:
    """
    遍历所有启用的 TXT 站点，下载全本并切章，返回（官方章号 → 章节内容, 站点简介）。

    Args:
        needed_numbers: 需要补的章号列表；None = 官方目录全部章节
            （重建模式：TXT 站内容即官方编排，可整体覆盖纠正历史污染的章号）
        official_titles: {chapter_number: title}（来自番茄官方目录，index+1 为章号）

    Returns:
        ({chapter_number: {no, title, content}}, site_description)；
        找不到书/无分段/全不匹配时返回 ({}, "")，简介为站点详情页原文
    """
    needed = set(needed_numbers) if needed_numbers else set(official_titles.keys())
    if not needed:
        return {}, ""

    combined: dict[int, dict] = {}
    first_desc = ""
    for site in load_sites():
        if not site.get("enabled", True):
            continue
        remaining = needed - set(combined.keys())
        if not remaining:
            break
        try:
            book = await find_book_by_author(site, book_name, author)
            if not book:
                if progress:
                    await progress(f"[{site['name']}] 未收录该书", 0, 1)
                continue
            if progress:
                await progress(f"[{site['name']}] 已找到书籍 (id={book.site_book_id})，解析 TXT 分包...", 0, 1)
            site_desc = await fetch_book_description(site, book.site_book_id)
            raw_chapters = await fetch_full_book_chapters(
                site, book.site_book_id, progress,
                expect_title=book.title, save_dir=save_dir,
            )
            if progress:
                await progress(
                    f"[{site['name']}] TXT 全本解析完成：{len(raw_chapters)} 章，开始与官方目录对齐...",
                    0, 1,
                )

            # 对齐：官方章号 → TXT 章节（两级阈值，防引流章节与站点错乱段混入）
            # 直采：TXT 章号 ∈ needed 且与官方同号标题 ratio>=0.45（同号多候选取最高）
            # 兜底：标题全目录最优匹配 ratio>=0.80（收紧，拒绝「厨神的起点/全新的
            # 起点」0.6 这类擦边误配）
            aligned: dict[int, dict] = {}
            direct_best: dict[int, tuple[float, dict]] = {}
            for ch in raw_chapters:
                if ch["no"] in remaining and ch["no"] in official_titles:
                    r = title_match_ratio(official_titles[ch["no"]], ch["title"])
                    if r >= 0.45:
                        old = direct_best.get(ch["no"])
                        if old is None or r > old[0]:
                            direct_best[ch["no"]] = (r, ch)
            for no, (_r, ch) in direct_best.items():
                ch = dict(ch)
                ch["no"] = no
                aligned[no] = ch

            direct_nos = set(direct_best.keys())
            unmatched = 0
            # V26.9: 兜底对齐只在自身章号 ±ALIGN_WINDOW 内找候选。
            # 原实现对每个未直采章遍历「全部未命中官方章号」跑 SequenceMatcher，
            # 全本 1000+ 章时是百万级比对，「对齐中」可卡分钟级。
            # 站点与官方编排的偏移实证为前 27 章量级（见模块头注释），±50 有余量。
            ALIGN_WINDOW = 50
            for ch in raw_chapters:
                if ch["no"] in direct_nos:
                    continue  # 该章已由直采命中，跳过（防同章重复参与兜底）
                lo_no = ch["no"] - ALIGN_WINDOW
                hi_no = ch["no"] + ALIGN_WINDOW
                best_no, best_r = None, 0.0
                for off_no in remaining:
                    if off_no in aligned or not (lo_no <= off_no <= hi_no):
                        continue
                    r = title_match_ratio(official_titles[off_no], ch["title"])
                    if r > best_r:
                        best_no, best_r = off_no, r
                if best_no is not None and best_r >= 0.80:
                    ch = dict(ch)
                    ch["no"] = best_no
                    aligned[best_no] = ch
                else:
                    unmatched += 1

            if progress:
                await progress(
                    f"[{site['name']}] 对齐完成：命中 {len(aligned)}/{len(needed)} 个待补章（无法对齐丢弃 {unmatched} 章）",
                    0, 1,
                )
            if aligned:
                combined.update(aligned)
                if not first_desc:
                    first_desc = site_desc
                if progress:
                    await progress(
                        f"[{site['name']}] 累计命中 {len(combined)}/{len(needed)} 章，继续尝试其他站点补齐缺口…",
                        0, 1,
                    )
                if len(combined) >= len(needed):
                    return combined, first_desc
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[TxtSite] 站点 {site.get('name')} 处理失败: {e}")
            if progress:
                await progress(f"[{site['name']}] 失败: {e}", 0, 1)
    return combined, first_desc

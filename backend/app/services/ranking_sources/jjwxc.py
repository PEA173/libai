"""jjwxc.py — 晋江文学城榜单适配器（topten.php HTML，gb18030，实机探通版）。

取数形态：topten.php?orderstr=N 的表格页；行结构 8 列：
    排名 / 作者 / 文案(含书名锚点) / 分类(原创-言情-…) / 状态 / 字数 / 积分 / 发表时间。
书名在 onebook 锚点的 title 属性（title 在 href 之前——不能用 href 起点的短正则）。
只读公开页；解析不出榜单就抛 AdapterError（fail closed）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import html as html_lib
import logging
import re
from typing import Any, Dict, List, Optional

import httpx

from app.services.ranking_sources.http_client import fetch_with_retry

logger = logging.getLogger(__name__)

_BASE = "https://www.jjwxc.net"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# list_key → orderstr（实机验证：月榜5 / 季榜4 / 半年榜6 / 新晋3 / 总分7 / 千字21 / 完结全订22 / VIP新文24）
_LIST_ROUTES: Dict[str, int] = {
    "totalpoints": 7,    # 总分排行榜（200 行）
    "total": 7,
    "month": 5,          # 月榜
    "season": 4,         # 季榜
    "half": 6,           # 半年榜
    "newauthor": 3,      # 新晋作者榜
    "qianzi": 21,        # 千字金榜·言情站（200 行）
    "finish_quan": 22,   # 完结全订榜（多表，取首个连续名次段）
    "new_vip": 24,       # VIP新文榜
}

_MAX_ROWS = 100  # 完结全订榜 590 行含多段，取前 100 名
_META_CACHE: Dict[str, Dict[str, str]] = {}
_META_HYDRATE_LIMIT = 100  # 为全榜前 100 本并发补齐封面/文案（带进程级缓存）


def _plain_intro(raw: Any) -> str:
    """晋江文案是转义过的富文本（&lt;br/&gt;），统一还原成纯文本段落。"""
    text = html_lib.unescape(str(raw or ""))
    text = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", text)
    text = re.sub(r"(?i)</\s*p\s*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def _fetch_jjwxc_meta_one(novelid: str) -> Dict[str, str]:
    """一次请求拿齐封面 + 文案（榜单表格页本身没有简介，只有 rel 属性）。"""
    if novelid in _META_CACHE:
        return _META_CACHE[novelid]
    try:
        resp = httpx.get(
            f"https://app-cdn.jjwxc.net/androidapi/novelbasicinfo?novelId={novelid}",
            headers=_HEADERS,
            timeout=6.0,
            follow_redirects=True,
        )
        if resp.status_code == 200:
            data = resp.json() if isinstance(resp.json(), dict) else {}
            cover = str(data.get("novelCover") or data.get("cover") or "").strip()
            if cover.startswith("//"):
                cover = "https:" + cover
            elif cover.startswith("http://"):
                cover = "https://" + cover[7:]
            meta = {
                "cover": cover,
                "intro": _plain_intro(data.get("novelIntro") or data.get("novelIntroShort")),
                "author": str(data.get("authorName") or "").strip(),
                "tags": str(data.get("novelTags") or "").strip(),
            }
            _META_CACHE[novelid] = meta
            return meta
    except Exception:
        logger.debug("[jjwxc] 获取详情失败 novelId=%s", novelid)
    return {}


_JUNK_DESC_RE = re.compile(
    r"^(nofollow|external|noopener|noreferrer|_blank|self|next|prev|"
    r"连载中?|已完结|完结|完本|vip|收费|免费)$",
    re.I,
)


def _looks_like_junk_desc(value: str) -> bool:
    """判断旧 description 是不是被误写进来的标记词（不是文案）。"""
    text = str(value or "").strip()
    if not text:
        return True
    if _JUNK_DESC_RE.match(text):
        return True
    # 很短且没有任何句子标点，基本不是简介
    return len(text) < 12 and not re.search(r"[，。！？；：,.!?;:]", text)


def _hydrate_jjwxc_meta(books: List[Dict[str, Any]]) -> None:
    """为榜单前 N 本补齐封面与真实文案；只填空值，不覆盖已解析到的字段。"""
    targets = books[:_META_HYDRATE_LIMIT]
    if not targets:
        return
    ids = [str(b.get("book_id") or "").replace("jjwxc_", "") for b in targets]
    with ThreadPoolExecutor(max_workers=16) as pool:
        metas = list(pool.map(_fetch_jjwxc_meta_one, ids))
    for book, meta in zip(targets, metas):
        if not meta:
            continue
        if meta.get("cover"):
            book["cover_url"] = meta["cover"]
        # 旧解析把 rel 属性当简介写进库（nofollow/状态词之类），会挡住真实文案；
        # 只替换“空值或明显是标记词”的旧值，真实简介保持不动。
        old_desc = str(book.get("description") or "").strip()
        if meta.get("intro") and _looks_like_junk_desc(old_desc):
            book["description"] = meta["intro"]
        if meta.get("author") and not str(book.get("author") or "").strip():
            book["author"] = meta["author"]
        if meta.get("tags") and not book.get("tags"):
            book["tags"] = [t for t in re.split(r"[,，、]", meta["tags"]) if t]


class AdapterError(RuntimeError):
    """解析失败 / 上游不可用——调用方按 fail closed 处理，绝不半份假榜。"""


def supported_lists() -> List[str]:
    return sorted(_LIST_ROUTES)


def _fetch_orderstr(orderstr: int, timeout: float) -> List[Dict[str, Any]]:
    url = f"{_BASE}/topten.php?orderstr={orderstr}"
    try:
        resp = fetch_with_retry(url, headers=_HEADERS, timeout=timeout)
    except httpx.HTTPError as exc:
        raise AdapterError(f"晋江请求失败 {url}: {exc}") from exc
    if resp.status_code != 200:
        raise AdapterError(f"晋江返回 {resp.status_code}（{url}）——按 fail closed 处理")
    resp.encoding = "gb18030"
    return _parse_rank_html(resp.text)


def fetch_publish_dates(list_key: str, *, timeout: float = 12.0) -> Dict[str, str]:
    """只抓榜单页并解析「book_id -> 发表日期(YYYY-MM-DD)」，不做文案/封面补全（轻量）。

    用于市场认知里筛选「近两年在榜新书」；不落库、不改同步链路。
    """
    if list_key not in _LIST_ROUTES:
        raise AdapterError(f"晋江未登记榜单元型: {list_key}")
    books = _fetch_orderstr(_LIST_ROUTES[list_key], timeout)
    return {
        str(b.get("book_id") or ""): str(b.get("publish_date") or "")
        for b in books
        if b.get("book_id") and b.get("publish_date")
    }


def fetch_list(list_key: str, *, timeout: float = 25.0) -> List[Dict[str, Any]]:
    """抓一个晋江榜。晋江无男女频（言情站），故无 gender 参数。"""
    if list_key not in _LIST_ROUTES:
        raise AdapterError(f"晋江未登记榜单元型: {list_key}")
    books = _fetch_orderstr(_LIST_ROUTES[list_key], timeout)
    if len(books) < 10 and list_key == "new_vip":
        books = _fetch_orderstr(_LIST_ROUTES["newauthor"], timeout)
    if len(books) < 10:
        raise AdapterError(
            f"晋江解析仅得 {len(books)} 本（<10，可能页面结构变化）——fail closed"
        )
    _hydrate_jjwxc_meta(books)
    return books


_TAG_RE = re.compile(r"<[^>]+>")
_ROW_RE = re.compile(r"<tr[^>]*>(?:(?!</tr>).)*onebook(?:(?!</tr>).)*</tr>", flags=re.S)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", flags=re.S)
_ONEBOOK_TAG_RE = re.compile(r'<a\s[^>]*href="onebook\.php\?novelid=(\d+)"[^>]*>', flags=re.S)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub("", text)).replace("&nbsp;", " ").strip()


def _parse_rank_html(html: str) -> List[Dict[str, Any]]:
    rows = _ROW_RE.findall(html)
    books: List[Dict[str, Any]] = []
    seen_first_rank = False
    for row in rows:
        cells = _CELL_RE.findall(row)
        if len(cells) < 8:
            continue
        rank_txt = _clean(cells[0])
        if not rank_txt.isdigit():
            continue
        rank = int(rank_txt)
        if rank == 1 and seen_first_rank:
            break  # 名次重置 = 进入第二张表，止步（完结全订榜多表防护）
        seen_first_rank = seen_first_rank or rank == 1
        if len(books) >= _MAX_ROWS:
            break

        author = _clean(cells[1])
        category = _clean(cells[3])
        status = _clean(cells[4])
        words_txt = _clean(cells[5]).replace(",", "")
        points_txt = _clean(cells[6]).replace(",", "")
        # 第 8 列 = 发表时间（如 2018-10-24 00:00:00）；仅认 YYYY-MM-DD，其余留空
        pub_raw = _clean(cells[7])
        publish_date = pub_raw[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", pub_raw) else ""

        anchor = _ONEBOOK_TAG_RE.search(row)
        if not anchor:
            continue
        novelid = anchor.group(1)
        title_m = re.search(r'title="([^"]+)"', anchor.group(0))
        title = title_m.group(1).strip() if title_m else _clean(cells[2])
        if not title:
            continue  # 无书名不计入（宁缺毋假）
        # 榜单表格页没有简介：rel 属性只是关系标记，不能当文案。
        # 真实文案由 _hydrate_jjwxc_meta 从 novelbasicinfo 的 novelIntro 补齐。
        description = ""

        words = int(words_txt) if words_txt.isdigit() else None
        points = int(points_txt) if points_txt.isdigit() else None

        books.append({
            "book_id": f"jjwxc_{novelid}",
            "name": title,
            "author": author,
            "rank": rank,
            "heat": points,
            "heat_label": "积分",
            "words": words,
            "status": status or None,
            "category": category or "",
            "sub_category": "",
            "tags": [p for p in (category or "").split("-") if p],
            "description": description,
            "publish_date": publish_date,
            "source": "jjwxc_html",
        })
    return books


def parse_fixture(html: str) -> List[Dict[str, Any]]:
    """fixture replay 入口（离线测试用，与在线同一解析器）。"""
    return _parse_rank_html(html)

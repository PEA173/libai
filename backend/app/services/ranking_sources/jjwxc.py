"""jjwxc.py — 晋江文学城榜单适配器（topten.php HTML，gb18030，实机探通版）。

取数形态：topten.php?orderstr=N 的表格页；行结构 8 列：
    排名 / 作者 / 文案(含书名锚点) / 分类(原创-言情-…) / 状态 / 字数 / 积分 / 发表时间。
书名在 onebook 锚点的 title 属性（title 在 href 之前——不能用 href 起点的短正则）。
只读公开页；解析不出榜单就抛 AdapterError（fail closed）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
_COVER_CACHE: Dict[str, str] = {}
_COVER_HYDRATE_LIMIT = 100  # 为全榜前 100 本并发补齐高清封面（带进程级缓存）


def _fetch_jjwxc_cover_one(novelid: str) -> str:
    if novelid in _COVER_CACHE:
        return _COVER_CACHE[novelid]
    try:
        resp = httpx.get(
            f"https://app-cdn.jjwxc.net/androidapi/novelbasicinfo?novelId={novelid}",
            headers=_HEADERS,
            timeout=6.0,
            follow_redirects=True,
        )
        if resp.status_code == 200:
            data = resp.json()
            cover = str(data.get("novelCover") or data.get("cover") or "").strip()
            if cover.startswith("//"):
                cover = "https:" + cover
            elif cover.startswith("http://"):
                cover = "https://" + cover[7:]
            _COVER_CACHE[novelid] = cover
            return cover
    except Exception:
        logger.debug("[jjwxc] 获取封面失败 novelId=%s", novelid)
    return ""


def _hydrate_jjwxc_covers(books: List[Dict[str, Any]]) -> None:
    targets = books[:_COVER_HYDRATE_LIMIT]
    if not targets:
        return
    ids = [str(b.get("book_id") or "").replace("jjwxc_", "") for b in targets]
    with ThreadPoolExecutor(max_workers=16) as pool:
        covers = list(pool.map(_fetch_jjwxc_cover_one, ids))
    for book, cov in zip(targets, covers):
        if cov:
            book["cover_url"] = cov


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
    _hydrate_jjwxc_covers(books)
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

        anchor = _ONEBOOK_TAG_RE.search(row)
        if not anchor:
            continue
        novelid = anchor.group(1)
        title_m = re.search(r'title="([^"]+)"', anchor.group(0))
        title = title_m.group(1).strip() if title_m else _clean(cells[2])
        if not title:
            continue  # 无书名不计入（宁缺毋假）
        rel_m = re.search(r'rel="([^"]+)"', anchor.group(0))
        description = _clean(rel_m.group(1)) if rel_m else ""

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
            "source": "jjwxc_html",
        })
    return books


def parse_fixture(html: str) -> List[Dict[str, Any]]:
    """fixture replay 入口（离线测试用，与在线同一解析器）。"""
    return _parse_rank_html(html)

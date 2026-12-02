"""qidian.py — 起点中文网榜单适配器（m.qidian.com 移动站 SSR 解析）。

取数形态：https://m.qidian.com/rank/{route}/catid{cat}/ 的 div.y-list__item 列表。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import httpx
from bs4 import BeautifulSoup

from app.services.ranking_sources.http_client import fetch_with_retry

logger = logging.getLogger(__name__)

_BASE = "https://m.qidian.com"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_LIST_ROUTES: Dict[str, Dict[str, str]] = {
    "yuepiao": {"route": "yuepiao", "heat_label": "月票"},
    "changxiao": {"route": "hotsales", "heat_label": "热度"},
    "hotsales": {"route": "hotsales", "heat_label": "热度"},
    "yuedu": {"route": "readindex", "heat_label": "阅读"},
    "readindex": {"route": "readindex", "heat_label": "阅读"},
    "tuijian": {"route": "rec", "heat_label": "推荐"},
    "rec": {"route": "rec", "heat_label": "推荐"},
    "shuyou": {"route": "newfans", "heat_label": "粉丝"},
    "newfans": {"route": "newfans", "heat_label": "粉丝"},
    "xinshu": {"route": "newbook", "heat_label": "热度"},
    "newbook": {"route": "newbook", "heat_label": "热度"},
    "qianyue": {"route": "sign", "heat_label": "热度"},
    "sign": {"route": "sign", "heat_label": "热度"},
    "newauthor": {"route": "newauthor", "heat_label": "热度"},
}

# 起点中文网真实分类 ID（实机探通：/rank/{route}/catid{cat}/）
QIDIAN_CATEGORY_IDS: Dict[str, str] = {
    "全站": "-1",
    "全部分类": "-1",
    "全部": "-1",
    "玄幻": "21",
    "奇幻": "1",
    "武侠": "2",
    "仙侠": "22",
    "都市": "4",
    "现实": "15",
    "军事": "6",
    "历史": "5",
    "游戏": "7",
    "体育": "8",
    "科幻": "9",
    "悬疑灵异": "10",
    "诸天无限": "20109",
    "轻小说": "12",
}


class AdapterError(RuntimeError):
    """解析失败或上游不可用"""


def supported_lists() -> List[str]:
    return sorted(_LIST_ROUTES)


def _parse_wan_number(raw: str) -> Optional[int]:
    if not raw:
        return None
    m = re.search(r"([\d.,]+)\s*(万|亿)?", raw)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = m.group(2)
    if unit == "亿":
        return int(round(val * 100_000_000))
    if unit == "万":
        return int(round(val * 10_000))
    return int(round(val))


def _normalize_url(u: str) -> str:
    u = (u or "").strip()
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("/"):
        return _BASE + u
    return u


def fetch_list(
    list_key: str = "yuepiao",
    gender: str = "male",
    *,
    cat: str = "-1",
    category: str = "",
    timeout: float = 20.0,
) -> List[Dict[str, Any]]:
    meta = _LIST_ROUTES.get(list_key)
    if not meta:
        raise AdapterError(f"起点未登记榜单元型: {list_key}")
    cat_key = str(category or "").strip()
    resolved_cat = QIDIAN_CATEGORY_IDS.get(cat_key, cat) if cat_key else cat
    url = f"{_BASE}/rank/{meta['route']}/catid{resolved_cat}/"
    try:
        resp = fetch_with_retry(url, headers=_HEADERS, timeout=timeout)
    except httpx.HTTPError as exc:
        raise AdapterError(f"起点请求失败 {url}: {exc}") from exc
    if resp.status_code != 200:
        raise AdapterError(f"起点返回 {resp.status_code} ({url})")
    books = _parse_html(resp.text, heat_label=meta["heat_label"])
    if not books:
        raise AdapterError(f"起点页面未解析出任何书籍 ({url})")
    return books


def _parse_html(html: str, *, heat_label: str = "月票") -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items = soup.select("div.y-list__item")
    books: List[Dict[str, Any]] = []
    for idx, node in enumerate(items, start=1):
        h2 = node.find("h2")
        title = h2.get_text(strip=True) if h2 else ""
        if not title:
            continue
        a_tag = node.find("a", href=True)
        href = a_tag["href"] if a_tag else ""
        m_id = re.search(r"/book/(\d+)", href)
        raw_id = m_id.group(1) if m_id else str(idx)

        img = node.find("img")
        cover = ""
        if img:
            cover = _normalize_url(img.get("data-src") or img.get("src") or "")

        desc_node = node.find("p", class_=lambda c: c and "bookDesc" in c)
        description = desc_node.get_text(" ", strip=True) if desc_node else ""

        sub_node = node.find("p", class_=lambda c: c and "subTitle" in c)
        sub_text = sub_node.get_text(" ", strip=True) if sub_node else ""
        parts = [p.strip() for p in sub_text.split("·") if p.strip()]
        author = parts[0] if len(parts) >= 1 else ""
        category = parts[1] if len(parts) >= 2 else "全站"
        words_raw = parts[2] if len(parts) >= 3 else sub_text
        words = _parse_wan_number(words_raw) or 0

        heat_node = node.find("div", class_=lambda c: c and "bookTitleR" in c)
        heat_raw = heat_node.get_text(" ", strip=True) if heat_node else ""
        heat = _parse_wan_number(heat_raw) or 0

        books.append({
            "book_id": f"qidian_{raw_id}",
            "name": title,
            "author": author,
            "rank": idx,
            "heat": heat,
            "heat_label": heat_label,
            "words": words,
            "status": "连载",
            "category": category,
            "sub_category": "",
            "tags": [category] if category else [],
            "description": description,
            "cover_url": cover,
            "source": "qidian_html",
        })
    return books

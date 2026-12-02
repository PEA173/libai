"""faloo.py — 飞卢小说网榜单适配器（b.faloo.com HTML，gb18030 解析）。"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import httpx
from bs4 import BeautifulSoup

from app.services.ranking_sources.http_client import fetch_with_retry

logger = logging.getLogger(__name__)

_BASE = "https://b.faloo.com"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_LIST_ROUTES: Dict[str, Dict[str, str]] = {
    "yuepiao": {"path": "y_{cat}_0_0_0_3_15_{page}.html", "heat_label": "月票"},
    "xinshu_pk": {"path": "y_{cat}_0_0_0_0_66_{page}.html", "heat_label": "PK值"},
    "newpk": {"path": "y_{cat}_0_0_0_0_66_{page}.html", "heat_label": "PK值"},
    "dianji": {"path": "y_{cat}_0_0_0_0_2_{page}.html", "heat_label": "点击"},
    "click": {"path": "y_{cat}_0_0_0_0_2_{page}.html", "heat_label": "点击"},
    "dashang": {"path": "y_{cat}_0_0_0_3_13_{page}.html", "heat_label": "打赏"},
    "reward": {"path": "y_{cat}_0_0_0_3_13_{page}.html", "heat_label": "打赏"},
    "xianhua": {"path": "y_{cat}_0_0_0_0_4_{page}.html", "heat_label": "鲜花"},
    "flower": {"path": "y_{cat}_0_0_0_0_4_{page}.html", "heat_label": "鲜花"},
    "shoucang": {"path": "y_{cat}_0_0_0_0_7_{page}.html", "heat_label": "收藏"},
    "collect": {"path": "y_{cat}_0_0_0_0_7_{page}.html", "heat_label": "收藏"},
    "cuigeng": {"path": "y_{cat}_0_0_0_0_19_{page}.html", "heat_label": "催更"},
    "urge": {"path": "y_{cat}_0_0_0_0_19_{page}.html", "heat_label": "催更"},
    "wanben": {"path": "y_{cat}_0_0_0_2_2_{page}.html", "heat_label": "点击"},
    "finished": {"path": "y_{cat}_0_0_0_2_2_{page}.html", "heat_label": "点击"},
}

# 飞卢小说网真实分类 ID（实机探通：/y_{cat}_0_0_0_..._{page}.html）
FALOO_CATEGORY_IDS: Dict[str, str] = {
    "全部": "0",
    "全部分类": "0",
    "同人小说": "44",
    "玄幻奇幻": "1",
    "武侠仙侠": "6",
    "都市言情": "4",
    "军事历史": "3",
    "科幻网游": "2",
    "恐怖灵异": "5",
    "青春校园": "7",
    "轻小说": "97",
    "女生小说": "54",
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
    *,
    cat: str = "0",
    category: str = "",
    page: int = 1,
    timeout: float = 20.0,
) -> List[Dict[str, Any]]:
    meta = _LIST_ROUTES.get(list_key)
    if not meta:
        raise AdapterError(f"飞卢未登记榜单元型: {list_key}")
    cat_key = str(category or "").strip()
    resolved_cat = FALOO_CATEGORY_IDS.get(cat_key, cat) if cat_key else cat
    path = meta["path"].format(cat=resolved_cat, page=page)
    url = f"{_BASE}/{path}"
    try:
        resp = fetch_with_retry(url, headers=_HEADERS, timeout=timeout)
    except httpx.HTTPError as exc:
        raise AdapterError(f"飞卢请求失败 {url}: {exc}") from exc
    if resp.status_code != 200:
        raise AdapterError(f"飞卢返回 {resp.status_code} ({url})")
    resp.encoding = "gb18030"
    books = _parse_html(resp.text, heat_label=meta["heat_label"])
    if not books:
        raise AdapterError(f"飞卢页面未解析出任何书籍 ({url})")
    return books


def _parse_html(html: str, *, heat_label: str = "点击") -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items = soup.select("#BookContent div.TwoBox02_02") or soup.select("div.TwoBox02_02")
    books: List[Dict[str, Any]] = []
    for idx, node in enumerate(items, start=1):
        title_a = node.select_one(".TwoBox02_08 h1 a") or node.find("h1")
        if not title_a:
            continue
        title = title_a.get_text(strip=True)
        if not title:
            continue
        href = title_a.get("href") or ""
        m_id = re.search(r"/(\d+)\.html", href)
        raw_id = m_id.group(1) if m_id else str(idx)

        img = node.select_one(".TwoBox02_03 img") or node.find("img")
        cover = ""
        if img:
            cover = _normalize_url(img.get("data-original") or img.get("src") or "")
            if cover.startswith("http://img.faloo.com/"):
                cover = "https://" + cover[7:]

        author_node = node.select_one('.TwoBox02_09 a[href*="t=2"]') or node.select_one(".TwoBox02_09 a")
        author = author_node.get_text(strip=True) if author_node else ""

        cat_node = node.select_one(".fontSize14andHui a")
        category = cat_node.get_text(strip=True) if cat_node else "综合"

        meta_node = node.select_one(".fontSize14andHui")
        meta_text = meta_node.get_text(" ", strip=True) if meta_node else ""
        words = 0
        m_words = re.search(r"字数[：:]\s*([\d.]+\s*万?)", meta_text)
        if m_words:
            words = _parse_wan_number(m_words.group(1)) or 0

        heat = 0
        m_heat = re.search(r"\|[^|：:]+[：:]\s*([\d.]+\s*万?)\s*\|\s*字数", meta_text)
        if m_heat:
            heat = _parse_wan_number(m_heat.group(1)) or 0
        elif not heat:
            m_any = re.search(r"[：:]\s*([\d.]+\s*万?)", meta_text)
            if m_any:
                heat = _parse_wan_number(m_any.group(1)) or 0

        desc_node = node.select_one(".TwoBox02_06 a") or node.select_one(".TwoBox02_06")
        description = desc_node.get_text(" ", strip=True) if desc_node else ""

        books.append({
            "book_id": f"faloo_{raw_id}",
            "name": title,
            "author": author,
            "rank": idx,
            "heat": heat,
            "heat_label": heat_label,
            "words": words,
            "status": "完结" if "完本" in heat_label else "连载",
            "category": category,
            "sub_category": "",
            "tags": [category] if category else [],
            "description": description,
            "cover_url": cover,
            "source": "faloo_html",
        })
    return books

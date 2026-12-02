"""qimao.py — 七猫中文网榜单适配器（HTML/SSR 解析，实机探通版）。

取数形态：www.qimao.com/paihang/{boy|girl}/{type}/{period}/ 的 Nuxt SSR 页，
每榜 20 本，字段齐（书号/排名/书名/作者/分类/字数/连载状态/热度值/更新时间）。
只读公开页，不登录、不碰验证码；解析不出榜单就抛 AdapterError（fail closed）。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import httpx

from app.services.ranking_sources.http_client import fetch_with_retry

logger = logging.getLogger(__name__)

_BASE = "https://www.qimao.com"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_CHANNEL_OF_GENDER = {"male": "boy", "female": "girl"}

# list_key → (路径类型, 周期)；未登记的 list_key 直接不支持
_LIST_ROUTES: Dict[str, tuple] = {
    "hot_date": ("hot", "date"),
    "hot_month": ("hot", "month"),
    "new_date": ("new", "date"),
    "collect_date": ("collect", "date"),
    "update_date": ("update", "date"),
    "over_date": ("over", "date"),
}

# 七猫官网书库真实分类 ID（实机探通：/shuku/a-{cat_id}-a-a-a-a-a-{sort}-1/）
QIMAO_CATEGORY_IDS: Dict[str, str] = {
    # 男频
    "玄幻奇幻": "202",
    "都市": "203",
    "武侠仙侠": "205",
    "历史": "56",
    "军事": "60",
    "科幻": "64",
    "游戏": "75",
    "奇闻异事": "204",
    "体育": "206",
    "N次元": "207",
    # 女频
    "现代言情": "1",
    "古代言情": "2",
    "玄幻仙侠": "21",
    "宫闱宅斗": "209",
    "未来科幻": "22",
    "网游电竞": "25",
}


class AdapterError(RuntimeError):
    """解析失败 / 上游不可用——调用方按 fail closed 处理，绝不半份假榜。"""


def supported_lists() -> List[str]:
    return sorted(_LIST_ROUTES)


def fetch_list(list_key: str, gender: str = "male", *, timeout: float = 25.0) -> List[Dict[str, Any]]:
    """抓一个实体榜（list_key + 频道）。返回标准书 dict 列表；解析不足 10 本即抛错。"""
    if list_key not in _LIST_ROUTES:
        raise AdapterError(f"七猫未登记榜单元型: {list_key}")
    channel = _CHANNEL_OF_GENDER.get(gender)
    if not channel:
        raise AdapterError(f"七猫频道仅支持 male/female，收到: {gender}")
    list_type, period = _LIST_ROUTES[list_key]
    url = f"{_BASE}/paihang/{channel}/{list_type}/{period}/"

    try:
        resp = fetch_with_retry(url, headers=_HEADERS, timeout=timeout)
    except httpx.HTTPError as exc:
        raise AdapterError(f"七猫请求失败 {url}: {exc}") from exc
    if resp.status_code != 200:
        raise AdapterError(f"七猫返回 {resp.status_code}（{url}）——按 fail closed 处理")
    books = _parse_rank_html(resp.text)
    if len(books) < 10:
        raise AdapterError(f"七猫解析仅得 {len(books)} 本（<10，可能页面结构变化）——fail closed")
    return books


_TAG_RE = re.compile(r"<[^>]+>")


def _tag_text(block: str, pattern: str) -> Optional[str]:
    m = re.search(pattern, block)
    if not m:
        return None
    return _TAG_RE.sub("", m.group(1)).strip()


def _parse_rank_html(html: str) -> List[Dict[str, Any]]:
    """SSR HTML → 标准书 dict。字段缺失就是 None/空串，绝不填 0 或估算值。"""
    books: List[Dict[str, Any]] = []
    # 每个条目从 rank-list-item 开始到下一个 rank-list-item 结束
    blocks = re.split(r'<li class="rank-list-item"', html)[1:]
    for idx, block in enumerate(blocks, start=1):
        book_id_m = re.search(r'href="https://www\.qimao\.com/shuku/(\d+)/"', block)
        title = _tag_text(block, r'class="s-book-title"[^>]*>([^<]+)</a>')
        author = _tag_text(block, r'href="https://www\.qimao\.com/zuozhe/[^"]*"[^>]*>([^<]+)</a>')
        if not book_id_m or not title:
            continue  # 无书号/书名的条目不计入（宁缺毋假）
        rank_m = re.search(r'class="rank-number[^"]*"[^>]*>(\d+)</span>', block)

        # 封面图：兼容 src / data-src 以及协议相对链接 //cdn.qimao.com/...
        cover_m = re.search(r'<img[^>]+(?:data-src|src)="((?:https?:)?//[^"]+)"', block)
        cover_url = cover_m.group(1).strip() if cover_m else ""
        if cover_url.startswith("//"):
            cover_url = "https:" + cover_url

        # 分类：s-book-info 里前两个 shuku 链接文本 = 大类/小类
        cat_links = re.findall(r'href="https://www\.qimao\.com/shuku/a-\d+[^"]*"[^>]*>([^<]+)</a>', block)
        category = cat_links[0] if cat_links else None
        sub_category = cat_links[1] if len(cat_links) > 1 else None

        status_m = re.search(r"<em[^>]*>(连载中|已完结|完结|完本)</em>", block)
        words_m = re.search(r"<em[^>]*>([\d.]+)万字</em>", block)
        intro = _tag_text(block, r'class="s-book-intro"[^>]*>([^<]+)</span>')

        # 热度：rank-num 数值 + rank-unit 单位（万）
        heat = None
        heat_num = _tag_text(block, r'class="rank-num"[^>]*>([\d.]+)</em>')
        heat_unit = _tag_text(block, r'class="rank-unit"[^>]*>([^<]+)</em>')
        if heat_num:
            try:
                val = float(heat_num)
                if heat_unit and "万" in heat_unit:
                    val *= 10000
                heat = int(val)
            except ValueError:
                heat = None

        direction = None
        if 'class="iconfont drop"' in block or "icon-down" in block:
            direction = "down"
        elif "icon-up" in block:
            direction = "up"

        tags = [t for t in (category, sub_category) if t]
        books.append({
            "book_id": f"qimao_{book_id_m.group(1)}",
            "name": title,
            "author": author or "",
            "rank": int(rank_m.group(1)) if rank_m else idx,
            "heat": heat,
            "heat_label": "热度",
            "words": int(float(words_m.group(1)) * 10000) if words_m else None,
            "status": status_m.group(1) if status_m else None,
            "category": category or "",
            "sub_category": sub_category or "",
            "tags": tags,
            "cover_url": cover_url,
            "description": (intro or "").strip(),
            "source": "qimao_html",
        })
    return books


def _parse_shuku_html(html: str, default_category: str = "") -> List[Dict[str, Any]]:
    """解析七猫书库分类页（<li class="qm-cover-text-item ...">）为标准书列表。"""
    books: List[Dict[str, Any]] = []
    blocks = re.split(r'<li class="qm-cover-text-item', html)[1:]
    for idx, block in enumerate(blocks, start=1):
        book_id_m = re.search(r'href="https://www\.qimao\.com/shuku/(\d+)/"', block)
        title = _tag_text(block, r'class="s-tit"[^>]*>\s*<a[^>]*>([^<]+)</a>')
        if not book_id_m or not title:
            continue
        cover_m = re.search(r'<img[^>]+(?:data-src|src)="((?:https?:)?//[^"]+)"', block)
        cover_url = cover_m.group(1).strip() if cover_m else ""
        if cover_url.startswith("//"):
            cover_url = "https:" + cover_url
        author = _tag_text(block, r'class="s-author"[^>]*>([^<]+)</a>') or ""
        sub_cat = _tag_text(block, r'class="s-category"[^>]*>([^<]+)</a>') or ""
        status = _tag_text(block, r'class="s-status"[^>]*>([^<]+)</em>')
        words_m = re.search(r'class="s-words-num"[^>]*>([\d.]+)万字</em>', block)
        desc_m = re.search(r'class="s-desc"[^>]*>([\s\S]*?)</span>', block)
        intro = _TAG_RE.sub("", desc_m.group(1)).strip() if desc_m else ""
        tags = [t for t in (default_category, sub_cat) if t]
        books.append({
            "book_id": f"qimao_{book_id_m.group(1)}",
            "name": title,
            "author": author,
            "rank": idx,
            "heat": None,
            "heat_label": "热度",
            "words": int(float(words_m.group(1)) * 10000) if words_m else None,
            "status": status,
            "category": default_category or sub_cat,
            "sub_category": sub_cat,
            "tags": tags,
            "cover_url": cover_url,
            "description": intro,
            "source": "qimao_shuku_html",
        })
    return books


def fetch_category_books(
    category_name: str,
    gender: str = "male",
    rank_type: str = "",
    *,
    timeout: float = 25.0,
) -> List[Dict[str, Any]]:
    """按七猫书库分类真实抓取该分类下的热门书籍（每页 15~20 本，含封面与简介）。"""
    cat_id = QIMAO_CATEGORY_IDS.get((category_name or "").strip())
    if not cat_id:
        return []
    sort_key = "click"
    if "收藏" in (rank_type or ""):
        sort_key = "collect"
    elif "更新" in (rank_type or ""):
        sort_key = "update"
    url = f"{_BASE}/shuku/a-{cat_id}-a-a-a-a-a-{sort_key}-1/"
    try:
        resp = fetch_with_retry(url, headers=_HEADERS, timeout=timeout)
    except httpx.HTTPError as exc:
        raise AdapterError(f"七猫分类书库请求失败 {url}: {exc}") from exc
    if resp.status_code != 200:
        raise AdapterError(f"七猫分类书库返回 {resp.status_code}（{url}）")
    return _parse_shuku_html(resp.text, default_category=category_name)


def parse_fixture(html: str) -> List[Dict[str, Any]]:
    """fixture replay 入口（离线测试用，与在线同一解析器）。"""
    return _parse_rank_html(html)

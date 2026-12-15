"""yanyan.py — 知乎盐言故事榜单适配器（官方 billboard JSON API）。"""

from __future__ import annotations

import concurrent.futures
import html as html_lib
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.services.ranking_sources.http_client import fetch_with_retry

logger = logging.getLogger(__name__)

_API_URL = "https://www.zhihu.com/api/vip/km-indep-home-comm/billboard/list"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://story.zhihu.com/vip-ranking",
}

_LIST_ROUTES: Dict[str, Dict[str, str]] = {
    "hot": {"tab_type": "hot", "heat_label": "热度"},
    "hot_search": {"tab_type": "hot_search", "heat_label": "热搜", "fixed_channel": "female"},
    "hot-search": {"tab_type": "hot_search", "heat_label": "热搜", "fixed_channel": "female"},
    "yan_value": {"tab_type": "salt_soda", "heat_label": "盐值"},
    "salt": {"tab_type": "salt_soda", "heat_label": "盐值"},
    "new": {"tab_type": "new_book", "heat_label": "热度"},
    "potential": {"tab_type": "potential", "heat_label": "潜力", "fixed_channel": "female"},
    "koubei": {"tab_type": "reputation", "heat_label": "口碑"},
    "reputation": {"tab_type": "reputation", "heat_label": "口碑"},
    "interact": {"tab_type": "interactive", "heat_label": "互动"},
    "interactive": {"tab_type": "interactive", "heat_label": "互动"},
    "changpian": {"tab_type": "well", "heat_label": "热度"},
    "long": {"tab_type": "well", "heat_label": "热度"},
}

# 知乎盐言故事官方 billboard/config filter_key 映射
YANYAN_FILTER_KEYS: Dict[str, str] = {
    "全部": "0",
    "全部分类": "0",
    "言情": "1",
    "现实情感": "2",
    "悬疑": "3",
    "恐怖": "4",
    "权谋": "7",
    "脑洞": "12",
    "大女主": "15",
    "古言": "15",
    "现言": "16",
    "病娇": "18",
    "悬疑推理": "19",
    "恐怖惊悚": "20",
    "甜宠": "31",
    "虐恋": "32",
    "追妻火葬场": "36",
    "家庭": "40",
    "校园": "41",
    "娱乐圈": "43",
    "沙雕文": "44",
    "爽文": "45",
    "复仇": "46",
    "重生": "48",
}


class AdapterError(RuntimeError):
    """解析失败或上游不可用"""


def supported_lists() -> List[str]:
    return sorted(_LIST_ROUTES)


def _parse_wan_number(raw: str) -> Optional[int]:
    if not raw:
        return None
    m = re.search(r"([\d.,]+)\s*(万|亿)?", str(raw))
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


def _request_billboard_rows(
    tab_type: str,
    channel: str,
    filter_key: str,
    limit: int,
    offset: int,
    timeout: float,
) -> list:
    params = {
        "channel_type": channel,
        "filter_key": filter_key,
        "limit": limit,
        "offset": offset,
        "tab_type": tab_type,
    }
    try:
        resp = fetch_with_retry(_API_URL, params=params, headers=_HEADERS, timeout=timeout)
    except httpx.HTTPError as exc:
        raise AdapterError(f"盐言请求失败: {exc}") from exc
    if resp.status_code != 200:
        raise AdapterError(f"盐言返回 {resp.status_code}")
    try:
        payload = resp.json()
    except Exception as exc:
        raise AdapterError(f"盐言 JSON 解析失败: {exc}") from exc
    rows = payload.get("data") if isinstance(payload, dict) else []
    return rows if isinstance(rows, list) else []


def fetch_list(
    list_key: str = "hot",
    gender: str = "female",
    *,
    filter_key: str = "0",
    category: str = "",
    limit: int = 50,
    offset: int = 0,
    timeout: float = 20.0,
) -> List[Dict[str, Any]]:
    meta = _LIST_ROUTES.get(list_key)
    if not meta:
        raise AdapterError(f"盐言未登记榜单元型: {list_key}")
    channel = meta.get("fixed_channel") or (gender if gender in ("male", "female") else "female")
    cat_key = str(category or "").strip()
    resolved_fk = YANYAN_FILTER_KEYS.get(cat_key, filter_key) if cat_key else filter_key
    rows = _request_billboard_rows(meta["tab_type"], channel, resolved_fk, limit, offset, timeout)
    if not rows and meta["tab_type"] == "salt_soda":
        rows = _request_billboard_rows("recommend", channel, resolved_fk, limit, offset, timeout)
    if not rows:
        raise AdapterError("盐言榜单返回空数据")

    books: List[Dict[str, Any]] = []
    for idx, item in enumerate(rows, start=1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        raw_id = str(item.get("id") or idx)
        full_url = str(item.get("url") or "").strip()
        raw_url = full_url.split("?", 1)[0].strip()
        sec_m = re.search(r"paid_column/(\d+)/section/(\d+)", raw_url)
        col_m = re.search(r"paid_column/(\d+)", raw_url)
        ms_m = re.search(r"market/manuscript\b.*[?&]business_id=(\d+)", full_url)
        if sec_m:
            encoded_id = f"yanyan_{sec_m.group(1)}_{sec_m.group(2)}"
        elif col_m:
            encoded_id = f"yanyan_col_{col_m.group(1)}"
        elif ms_m:
            encoded_id = f"yanyan_ms_{ms_m.group(1)}"
        else:
            encoded_id = f"yanyan_{raw_id}"
        labels = [str(x).strip() for x in (item.get("labels") or []) if str(x).strip()]
        category = labels[0] if labels else "盐言故事"
        sub_category = labels[1] if len(labels) > 1 else ""
        t_type = str(item.get("type") or "")
        finish_status = str(item.get("finish_status") or "")
        status = "完结" if ("Section" in t_type or "完结" in finish_status) else "连载"
        heat_raw = str(item.get("interaction_text") or "")
        heat = _parse_wan_number(heat_raw) or 0

        books.append({
            "book_id": encoded_id,
            "name": title,
            "author": str(item.get("author_text") or "").strip(),
            "rank": idx,
            "heat": heat,
            "heat_label": meta["heat_label"],
            "words": 0,
            "status": status,
            "category": category,
            "sub_category": sub_category,
            "tags": labels,
            "description": str(item.get("content_abstract") or "").strip(),
            "cover_url": str(item.get("tab_artwork") or "").strip(),
            "source": "yanyan_api",
        })
    _enrich_yanyan_full_leads(books, top_n=10)
    return books


_YANYAN_LEAD_CACHE: Dict[str, Tuple[float, str]] = {}
_YANYAN_LEAD_TTL = 600.0


def _strip_lead_html(raw: str) -> str:
    text = html_lib.unescape(re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", str(raw or "")))
    text = re.sub(r"(?i)</\s*p\s*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def _fetch_single_yanyan_lead(book_id: str) -> str:
    m = re.match(r"^yanyan_(?:col_)?(\d+)", str(book_id or ""))
    if not m:
        return ""
    col_id = m.group(1)
    now = time.monotonic()
    cached = _YANYAN_LEAD_CACHE.get(col_id)
    if cached and (now - cached[0]) < _YANYAN_LEAD_TTL:
        return cached[1]
    url = f"https://api.zhihu.com/pluton/products/{col_id}/paid_column/detail"
    try:
        resp = httpx.get(url, headers=_HEADERS, timeout=8.0)
        if resp.status_code != 200:
            return ""
        payload = resp.json()
        extra = payload.get("extra") if isinstance(payload, dict) else None
        if not isinstance(extra, dict):
            return ""
        raw_lead = str(extra.get("description") or extra.get("synopsis") or "").strip()
        lead = _strip_lead_html(raw_lead)
        if lead:
            _YANYAN_LEAD_CACHE[col_id] = (now, lead)
        return lead
    except Exception as exc:
        logger.debug("[yanyan] 详情导语补全跳过 (%s): %s", book_id, exc)
        return ""


def _enrich_yanyan_full_leads(books: List[Dict[str, Any]], top_n: int = 10) -> None:
    """并发拉取 Top N 盐言作品的官方详情完整导语，替代榜单 API 截断在 200 字的残缺摘要。"""
    targets = books[: max(1, top_n)]
    if not targets:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        future_map = {
            pool.submit(_fetch_single_yanyan_lead, str(b.get("book_id") or "")): b
            for b in targets
        }
        for fut in concurrent.futures.as_completed(future_map):
            book = future_map[fut]
            try:
                lead = fut.result()
                if lead and len(lead) >= 20:
                    book["description"] = lead
            except Exception:
                continue

# -*- coding: utf-8 -*-
"""
multi_platform_reader.py — 多平台（起点 / 飞卢 / 晋江 / 盐言）在线阅读与下载适配器

职责：
1. 识别多平台 book_id（qidian_* / faloo_* / jjwxc_* / yanyan_*）；
2. 提供统一格式的详情（detail-extended）、目录（catalog）、单章正文（chapter）；
3. 提供统一的下载任务（TXT 开放书源全本优先 → 平台官方公开免费章节直拉兜底），
   写入 NovelDatabase 并导出 TXT 到 novels/<书名>/<书名>.txt，无缝接入现有
   NovelReaderModal / FanqieNovelDetailModal / downloadWithProgress。
"""

from __future__ import annotations

import asyncio
import html as html_lib
import os
import re
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from bs4 import BeautifulSoup
from loguru import logger

from app.services.novel_database import get_novel_database
from app.services.novel_downloader import book_export_dir, safe_book_dirname

EXTERNAL_PLATFORMS = ("qidian", "faloo", "jjwxc", "yanyan", "qimao")

PLATFORM_LABELS: Dict[str, str] = {
    "qidian": "起点中文网",
    "faloo": "飞卢小说",
    "jjwxc": "晋江文学城",
    "yanyan": "知乎盐言故事",
    "qimao": "七猫中文网",
    "fanqie": "番茄小说",
}

_MOBILE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_DESKTOP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# 10 分钟目录缓存：book_id -> (ts, chapters)
_CATALOG_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CATALOG_TTL = 600.0


def _platform_auth_headers(platform: str) -> Dict[str, str]:
    """本机保存了该平台登录态时才附带 Cookie；没有就返回空，绝不伪造身份。

    登录只决定平台是否把已购章节下发给这个请求；是否已购买仍由平台判定。
    """
    try:
        from app.services import platform_auth

        cookie = platform_auth.get_cookie(platform)
        return {"Cookie": cookie} if cookie else {}
    except Exception as exc:
        logger.debug("[MultiPlatformReader] 读取平台登录态跳过 ({}): {}", platform, exc)
        return {}


def parse_platform_book_id(book_id: str) -> Tuple[str, str]:
    """解析平台前缀，返回 (platform, raw_id)。"""
    s = str(book_id or "").strip()
    if s.startswith("zhihu_yanyan_"):
        return "yanyan", s[len("zhihu_yanyan_"):]
    for p in EXTERNAL_PLATFORMS:
        prefix = f"{p}_"
        if s.startswith(prefix):
            return p, s[len(prefix):]
    if s.startswith("fanqie_"):
        return "fanqie", s[len("fanqie_"):]
    return "fanqie", s


def is_external_platform(book_id: str) -> bool:
    """判断是否为起点/飞卢/晋江/盐言这四个非番茄平台 ID。"""
    platform, raw_id = parse_platform_book_id(book_id)
    return platform in EXTERNAL_PLATFORMS and bool(raw_id)


def get_platform_book_url(book_id: str, title: str = "") -> str:
    """返回该书在原平台的官方页面 URL。"""
    platform, raw_id = parse_platform_book_id(book_id)
    if platform == "qidian":
        return f"https://www.qidian.com/book/{raw_id}/"
    if platform == "faloo":
        return f"https://b.faloo.com/{raw_id}.html"
    if platform == "jjwxc":
        return f"https://www.jjwxc.net/onebook.php?novelid={raw_id}"
    if platform == "qimao":
        return f"https://www.qimao.com/shuku/{raw_id}/"
    if platform == "yanyan":
        meta = _lookup_ranking_book_meta(book_id)
        if meta and meta.get("url"):
            return str(meta["url"])
        # 与前端 buildYanyanSourceUrl 同口径：section / column / manuscript 精确直达。
        sec = re.match(r"^(\d+)_(\d+)$", raw_id)
        col = re.match(r"^col_(\d+)$", raw_id, re.IGNORECASE)
        ms = re.match(r"^ms_(\d+)$", raw_id, re.IGNORECASE)
        if sec:
            return f"https://www.zhihu.com/market/paid_column/{sec.group(1)}/section/{sec.group(2)}"
        if col:
            return f"https://www.zhihu.com/market/paid_column/{col.group(1)}"
        if ms:
            return (
                "https://www.zhihu.com/market/manuscript"
                f"?business_id={ms.group(1)}&is_mid_long=true&sku_type=paid_column"
            )
        return f"https://www.zhihu.com/search?type=content&q={title}" if title else "https://story.zhihu.com/"
    return f"https://fanqienovel.com/page/{raw_id}"


def _crawler_db_path() -> str:
    data_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if data_dir:
        candidate = os.path.join(data_dir, "crawler.db")
        if os.path.exists(candidate):
            return candidate
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "data",
        "crawler.db",
    )


def _lookup_ranking_book_meta(book_id: str) -> Optional[Dict[str, Any]]:
    """从本地 crawler.db 的 ranking_books 表查缓存元数据（书名/作者/封面/简介/标签）。"""
    db_path = _crawler_db_path()
    if not os.path.exists(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path, timeout=3)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM ranking_books WHERE book_id = ? LIMIT 1",
                (book_id,),
            ).fetchone()
            if row is not None:
                meta = dict(row)
                from app.services.pua_mapping import clean_ranking_text as _clean

                for key in ("name", "author", "category", "sub_category",
                            "description", "tags", "last_chapter_title", "status"):
                    if isinstance(meta.get(key), str) and meta[key]:
                        meta[key] = _clean(meta[key])
                return meta
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("[MultiPlatformReader] 查询 ranking_books 失败 (%s): %s", book_id, exc)
    return None


def _text_to_paragraphs(text: str) -> List[Dict[str, Any]]:
    """将纯文本按行切分为阅读器使用的 paragraphs 结构。"""
    lines = [ln.strip() for ln in str(text or "").replace("\r\n", "\n").split("\n")]
    paras: List[Dict[str, Any]] = []
    idx = 0
    for ln in lines:
        if not ln:
            continue
        paras.append({"index": idx, "text": ln})
        idx += 1
    return paras


# ─── 盐言移动端目录（api.zhihu.com） ───────────────────────────────────────────

_YANYAN_SECTION_API = "https://api.zhihu.com/pluton/products/{column_id}/paid_column/section"
_YANYAN_PAGE_SIZE = 50
_YANYAN_MAX_PAGES = 100


def _plain_excerpt(value: Any) -> str:
    """把接口摘要清理成纯文本；摘要本身不是正文，不做任何扩写。"""
    raw = html_lib.unescape(re.sub(r"<[^>]+>", "", str(value or "")))
    return re.sub(r"[ \t\r\f\v]+", " ", raw).strip()


def _yanyan_column_id(raw_id: str) -> str:
    """从 col_<id> / <col>_<section> / 兼容纯数字 ID 中取专栏 ID。"""
    col = re.match(r"^col_(\d+)$", raw_id, re.IGNORECASE)
    if col:
        return col.group(1)
    sec = re.match(r"^(\d+)_(\d+)$", raw_id)
    if sec:
        return sec.group(1)
    return raw_id if raw_id.isdigit() else ""


def _yanyan_section_url(column_id: str, section_id: str) -> str:
    return (
        f"https://www.zhihu.com/market/paid_column/"
        f"{column_id}/section/{section_id}"
    )


def _parse_yanyan_catalog_items(
    book_id: str,
    column_id: str,
    rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """把移动端节目录归一化为统一章节结构，保留摘要与权限事实。"""
    chapters: List[Dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        section_id = str(item.get("id") or "").strip()
        if not section_id:
            continue
        resource = item.get("resource") if isinstance(item.get("resource"), dict) else {}
        resource_data = resource.get("data") if isinstance(resource.get("data"), dict) else {}
        abstract = _plain_excerpt(
            resource_data.get("content_abstract")
            or resource_data.get("excerpt")
            or resource_data.get("summary")
        )
        right = item.get("right") if isinstance(item.get("right"), dict) else {}
        owned = bool(right.get("ownership") or right.get("purchased"))
        locked = bool(item.get("is_locked")) and not owned
        if not owned and str(item.get("ownership_type") or "") == "pay":
            locked = True
        title = _plain_excerpt(item.get("title")) or f"第 {len(chapters) + 1} 节"
        source_url = str(resource.get("url") or "").split("?", 1)[0].strip()
        if not source_url.startswith("https://www.zhihu.com/"):
            source_url = _yanyan_section_url(column_id, section_id)
        chapter_meta = item.get("chapter") if isinstance(item.get("chapter"), dict) else {}
        chapters.append({
            "id": section_id,
            "novel_id": book_id,
            "item_id": section_id,
            "chapter_id": str(chapter_meta.get("id") or ""),
            "chapter_number": len(chapters) + 1,
            "title": title,
            "word_count": 0,
            "is_vip": locked,
            "is_locked": locked,
            "is_owned": owned,
            "abstract": abstract,
            "source_url": source_url,
            "catalog_source": "zhihu_mobile_api",
        })
    return chapters


async def _fetch_yanyan_catalog(raw_id: str, book_id: str) -> Optional[List[Dict[str, Any]]]:
    """拉取真实节目录。

    返回 None 表示该 ID 不是 paid_column 或移动端目录不可用，由调用方降级到
    本地榜单简介；返回 [] 表示官方明确没有节目录。这里不获取、也不伪造付费正文。
    """
    column_id = _yanyan_column_id(raw_id)
    if not column_id:
        return None

    headers = {
        **_MOBILE_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.zhihu.com/",
        "X-Requested-With": "Fetch",
    }
    # 用户在本机登录知乎后，目录接口才能返回真实的购买状态（right.ownership）。
    # 只在本地有登录态时附带；没有就按未登录请求，不伪造身份。
    try:
        from app.services import platform_auth as _platform_auth

        _cookie = _platform_auth.get_cookie("zhihu_yanyan")
        if _cookie:
            headers["Cookie"] = _cookie
    except Exception as exc:
        logger.debug("[MultiPlatformReader] 读取知乎登录态跳过: {}", exc)
    rows: List[Dict[str, Any]] = []
    offset = 0
    totals = 0
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=20.0, follow_redirects=True, headers=headers
    ) as client:
        for page_index in range(_YANYAN_MAX_PAGES):
            try:
                resp = await client.get(
                    _YANYAN_SECTION_API.format(column_id=column_id),
                    params={
                        "offset": offset,
                        "limit": _YANYAN_PAGE_SIZE,
                        "order_by": "global_idx",
                    },
                )
            except httpx.HTTPError as exc:
                logger.info("[MultiPlatformReader] 盐言目录请求失败 ({}): {}", book_id, exc)
                return None
            if resp.status_code != 200:
                logger.info(
                    "[MultiPlatformReader] 盐言目录返回 {} ({}, offset={})",
                    resp.status_code, book_id, offset,
                )
                return None
            try:
                payload = resp.json()
            except Exception:
                logger.info("[MultiPlatformReader] 盐言目录不是 JSON ({})", book_id)
                return None
            page_rows = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(page_rows, list):
                return None
            rows.extend(row for row in page_rows if isinstance(row, dict))
            paging = payload.get("paging") if isinstance(payload.get("paging"), dict) else {}
            try:
                totals = int(paging.get("totals") or totals or 0)
            except (TypeError, ValueError):
                totals = totals
            if not page_rows or bool(paging.get("is_end")):
                break
            if totals > 0 and len(rows) >= totals:
                break
            offset += len(page_rows)
            if len(page_rows) < _YANYAN_PAGE_SIZE and not paging.get("next"):
                break
            await asyncio.sleep(0.08)
        else:
            logger.warning("[MultiPlatformReader] 盐言目录达到分页上限 ({})", book_id)
            return None

    return _parse_yanyan_catalog_items(book_id, column_id, rows)


def _yanyan_cached_intro_catalog(book_id: str) -> List[Dict[str, Any]]:
    """移动端目录不可用时的明确降级：只有一条本地榜单简介，不是真实章节。"""
    meta = _lookup_ranking_book_meta(book_id) or {}
    title = str(meta.get("name") or meta.get("title") or "盐言故事").strip()
    return [{
        "id": "ranking_intro",
        "novel_id": book_id,
        "item_id": "ranking_intro",
        "chapter_number": 1,
        "title": f"作品简介 · {title}",
        "word_count": 0,
        "is_vip": False,
        "is_locked": True,
        "is_owned": False,
        "abstract": str(meta.get("description") or "").strip(),
        "source_url": get_platform_book_url(book_id, title),
        "catalog_source": "ranking_cache",
    }]


# ─── 各平台目录抓取 ─────────────────────────────────────────────────────────────


async def _fetch_qidian_catalog(raw_id: str) -> List[Dict[str, Any]]:
    url = f"https://m.qidian.com/book/{raw_id}/catalog/"
    headers = {**_MOBILE_HEADERS, **_platform_auth_headers("qidian")}
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        logger.warning("[MultiPlatformReader] 起点目录返回 %s: %s", resp.status_code, url)
        return []

    # 从起点移动版内嵌 JSON 中提取每章精确字数（"cnt":5028, ..., "id":925357978）
    wc_map: Dict[str, int] = {}
    for wm in re.finditer(r'"cnt"\s*:\s*(\d+)[^}]*?"id"\s*:\s*(\d+)', resp.text):
        try:
            wc_map[wm.group(2)] = int(wm.group(1))
        except (TypeError, ValueError):
            continue

    soup = BeautifulSoup(resp.text, "html.parser")
    chapters: List[Dict[str, Any]] = []
    seen_ids = set()
    pattern = re.compile(rf"/chapter/{re.escape(raw_id)}/(\d+)/?")
    for a in soup.find_all("a", href=pattern):
        # 跳过顶部「最新章节」快捷入口（含日期或“作家入驻”文案）
        raw_txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        if "作家入驻" in raw_txt or re.search(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}", raw_txt):
            continue
        href = str(a.get("href") or "")
        m = pattern.search(href)
        if not m:
            continue
        ch_id = m.group(1)
        if ch_id in seen_ids:
            continue
        seen_ids.add(ch_id)
        is_free_tag = raw_txt.endswith("免费")
        title = re.sub(r"\s*(免费|VIP|收费)\s*$", "", raw_txt).strip()
        if not title:
            title = f"第{len(chapters) + 1}章"
        is_vip = (not is_free_tag) and (
            bool(a.find(class_=re.compile(r"vip|lock", re.I))) or "VIP" in raw_txt.upper() or raw_txt.endswith("收费")
        )
        chapters.append({
            "id": ch_id,
            "novel_id": f"qidian_{raw_id}",
            "item_id": ch_id,
            "chapter_number": len(chapters) + 1,
            "title": title,
            "word_count": wc_map.get(ch_id, 0),
            "is_vip": is_vip,
        })
    return chapters


async def _fetch_faloo_catalog(raw_id: str) -> List[Dict[str, Any]]:
    url = f"https://b.faloo.com/{raw_id}.html"
    headers = {**_DESKTOP_HEADERS, **_platform_auth_headers("faloo")}
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        logger.warning("[MultiPlatformReader] 飞卢目录返回 %s: %s", resp.status_code, url)
        return []
    resp.encoding = "gb18030"
    soup = BeautifulSoup(resp.text, "html.parser")
    chapters: List[Dict[str, Any]] = []
    seen = set()
    pattern = re.compile(rf"/{re.escape(raw_id)}_(\d+)\.html")
    for a in soup.find_all("a", href=pattern):
        href = str(a.get("href") or "")
        m = pattern.search(href)
        if not m:
            continue
        idx_str = m.group(1)
        if idx_str in seen:
            continue
        seen.add(idx_str)
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        if not title:
            title = f"第{idx_str}章"
        chapters.append({
            "id": f"{raw_id}_{idx_str}",
            "novel_id": f"faloo_{raw_id}",
            "item_id": idx_str,
            "chapter_number": len(chapters) + 1,
            "title": title,
            "word_count": 0,
            "is_vip": False,
        })
    return chapters


async def _fetch_jjwxc_catalog(raw_id: str) -> List[Dict[str, Any]]:
    url = f"https://app-cdn.jjwxc.net/androidapi/chapterList?novelId={raw_id}&more=0&whole=1"
    headers = {**_MOBILE_HEADERS, **_platform_auth_headers("jjwxc")}
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        logger.warning("[MultiPlatformReader] 晋江目录返回 %s: %s", resp.status_code, url)
        return []
    try:
        data = resp.json()
    except Exception as exc:
        logger.warning("[MultiPlatformReader] 晋江目录 JSON 解析失败: %s", exc)
        return []
    raw_list = data.get("chapterlist") if isinstance(data, dict) else []
    if not isinstance(raw_list, list):
        return []
    chapters: List[Dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        # chaptertype == "1" 是卷标，跳过
        if str(item.get("chaptertype") or "0") == "1":
            continue
        ch_id = str(item.get("chapterid") or "").strip()
        if not ch_id:
            continue
        ch_name = str(item.get("chaptername") or "").strip()
        ch_intro = str(item.get("chapterintro") or "").strip()
        # 晋江 chaptername 通常已带「第 1 章」前缀，避免重复拼成「第1章 第 1 章」
        if ch_name:
            if re.match(r"^第\s*\d+\s*章", ch_name):
                title = re.sub(r"^第\s*(\d+)\s*章", r"第\1章", ch_name)
            else:
                title = f"第{ch_id}章 {ch_name}"
        else:
            title = f"第{ch_id}章"
        if ch_intro and ch_intro not in title and len(ch_intro) <= 24:
            title = f"{title} · {ch_intro}"
        is_vip = str(item.get("isvip") or "0") not in ("0", "", "False", "false")
        try:
            wc = int(item.get("chaptersize") or 0)
        except (TypeError, ValueError):
            wc = 0
        chapters.append({
            "id": ch_id,
            "novel_id": f"jjwxc_{raw_id}",
            "item_id": ch_id,
            "chapter_number": len(chapters) + 1,
            "title": title,
            "word_count": wc,
            "is_vip": is_vip,
        })
    return chapters


async def _fetch_qimao_catalog(raw_id: str) -> List[Dict[str, Any]]:
    """拉取七猫中文网官方目录 API（JSON，免登录）。"""
    url = f"https://www.qimao.com/api/book/chapter-list?book_id={raw_id}"
    headers = {
        **_DESKTOP_HEADERS,
        "Referer": f"https://www.qimao.com/shuku/{raw_id}/",
        **_platform_auth_headers("qimao"),
    }
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        logger.warning("[MultiPlatformReader] 七猫目录返回 %s: %s", resp.status_code, url)
        return []
    payload = resp.json()
    raw_chapters = ((payload.get("data") or {}).get("chapters") or []) if isinstance(payload, dict) else []
    chapters: List[Dict[str, Any]] = []
    for idx, ch in enumerate(raw_chapters, start=1):
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id") or idx)
        title = str(ch.get("title") or f"第{idx}章").strip()
        try:
            words = int(ch.get("words") or 0)
        except (TypeError, ValueError):
            words = 0
        is_vip = str(ch.get("is_vip") or "0") not in ("0", "", "False", "false")
        try:
            update_time = int(ch.get("update_time") or 0)
        except (TypeError, ValueError):
            update_time = 0
        chapters.append({
            "id": cid,
            "novel_id": f"qimao_{raw_id}",
            "item_id": cid,
            "chapter_number": idx,
            "title": title,
            "word_count": words,
            "is_vip": is_vip,
            "update_time": update_time,
        })
    return chapters


async def get_platform_catalog(book_id: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
    """获取非番茄平台在线章节目录（带 10 分钟缓存）。"""
    now = time.time()
    if not force_refresh and book_id in _CATALOG_CACHE:
        ts, cached = _CATALOG_CACHE[book_id]
        if now - ts < _CATALOG_TTL and cached:
            return cached

    platform, raw_id = parse_platform_book_id(book_id)
    chapters: List[Dict[str, Any]] = []
    try:
        if platform == "qimao":
            chapters = await _fetch_qimao_catalog(raw_id)
        elif platform == "qidian":
            chapters = await _fetch_qidian_catalog(raw_id)
        elif platform == "faloo":
            chapters = await _fetch_faloo_catalog(raw_id)
        elif platform == "jjwxc":
            chapters = await _fetch_jjwxc_catalog(raw_id)
        elif platform == "yanyan":
            chapters = await _fetch_yanyan_catalog(raw_id, book_id)
            if chapters is None:
                chapters = _yanyan_cached_intro_catalog(book_id)
    except Exception as exc:
        logger.warning("[MultiPlatformReader] 拉取目录异常 (%s): %s", book_id, exc)
        chapters = []

    if chapters:
        _CATALOG_CACHE[book_id] = (now, chapters)
    return chapters


# ─── 各平台单章正文抓取 ─────────────────────────────────────────────────────────


async def _fetch_qidian_chapter(raw_id: str, ch_meta: Dict[str, Any]) -> Tuple[str, str]:
    ch_id = str(ch_meta.get("item_id") or ch_meta.get("id") or "")
    if not ch_id:
        return "", ""
    url = f"https://m.qidian.com/chapter/{raw_id}/{ch_id}/"
    headers = {**_MOBILE_HEADERS, **_platform_auth_headers("qidian")}
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        return "", ""

    soup = BeautifulSoup(resp.text, "html.parser")
    # 起点手机版正文在 main / .read-content / article 内
    container = (
        soup.select_one("main")
        or soup.select_one(".read-content")
        or soup.select_one("#chapterContent")
        or soup
    )
    paras: List[str] = []
    for p in container.find_all("p"):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if not txt:
            continue
        # 过滤站点提示/按钮文案
        if any(skip in txt for skip in ("订阅本章节", "客户端阅读", "起点读书", "本章已订阅")):
            continue
        paras.append(txt)

    content = "\n\n".join(paras).strip()
    if not content and ("订阅" in resp.text or "VIP" in resp.text):
        return "", "vip_locked"
    return content, ""


_FALOO_AD_RE = re.compile(
    r"(读书三件事|飞卢小说网提醒您|本故事纯属虚构|如有雷同|纯属巧合|切勿模仿|求鲜花|求评价票|求月票)"
)


async def _fetch_faloo_chapter(raw_id: str, ch_meta: Dict[str, Any]) -> Tuple[str, str]:
    idx_str = str(ch_meta.get("item_id") or ch_meta.get("chapter_number") or "1")
    url = f"https://b.faloo.com/{raw_id}_{idx_str}.html"
    headers = {**_DESKTOP_HEADERS, **_platform_auth_headers("faloo")}
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        return "", ""
    resp.encoding = "gb18030"
    soup = BeautifulSoup(resp.text, "html.parser")
    box = soup.select_one("div.noveContent") or soup.select_one("#content")
    if box is None:
        if "VIP" in resp.text or "订阅" in resp.text:
            return "", "vip_locked"
        return "", ""
    paras: List[str] = []
    for p in box.find_all("p"):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if not txt or _FALOO_AD_RE.search(txt):
            continue
        paras.append(txt)
    if not paras:
        raw_txt = box.get_text("\n", strip=True)
        for ln in raw_txt.split("\n"):
            ln = ln.strip()
            if ln and not _FALOO_AD_RE.search(ln):
                paras.append(ln)
    content = "\n\n".join(paras).strip()
    if not content and ("VIP" in resp.text or "img" in str(box).lower()):
        return "", "vip_locked"
    return content, ""


async def _fetch_jjwxc_chapter(raw_id: str, ch_meta: Dict[str, Any]) -> Tuple[str, str, str]:
    ch_id = str(ch_meta.get("item_id") or ch_meta.get("id") or ch_meta.get("chapter_number") or "1")
    url = f"https://app-cdn.jjwxc.net/androidapi/chapterContent?novelId={raw_id}&chapterId={ch_id}"
    headers = {**_MOBILE_HEADERS, **_platform_auth_headers("jjwxc")}
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        return "", "", ""
    try:
        data = resp.json()
    except Exception as exc:
        logger.debug("[MultiPlatformReader] 晋江章节 JSON 解析失败: %s", exc)
        return "", "", ""
    if not isinstance(data, dict):
        return "", "", ""

    raw_content = str(data.get("content") or "")
    say_body = str(data.get("sayBody") or "").strip()
    if not raw_content:
        msg = str(data.get("message") or "")
        if "VIP" in msg.upper() or "购买" in msg or "登录" in msg or ch_meta.get("is_vip"):
            return "", say_body, "vip_locked"
        return "", say_body, ""

    # 晋江内容含 <br> 与 HTML 实体
    cleaned = re.sub(r"<br\s*/?>", "\n", raw_content, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [ln.strip() for ln in cleaned.replace("\r\n", "\n").split("\n") if ln.strip()]
    return "\n\n".join(lines), say_body, ""


async def _fetch_qimao_chapter(raw_id: str, ch_meta: Dict[str, Any]) -> Tuple[str, str]:
    """拉取七猫中文网单章正文 HTML 并提取段落。"""
    ch_id = str(ch_meta.get("item_id") or ch_meta.get("id") or "")
    if not ch_id:
        return "", ""
    url = f"https://www.qimao.com/shuku/{raw_id}-{ch_id}/"
    headers = {
        **_DESKTOP_HEADERS,
        "Referer": f"https://www.qimao.com/shuku/{raw_id}/",
        **_platform_auth_headers("qimao"),
    }
    async with httpx.AsyncClient(
        trust_env=True, http2=False, timeout=22.0, follow_redirects=True, headers=headers
    ) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        logger.warning("[MultiPlatformReader] 七猫章节返回 %s: %s", resp.status_code, url)
        return "", ""
    soup = BeautifulSoup(resp.text, "html.parser")
    art = soup.select_one("article, .article, .chapter-content, .read-content")
    if not art:
        return "", ("vip_locked" if ch_meta.get("is_vip") else "")
    paras = [
        html_lib.unescape(p.get_text(" ", strip=True))
        for p in art.select("p")
        if p.get_text(strip=True)
    ]
    text = "\n\n".join(p for p in paras if p)
    if not text and ch_meta.get("is_vip"):
        return "", "vip_locked"
    return text, ""


async def _fetch_yanyan_section_content(section_id: str, column_id: str = "") -> str:
    """已登录且已购买时，向官方节目录接口要 content 字段。

    返回空串表示上游没有下发正文（没买/没登录/接口不提供），调用方必须
    继续展示摘要并说明“不是正文”，不得补写。
    """
    if not section_id or not column_id:
        return ""
    try:
        from app.services import platform_auth as _platform_auth

        cookie = _platform_auth.get_cookie("zhihu_yanyan")
    except Exception as exc:
        logger.debug("[MultiPlatformReader] 盐言正文探测读取登录态失败: {}", exc)
        cookie = ""
    if not cookie:
        return ""
    headers = {
        **_MOBILE_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Referer": f"https://www.zhihu.com/market/paid_column/{column_id}/section/{section_id}",
        "X-Requested-With": "Fetch",
        "Cookie": cookie,
    }
    try:
        async with httpx.AsyncClient(
            trust_env=True, http2=False, timeout=20.0, follow_redirects=True, headers=headers
        ) as client:
            resp = await client.get(
                f"{_YANYAN_SECTION_API.format(column_id=column_id)}/{section_id}",
                params={"include": "content,detail"},
            )
        if resp.status_code != 200:
            return ""
        payload = resp.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
        if not row:
            return ""
        resource = row.get("resource") if isinstance(row.get("resource"), dict) else {}
        data = resource.get("data") if isinstance(resource.get("data"), dict) else {}
        raw = data.get("content") or data.get("content_html") or ""
        if not raw:
            return ""
        text = html_lib.unescape(re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", str(raw)))
        text = re.sub(r"(?i)</\s*p\s*>", "\n", text)
        text = re.sub(r"<[^>]+>", "", text)
        return "\n".join(ln.strip() for ln in text.split("\n") if ln.strip()).strip()
    except Exception as exc:
        logger.info("[MultiPlatformReader] 盐言正文探测跳过 ({}): {}", section_id, type(exc).__name__)
        return ""


async def get_platform_chapter_content(book_id: str, chapter_number: int) -> Optional[Dict[str, Any]]:
    """在线直拉非番茄平台单章正文，返回与 downloader.py 同构的章节字典。"""
    platform, raw_id = parse_platform_book_id(book_id)
    if platform == "yanyan":
        catalog = await get_platform_catalog(book_id)
        if not catalog or chapter_number < 1 or chapter_number > len(catalog):
            return None
        ch_meta = catalog[chapter_number - 1]
        ch_title = str(ch_meta.get("title") or f"第{chapter_number}节")
        abstract = str(ch_meta.get("abstract") or "").strip()
        from_ranking = ch_meta.get("catalog_source") == "ranking_cache"
        owned = bool(ch_meta.get("is_owned"))
        locked = bool(ch_meta.get("is_locked") or ch_meta.get("is_vip"))

        # 已购 + 本机有知乎登录态：只尝试官方接口是否下发 content 字段；
        # 上游不给就如实回到摘要，绝不补写或破解。
        if owned and not from_ranking:
            official = await _fetch_yanyan_section_content(
                str(ch_meta.get("item_id") or ""),
                column_id=_yanyan_column_id(raw_id),
            )
            if official:
                return {
                    "id": str(ch_meta.get("item_id") or chapter_number),
                    "novel_id": book_id,
                    "item_id": str(ch_meta.get("item_id") or chapter_number),
                    "chapter_number": chapter_number,
                    "title": ch_title,
                    "content": official,
                    "paragraphs": _text_to_paragraphs(official),
                    "word_count": len(official),
                    "author_say": "",
                    "source": "yanyan_official",
                    "preview_kind": "section_content",
                    "access_state": "owned",
                    "is_full_content": True,
                    "expected_word_count": None,
                    "content_chars": len(re.sub(r"\s+", "", official)),
                    "completeness_ratio": None,
                    "is_truncated": False,
                    "integrity_notice": "",
                    "source_url": str(ch_meta.get("source_url") or get_platform_book_url(book_id, ch_title)),
                }

        if from_ranking and not abstract:
            notice = (
                "盐言移动端节目录暂未收录该作品，本地榜单也没有可展示的简介。"
                "当前没有获取到任何正文；请前往原平台查看。"
            )
            preview_kind = "ranking_description_empty"
        elif from_ranking:
            notice = (
                "盐言移动端节目录暂时不可用，这里展示的是本地榜单缓存中的作品简介，"
                "不是官方章节正文，也不能据此判断完整章节数量。"
            )
            preview_kind = "ranking_description"
        elif owned:
            notice = (
                "已确认该节在当前知乎账号下可阅读，但当前版本尚未接入盐言正文下发通道；"
                "以下仅为官方摘要，不是完整正文。请前往知乎盐言官方页面阅读。"
            )
            preview_kind = "owned_without_content_adapter"
        elif locked:
            notice = (
                "该节为盐言会员/付费内容，当前请求未携带已购买的登录态，"
                "只能展示官方摘要；摘要不是正文，未做补写或破解。"
                "请前往原平台登录或购买后阅读正版全文。"
            )
            preview_kind = "section_abstract"
        else:
            notice = (
                "已获取该节真实目录，但知乎移动端目录接口未下发正文；"
                "以下仅为官方摘要，不是完整章节。请前往原平台阅读。"
            )
            preview_kind = "content_not_delivered"

        return {
            "id": str(ch_meta.get("item_id") or chapter_number),
            "novel_id": book_id,
            "item_id": str(ch_meta.get("item_id") or chapter_number),
            "chapter_number": chapter_number,
            "title": ch_title,
            "content": abstract,
            "paragraphs": _text_to_paragraphs(abstract),
            "word_count": len(abstract),
            "author_say": "",
            "source": "yanyan_protected",
            "preview_kind": preview_kind,
            "access_state": "owned" if owned else ("locked" if locked else "unavailable"),
            "is_full_content": False,
            "expected_word_count": None,
            "content_chars": len(re.sub(r"\s+", "", abstract)),
            "completeness_ratio": None,
            "is_truncated": True,
            "integrity_notice": notice,
            "source_url": str(ch_meta.get("source_url") or get_platform_book_url(book_id, ch_title)),
        }

    catalog = await get_platform_catalog(book_id)
    if not catalog or chapter_number < 1 or chapter_number > len(catalog):
        return None
    ch_meta = catalog[chapter_number - 1]
    ch_title = ch_meta.get("title") or f"第{chapter_number}章"
    item_id = str(ch_meta.get("item_id") or ch_meta.get("id") or chapter_number)

    content = ""
    author_say = ""
    lock_reason = ""
    try:
        if platform == "qimao":
            content, lock_reason = await _fetch_qimao_chapter(raw_id, ch_meta)
        elif platform == "qidian":
            content, lock_reason = await _fetch_qidian_chapter(raw_id, ch_meta)
        elif platform == "faloo":
            content, lock_reason = await _fetch_faloo_chapter(raw_id, ch_meta)
        elif platform == "jjwxc":
            content, author_say, lock_reason = await _fetch_jjwxc_chapter(raw_id, ch_meta)
    except Exception as exc:
        logger.warning("[MultiPlatformReader] 单章抓取失败 (%s#%s): %s", book_id, chapter_number, exc)
        return None

    if not content and lock_reason == "vip_locked":
        p_label = PLATFORM_LABELS.get(platform, platform)
        if _platform_auth_headers(platform):
            notice = (
                f"已带上本机 {p_label} 登录态请求本章，但平台仍未下发正文："
                "可能该账号未购买/未订阅本章，或该平台只允许在官方客户端内阅读。"
                "请到原平台确认购买状态后重试。"
            )
        else:
            notice = (
                f"本章为 {p_label} 付费/VIP 章节，当前未连接该平台账号，无法直读。"
                "请先登录已购买/已订阅的账号，或前往原平台阅读。"
            )
        return {
            "id": item_id,
            "novel_id": book_id,
            "item_id": item_id,
            "chapter_number": chapter_number,
            "title": ch_title,
            "content": notice,
            "paragraphs": _text_to_paragraphs(notice),
            "word_count": len(notice),
            "author_say": author_say,
            "source": f"{platform}_vip_locked",
        }

    if not content:
        return None

    return {
        "id": item_id,
        "novel_id": book_id,
        "item_id": item_id,
        "chapter_number": chapter_number,
        "title": ch_title,
        "content": content,
        "paragraphs": _text_to_paragraphs(content),
        "word_count": len(content),
        "author_say": author_say,
        "source": f"{platform}_online_live",
    }


async def get_platform_book_detail(book_id: str) -> Dict[str, Any]:
    """为非番茄平台构造与 FanqieNovelDetailModal 兼容的扩展详情对象。"""
    platform, raw_id = parse_platform_book_id(book_id)
    p_label = PLATFORM_LABELS.get(platform, platform)
    meta = _lookup_ranking_book_meta(book_id) or {}
    catalog = await get_platform_catalog(book_id)

    title = str(meta.get("name") or meta.get("title") or "").strip()
    if not title and platform == "yanyan" and len(catalog) == 1:
        # 单节短篇的节标题通常就是书名；多节合集不能拿第一节冒充整本书名。
        title = str(catalog[0].get("title") or "").strip()
    title = title or f"{p_label}作品 ({raw_id})"
    author = str(meta.get("author") or "").strip() or "未知作者"
    cover = str(meta.get("cover_url") or "").strip()
    desc = str(meta.get("description") or "").strip()
    if not desc and platform == "yanyan" and catalog:
        desc = str(catalog[0].get("abstract") or "").strip()
    category = str(meta.get("category") or "").strip()
    status_str = str(meta.get("status") or "连载中").strip()
    try:
        read_count = int(meta.get("read_count") or 0)
    except (TypeError, ValueError):
        read_count = 0
    try:
        word_count = int(meta.get("word_count") or meta.get("words") or 0)
    except (TypeError, ValueError):
        word_count = 0

    tags: List[str] = [p_label]
    if category and category not in tags:
        tags.append(category)

    return {
        "book_id": book_id,
        "platform": platform,
        "platform_label": p_label,
        "source_url": get_platform_book_url(book_id, title),
        "title": title,
        "original_title": title,
        "author": author,
        "cover_url": cover,
        "alt_cover_urls": [cover] if cover else [],
        "description": desc,
        "tags": tags,
        "category": category or p_label,
        "status": status_str,
        "word_count": word_count,
        "read_count": read_count,
        "score": 0,
        "chapter_count": len(catalog),
        "total_chapters": len(catalog),
        "first_chapter_title": catalog[0]["title"] if catalog else "",
        "last_chapter_title": catalog[-1]["title"] if catalog else "",
        "last_chapter_time": int(catalog[-1].get("update_time") or 0) if catalog else 0,
    }


# ─── 多平台下载管线 ─────────────────────────────────────────────────────────────


def _export_novel_txt_file(title: str, author: str, description: str, chapters: List[Dict[str, Any]]) -> str:
    """将已入库章节导出为 <download_dir>/<书名>/<书名>.txt（与设置落点一致）。"""
    safe = safe_book_dirname(title or "未命名小说")
    book_dir = book_export_dir(title or "未命名小说")
    out_path = os.path.join(book_dir, f"{safe}.txt")
    lines = [f"《{title}》", f"作者：{author or '佚名'}"]
    if description:
        lines.append(f"简介：{description}")
    lines.append("")
    for ch in chapters:
        lines.append(ch.get("title") or f"第{ch.get('chapter_number', 1)}章")
        lines.append("")
        lines.append(ch.get("content") or "")
        lines.append("")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


async def download_platform_book(
    book_id: str,
    book_name: str = "",
    author: str = "",
    description: str = "",
    max_chapters: Optional[int] = None,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """
    下载非番茄平台作品：
    1. 优先尝试开放 TXT 全本站（如速读谷）按 书名+作者 匹配完整全本；
    2. 未命中时，按平台官方免费目录并发拉取所有可公开访问的免费章节；
    3. 写入 NovelDatabase（source_book_id = book_id）并导出本地 TXT。
    """
    platform, _raw_id = parse_platform_book_id(book_id)
    p_label = PLATFORM_LABELS.get(platform, platform)
    meta = _lookup_ranking_book_meta(book_id) or {}
    title = (book_name or str(meta.get("name") or "")).strip() or book_id
    auth = (author or str(meta.get("author") or "")).strip()
    desc = (description or str(meta.get("description") or "")).strip()
    cover = str(meta.get("cover_url") or "").strip()

    def _report(**kwargs: Any) -> None:
        if progress_cb:
            progress_cb(kwargs)

    started_at = time.time()
    _report(
        status="downloading",
        current_chapter=0,
        total_chapters=0,
        percent=2.0,
        message=f"正在为《{title}》({p_label}) 检索可用书源…",
        started_at=started_at,
    )

    db = get_novel_database()
    existing = await db.get_novel_by_source_book_id(book_id)

    # ── 通道 1：开放 TXT 全本站（按 书名 + 作者 匹配完整全本）──
    try:
        from app.services.txt_site_source import (
            load_sites,
            find_book_by_author,
            fetch_segment_links,
            download_segments,
            split_txt_into_chapters,
        )

        enabled_sites = [s for s in load_sites() if s.get("enabled", True)]
        for site in enabled_sites:
            tb = await find_book_by_author(site, title, auth)
            if not tb:
                continue
            links = await fetch_segment_links(site, tb.site_book_id)
            if not links:
                continue
            _report(
                status="downloading",
                percent=15.0,
                message=f"在开放书源「{site.get('name', 'TXT站')}」找到《{title}》，正在下载 {len(links)} 个分包…",
            )
            texts = await download_segments(site, links, expect_title=title)
            all_chs: List[Dict[str, Any]] = []
            for seg_txt in texts:
                if seg_txt:
                    all_chs.extend(split_txt_into_chapters(seg_txt))
            if max_chapters and max_chapters > 0:
                all_chs = all_chs[:max_chapters]
            if not all_chs:
                continue

            if existing is None:
                existing = await db.create_novel(
                    title=title,
                    author=auth or "佚名",
                    description=desc,
                    source_book_id=book_id,
                    cover_url=cover,
                    total_chapters=len(all_chs),
                )
            novel_db_id = existing["id"]
            saved_rows: List[Dict[str, Any]] = []
            total = len(all_chs)
            for idx, c in enumerate(all_chs, 1):
                c_title = c.get("title") or f"第{idx}章"
                c_body = c.get("content") or ""
                await db.save_chapter(
                    novel_id=novel_db_id,
                    chapter_number=idx,
                    title=c_title,
                    content=c_body,
                    word_count=len(c_body),
                )
                saved_rows.append({"chapter_number": idx, "title": c_title, "content": c_body})
                if idx % 50 == 0 or idx == total:
                    _report(
                        status="downloading",
                        current_chapter=idx,
                        total_chapters=total,
                        percent=round(20.0 + 75.0 * idx / max(1, total), 1),
                        message=f"正在写入章节 {idx}/{total}…",
                    )

            await db.update_novel_progress(novel_db_id, downloaded_chapters=len(saved_rows), status="completed")
            txt_path = _export_novel_txt_file(title, auth, desc, saved_rows)
            _report(
                status="completed",
                current_chapter=len(saved_rows),
                total_chapters=len(saved_rows),
                percent=100.0,
                message=f"下载完成（开放书源全本，共 {len(saved_rows)} 章）",
                export_path=txt_path,
            )
            return {"downloaded": len(saved_rows), "failed": 0, "source": "txt_site", "export_path": txt_path}
    except Exception as exc:
        logger.warning("[MultiPlatformReader] 开放 TXT 书源通道跳过 (%s): %s", book_id, exc)

    # ── 通道 2：平台官方公开免费章节直拉（起点 / 飞卢 / 晋江）──
    if platform == "yanyan":
        msg = f"未在开放书源中找到《{title}》，且知乎盐言故事正文受会员权限保护，建议点击「前往原平台」阅读"
        _report(status="failed", percent=0.0, message=msg)
        return {"downloaded": 0, "failed": 1, "source": "yanyan_protected", "message": msg}

    catalog = await get_platform_catalog(book_id)
    if not catalog:
        msg = f"未能获取到《{title}》({p_label}) 的在线目录，请稍后重试或前往原平台查看"
        _report(status="failed", percent=0.0, message=msg)
        return {"downloaded": 0, "failed": 1, "source": "no_catalog", "message": msg}

    # 仅筛选非 VIP 标记的章节（若未标 VIP 则顺序抓取，遇到连续 3 章 VIP 锁定自动停止）
    target_catalog = catalog[:max_chapters] if (max_chapters and max_chapters > 0) else catalog
    total_target = len(target_catalog)
    _report(
        status="downloading",
        current_chapter=0,
        total_chapters=total_target,
        percent=5.0,
        message=f"正在从 {p_label} 拉取公开章节（共发现 {total_target} 章目录）…",
    )

    if existing is None:
        existing = await db.create_novel(
            title=title,
            author=auth or "佚名",
            description=desc,
            source_book_id=book_id,
            cover_url=cover,
            total_chapters=total_target,
        )
    novel_db_id = existing["id"]

    saved_rows = []
    failed_count = 0
    consecutive_vip = 0

    for ch in target_catalog:
        ch_num = int(ch["chapter_number"])
        if ch.get("is_vip"):
            consecutive_vip += 1
            if consecutive_vip >= 3 and saved_rows:
                break
            continue

        ch_res = await get_platform_chapter_content(book_id, ch_num)
        if not ch_res or str(ch_res.get("source") or "").endswith("vip_locked"):
            consecutive_vip += 1
            failed_count += 1
            if consecutive_vip >= 3 and saved_rows:
                break
            continue

        consecutive_vip = 0
        c_title = ch_res.get("title") or f"第{ch_num}章"
        c_body = ch_res.get("content") or ""
        await db.save_chapter(
            novel_id=novel_db_id,
            chapter_number=ch_num,
            title=c_title,
            content=c_body,
            word_count=len(c_body),
        )
        saved_rows.append({"chapter_number": ch_num, "title": c_title, "content": c_body})
        _report(
            status="downloading",
            current_chapter=len(saved_rows),
            total_chapters=total_target,
            percent=min(95.0, round(5.0 + 90.0 * ch_num / max(1, total_target), 1)),
            message=f"已获取 {len(saved_rows)} 章（当前：{c_title}）",
        )
        await asyncio.sleep(0.15)

    if not saved_rows:
        msg = f"《{title}》({p_label}) 未拉取到可公开下载的正文章节（可能已全部入 V）"
        await db.update_novel_progress(novel_db_id, downloaded_chapters=0, status="failed")
        _report(status="failed", percent=0.0, message=msg)
        return {"downloaded": 0, "failed": max(1, failed_count), "source": platform, "message": msg}

    await db.update_novel_progress(novel_db_id, downloaded_chapters=len(saved_rows), status="completed")
    txt_path = _export_novel_txt_file(title, auth, desc, saved_rows)
    done_msg = (
        f"下载完成：已保存 {len(saved_rows)} 章公开免费章节并导出 TXT"
        if len(saved_rows) < total_target
        else f"下载完成：共保存 {len(saved_rows)} 章并导出 TXT"
    )
    _report(
        status="completed",
        current_chapter=len(saved_rows),
        total_chapters=len(saved_rows),
        percent=100.0,
        message=done_msg,
        export_path=txt_path,
    )
    return {"downloaded": len(saved_rows), "failed": failed_count, "source": platform, "export_path": txt_path}

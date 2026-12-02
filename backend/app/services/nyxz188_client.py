"""
nyxz188 聚合书源客户端 - 轻量搜索+目录补充源

仅使用搜索和目录接口（无需Key），绝不调用 /reader 正文接口（有30次封禁限制）。
支持平台：番茄、七猫、得间、QQ阅读、熊猫、起点（69来源）、喜马拉雅

限流策略：请求间隔 ≥ 1.2s，LRU缓存 200条/6h TTL
"""

import asyncio
import time
import hashlib
import logging
from typing import Optional
from collections import OrderedDict
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

# ============================================================
# 配置
# ============================================================

BASE_URLS = [
    "http://api.nyxz188.com",
    "http://140.143.165.56",
]

REQUEST_INTERVAL = 1.2  # 最小请求间隔（秒）
CACHE_MAX_SIZE = 200
CACHE_TTL = 6 * 3600  # 6小时过期
REQUEST_TIMEOUT = 15  # 单次请求超时（秒）


# ============================================================
# LRU 缓存
# ============================================================

@dataclass
class _CacheEntry:
    data: object
    timestamp: float = field(default_factory=time.time)

    @property
    def expired(self) -> bool:
        return (time.time() - self.timestamp) > CACHE_TTL


class _LRUCache:
    """简单 LRU 缓存，带 TTL 过期"""

    def __init__(self, max_size: int = CACHE_MAX_SIZE):
        self._store: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._max_size = max_size

    def get(self, key: str) -> Optional[object]:
        entry = self._store.get(key)
        if entry is None:
            return None
        if entry.expired:
            del self._store[key]
            return None
        self._store.move_to_end(key)
        return entry.data

    def put(self, key: str, data: object):
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = _CacheEntry(data=data)
        while len(self._store) > self._max_size:
            self._store.popitem(last=False)


# ============================================================
# 客户端主体
# ============================================================

class Nyxz188Client:
    """
    nyxz188 聚合书源客户端

    仅提供搜索和目录功能，不提供正文读取（避免触发封禁）。
    """

    def __init__(self):
        self._cache = _LRUCache()
        self._last_request_time: float = 0.0
        self._lock = asyncio.Lock()
        self._base_url_index = 0

    @property
    def _base_url(self) -> str:
        return BASE_URLS[self._base_url_index % len(BASE_URLS)]

    def _rotate_base_url(self):
        """主备切换"""
        self._base_url_index = (self._base_url_index + 1) % len(BASE_URLS)

    async def _throttle(self):
        """限流：确保两次请求间隔 ≥ REQUEST_INTERVAL"""
        async with self._lock:
            now = time.time()
            elapsed = now - self._last_request_time
            if elapsed < REQUEST_INTERVAL:
                await asyncio.sleep(REQUEST_INTERVAL - elapsed)
            self._last_request_time = time.time()

    async def _request(self, path: str, params: dict) -> Optional[dict]:
        """
        发送 GET 请求，带限流 + 主备切换 + 超时保护。
        返回解析后的 JSON dict，失败返回 None。
        """
        await self._throttle()

        url = f"{self._base_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                resp = await client.get(url, params=params, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                })
                if resp.status_code == 200:
                    return resp.json()
                else:
                    logger.warning(f"[nyxz188] HTTP {resp.status_code} @ {path}")
                    return None
        except Exception as e:
            logger.warning(f"[nyxz188] 请求失败 {path}: {e}，尝试备用节点")
            self._rotate_base_url()
            # 备用节点重试一次
            try:
                await self._throttle()
                url2 = f"{self._base_url}{path}"
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                    resp = await client.get(url2, params=params, headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                    })
                    if resp.status_code == 200:
                        return resp.json()
            except Exception as e2:
                logger.error(f"[nyxz188] 备用节点也失败: {e2}")
            return None

    def _cache_key(self, method: str, **kwargs) -> str:
        raw = f"{method}:{sorted(kwargs.items())}"
        return hashlib.md5(raw.encode()).hexdigest()

    # ----------------------------------------------------------
    # 公开接口
    # ----------------------------------------------------------

    async def search_novels(self, title: str, novel_only: bool = True) -> list[dict]:
        """
        搜索小说（多平台聚合）

        Args:
            title: 搜索关键词（书名或作者）
            novel_only: True=仅小说(/searchNovel)，False=全部(/search)

        Returns:
            统一格式的书籍列表:
            [{title, author, platform_book_id, status, word_count,
              category, cover_url, synopsis, platform, source}]
        """
        cache_key = self._cache_key("search", title=title, novel_only=novel_only)
        cached = self._cache.get(cache_key)
        if cached is not None:
            logger.debug(f"[nyxz188] 搜索命中缓存: {title}")
            return cached

        path = "/searchNovel" if novel_only else "/search"
        data = await self._request(path, {"title": title})

        if not data or data.get("code") != 0:
            logger.warning(f"[nyxz188] 搜索失败或无结果: {title}")
            return []

        book_data = data.get("data", {}).get("book_data", [])
        results = []
        for item in book_data:
            results.append({
                "title": item.get("book_name", ""),
                "author": item.get("author", ""),
                "platform_book_id": item.get("book_id", ""),
                "status": item.get("status", "连载中"),
                "word_count": self._parse_word_count(item.get("word_number", "")),
                "category": item.get("category", ""),
                "sub_category": item.get("tags", ""),
                "cover_url": item.get("thumb_url", ""),
                "synopsis": item.get("abstract", ""),
                "platform": self._parse_platform(item.get("media", "")),
                "media": item.get("media", ""),
                "score": item.get("score", ""),
                "read_count": item.get("read_count_all", ""),
                "last_chapter_update_time": item.get("last_chapter_update_time", ""),
                "source": "nyxz188",
            })

        self._cache.put(cache_key, results)
        logger.info(f"[nyxz188] 搜索 '{title}' 返回 {len(results)} 条结果")
        return results

    async def get_chapter_list(self, book_id: str) -> list[dict]:
        """
        获取章节目录列表

        Args:
            book_id: 书籍ID（格式如 7132355050277440548_fanqie）

        Returns:
            章节列表: [{title, item_id, volume_name, first_pass_time, media}]
        """
        cache_key = self._cache_key("chapters", book_id=book_id)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        data = await self._request("/detail", {"bookId": book_id})

        # nyxz188 detail 接口成功时可能不返回 code 字段，直接返回 {data: {...}}
        if not data or (data.get("code") is not None and data.get("code") != 0):
            # 尝试 multi_detail
            data = await self._request("/multi_detail", {"bookId": book_id})

        if not data:
            logger.warning(f"[nyxz188] 获取目录失败: {book_id}")
            return []

        inner = data.get("data", {})
        chapter_list_raw = inner.get("chapterListWithVolume", [])

        chapters = []
        for volume in chapter_list_raw:
            if isinstance(volume, list):
                for ch in volume:
                    chapters.append({
                        "title": ch.get("title", ""),
                        "item_id": ch.get("itemId", ""),
                        "volume_name": ch.get("volume_name", ""),
                        "first_pass_time": ch.get("firstPassTime", ""),
                        "media": ch.get("media", ""),
                        "book_id": ch.get("book_id", book_id),
                    })
            elif isinstance(volume, dict):
                chapters.append({
                    "title": volume.get("title", ""),
                    "item_id": volume.get("itemId", ""),
                    "volume_name": volume.get("volume_name", ""),
                    "first_pass_time": volume.get("firstPassTime", ""),
                    "media": volume.get("media", ""),
                    "book_id": volume.get("book_id", book_id),
                })

        self._cache.put(cache_key, chapters)
        logger.info(f"[nyxz188] 目录 '{book_id}' 共 {len(chapters)} 章")
        return chapters

    async def get_book_info(self, book_id: str) -> Optional[dict]:
        """
        获取书籍基本信息（从目录接口提取元数据）

        Returns:
            {book_id, chapter_count, volumes, media, first_chapter, last_chapter}
        """
        chapters = await self.get_chapter_list(book_id)
        if not chapters:
            return None

        volumes = list({ch["volume_name"] for ch in chapters if ch.get("volume_name")})
        return {
            "book_id": book_id,
            "chapter_count": len(chapters),
            "volumes": volumes,
            "volume_count": len(volumes),
            "media": chapters[0].get("media", ""),
            "first_chapter": chapters[0]["title"] if chapters else "",
            "last_chapter": chapters[-1]["title"] if chapters else "",
            "first_pass_time": chapters[0].get("first_pass_time", ""),
            "last_pass_time": chapters[-1].get("first_pass_time", ""),
        }

    # ----------------------------------------------------------
    # 工具方法
    # ----------------------------------------------------------

    @staticmethod
    def _parse_word_count(raw: str) -> int:
        """解析 '502.77 万字' 格式为整数字数"""
        if not raw:
            return 0
        try:
            raw = raw.replace(",", "").strip()
            if "万字" in raw:
                return int(float(raw.replace("万字", "").strip()) * 10000)
            elif "字" in raw:
                return int(float(raw.replace("字", "").strip()))
            return int(float(raw))
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _parse_platform(media: str) -> str:
        """将 media 字段映射为平台标识"""
        media_lower = media.lower() if media else ""
        mapping = {
            "番茄": "fanqie",
            "七猫": "qimao",
            "得间": "dejian",
            "qq": "qq_reading",
            "熊猫": "xiongmao",
            "起点": "qidian",
            "喜马拉雅": "ximalaya",
        }
        for key, val in mapping.items():
            if key in media_lower:
                return val
        return media or "unknown"


# ============================================================
# 全局单例
# ============================================================

nyxz188_client = Nyxz188Client()

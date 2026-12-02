"""
热梗采集器实现
支持微博热搜、百度热搜、知乎热榜的异步采集
"""

import re
import json
import logging
import asyncio
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

# 共享 HTTP 客户端，复用连接池
_shared_client: Optional[httpx.AsyncClient] = None


async def get_shared_client() -> httpx.AsyncClient:
    """获取共享的 HTTP 客户端（连接池复用）"""
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=httpx.Timeout(10.0),
            follow_redirects=True,
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
                keepalive_expiry=30,
            ),
        )
    return _shared_client


async def close_shared_client():
    """关闭共享 HTTP 客户端"""
    global _shared_client
    if _shared_client and not _shared_client.is_closed:
        await _shared_client.aclose()
        _shared_client = None


@dataclass
class RawMemeItem:
    """原始热梗条目"""
    title: str
    url: str = ""
    heat: int = 0
    source: str = ""  # weibo / baidu / zhihu
    rank: int = 0
    category: str = ""  # 原始分类
    tags: List[str] = field(default_factory=list)
    raw_data: Dict[str, Any] = field(default_factory=dict)
    collected_at: str = field(default_factory=lambda: datetime.now().isoformat())


class BaseHotCollector(ABC):
    """采集器基类"""

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout
        self.source_name = "unknown"

    @abstractmethod
    async def collect(self, limit: int = 50) -> List[RawMemeItem]:
        """执行采集，返回原始热梗列表"""
        pass

    async def _fetch(self, url: str, headers: Optional[Dict[str, str]] = None, retries: int = 2) -> str:
        """发送 GET 请求并返回文本（使用共享连接池 + 自动重试）"""
        default_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
        }
        if headers:
            default_headers.update(headers)

        client = await get_shared_client()
        last_error = None
        for attempt in range(retries + 1):
            try:
                resp = await client.get(url, headers=default_headers, timeout=self.timeout)
                resp.raise_for_status()
                return resp.text
            except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.ConnectError) as e:
                last_error = e
                if attempt < retries:
                    logger.warning(f"[{self.source_name}] 请求失败 (尝试 {attempt + 1}/{retries + 1}): {e}")
                    await asyncio.sleep(0.5 * (attempt + 1))
        raise last_error

    def _extract_heat(self, text: str) -> int:
        """从热度文本中提取数字"""
        if not text:
            return 0
        # 匹配 123.4万、12.3亿、12345 等格式
        match = re.search(r'(\d+(?:\.\d+)?)\s*(万|亿)?', text)
        if not match:
            return 0
        num = float(match.group(1))
        unit = match.group(2) or ""
        if unit == "万":
            num *= 10000
        elif unit == "亿":
            num *= 100000000
        return int(num)


class WeiboHotCollector(BaseHotCollector):
    """微博热搜采集器"""

    def __init__(self, timeout: float = 8.0):
        super().__init__(timeout)
        self.source_name = "weibo"

    async def collect(self, limit: int = 50) -> List[RawMemeItem]:
        """
        采集微博热搜榜
        数据来源：微博热搜 API（移动端接口更稳定）
        """
        url = "https://weibo.com/ajax/side/hotSearch"
        try:
            text = await self._fetch(url, headers={
                "Referer": "https://weibo.com/hot/search",
                "X-Requested-With": "XMLHttpRequest",
            })
            data = json.loads(text)
            realtime_list = data.get("data", {}).get("realtime", [])

            items = []
            for idx, entry in enumerate(realtime_list[:limit]):
                title = entry.get("word", "").strip()
                if not title:
                    continue

                # 热度数值
                raw_hot = entry.get("raw_hot", 0)
                if not raw_hot:
                    raw_hot = entry.get("num", 0)

                # 分类标签
                category = ""
                tags = []
                flag = entry.get("flag", "")
                if flag:
                    tags.append(flag)
                if entry.get("is_new"):
                    tags.append("新")
                if entry.get("is_hot"):
                    tags.append("热")
                if entry.get("is_boom"):
                    tags.append("爆")

                items.append(RawMemeItem(
                    title=title,
                    url=f"https://s.weibo.com/weibo?q={quote(title)}",
                    heat=int(raw_hot) if raw_hot else 0,
                    source=self.source_name,
                    rank=idx + 1,
                    category=category,
                    tags=tags,
                    raw_data=entry,
                ))

            logger.info(f"[WeiboHotCollector] 采集到 {len(items)} 条热搜")
            return items

        except Exception as e:
            logger.error(f"[WeiboHotCollector] 采集失败: {e}")
            return []


class BaiduHotCollector(BaseHotCollector):
    """百度热搜采集器"""

    def __init__(self, timeout: float = 8.0):
        super().__init__(timeout)
        self.source_name = "baidu"

    async def collect(self, limit: int = 50) -> List[RawMemeItem]:
        """
        采集百度热搜榜
        数据来源：百度热搜 JSON 接口
        """
        url = "https://top.baidu.com/api/board?platform=wise&tab=realtime"
        try:
            text = await self._fetch(url, headers={
                "Referer": "https://top.baidu.com/board?tab=realtime",
            })
            data = json.loads(text)
            cards = data.get("data", {}).get("cards", [])

            items = []
            for card in cards:
                content = card.get("content", [])
                # 百度 API 嵌套结构: cards[].content[].content[]
                entries = []
                for item in content:
                    if isinstance(item, dict):
                        inner = item.get("content", [])
                        if isinstance(inner, list) and inner:
                            entries.extend(inner)
                        else:
                            entries.append(item)
                if not entries:
                    entries = content

                for idx, entry in enumerate(entries[:limit]):
                    title = entry.get("word", "").strip()
                    if not title:
                        continue

                    raw_hot = entry.get("hotScore", entry.get("hotTag", "0"))
                    heat = self._extract_heat(str(raw_hot))

                    tags = []
                    if entry.get("isNew"):
                        tags.append("新")
                    label = entry.get("label", "")
                    if label:
                        tags.append(label)

                    items.append(RawMemeItem(
                        title=title,
                        url=entry.get("rawUrl", entry.get("url", f"https://www.baidu.com/s?wd={quote(title)}")),
                        heat=heat,
                        source=self.source_name,
                        rank=idx + 1,
                        category=entry.get("category", ""),
                        tags=tags,
                        raw_data=entry,
                    ))

            logger.info(f"[BaiduHotCollector] 采集到 {len(items)} 条热搜")
            return items

        except Exception as e:
            logger.error(f"[BaiduHotCollector] 采集失败: {e}")
            return []


class ZhihuHotCollector(BaseHotCollector):
    """知乎热榜采集器"""

    def __init__(self, timeout: float = 8.0):
        super().__init__(timeout)
        self.source_name = "zhihu"

    async def collect(self, limit: int = 50) -> List[RawMemeItem]:
        """
        采集知乎热榜
        数据来源：知乎热榜 API
        """
        url = "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total?limit=50&desktop=true"
        try:
            text = await self._fetch(url, headers={
                "Referer": "https://www.zhihu.com/hot",
                "X-Requested-With": "fetch",
            })
            data = json.loads(text)
            hot_list = data.get("data", [])

            items = []
            for idx, entry in enumerate(hot_list[:limit]):
                target = entry.get("target", {})
                title = target.get("title", "").strip() or target.get("question", {}).get("title", "").strip()
                if not title:
                    continue

                # 热度：知乎使用 metric 字段中的数值
                detail_text = entry.get("detail_text", "")
                heat = self._extract_heat(detail_text)
                if not heat:
                    # 备用：从 metric 数组中找
                    metrics = entry.get("metrics", [])
                    for m in metrics:
                        if isinstance(m, dict) and "text" in m:
                            heat = self._extract_heat(m["text"])
                            if heat:
                                break

                # 构建链接
                question_id = target.get("id", "")
                if question_id:
                    url = f"https://www.zhihu.com/question/{question_id}"
                else:
                    url = target.get("url", "")

                items.append(RawMemeItem(
                    title=title,
                    url=url,
                    heat=heat,
                    source=self.source_name,
                    rank=idx + 1,
                    category=entry.get("category", ""),
                    raw_data=entry,
                ))

            logger.info(f"[ZhihuHotCollector] 采集到 {len(items)} 条热榜")
            return items

        except Exception as e:
            logger.error(f"[ZhihuHotCollector] 采集失败: {e}")
            return []

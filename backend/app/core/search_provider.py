"""
Search Provider 抽象层 - 统一搜索接口

支持多 Provider fallback，统一结果格式，自动去重。
包含结果质量过滤：黑名单域名、相关性评分、噪音过滤。
"""
import asyncio
import logging
import re
import base64
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from urllib.parse import quote_plus

import httpx

logger = logging.getLogger(__name__)

# ============================================================
# 结果质量过滤配置
# ============================================================

# 黑名单域名 / URL 片段 — 命中任一则过滤掉该结果
_DOMAIN_BLACKLIST: set[str] = {
    # 下载站 / 软件安装
    "download.csdn.net", "xxzj.com", "52pojie.cn", "www.xiazaizhijia.com",
    "www.pconline.com.cn", "dl.pconline.com.cn", "www.cncrk.com",
    "www.cr173.com", "www.greensoft.cn", "www.downkuai.com",
    "www.winwin7.com", "www.xitongzhijia.net", "www.sysroot.cn",
    "www.windowszj.com", "www.moom.com.cn",
    # 广告 / 导航 / 低质量聚合
    "hao123.com", "2345.com", "360.cn", "sogou.com",
    "zhidao.baidu.com", "tieba.baidu.com",
    # 电商 / 无关商业站
    "jd.com", "taobao.com", "tmall.com", "pinduoduo.com",
    "1688.com", "alibaba.com",
}

# URL 片段黑名单（匹配即过滤）
_URL_BLACKLIST_PATTERNS: list[str] = [
    r"/download", r"/install", r"/setup", r"/\.exe$", r"/\.apk$",
    r"/soft/", r"/tools/", r"/xiazai/",
]

# 低质量标题关键词（标题含这些词大概率是垃圾结果）
_TITLE_NOISE_KEYWORDS: set[str] = {
    "下载", "安装", "破解版", "免费下载", "官方下载", "一键安装",
    "重装系统", "系统下载", "驱动下载", "软件下载",
}


def _normalize_text(text: str) -> str:
    """统一全角/半角、大小写，用于关键词匹配。"""
    return text.lower().replace(" ", "")


def _extract_keywords(query: str) -> set[str]:
    """从查询中提取核心关键词（简单切词，无外部依赖）。"""
    # 移除常见停用词
    stopwords = {
        "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一",
        "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着",
        "没有", "看", "好", "自己", "这", "他", "她", "它", "们", "那", "被",
        "从", "把", "让", "用", "为", "以", "与", "及", "或", "但", "而",
        "能", "可以", "这个", "那个", "什么", "怎么", "如何", "哪", "哪些",
        "吗", "呢", "吧", "啊", "呀", "哦", "嗯",
        "帮我", "请", "告诉", "查一下", "搜一下", "搜索",
    }
    # 提取连续中文词 / 英文词 / 数字
    tokens = re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z]+|\d{4}", query)
    keywords = set()
    for t in tokens:
        t_norm = _normalize_text(t)
        if t_norm not in stopwords and len(t_norm) >= 2:
            keywords.add(t_norm)
        # 也加入 2-gram（中文常见）
        if re.match(r"[\u4e00-\u9fff]", t) and len(t) >= 4:
            for i in range(len(t) - 1):
                keywords.add(t[i:i+2])
    return keywords


def _result_relevance_score(title: str, snippet: str, query: str) -> float:
    """计算搜索结果与查询的相关性分数 (0.0 ~ 1.0)。"""
    query_kw = _extract_keywords(query)
    if not query_kw:
        return 0.5  # 无法判断时给中间分

    title_norm = _normalize_text(title)
    snippet_norm = _normalize_text(snippet)
    combined = title_norm + " " + snippet_norm

    # 标题命中权重更高
    title_hits = sum(1 for kw in query_kw if kw in title_norm)
    snippet_hits = sum(1 for kw in query_kw if kw in snippet_norm)

    score = (title_hits * 2.0 + snippet_hits * 1.0) / (len(query_kw) * 3.0)
    return min(1.0, score)


def _is_blacklisted(url: str, title: str) -> bool:
    """检查结果是否在黑名单中。"""
    url_lower = url.lower()
    title_lower = title.lower()

    # 域名黑名单
    for domain in _DOMAIN_BLACKLIST:
        if domain in url_lower:
            return True

    # URL 片段黑名单
    for pattern in _URL_BLACKLIST_PATTERNS:
        if re.search(pattern, url_lower):
            return True

    # 标题噪音关键词
    for kw in _TITLE_NOISE_KEYWORDS:
        if kw in title_lower:
            return True

    return False


@dataclass
class SearchResult:
    """标准化搜索结果"""
    title: str
    url: str
    snippet: str
    source: str  # Provider 名称
    rank: int = 0  # 排序位置


class SearchProvider(ABC):
    """搜索 Provider 抽象基类"""
    
    @abstractmethod
    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        """执行搜索，返回标准化结果"""
        pass
    
    @abstractmethod
    def is_available(self) -> bool:
        """检查 Provider 是否可用"""
        pass
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider 名称"""
        pass
    
    @property
    def timeout(self) -> float:
        """Provider 超时时间（秒）"""
        return 10.0


class DuckDuckGoProvider(SearchProvider):
    """DuckDuckGo 搜索 Provider"""
    
    @property
    def name(self) -> str:
        return "duckduckgo"
    
    @property
    def timeout(self) -> float:
        return 2.5
    
    def is_available(self) -> bool:
        return True
    
    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        """执行 DuckDuckGo 搜索"""
        results = []
        
        for endpoint in self._get_endpoints(query):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
                        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    }
                    resp = await client.get(endpoint, headers=headers, follow_redirects=True)
                    
                    if resp.status_code == 200 and resp.text:
                        results = self._parse_html(resp.text, max_results)
                        if results:
                            logger.info(f"[DuckDuckGo] Found {len(results)} results for: {query[:50]}...")
                            return results
            except Exception as e:
                logger.warning(f"[DuckDuckGo] Endpoint failed: {e}")
                continue
        
        logger.info(f"[DuckDuckGo] No results for: {query[:50]}...")
        return results
    
    def _get_endpoints(self, query: str) -> List[str]:
        """获取搜索端点列表"""
        encoded_query = quote_plus(query)
        return [
            f"https://html.duckduckgo.com/html/?q={encoded_query}",
            f"https://lite.duckduckgo.com/lite/?q={encoded_query}",
        ]
    
    def _parse_html(self, html: str, max_results: int) -> List[SearchResult]:
        """解析 DuckDuckGo HTML"""
        results = []
        
        href_blocks = []
        for tag in re.findall(r'<a\b[^>]*class=["\'](?:result__a|result-link)["\'][^>]*>', html, re.DOTALL):
            m = re.search(r'href="([^"]+)"', tag)
            href_blocks.append(m.group(1) if m else "")
        
        title_blocks = re.findall(r'<a[^>]*class=["\'](?:result__a|result-link)["\'][^>]*>(.*?)</a>', html, re.DOTALL)
        text_blocks = re.findall(r'<[^>]*class=["\'](?:result__snippet|result-snippet)["\'][^>]*>(.*?)</[^>]+>', html, re.DOTALL)
        
        for i in range(min(len(title_blocks), len(text_blocks), max_results)):
            title = re.sub(r'<[^>]+>', '', title_blocks[i]).strip()
            snippet = re.sub(r'<[^>]+>', '', text_blocks[i]).strip()
            url = href_blocks[i] if i < len(href_blocks) else ""
            
            if title and snippet:
                results.append(SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source=self.name,
                    rank=i + 1
                ))
        
        return results


class BingProvider(SearchProvider):
    """Bing 搜索 Provider"""
    
    @property
    def name(self) -> str:
        return "bing"
    
    @property
    def timeout(self) -> float:
        return 3.5
    
    def is_available(self) -> bool:
        return True
    
    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        """执行 Bing 搜索"""
        results = []
        
        try:
            encoded_query = quote_plus(query)
            url = f"https://www.bing.com/search?q={encoded_query}&setlang=zh-hans"
            
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                headers = {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                }
                resp = await client.get(url, headers=headers, follow_redirects=True)
                
                if resp.status_code == 200 and resp.text:
                    results = self._parse_html(resp.text, max_results)
                    if results:
                        logger.info(f"[Bing] Found {len(results)} results for: {query[:50]}...")
                        return results
        except Exception as e:
            logger.warning(f"[Bing] Search failed: {e}")
        
        logger.info(f"[Bing] No results for: {query[:50]}...")
        return results
    
    def _parse_html(self, html: str, max_results: int) -> List[SearchResult]:
        """解析 Bing HTML"""
        results = []
        
        for block in re.findall(r'<li class="b_algo".*?</li>', html, re.DOTALL):
            hm = re.search(r'<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.DOTALL)
            pm = re.search(r'<p[^>]*>(.*?)</p>', block, re.DOTALL)
            
            if not hm:
                continue
            
            title = re.sub(r'<[^>]+>', '', hm.group(2)).strip()
            url = hm.group(1)
            
            m = re.search(r'[?&]u=a1([^&]+)', url)
            if m:
                try:
                    url = base64.b64decode(m.group(1)).decode('utf-8', 'ignore')
                except Exception as exc:
                    logger.debug("[search_provider] Suppressed: %s", exc)
            
            snippet = re.sub(r'<[^>]+>', '', pm.group(1)).strip() if pm else ''
            
            if title and url:
                results.append(SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source=self.name,
                    rank=len(results) + 1
                ))
            
            if len(results) >= max_results:
                break
        
        return results


class SearchService:
    """搜索服务 - 统一入口"""
    
    def __init__(self):
        self._providers: List[tuple] = []  # (priority, provider)
        self._register_default_providers()
    
    def _register_default_providers(self):
        """注册默认 Provider"""
        self.register_provider(BingProvider(), priority=1)
        self.register_provider(DuckDuckGoProvider(), priority=2)
    
    def register_provider(self, provider: SearchProvider, priority: int = 0):
        """注册搜索 Provider"""
        self._providers.append((priority, provider))
        self._providers.sort(key=lambda x: x[0])
        logger.info(f"[SearchService] Registered provider: {provider.name} (priority={priority})")
    
    @property
    def providers(self) -> List[SearchProvider]:
        """获取按优先级排序的 Provider 列表"""
        return [p for _, p in self._providers]
    
    async def search(self, query: str, max_results: int = 8, min_relevance: float = 0.08) -> List[SearchResult]:
        """
        执行搜索 - 自动 fallback + 质量过滤
        
        流程:
        1. 按优先级尝试 Provider
        2. Provider 失败/无结果 → 尝试下一个
        3. 所有结果经黑名单 + 相关性过滤
        4. 按相关性降序排列，截断到 max_results
        """
        if not query or not query.strip():
            return []
        
        query = query.strip()
        seen_urls: set[str] = set()
        all_results: list[SearchResult] = []
        low_relevance: list[SearchResult] = []
        
        for provider in self.providers:
            if not provider.is_available():
                logger.info(f"[SearchService] Skipping unavailable provider: {provider.name}")
                continue
            
            try:
                logger.info(f"[SearchService] Trying provider: {provider.name}")
                results = await asyncio.wait_for(
                    provider.search(query, max_results * 2),  # 多取一些，过滤后截断
                    timeout=provider.timeout + 2
                )
                
                for result in results:
                    if result.url in seen_urls:
                        continue
                    seen_urls.add(result.url)
                    
                    # 黑名单过滤
                    if _is_blacklisted(result.url, result.title):
                        logger.debug(f"[SearchService] Blacklisted: {result.url}")
                        continue
                    
                    # 相关性评分
                    relevance = _result_relevance_score(result.title, result.snippet, query)
                    if relevance < min_relevance:
                        logger.debug(f"[SearchService] Low relevance ({relevance:.2f}): {result.title[:40]}")
                        low_relevance.append(result)
                        continue
                    
                    all_results.append(result)
                
                if len(all_results) >= max_results:
                    logger.info(f"[SearchService] Got enough results from {provider.name}")
                    break
                    
            except asyncio.TimeoutError:
                logger.warning(f"[SearchService] Provider {provider.name} timed out")
                continue
            except Exception as e:
                logger.warning(f"[SearchService] Provider {provider.name} failed: {e}")
                continue
        
        # 按相关性排序（结果自带 rank + 相关性分数）
        for result in all_results:
            result.rank = int(_result_relevance_score(result.title, result.snippet, query) * 100)
        all_results.sort(key=lambda r: r.rank, reverse=True)
        
        # 截断并重排 rank
        final_results = all_results[:max_results]
        for i, result in enumerate(final_results):
            result.rank = i + 1
        
        # 搜索引擎级兜底：若严格过滤后无结果，放宽阈值返回 Top 结果（避免“暂无相关结果”误伤）
        if not final_results and low_relevance:
            logger.warning(f"[SearchService] No high-relevance results (>{min_relevance}), fallback to low-relevance Top {max_results} for: {query[:50]}...")
            # 按相关性排序后返回低分结果，而非重新请求
            for r in low_relevance:
                r.rank = int(_result_relevance_score(r.title, r.snippet, query) * 100)
            low_relevance.sort(key=lambda x: x.rank, reverse=True)
            fallback = low_relevance[:max_results]
            for i, r in enumerate(fallback):
                r.rank = i + 1
            logger.info(f"[SearchService] Fallback returned {len(fallback)} low-relevance results")
            return fallback
        
        logger.info(f"[SearchService] Final: {len(final_results)}/{len(all_results)} for: {query[:50]}...")
        return final_results


# 全局单例
_search_service: Optional[SearchService] = None


def get_search_service() -> SearchService:
    """获取搜索服务单例"""
    global _search_service
    if _search_service is None:
        _search_service = SearchService()
    return _search_service
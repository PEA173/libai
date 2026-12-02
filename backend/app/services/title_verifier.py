"""
V20.0: 书名解密验证器 (Title Verifier)

在 PUA 解密后，通过实际访问番茄小说页面来验证解密结果是否正确。
这是防止 OCR 误识别导致错误映射的最终防线。

工作流程：
1. 爬虫完成书名解密后，选取样本（优先选含 ASCII 字母的书名）
2. 异步获取对应番茄小说页面
3. 提取页面真实书名和作者
4. 比对解密结果与真实值
5. 若不一致，标记错误映射，触发修正
"""

import asyncio
import re
from typing import Dict, List, Optional, Tuple

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

try:
    from loguru import logger
except ImportError:
    import logging
    logger = logging.getLogger(__name__)


class TitleVerifier:
    """
    书名解密验证器
    
    通过对比番茄小说页面实际标题与解密后的标题，
    检测 PUA 映射是否正确。
    """

    # 用于从页面提取标题的正则
    _TITLE_RE = re.compile(r'<title>([^<]+)</title>', re.IGNORECASE)
    _AUTHOR_RE = re.compile(r'<meta[^>]+name="author"[^>]+content="([^"]+)"', re.IGNORECASE)
    # 备用：从 ld+json 提取
    _LDJSON_RE = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)

    def __init__(self, timeout: float = 15.0, max_concurrent: int = 5):
        """
        Args:
            timeout: 单次请求超时（秒）
            max_concurrent: 最大并发验证数
        """
        self._timeout = timeout
        self._max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._stats = {"verified": 0, "mismatch": 0, "failed": 0}

    async def verify_batch(
        self, books: List[Tuple[str, str, str]]
    ) -> Dict[str, dict]:
        """
        批量验证书名解密结果。
        
        Args:
            books: [(book_id, decrypted_name, decrypted_author), ...]
            
        Returns:
            {
                book_id: {
                    "match": bool,
                    "page_name": str | None,
                    "page_author": str | None,
                    "verified_pua_chars": set | None,  # 如果验证通过，返回涉及的 PUA 字符
                }
            }
        """
        if not HAS_HTTPX:
            logger.warning("[TitleVerifier] httpx 未安装，跳过验证")
            return {}

        tasks = [self._verify_one(bid, name, author) for bid, name, author in books]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        result_dict = {}
        for (bid, name, author), result in zip(books, results):
            if isinstance(result, Exception):
                logger.warning(f"[TitleVerifier] 验证 {bid} 异常: {result}")
                self._stats["failed"] += 1
                result_dict[bid] = {"match": None, "page_name": None, "page_author": None}
            else:
                result_dict[bid] = result

        logger.info(
            f"[TitleVerifier] 批量验证完成: "
            f"匹配={self._stats['verified']}, 不匹配={self._stats['mismatch']}, 失败={self._stats['failed']}"
        )
        return result_dict

    async def _verify_one(
        self, book_id: str, decrypted_name: str, decrypted_author: str
    ) -> dict:
        """验证单本书"""
        async with self._semaphore:
            try:
                # 提取数字 ID（fanqie_7642136302778846232 → 7642136302778846232）
                numeric_id = book_id.replace("fanqie_", "")
                page_url = f"https://fanqienovel.com/page/{numeric_id}"

                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self._timeout),
                    follow_redirects=True,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"
                        ),
                        "Accept": "text/html,application/xhtml+xml",
                        "Accept-Language": "zh-CN,zh;q=0.9",
                    },
                ) as client:
                    resp = await client.get(page_url)
                    if resp.status_code != 200:
                        self._stats["failed"] += 1
                        return {"match": None, "page_name": None, "page_author": None}

                    html = resp.text
                    page_name, page_author = self._extract_title_and_author(html)

                    if not page_name:
                        self._stats["failed"] += 1
                        return {"match": None, "page_name": None, "page_author": None}

                    # 对比：忽略标点符号和大小写差异
                    name_match = self._fuzzy_compare(decrypted_name, page_name)
                    author_match = self._fuzzy_compare(decrypted_author, page_author) if page_author else True

                    if name_match and author_match:
                        self._stats["verified"] += 1
                        return {
                            "match": True,
                            "page_name": page_name,
                            "page_author": page_author,
                        }
                    else:
                        self._stats["mismatch"] += 1
                        logger.warning(
                            f"[TitleVerifier] 书名不匹配! "
                            f"解密: '{decrypted_name}' / '{decrypted_author}' "
                            f"实际: '{page_name}' / '{page_author}' "
                            f"URL: {page_url}"
                        )
                        return {
                            "match": False,
                            "page_name": page_name,
                            "page_author": page_author,
                        }

            except httpx.TimeoutException:
                self._stats["failed"] += 1
                return {"match": None, "page_name": None, "page_author": None}
            except Exception as e:
                self._stats["failed"] += 1
                logger.debug(f"[TitleVerifier] {book_id} 验证失败: {e}")
                return {"match": None, "page_name": None, "page_author": None}

    def _extract_title_and_author(self, html: str) -> Tuple[Optional[str], Optional[str]]:
        """
        从 HTML 中提取书名和作者。
        
        策略：
        1. <title> 标签（格式："书名 - 番茄小说" 或 "书名"）
        2. ld+json 结构化数据
        3. meta author 标签
        """
        name = None
        author = None

        # 策略1: <title> 标签
        title_match = self._TITLE_RE.search(html)
        if title_match:
            raw_title = title_match.group(1).strip()
            # 去除 " - 番茄小说" 后缀
            name = re.sub(r'\s*[-–—|]\s*番茄小说.*$', '', raw_title).strip()
            # 去除其他常见后缀
            name = re.sub(r'\s*[-–—|]\s*.*?(?:小说|阅读|文学).*$', '', name).strip()

        # 策略2: ld+json
        ldjson_match = self._LDJSON_RE.search(html)
        if ldjson_match:
            try:
                import json
                data = json.loads(ldjson_match.group(1))
                if isinstance(data, dict):
                    if not name:
                        name = data.get("name") or data.get("headline")
                    author_obj = data.get("author", {})
                    if isinstance(author_obj, dict):
                        author = author_obj.get("name")
                    elif isinstance(author_obj, str):
                        author = author_obj
            except (json.JSONDecodeError, KeyError) as exc:
                logger.debug("[title_verifier] Suppressed: %s", exc)

        # 策略3: meta author
        if not author:
            author_match = self._AUTHOR_RE.search(html)
            if author_match:
                author = author_match.group(1).strip()

        return name, author

    @staticmethod
    def _fuzzy_compare(a: str, b: str) -> bool:
        """
        模糊比较两个字符串，忽略标点符号和大小写差异。
        
        例如 "Buff永久化，开局随身带泉水" vs "Buff永久化，开局随身带泉水" → True
        """
        if not a or not b:
            return False

        # 标准化：去除所有标点和空格
        def normalize(s: str) -> str:
            result = []
            for ch in s:
                if ch.isalnum():
                    result.append(ch.lower())
            return "".join(result)

        na = normalize(a)
        nb = normalize(b)
        return na == nb

    def get_stats(self) -> dict:
        """获取验证统计"""
        return dict(self._stats)


# 模块级单例
_verifier_instance: Optional[TitleVerifier] = None


def get_title_verifier() -> TitleVerifier:
    """获取 TitleVerifier 单例"""
    global _verifier_instance
    if _verifier_instance is None:
        _verifier_instance = TitleVerifier()
    return _verifier_instance
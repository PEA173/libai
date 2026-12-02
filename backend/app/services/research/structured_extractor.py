"""
Structured Metadata Extractor V2 — 从原始作品页提取结构化字段
仅复用 web_read，不新增 REACH

提取字段：
- title
- author
- platform (domain 去 www)
- category (都市/高武等)
- status (连载/完结/完本)
- word_count (整数，单位字)
- word_count_text (如 "321.9万字")

核心原则：
- snippet 只能作为发现线索，不能作为高置信 FACT
- FACT 必须绑定原始页面证据
- UNKNOWN 仅在原始来源确实无法确认时保留
- 非作品类研究不得强制套用
"""
from __future__ import annotations
import re
from typing import Dict, Any, Optional
from urllib.parse import urlparse

# 平台域名到展示名
_PLATFORM_MAP = {
    "qidian.com": "起点中文网",
    "www.qidian.com": "起点中文网",
    "m.qidian.com": "起点中文网",
    "fanqienovel.com": "番茄小说",
    "www.fanqienovel.com": "番茄小说",
    "fanqie.com": "番茄小说",
    "zongheng.com": "纵横中文网",
    "book.zongheng.com": "纵横中文网",
    "qimao.com": "七猫小说",
    "www.qimao.com": "七猫小说",
    "jjwxc.net": "晋江文学城",
    "www.jjwxc.net": "晋江文学城",
    "ciweimao.com": "刺猬猫",
    "www.ciweimao.com": "刺猬猫",
}

def canonical_platform(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        # 模糊匹配
        for domain, name in _PLATFORM_MAP.items():
            if domain.replace("www.", "") in host or host in domain:
                return name
        # 兜底：host 本身
        return host or "未知平台"
    except Exception:
        return "未知平台"

def extract_word_count(text: str) -> tuple[Optional[int], Optional[str]]:
    """返回 (word_count_int, text) 如 3219000, '321.9万字'"""
    if not text:
        return None, None
    # 优先匹配 x万字（含小数）
    m = re.search(r'(\d+(?:\.\d+)?)\s*万字', text)
    if m:
        try:
            val = float(m.group(1))
            return int(val * 10000), m.group(0)
        except Exception as exc:
            logger.debug("[StructuredExtractor] Suppressed: %s", exc)
    # 匹配 纯数字 字（如 4010字 / 31973字）
    m2 = re.search(r'(\d{3,7})\s*字', text)
    if m2:
        try:
            return int(m2.group(1)), m2.group(0)
        except Exception as exc:
            logger.debug("[StructuredExtractor] Suppressed: %s", exc)
    return None, None

def extract_status(text: str) -> Optional[str]:
    """
    旧接口兼容：返回中文状态字符串 (连载/完结/None)，内部已委托 status_normalizer
    保留以兼容已有调用方，V3 推荐使用 normalized 字段
    """
    if not text:
        return None
    try:
        from .status_normalizer import normalize_status, NormalizedStatus
        norm, raw = normalize_status(text)
        if norm == NormalizedStatus.ACTIVE:
            return "连载"
        if norm == NormalizedStatus.COMPLETED:
            return "完结"
        if norm == NormalizedStatus.PAUSED:
            return "暂停"
        return None
    except Exception:
        # 回退旧逻辑
        if "连载" in text:
            if any(k in text for k in ["已完结", "已完本", "完结", "完本"]):
                last_serial = text.rfind("连载")
                last_finish = max(text.rfind("完结"), text.rfind("完本"))
                if last_finish > last_serial:
                    return "完结"
            return "连载"
        if any(k in text for k in ["完结", "完本", "已完结", "已完本"]):
            return "完结"
        return None

def extract_author(text: str) -> Optional[str]:
    if not text:
        return None
    # 常见模式：作者：xxx / 作者 xxx / Author: xxx
    patterns = [
        r'作者[:：]\s*([^\s\n，,。|]+)',
        r'Author[:：]\s*([^\s\n，,。|]+)',
        r'作者\s+([^\s\n，,。|]{2,10})',
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            cand = m.group(1).strip().strip('.,;!?）)】"\'“”‘’')
            # 过滤过长或含数字的假阳性
            if 2 <= len(cand) <= 12 and not re.search(r'\d', cand):
                return cand
    return None

def extract_category(text: str) -> Optional[str]:
    if not text:
        return None
    # 常见：都市 / 都市异能 / 高武 / 都市高武 等
    # 从文本中提取最具体的
    cats = ["都市高武", "都市异能", "都市修真", "都市生活", "高武世界", "高武", "都市"]
    for cat in cats:
        if cat in text:
            return cat
    return None

def extract_title_from_content(content: str, fallback: str = "") -> str:
    """从 Jina Markdown 中提取标题：优先 Titles / # 标题"""
    if not content:
        return fallback
    # Jina 通常以 Title: xxx 开头
    m = re.search(r'Title:\s*(.+)', content)
    if m:
        t = m.group(1).strip()
        # 去掉后缀如 “小说在线阅读-首发起点中文网”
        t = re.split(r'[-_|]', t)[0].strip()
        if t and len(t) < 50:
            return t
    # 其次找 Markdown 标题
    m2 = re.search(r'^#\s*(.+)', content, re.MULTILINE)
    if m2:
        t = m2.group(1).strip()
        if t and len(t) < 50:
            return t
    return fallback

def extract_structured_metadata(url: str, content: str, candidate_title: str = "") -> Dict[str, Any]:
    """
    从原始页面 content 提取结构化元数据
    返回 dict 含 title/author/platform/category/status/word_count/word_count_text/url
    + V3 新增 status_raw / normalized_status (ACTIVE/COMPLETED/PAUSED/UNKNOWN)
    + V4 新增 popularity / freshness
    若字段无法确认，则为 None（供上游判 UNKNOWN）
    """
    platform = canonical_platform(url)
    # 标题：优先 content，其次 candidate
    title = extract_title_from_content(content, candidate_title) if content else candidate_title
    # 清理标题中的平台后缀
    if title:
        title = re.sub(r'小说在线阅读.*$', '', title).strip()
        title = re.sub(r'_.*$', '', title).strip()
        title = title.strip('《》"\' ')
    word_count, wc_text = extract_word_count(content or "")
    author = extract_author(content or "")
    category = extract_category(content or "")
    popularity = extract_popularity(content or "")
    freshness = extract_freshness(content or "")

    # V3 状态标准化：保留 raw + 归一化 enum
    try:
        from .status_normalizer import normalize_status, NormalizedStatus
        normalized, raw = normalize_status(content or "", platform)
        status_raw = raw
        normalized_status = normalized.value  # ACTIVE/COMPLETED/PAUSED/UNKNOWN
        # 旧 status 字段保持中文映射以兼容 filter
        if normalized == NormalizedStatus.ACTIVE:
            status = "连载"
        elif normalized == NormalizedStatus.COMPLETED:
            status = "完结"
        elif normalized == NormalizedStatus.PAUSED:
            status = "暂停"
        else:
            status = None
    except Exception:
        status_raw = None
        normalized_status = "UNKNOWN"
        status = extract_status(content or "")

    meta = {
        "title": title or None,
        "author": author,
        "platform": platform,
        "category": category,
        "status": status,
        "status_raw": status_raw,
        "normalized_status": normalized_status,
        "word_count": word_count,
        "word_count_text": wc_text,
        "url": url,
        "has_content": bool(content and not content.startswith("[错误]")),
    }
    # 合并 popularity/freshness
    meta.update(popularity)
    if freshness:
        meta["freshness_raw"] = freshness
    return meta

def is_novel_task(query: str) -> bool:
    """判断是否为小说/作品类任务，非此类不强制结构化"""
    if not query:
        return False
    keywords = ["小说", "作品", "榜单", "作者", "连载", "字数", "万字", "都市", "高武", "书单", "番茄", "起点", "纵横", "七猫"]
    return any(k in query for k in keywords)

def is_novel_url(url: str) -> bool:
    if not url:
        return False
    return any(d in url.lower() for d in ["qidian", "fanqie", "zongheng", "qimao", "jjwxc", "ciweimao"])

def extract_popularity(text: str) -> Dict[str, Any]:
    """提取 热度/月票/收藏/推荐票 等，仅当显式证据存在时返回"""
    if not text:
        return {}
    result: Dict[str, Any] = {}
    # 热度
    m = re.search(r'热度\s*[:：]?\s*(\d+(?:\.\d+)?)\s*万?', text)
    if m:
        try:
            val = float(m.group(1))
            # 若含“万”则扩大
            if "万" in m.group(0):
                val *= 10000
            result["heat"] = int(val)
        except Exception as exc:
            logger.debug("[StructuredExtractor] Suppressed: %s", exc)
    m2 = re.search(r'月票\s*[:：]?\s*(\d+)', text)
    if m2:
        try:
            result["monthly_tickets"] = int(m2.group(1))
        except Exception as exc:
            logger.debug("[StructuredExtractor] Suppressed: %s", exc)
    m3 = re.search(r'收藏\s*[:：]?\s*(\d+(?:\.\d+)?)\s*万?', text)
    if m3:
        try:
            val = float(m3.group(1))
            if "万" in m3.group(0):
                val *= 10000
            result["collection"] = int(val)
        except Exception as exc:
            logger.debug("[StructuredExtractor] Suppressed: %s", exc)
    m4 = re.search(r'推荐票\s*[:：]?\s*(\d+)', text)
    if m4:
        try:
            result["recommend"] = int(m4.group(1))
        except Exception as exc:
            logger.debug("[StructuredExtractor] Suppressed: %s", exc)
    return result

def extract_freshness(text: str) -> Optional[str]:
    """提取最近更新日期或章节"""
    if not text:
        return None
    # 日期
    m = re.search(r'(\d{4}-\d{2}-\d{2})', text)
    if m:
        return m.group(1)
    # 更新至
    m2 = re.search(r'更新至[^\n]{0,20}', text)
    if m2:
        return m2.group(0).strip()
    return None

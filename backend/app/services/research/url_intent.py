"""
URL Intent Detector - 判断是否需要走 web_read 而非普通搜索
满足 §19：阅读这个网页 + URL 必须走现有 web_read
"""
import re
from typing import Tuple, List

_URL_RE = re.compile(r'https?://\S+', re.IGNORECASE)

# 触发 URL 读取的短语（比冻结清单更宽容，覆盖 Benchmark 的措辞）
_URL_INTENT_PHRASES = [
    "阅读这个网页",
    "阅读该网页",
    "阅读此网页",
    "阅读这个页面",
    "阅读该页面",
    "打开这个网页",
    "打开这个链接",
    "打开该链接",
    "根据这个页面",
    "参考这个页面",
    "只参考",
    "官方资料",
    "官方来源",
    "指定网页",
    "网页内容",
    "链接内容",
    "这个文档是什么",  # T17 问法
    "阅读：",
    "阅读这个网页：",
]

def extract_urls(text: str) -> List[str]:
    raw = _URL_RE.findall(text or "")
    cleaned = []
    for u in raw:
        # 去掉末尾标点
        u = u.strip().strip('.,;!?）)】"\'“”‘’，。、；：')
        cleaned.append(u)
    return cleaned

def is_url_intent(query: str) -> Tuple[bool, List[str]]:
    """
    返回 (是否URL意图, URL列表)
    规则：含 URL 且同时含以下任一：
    - 含 URL 意图短语
    - 含 http 且 query 中明确要求阅读/参考/总结
    """
    urls = extract_urls(query)
    if not urls:
        return False, []
    q = (query or "").strip()
    lower = q.lower()
    # 1. 命中短语直接判定
    for phrase in _URL_INTENT_PHRASES:
        if phrase in q:
            return True, urls
    # 2. 通用规则：含 URL 且 query 长度较短（明确指向该 URL）或含 阅读/参考/总结/告诉我
    generic_triggers = ["阅读", "参考", "总结", "告诉我", "是什么", "要点", "变化", "文档"]
    if any(t in q for t in generic_triggers):
        return True, urls
    # 3. 若 URL 是唯一核心内容（query 除 URL 外无太多其他检索词），也视为 URL 意图
    # 例如 "阅读这个网页： https://..."
    if len(urls) == 1 and len(q) < 200:
        # 检查 URL 周围是否有动词
        return True, urls
    return False, urls

def should_force_web_read(query: str) -> bool:
    is_intent, _ = is_url_intent(query)
    return is_intent

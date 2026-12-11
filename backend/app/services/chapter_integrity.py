"""章节正文完整性口径（阅读 / 下载 / 拆书共用）。

番茄网页 `chapterWordNumber` 是平台给出的章节字数；在线预览有时只下发部分正文。
必须把“实际取到多少字 / 官方多少字 / 是否可能截断”明确传给前端，不能把片段标成全文。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional


# 与 novel_downloader.COMPLETENESS_THRESHOLD 的既有下载口径保持一致。
COMPLETE_RATIO = 0.95


def visible_text_len(text: str) -> int:
    """统计可读字符：去掉 HTML 标签与所有空白；PUA 字符仍计入原始长度。"""
    raw = str(text or "")
    raw = re.sub(r"<[^>]+>", "", raw)
    return len(re.sub(r"\s+", "", raw))


def build_chapter_integrity(
    content: str,
    expected_word_count: Optional[int] = None,
    *,
    source: str = "",
    locked: bool = False,
) -> Dict[str, Any]:
    """生成可直接并入章节响应的字段。

    expected 缺失时不猜“完整”：`is_truncated=None` 表示无法核对。
    本地已下载/离线缓存由调用方知道是完整文件，可显式传 expected=actual。
    """
    actual = visible_text_len(content)
    try:
        expected = int(expected_word_count or 0)
    except (TypeError, ValueError):
        expected = 0
    if expected <= 0:
        expected = 0

    if locked:
        truncated: Optional[bool] = True
        ratio = 0.0
        notice = "该章节受平台权限保护，当前只获取到试读内容；请在原平台登录或购买后阅读。"
    elif expected > 0:
        ratio = round(actual / expected, 4)
        truncated = actual < max(1, int(expected * COMPLETE_RATIO))
        notice = (
            f"当前仅获取到约 {actual} 字 / 平台标注 {expected} 字，可能是试读片段或加载受限；"
            "可前往原平台阅读完整内容。"
            if truncated
            else ""
        )
    else:
        ratio = 0.0
        truncated = None
        notice = ""

    return {
        "expected_word_count": expected or None,
        "content_chars": actual,
        "completeness_ratio": ratio if expected else None,
        "is_truncated": truncated,
        "integrity_notice": notice,
        "source": source,
    }

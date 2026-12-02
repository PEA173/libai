"""
Status Normalizer V3 — 跨平台作品状态标准化

将不同平台原始文案统一映射为：
  ACTIVE    = 连载中 / 连载 / 更新至XX章 / 连载至XX章
  COMPLETED = 完结 / 已完结 / 完本 / 已完本
  PAUSED    = 暂停 / 停更 / 暂停更新
  UNKNOWN   = 无法确认

保留 status_raw 作为 FACT 证据原文
非小说任务不得强制套用
"""
from __future__ import annotations
import re
from enum import Enum
from typing import Optional, Tuple

class NormalizedStatus(str, Enum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    UNKNOWN = "UNKNOWN"

# 平台特定可扩展（当前统一规则，预留按平台覆盖）
_PLATFORM_OVERRIDES: dict[str, dict] = {
    # 例：起点可能有特殊文案，可在此覆盖
    # "qidian.com": {"active": [...], "completed": [...]}
}

# 通用模式（按优先级：PAUSED > COMPLETED > ACTIVE，避免“连载中”误判为 PAUSED 包含“载”？）
# 实际按最后出现位置决定，优先级仅用于同位置冲突

_PAUSED_PATTERNS = [
    r'暂停更新',
    r'暂停连载',
    r'暂停',
    r'停更',
]

_COMPLETED_PATTERNS = [
    r'已完结',
    r'已完本',
    r'完结',
    r'完本',
]

_ACTIVE_PATTERNS = [
    r'连载中',
    r'连载至\s*第?\s*\d+\s*章',
    r'更新至\s*第?\s*\d+\s*章',
    r'更新至\s*\d+\s*章',
    r'连载至\s*\d+\s*章',
    r'连载',
    r'更新至',
]

def _find_last_match(text: str, patterns: list[str]) -> Optional[Tuple[str, int, str]]:
    """返回 (matched_text, pos, pattern) 的最后一次匹配"""
    last = None
    for pat in patterns:
        for m in re.finditer(pat, text):
            matched = m.group(0)
            pos = m.start()
            if last is None or pos >= last[1]:
                last = (matched, pos, pat)
    return last

def normalize_status(content: str, platform: str = "") -> Tuple[NormalizedStatus, Optional[str]]:
    """
    解析 content 中的状态，返回 (normalized, status_raw)
    platform 可用于平台特定覆盖（当前未差异化，但预留）
    """
    if not content:
        return NormalizedStatus.UNKNOWN, None
    # 特殊重叠短语优先：暂停连载 应判 PAUSED 而非 ACTIVE
    if "暂停连载" in content:
        return NormalizedStatus.PAUSED, "暂停连载"
    if "暂停更新" in content:
        # 已在 PAUSED 列表，但确保优先
        # 查找具体匹配
        m = re.search(r'暂停更新', content)
        if m:
            return NormalizedStatus.PAUSED, m.group(0)

    # 合并平台特定覆盖（若有）
    # 目前统一使用通用模式，预留扩展
    paused_patterns = _PAUSED_PATTERNS
    completed_patterns = _COMPLETED_PATTERNS
    active_patterns = _ACTIVE_PATTERNS

    # 查找三类最后出现位置
    paused_match = _find_last_match(content, paused_patterns)
    completed_match = _find_last_match(content, completed_patterns)
    active_match = _find_last_match(content, active_patterns)

    # 收集所有候选
    candidates = []
    if paused_match:
        candidates.append((paused_match[1], NormalizedStatus.PAUSED, paused_match[0]))
    if completed_match:
        candidates.append((completed_match[1], NormalizedStatus.COMPLETED, completed_match[0]))
    if active_match:
        candidates.append((active_match[1], NormalizedStatus.ACTIVE, active_match[0]))

    if not candidates:
        return NormalizedStatus.UNKNOWN, None

    # 按最后出现位置排序，取最后
    candidates.sort(key=lambda x: x[0])
    pos, norm, raw = candidates[-1]
    return norm, raw.strip()

def normalize_status_from_raw(status_raw: Optional[str], content: str = "", platform: str = "") -> Tuple[NormalizedStatus, Optional[str]]:
    """若已有 status_raw 优先，否则从 content 解析"""
    if status_raw:
        # 直接对 status_raw 归一化
        norm, raw = normalize_status(status_raw, platform)
        if norm != NormalizedStatus.UNKNOWN:
            return norm, raw
    return normalize_status(content, platform)

# 兼容旧接口：供 structured_extractor 调用
def parse_status(content: str, platform: str = "") -> Tuple[NormalizedStatus, Optional[str]]:
    return normalize_status(content, platform)

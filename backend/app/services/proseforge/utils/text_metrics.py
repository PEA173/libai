"""text_metrics.py — Shared text statistics helpers (migrated from ProseForge)."""
from __future__ import annotations
import re
import statistics
from collections import Counter
from typing import Iterable


def length_cv(values: Iterable[float]) -> float:
    lst = list(values)
    if len(lst) < 2:
        return 0.0
    mean_val = statistics.mean(lst)
    if mean_val <= 0:
        return 0.0
    std_val = statistics.stdev(lst)
    return round(std_val / mean_val, 3)


def repeated_phrase_ratio(text: str, min_len: int = 4, max_len: int = 8) -> float:
    chinese_only = ''.join(c for c in text if '\u4e00' <= c <= '\u9fff')
    if len(chinese_only) < min_len * 2:
        return 0.0
    phrases: Counter = Counter()
    total_phrases = 0
    for L in range(min_len, max_len + 1):
        for i in range(len(chinese_only) - L + 1):
            phrase = chinese_only[i:i + L]
            phrases[phrase] += 1
            total_phrases += 1
    if total_phrases == 0:
        return 0.0
    repeated = sum(1 for c in phrases.values() if c >= 3)
    return round(min(1.0, repeated / max(len(phrases), 1)), 3)

"""ranking_stats_service.py — 榜单确定性统计（零 LLM），分析页与 AI 解读共用的"数据事实"层。

纪律（与竞品同一句话、梨的版本）：
- 程序算，AI 不许重数：本模块输出的一切数字都能由 books 列表逐条复算；
- 缺失就是 null：words / heat 取不到（0 = 库里没有）不进中位数、不进覆盖率分母，
  绝不用 0 冒充"本期零字数"；
- 样本不足就不算：低于 MIN_SAMPLE 时 available=False，界面显示人话，不显示中位数；
- 热度只做同榜内口径：只给原始值与"在读"标签，不做跨平台归一化（不同平台不是一把尺）。

输入 books 的字段口径与 _snapshot_row_to_book / 历史存档对齐：
    name（或 title）、author、rank、heat、words、tags、status（可能缺）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# 复用既有样本阈值与 unavailable_reason 枚举（creation_trend_service 同源，口径不许漂移）
MIN_SAMPLE_FALLBACK = 20

WORD_BUCKETS = (
    ("lt_50w", 0, 500_000),
    ("50_100w", 500_000, 1_000_000),
    ("100_300w", 1_000_000, 3_000_000),
    ("gt_300w", 3_000_000, None),
)

TAG_LIMIT = 10
DELTA_LIMIT = 10


def _min_sample() -> int:
    try:
        from app.services.commercial_benchmark import MIN_SAMPLE

        return int(MIN_SAMPLE)
    except Exception:
        logger.warning("[RankingStats] 读取 MIN_SAMPLE 失败，用兜底值 %s", MIN_SAMPLE_FALLBACK)
        return MIN_SAMPLE_FALLBACK


def _book_name(b: Dict[str, Any]) -> str:
    return str(b.get("name") or b.get("title") or "").strip()


def _book_rank(b: Dict[str, Any]) -> int:
    try:
        return int(b.get("rank") or 0)
    except (TypeError, ValueError):
        return 0


def _median(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _clean_tags(b: Dict[str, Any]) -> List[str]:
    raw = b.get("tags")
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace("，", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw]
    else:
        parts = []
    return [p for p in parts if p]


def _words_of(b: Dict[str, Any]) -> Optional[int]:
    try:
        v = int(b.get("words") or 0)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None  # 0 = 库里没有，不是"零字作品"


def _heat_of(b: Dict[str, Any]) -> Optional[int]:
    try:
        v = int(b.get("heat") or 0)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None  # 0 = 库里没有，不是"零读者"


def _bucket_of(words: int) -> str:
    for key, lo, hi in WORD_BUCKETS:
        if words >= lo and (hi is None or words < hi):
            return key
    return "gt_300w"


def _tag_frequency(books: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counter: Dict[str, int] = {}
    for b in books:
        for tag in _clean_tags(b):
            counter[tag] = counter.get(tag, 0) + 1
    ordered = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:TAG_LIMIT]
    return [{"tag": tag, "count": count} for tag, count in ordered]


def _share(books: List[Dict[str, Any]], top_n: int) -> Optional[float]:
    """前 top_n 名（按 rank 序）的热度合计占全榜热度比。热样本不足 top_n 本 → None。"""
    heats = [(r, h) for r, h in ((_book_rank(b), _heat_of(b)) for b in books) if h]
    total = sum(h for _, h in heats)
    if total <= 0:
        return None
    heats.sort(key=lambda rh: rh[0] if rh[0] > 0 else 10**9)
    head = [h for _, h in heats[:top_n]]
    if len(head) < top_n:
        return None
    return round(sum(head) / total, 4)


def _match_key(name: str) -> str:
    return name.replace(" ", "").replace("《", "").replace("》", "")


def _compute_deltas(
    books: List[Dict[str, Any]], prev_books: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """相邻两期集合差分 + 名次变化，全部按书名匹配（快照层无稳定 book_id 时的诚实口径）。"""
    prev_by_key = {}
    for b in prev_books:
        name = _book_name(b)
        if name:
            prev_by_key[_match_key(name)] = b
    cur_by_key = {}
    for b in books:
        name = _book_name(b)
        if name:
            cur_by_key[_match_key(name)] = b

    new_entries, risers, droppers = [], [], []
    max_rise: Optional[Dict[str, Any]] = None
    for b in books:
        name = _book_name(b)
        key = _match_key(name)
        rank = _book_rank(b)
        prev = prev_by_key.get(key)
        if prev is None:
            new_entries.append({"name": name, "rank": rank})
            continue
        prev_rank = _book_rank(prev)
        if prev_rank > 0 and rank > 0 and prev_rank != rank:
            delta = prev_rank - rank  # 正数 = 上升
            item = {"name": name, "from": prev_rank, "to": rank, "delta": delta}
            (risers if delta > 0 else droppers).append(item)
            if delta > 0 and (max_rise is None or delta > max_rise["delta"]):
                max_rise = item
    dropouts = [
        {"name": _book_name(pb), "prev_rank": _book_rank(pb)}
        for key, pb in prev_by_key.items()
        if key not in cur_by_key and _book_name(pb)
    ]
    for lst in (new_entries, risers, droppers, dropouts):
        lst.sort(key=lambda item: item.get("rank") or item.get("prev_rank") or 0)
    return {
        "new_entries": new_entries[:DELTA_LIMIT],
        "new_entries_total": len(new_entries),
        "risers": sorted(risers, key=lambda x: -x["delta"])[:DELTA_LIMIT],
        "droppers": sorted(droppers, key=lambda x: x["delta"])[:DELTA_LIMIT],
        "dropouts": dropouts[:DELTA_LIMIT],
        "dropouts_total": len(dropouts),
        "max_rise": max_rise,
    }


def _prev_compare(
    books: List[Dict[str, Any]], prev_books: List[Dict[str, Any]]
) -> Dict[str, Any]:
    cur_words = [w for b in books if (w := _words_of(b))]
    prev_words = [w for b in prev_books if (w := _words_of(b))]
    cur_heat = [h for b in books if (h := _heat_of(b))]
    prev_heat = [h for b in prev_books if (h := _heat_of(b))]
    cur_med_w, prev_med_w = _median(cur_words), _median(prev_words)
    cur_med_h, prev_med_h = _median(cur_heat), _median(prev_heat)
    cur_top3, prev_top3 = _share(books, 3), _share(prev_books, 3)

    def _delta(a, b):
        return None if a is None or b is None else round(a - b, 4)

    return {
        "words_median_delta": None
        if cur_med_w is None or prev_med_w is None
        else int(cur_med_w - prev_med_w),
        "heat_median_delta": None
        if cur_med_h is None or prev_med_h is None
        else int(cur_med_h - prev_med_h),
        "top3_share_delta": _delta(cur_top3, prev_top3),
    }


def compute_board_stats(
    books: List[Dict[str, Any]],
    prev_books: Optional[List[Dict[str, Any]]] = None,
    *,
    platform: str = "",
    rank_type: str = "",
    gender: str = "",
    category: str = "",
    snapshot_date: str = "",
    prev_snapshot_date: str = "",
) -> Dict[str, Any]:
    """榜单确定性统计入口。纯函数：不读库、不联网、不调 LLM。"""
    all_books = [b for b in (books or []) if isinstance(b, dict)]
    prev_books = [b for b in (prev_books or []) if isinstance(b, dict)]
    book_count = len(all_books)
    min_sample = _min_sample()

    if book_count == 0:
        available, reason = False, "empty_corpus"
    elif book_count < min_sample:
        available, reason = False, "too_few_samples"
    else:
        available, reason = True, None

    words_values = [w for b in all_books if (w := _words_of(b))]
    heat_values = [h for b in all_books if (h := _heat_of(b))]
    buckets = {key: 0 for key, _, _ in WORD_BUCKETS}
    for w in words_values:
        buckets[_bucket_of(w)] += 1

    status_raw = [str(b.get("status") or "").strip() for b in all_books]
    status_known = [s for s in status_raw if s]
    serializing = sum(1 for s in status_known if "连载" in s)
    completed = sum(1 for s in status_known if ("完结" in s or "完本" in s))
    status_present = bool(status_known)

    stats: Dict[str, Any] = {
        "book_count": book_count,
        "status": {
            "serializing": serializing if status_present else None,
            "completed": completed if status_present else None,
            "unknown": book_count - len(status_known),
        },
        "words": {
            "median": int(_median(words_values)) if words_values else None,
            "buckets": buckets,
            "n": len(words_values),
            "coverage": round(len(words_values) / book_count, 4) if book_count else None,
        },
        "heat": {
            "max": max(heat_values) if heat_values else None,
            "median": int(_median(heat_values)) if heat_values else None,
            "top3_share": _share(all_books, 3),
            "top10_share": _share(all_books, 10),
            "n": len(heat_values),
            "coverage": round(len(heat_values) / book_count, 4) if book_count else None,
            "label": "在读",
        },
        "top_tags": _tag_frequency(all_books),
    }

    has_prev = bool(prev_books)
    deltas = _compute_deltas(all_books, prev_books) if has_prev else None
    if has_prev:
        deltas.update(_prev_compare(all_books, prev_books))

    return {
        "success": True,
        "scope": {
            "platform": platform,
            "rank_type": rank_type,
            "gender": gender,
            "category": category,
            "snapshot_date": snapshot_date,
        },
        "is_first_snapshot": not has_prev,
        "prev_snapshot_date": prev_snapshot_date or None,
        "available": available,
        "sample_count": book_count,
        "min_sample": min_sample,
        "unavailable_reason": reason,
        "stats": stats,
        "deltas": deltas,
    }


def render_stats_block(payload: Dict[str, Any]) -> str:
    """把统计压成喂给 AI 的【本地统计】文本块（数字原样引用，AI 禁止重算）。"""
    s = (payload or {}).get("stats") or {}
    lines: List[str] = []
    count = s.get("book_count") or 0
    st = s.get("status") or {}
    if st.get("serializing") is not None:
        lines.append(f"共 {count} 本；连载 {st['serializing']}、完结 {st['completed']}")
    else:
        lines.append(f"共 {count} 本（状态字段缺失，连载/完结未统计）")
    w = s.get("words") or {}
    if w.get("median") is not None:
        cov = w.get("coverage")
        cov_txt = f"，覆盖 {int(round(cov * 100))}%" if cov is not None else ""
        lines.append(f"字数中位 {w['median']} 字{cov_txt}")
        b = w.get("buckets") or {}
        lines.append(
            "字数分布：50 万以下 {a}、50–100 万 {b}、100–300 万 {c}、300 万以上 {d}".format(
                a=b.get("lt_50w", 0), b=b.get("50_100w", 0),
                c=b.get("100_300w", 0), d=b.get("gt_300w", 0),
            )
        )
    else:
        lines.append("字数：样本不足，未统计")
    h = s.get("heat") or {}
    if h.get("median") is not None:
        cov = h.get("coverage")
        cov_txt = f"，覆盖 {int(round(cov * 100))}%" if cov is not None else ""
        lines.append(f"热度（{h.get('label', '在读')}）：最高 {h.get('max')}、中位 {h['median']}{cov_txt}")
    if h.get("top3_share") is not None:
        lines.append(f"前三名合计占全榜热度 {int(round(h['top3_share'] * 100))}%")
    d = payload.get("deltas")
    if d:
        if d.get("new_entries_total") is not None:
            lines.append(f"新上榜 {d['new_entries_total']} 本")
        if d.get("max_rise"):
            lines.append(f"上升最多：{d['max_rise']['name']}（+{d['max_rise']['delta']}）")
        if d.get("dropouts_total") is not None:
            lines.append(f"掉出榜 {d['dropouts_total']} 本")
        if d.get("words_median_delta") is not None:
            sign = "+" if d["words_median_delta"] >= 0 else ""
            lines.append(f"和上一次比：字数中位 {sign}{d['words_median_delta']} 字")
        if d.get("top3_share_delta") is not None:
            pct = int(round(d["top3_share_delta"] * 100))
            lines.append(f"和上一次比：前三占比 {'+' if pct >= 0 else ''}{pct}%")
    else:
        lines.append("和上一次比：没有（第一次看这个榜），不说升降")
    tags = s.get("top_tags") or []
    if tags:
        lines.append("高频标签：" + "、".join(f"{t['tag']}({t['count']})" for t in tags[:8]))
    return "\n".join(lines)

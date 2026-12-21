"""网文市场认知数据包（孵化脑洞 / AI 熔炼共用，零 LLM 生成、纯数据侧）。

口径（与产品约定一致，不得私自扩大）：
- 长篇：番茄主站（新书榜 / 阅读榜）+ 起点 + 七猫 + 飞卢 + 晋江；**不读**番茄短故事与知乎盐言。
  其中晋江按频道分流：**女频完整抓取**（两榜全量、参与竞品摘要与趋势）；
  **男频仅轻量参考**（扫描两榜后只保留**近两年在榜新书**——发表时间 ≥ today-730 天，
  取头部少量样本，仅用于借鉴感情线推进节奏、人物关系张力、情感事件/桥段，
  **不作为男频竞品**、不计入赛道统计、不看趋势、不进八大维度主拆解）。
- 短篇：**只读**番茄短故事 + 知乎盐言（热度榜 / 盐气榜）。
- 「昨日首秀」= 平台昨日新书榜在榜作品（不是用户自己的作品），取自
  `daily_ranking_snapshots`；只认「完整日」快照，昨日快照不完整或缺失时回退到
  最近一个完整日，并在数据包里写明实际日期，不伪造「昨日」。
- 对标书正文：按调用方给的章节范围抓取（默认 1–10 章），抓不到的章节显式标注缺失。
- 一切统计数字都来自库内真实行，不估算、不编造平台阈值。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import aiosqlite

from app.services.incubation_channel_guards import (
    filter_cp_evidence,
    is_no_cp_positioning,
)

logger = logging.getLogger(__name__)

CRAWLER_DB_PATH_STR = None  # 延迟导入，避免循环依赖


def _crawler_db_path() -> str:
    from app.core.paths import CRAWLER_DB_PATH

    return str(CRAWLER_DB_PATH)


# (platform, board) —— 严格分流，不要在这里加「全平台」兜底
LONG_BOARDS: List[Tuple[str, str]] = [
    ("fanqie", "新书榜"),
    ("fanqie", "阅读榜"),
    ("qidian", "畅销榜"),
    ("qidian", "月票榜"),
    ("qimao", "大热榜·日"),
    ("faloo", "点击榜"),
    ("faloo", "月票榜"),
    ("jjwxc", "总分榜"),
    ("jjwxc", "千字金榜"),
]
SHORT_BOARDS: List[Tuple[str, str]] = [
    ("fanqie", "短故事"),
    ("zhihu_yanyan", "热度榜"),
    ("zhihu_yanyan", "盐气榜"),
]
PLATFORM_LABELS = {
    "fanqie": "番茄小说",
    "qidian": "起点中文网",
    "qimao": "七猫中文网",
    "faloo": "飞卢小说",
    "jjwxc": "晋江文学城",
    "zhihu_yanyan": "知乎盐言",
}
# 「昨日首秀」主看板
DEBUT_BOARDS_LONG = [("fanqie", "新书榜")]
DEBUT_BOARDS_SHORT = [("fanqie", "短故事"), ("zhihu_yanyan", "热度榜"), ("zhihu_yanyan", "盐气榜")]

# 男频时的晋江轻量参考：不按男频频道过滤（晋江库内 channel 全为 female），
# 只取头部少量样本，仅作感情线 / 人物关系 / 情感事件借鉴，不当竞品。
# 女频（或频道未指定）时晋江仍按完整逻辑抓取。
JJWXC_LIGHT_PLATFORM = "jjwxc"
JJWXC_LIGHT_LIMIT_PER_BOARD = 8
JJWXC_LIGHT_TOTAL_LIMIT = 12
JJWXC_LIGHT_NOTE = (
    "晋江为女频站，男频下仅作轻量参考：只能借鉴感情线推进节奏、人物关系张力、情感事件/桥段设计；"
    "禁止把其女频题材、金手指、世界观当作男频赛道风口，也不计入竞品/昨日首秀统计"
)
# 男频晋江轻量参考只取「近两年在榜新书」：发表时间不早于 today-730 天（晋江榜单页第 8 列）
JJWXC_RECENT_DAYS = 730
JJWXC_BOARD_LIST_KEYS = ("totalpoints", "qianzi")  # 总分榜 / 千字金榜
_JJWXC_PUB_CACHE: Dict[str, Any] = {"ts": 0.0, "map": {}}
JJWXC_PUB_CACHE_TTL = 6 * 3600


def _load_jjwxc_publish_dates() -> Tuple[Dict[str, str], str]:
    """拉晋江两榜的书籍发表时间映射（book_id -> YYYY-MM-DD），成功缓存 6 小时。

    返回 (映射, 错误说明)；失败不抛异常，由调用方降级并在数据包标注过滤未生效。
    """
    now_ts = time.time()
    cached = _JJWXC_PUB_CACHE.get("map") or {}
    if cached and now_ts - float(_JJWXC_PUB_CACHE.get("ts") or 0) < JJWXC_PUB_CACHE_TTL:
        return dict(cached), ""
    try:
        from app.services.ranking_sources import jjwxc as jjwxc_src
    except Exception as exc:
        logger.warning("[wangwen_cognition] 晋江榜单源导入失败: %s", exc)
        return {}, "晋江榜单源不可用"

    def _one(list_key: str) -> Tuple[Dict[str, str], bool]:
        try:
            return jjwxc_src.fetch_publish_dates(list_key, timeout=6.0), True
        except Exception as exc:
            logger.warning("[wangwen_cognition] 晋江发表时间抓取失败 %s: %s", list_key, exc)
            return {}, False

    # 两榜并发抓（总耗时取最大而非相加）；超时收紧到单榜 6s
    merged: Dict[str, str] = {}
    failed = 0
    with ThreadPoolExecutor(max_workers=len(JJWXC_BOARD_LIST_KEYS)) as pool:
        for part, ok in pool.map(_one, JJWXC_BOARD_LIST_KEYS):
            if ok:
                merged.update(part)
            else:
                failed += 1
    if merged:
        _JJWXC_PUB_CACHE["ts"] = now_ts
        _JJWXC_PUB_CACHE["map"] = dict(merged)
        return merged, (f"部分榜单发表时间抓取失败（{failed} 个）" if failed else "")
    return {}, "晋江发表时间抓取失败"


def _norm_channel(channel: Any) -> str:
    ch = str(channel or "").strip().lower()
    if ch in ("male", "男频", "男"):
        return "male"
    if ch in ("female", "女频", "女"):
        return "female"
    return ""


def _jjwxc_capture_mode(story_length: str, channel: Any) -> str:
    """晋江抓取模式：short 不读 -> none；男频 -> light_reference；女频/未指定 -> full。"""
    if story_length == "short":
        return "none"
    return "light_reference" if _norm_channel(channel) == "male" else "full"

def parse_tags(raw: Any) -> List[str]:
    """crawler.db 的 tags 列是 JSON 数组字符串（如 ["\\u60ac\\u7591\\u8111\\u6d1e"]），统一解析成纯文本标签。"""
    s = str(raw or "").strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except Exception as exc:
            logger.debug("[wangwen_cognition] tags JSON 解析失败，按分隔符降级: %s", exc)
    for ch in ("，", "、", " ", ";", "；"):
        s = s.replace(ch, ",")
    return [x.strip().strip('"').strip("'") for x in s.split(",") if x.strip()]


MIN_COMPLETE_ROWS = 20
CACHE_TTL_SECONDS = 600
_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def resolve_boards(story_length: str) -> List[Tuple[str, str]]:
    return SHORT_BOARDS if str(story_length or "").lower() == "short" else LONG_BOARDS


def _norm_story_length(value: Any) -> str:
    return "short" if str(value or "").strip().lower() in ("short", "短篇", "duanpian") else "long"


async def _board_dates(
    db: aiosqlite.Connection, platform: str, board: str,
) -> List[Tuple[str, int]]:
    cur = await db.execute(
        "SELECT snapshot_date, COUNT(*) AS c FROM daily_ranking_snapshots "
        "WHERE platform=? AND board_name=? GROUP BY snapshot_date ORDER BY snapshot_date DESC",
        (platform, board),
    )
    return [(str(r[0]), int(r[1] or 0)) for r in await cur.fetchall()]


def _pick_complete_date(
    dates: List[Tuple[str, int]], today: date, prefer_before_today: bool = True,
) -> Tuple[Optional[str], int, bool]:
    """返回 (实际日期, 行数, 是否回退)。优先昨日及以前的最近完整日。"""
    if not dates:
        return None, 0, True
    cutoff = (today - timedelta(days=1)).isoformat() if prefer_before_today else today.isoformat()
    for d, c in dates:
        if d <= cutoff and c >= MIN_COMPLETE_ROWS:
            # 不是恰好「昨日」就算回退（数据包里必须标注实际日期，不能冒充昨日）
            return d, c, d != cutoff
    # 没有「昨日以前」的完整日：退到任意日期里最近一个完整的
    for d, c in dates:
        if c >= MIN_COMPLETE_ROWS:
            return d, c, True
    # 全都很少：退到行数最多的
    d, c = max(dates, key=lambda x: x[1])
    return d, c, True


async def _board_rows(
    db: aiosqlite.Connection, snapshot_date: str, platform: str, board: str,
    limit: int = 1500, channel: str = "",
) -> List[Dict[str, Any]]:
    ch = str(channel or "").strip().lower()
    if ch in ("male", "男频", "男"):
        ch = "male"
    elif ch in ("female", "女频", "女"):
        ch = "female"
    else:
        ch = ""
    if ch:
        cur = await db.execute(
            "SELECT book_id, title, author_name, synopsis, tags, category_name, channel, "
            "current_rank, yesterday_rank, rank_delta, chapter_count "
            "FROM daily_ranking_snapshots "
            "WHERE platform=? AND board_name=? AND snapshot_date=? AND (channel=? OR channel IS NULL OR channel='') "
            "ORDER BY COALESCE(current_rank, 9999) ASC LIMIT ?",
            (platform, board, snapshot_date, ch, limit),
        )
    else:
        cur = await db.execute(
            "SELECT book_id, title, author_name, synopsis, tags, category_name, channel, "
            "current_rank, yesterday_rank, rank_delta, chapter_count "
            "FROM daily_ranking_snapshots "
            "WHERE platform=? AND board_name=? AND snapshot_date=? "
            "ORDER BY COALESCE(current_rank, 9999) ASC LIMIT ?",
            (platform, board, snapshot_date, limit),
        )
    rows = []
    for r in await cur.fetchall():
        rows.append({
            "book_id": str(r["book_id"] or ""),
            "title": str(r["title"] or "").strip(),
            "author": str(r["author_name"] or "").strip(),
            "synopsis": str(r["synopsis"] or "").strip(),
            "tags": "、".join(parse_tags(r["tags"])),
            "tags_list": parse_tags(r["tags"]),
            "category": str(r["category_name"] or "").strip(),
            "channel": str(r["channel"] or "").strip(),
            "rank": int(r["current_rank"]) if r["current_rank"] is not None else None,
            "yesterday_rank": int(r["yesterday_rank"]) if r["yesterday_rank"] is not None else None,
            "rank_delta": int(r["rank_delta"]) if r["rank_delta"] is not None else None,
            "chapter_count": int(r["chapter_count"]) if r["chapter_count"] is not None else None,
            "platform": platform,
            "board": board,
            "date": snapshot_date,
        })
    return rows


def _top_counts(items: Iterable[str], limit: int = 8) -> List[Tuple[str, int]]:
    counts: Dict[str, int] = {}
    for it in items:
        key = str(it or "").strip()
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


def _match_category(row: Dict[str, Any], terms: List[str]) -> bool:
    if not terms:
        return False
    hay = " ".join([row.get("category") or "", row.get("tags") or "", row.get("title") or "", row.get("synopsis") or ""])
    return any(t and t in hay for t in terms)


def _build_terms(channel: str, category: str, genres: List[str], tags: List[str]) -> List[str]:
    out: List[str] = []
    for v in [category, *(genres or []), *(tags or [])]:
        s = str(v or "").strip()
        if s and len(s) <= 8 and s not in out:
            out.append(s)
    return out


async def _benchmark_trend(
    db: aiosqlite.Connection, platform: str, board: str, dates: List[Tuple[str, int]], today: date,
    channel: str = "",
) -> Dict[str, Any]:
    """同一看板最近两个完整快照的对比：新进榜、上升、下滑。"""
    complete = [(d, c) for d, c in dates if c >= MIN_COMPLETE_ROWS]
    complete = [x for x in complete if x[0] <= (today - timedelta(days=1)).isoformat()]
    if len(complete) < 2:
        return {"available": False}
    cur_date, prev_date = complete[0][0], complete[1][0]
    cur_rows = await _board_rows(db, cur_date, platform, board, limit=1500, channel=channel)
    prev_rows = await _board_rows(db, prev_date, platform, board, limit=1500, channel=channel)
    prev_map = {r["book_id"]: r for r in prev_rows if r["book_id"]}
    cur_map = {r["book_id"]: r for r in cur_rows if r["book_id"]}
    shared = [b for b in cur_map if b in prev_map]
    new_entries = [cur_map[b] for b in cur_map if b not in prev_map]
    risers = [cur_map[b] for b in shared if prev_map[b]["rank"] and cur_map[b]["rank"] and cur_map[b]["rank"] < prev_map[b]["rank"]]
    fallers = [cur_map[b] for b in shared if prev_map[b]["rank"] and cur_map[b]["rank"] and cur_map[b]["rank"] > prev_map[b]["rank"]]
    risers.sort(key=lambda r: (r["rank"] or 9999))
    new_entries.sort(key=lambda r: (r["rank"] or 9999))
    return {
        "available": True,
        "current_date": cur_date,
        "previous_date": prev_date,
        "current_count": len(cur_rows),
        "previous_count": len(prev_rows),
        "shared_count": len(shared),
        "new_entry_count": len(new_entries),
        "riser_count": len(risers),
        "faller_count": len(fallers),
        "top_new_entries": [
            {"title": r["title"], "category": r["category"], "rank": r["rank"], "rank_delta": r["rank_delta"]}
            for r in new_entries[:5]
        ],
        "top_risers": [
            {"title": r["title"], "category": r["category"], "rank": r["rank"],
             "prev_rank": prev_map[r["book_id"]]["rank"], "rank_delta": r["rank_delta"]}
            for r in risers[:5]
        ],
        "note": "以同一看板最近两个完整快照对比：新进榜=只在当前快照出现的书；上升=排名数字变小",
    }


async def _debut_stats(
    db: aiosqlite.Connection, story_length: str, terms: List[str], today: date,
    channel: str = "",
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """昨日首秀（平台昨日新书榜在榜作品）统计 + 原始行（供正文抓取挑选）。"""
    specs = DEBUT_BOARDS_SHORT if story_length == "short" else DEBUT_BOARDS_LONG
    boards_meta: List[Dict[str, Any]] = []
    all_rows: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for platform, board in specs:
        dates = await _board_dates(db, platform, board)
        d, c, fallback = _pick_complete_date(dates, today)
        if not d:
            warnings.append(f"{PLATFORM_LABELS.get(platform, platform)}·{board} 没有任何快照")
            continue
        use_channel = channel if story_length != "short" else ""
        rows = await _board_rows(db, d, platform, board, limit=1500, channel=use_channel)
        boards_meta.append({
            "platform": platform,
            "platform_label": PLATFORM_LABELS.get(platform, platform),
            "board": board,
            "date": d,
            "rows": len(rows),
            "is_yesterday": d == (today - timedelta(days=1)).isoformat(),
            "fallback": fallback or len(rows) < MIN_COMPLETE_ROWS,
        })
        all_rows.extend(rows)
        if d != (today - timedelta(days=1)).isoformat():
            warnings.append(
                f"{PLATFORM_LABELS.get(platform, platform)}·{board} 最近完整快照为 {d}（非昨日），已按实际日期标注"
            )
    if not all_rows:
        return {"available": False, "boards": boards_meta, "warnings": warnings}, []

    # 题材聚类：分类 + 标签
    cat_rows = _top_counts([r["category"] for r in all_rows if r["category"]], limit=8)
    tag_counter: Dict[str, int] = {}
    for r in all_rows:
        for t in (r.get("tags_list") or parse_tags(r.get("tags"))):
            if t:
                tag_counter[t] = tag_counter.get(t, 0) + 1
    top_tags = sorted(tag_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:10]

    matched = [r for r in all_rows if _match_category(r, terms)]
    # 上升最快：优先 rank_delta（正数=上升），否则用 yesterday_rank - current_rank 推算
    risers: List[Dict[str, Any]] = []
    for r in all_rows:
        delta = r.get("rank_delta")
        if delta is None and r.get("yesterday_rank") and r.get("rank"):
            delta = r["yesterday_rank"] - r["rank"]
        if delta is not None and delta > 0:
            risers.append({**r, "_delta": delta})
    risers.sort(key=lambda r: (-int(r["_delta"]), r.get("rank") or 9999))

    chapters = [r["chapter_count"] for r in all_rows if r["chapter_count"] and r["chapter_count"] > 0]
    avg_chapters = round(sum(chapters) / len(chapters), 1) if chapters else None
    ranks_present = [r["rank"] for r in all_rows if r["rank"] and r["rank"] > 0][:5]
    # 头部集中度：同一看板内 rank=1 与 rank=5 的 book_id 集合大小不做热度推算（库里无在读字段），
    # 只给可验证的事实：各看板在榜数 + 分类集中度（top1 分类占比）。
    top_cat_share = round(cat_rows[0][1] / max(1, len(all_rows)), 3) if cat_rows else None

    stats = {
        "available": True,
        "boards": boards_meta,
        "total_rows": len(all_rows),
        "avg_chapters": avg_chapters,
        "top_categories": [{"category": k, "count": v} for k, v in cat_rows],
        "top_tags": [{"tag": k, "count": v} for k, v in top_tags],
        "top1_category_share": top_cat_share,
        "riser_count": len(risers),
        "top_risers": [
            {"title": r["title"], "category": r["category"], "delta": r["_delta"],
             "rank": r["rank"], "synopsis": r["synopsis"][:60]}
            for r in risers[:6]
        ],
        "category_match_count": len(matched),
        "category_matched_titles": [r["title"] for r in matched[:8]],
        "representatives": [
            {
                "title": r["title"], "author": r["author"], "category": r["category"],
                "tags": r["tags"], "rank": r["rank"], "synopsis": r["synopsis"][:80],
                "platform": r["platform"], "board": r["board"], "book_id": r["book_id"],
            }
            for r in matched[:8]
        ] or [
            {
                "title": r["title"], "author": r["author"], "category": r["category"],
                "tags": r["tags"], "rank": r["rank"], "synopsis": r["synopsis"][:80],
                "platform": r["platform"], "board": r["board"], "book_id": r["book_id"],
            }
            for r in all_rows[:8]
        ],
        "warnings": warnings,
        "note": "「昨日首秀」= 平台昨日新书榜在榜作品（非用户作品首秀）；统计仅基于库内快照",
    }
    return stats, all_rows


def _pick_benchmark_books(
    rows: List[Dict[str, Any]], terms: List[str], limit: int = 3,
) -> List[Dict[str, Any]]:
    """从昨日首秀里挑对标书：优先命中定位分类的，其次按排名靠前。"""
    if not rows:
        return []
    seen = set()
    picked: List[Dict[str, Any]] = []
    ranked = sorted(rows, key=lambda r: (-1 if _match_category(r, terms) else 0, r.get("rank") or 9999))
    for r in ranked:
        bid = r.get("book_id") or r.get("title")
        if not bid or bid in seen or not r.get("title"):
            continue
        seen.add(bid)
        picked.append(r)
        if len(picked) >= limit:
            break
    return picked


async def _fetch_benchmark_chapters(
    books: List[Dict[str, Any]], chapter_start: int, chapter_end: int,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """抓对标书正文（按调用方给的章节范围），单章截 500 字，缺失章节显式标注。"""
    warnings: List[str] = []
    if not books:
        return [], warnings
    try:
        from app.api.v1.downloader import get_chapter_content
        from app.api.incubate import _normalize_benchmark_novel_id
    except Exception as exc:  # pragma: no cover - 导入失败时降级
        return [], [f"章节抓取模块不可用：{type(exc).__name__}"]

    start = max(1, int(chapter_start or 1))
    end = max(start, min(30, int(chapter_end or 10)))
    chapter_nos = list(range(start, min(end, start + 15) + 1))
    sem = asyncio.Semaphore(6)

    async def _one(novel_id: str, ch: int) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                res = await asyncio.wait_for(get_chapter_content(novel_id, ch), timeout=12.0)
            except Exception:
                return None
            if not isinstance(res, dict):
                return None
            src = str(res.get("source") or "")
            if src.endswith("_vip_locked"):
                return None
            raw = str(res.get("content") or "").strip()
            if len(raw) < 80:
                return None
            return {"chapter": ch, "title": str(res.get("title") or f"第{ch}章"), "text": raw[:500]}

    async def _book(b: Dict[str, Any]) -> Dict[str, Any]:
        novel_id, platform = _normalize_benchmark_novel_id(b.get("book_id") or "", b.get("platform") or "fanqie")
        results = await asyncio.gather(*[_one(novel_id, ch) for ch in chapter_nos])
        valid = [x for x in results if x]
        missing = [ch for ch, x in zip(chapter_nos, results) if not x]
        return {
            "title": b.get("title") or "",
            "author": b.get("author") or "",
            "platform": b.get("platform") or platform,
            "book_id": b.get("book_id") or "",
            "category": b.get("category") or "",
            "tags": b.get("tags") or "",
            "synopsis": (b.get("synopsis") or "")[:120],
            "range": [start, end],
            "chapters": valid,
            "fetched": len(valid),
            "missing": missing,
        }

    try:
        out = await asyncio.wait_for(asyncio.gather(*[_book(b) for b in books]), timeout=45.0)
    except asyncio.TimeoutError:
        out = []
        warnings.append(f"对标书第 {start}-{end} 章正文抓取超时（>45s），本次仅使用书名/简介/标签")
    for item in out:
        if item["fetched"] == 0:
            warnings.append(f"《{item['title']}》第 {start}-{end} 章正文未抓取到（可能需付费/源站限制），仅书名+简介可用")
        elif item["missing"]:
            warnings.append(f"《{item['title']}》缺失章节：{item['missing']}")
    return out, warnings


def _build_market_reference(
    stats: Dict[str, Any], boards_rows_by_meta: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """数据侧兜底的市场分析参考（题材、脑洞、点子方向），标注为统计推断而非平台结论。"""
    themes = [f"{x['category']}（{x['count']} 本）" for x in stats.get("top_categories", [])[:6]]
    tags = [x["tag"] for x in stats.get("top_tags", [])[:8]]
    risers = stats.get("top_risers", [])[:4]
    brainholes = []
    if tags:
        brainholes.append(
            "高频标签：" + "、".join(f"「{t}」" for t in tags[:6])
            + "（昨日首秀高频，可检查各自绑定的核心情绪与金手指形态）"
        )
    if risers:
        brainholes.append("昨日上升最快：" + "、".join(f"《{r['title']}》({r['category']})" for r in risers[:3]))
    directions = []
    if themes and tags:
        directions.append(f"把「{tags[0]}」的高频机制嫁接到定位分类「{themes[0]}」的读者预期里")
    if len(themes) >= 2:
        directions.append(f"「{themes[0]}」×「{themes[1]}」跨题材转译：保留前者爽点结构，换成后者的舞台与冲突筹码")
    directions.append("优先做「昨日上升最快书籍」的同向差异轴（换金手指容器 / 换主角身份），不做同类换皮")
    return {
        "themes": themes,
        "brainholes": brainholes,
        "idea_directions": directions,
        "note": "以上为数据侧统计建议（非模型结论），供作者自行判断",
    }


def _render_markdown(pack: Dict[str, Any]) -> str:
    meta = pack["meta"]
    stats = meta.get("yesterday_debut") or {}
    lines: List[str] = []
    lines.append("【市场认知数据包（数据侧统计，禁止编造数据外内容）】")
    if meta["story_length"] == "short":
        scope_line = "短篇（只读番茄短故事 + 知乎盐言）"
    elif meta.get("jjwxc_mode") == "light_reference":
        scope_line = "长篇·男频（番茄主站 + 起点/七猫/飞卢完整抓取；晋江仅轻量参考感情线/事件，不作竞品；不读番茄短故事与盐言）"
    else:
        scope_line = "长篇（番茄主站 + 起点/七猫/飞卢/晋江完整抓取；不读番茄短故事与盐言）"
    lines.append(f"篇幅口径：{scope_line}")
    if meta.get("warnings"):
        for w in meta["warnings"]:
            lines.append(f"· 数据提示：{w}")
    lines.append("")
    lines.append("### 一、昨日首秀（= 平台昨日新书榜在榜作品，不是用户作品首秀）")
    for b in stats.get("boards", []):
        flag = "昨日" if b.get("is_yesterday") else "最近完整日"
        lines.append(f"- {b['platform_label']}·{b['board']}：{b['date']} 在榜 {b['rows']} 本（{flag}）")
    if stats.get("available"):
        avg_ch = stats.get("avg_chapters")
        avg_txt = f"{avg_ch} 章" if avg_ch else "暂无数据（快照未含章节数）"
        lines.append(f"- 在榜合计 {stats['total_rows']} 本；有排名上升记录 {stats['riser_count']} 本；平均章节数：{avg_txt}")
        lines.append("- 分类分布：" + "、".join(f"{x['category']} {x['count']}本" for x in stats.get("top_categories", [])[:6]))
        lines.append("- 高频标签：" + "、".join(f"{x['tag']}({x['count']})" for x in stats.get("top_tags", [])[:8]))
        if stats.get("top_risers"):
            lines.append("- 上升最快：" + "；".join(
                f"《{r['title']}》{r['category']} 升{r['delta']}位(第{r['rank']}名)" for r in stats["top_risers"][:5]
            ))
        if stats.get("representatives"):
            lines.append("- 代表作品（书名/分类/标签/简介）：")
            for r in stats["representatives"][:6]:
                lines.append(f"  · 《{r['title']}》（{r['category'] or '分类未知'}，{r.get('tags') or '无标签'}，第{r.get('rank')}名）—— {r.get('synopsis') or '无简介'}")
    lines.append("")
    lines.append("### 二、多日趋势（同看板最近两个完整快照对比）")
    for t in meta.get("trends", []):
        if not t.get("available"):
            lines.append(f"- {t['label']}：快照不足两日，暂无可比趋势")
            continue
        lines.append(
            f"- {t['label']}：{t['previous_date']}→{t['current_date']}，在榜 {t['previous_count']}→{t['current_count']} 本，"
            f"新进榜 {t['new_entry_count']}、上升 {t['riser_count']}、下滑 {t['faller_count']}"
        )
        if t.get("top_new_entries"):
            lines.append("  · 新进榜：" + "、".join(f"《{x['title']}》({x['category']})" for x in t["top_new_entries"][:4]))
        if t.get("top_risers"):
            lines.append("  · 上升：" + "、".join(f"《{x['title']}》(第{x['rank']}名)" for x in t["top_risers"][:4]))
    lines.append("")
    lines.append("### 三、跨平台当前榜单参考")
    for line in meta.get("board_digest_lines", []):
        lines.append(line)
    lines.append("")
    light_ref = meta.get("jjwxc_light_reference")
    if light_ref is not None:
        lines.append("### 三·附、晋江轻量参考（男频专用：只借感情线 / 人物关系 / 情感事件，不作竞品）")
        lines.append(f"- 口径：{light_ref.get('note', JJWXC_LIGHT_NOTE)}")
        lines.append(f"- 可借鉴：{light_ref.get('purpose', '')}")
        flt = light_ref.get("filter")
        if flt:
            if flt.get("applied"):
                lines.append(
                    f"- 筛选：{flt.get('rule')}（扫描 {flt.get('scanned')} 本、保留 {flt.get('kept')} 本；"
                    f"剔除早于截止日 {flt.get('dropped_old')} 本、发表时间未知 {flt.get('dropped_unknown')} 本）"
                )
            else:
                lines.append("- 筛选：近两年过滤未生效（发表时间未取到），本次按榜单头部取样，发表时间未知")
        rows = light_ref.get("rows") or []
        if not rows:
            lines.append("- 暂无可用样本（不影响其他榜单分析）")
        for r in rows:
            pub = r.get("publish_date") or "发表时间未知"
            lines.append(
                f"- 《{r.get('title')}》（{r.get('category') or '分类未知'} / {r.get('tags') or '无标签'} / "
                f"{r.get('board') or '榜单'} 第{r.get('rank')}名 / 发表 {pub}）—— {r.get('synopsis') or '无简介'}"
            )
        lines.append("")
    lines.append("### 四、对标书正文样本（按作者选定章节范围抓取）")
    if not meta.get("benchmark_chapters"):
        lines.append("- 未抓取到对标书正文（仅可使用书名/简介/标签，禁止声称读过正文）")
    for bk in meta.get("benchmark_chapters", []):
        lines.append(
            f"#### 《{bk['title']}》（{bk.get('category') or '分类未知'}；{bk.get('tags') or '无标签'}；"
            f"抓取第 {bk['range'][0]}-{bk['range'][1]} 章，成功 {bk['fetched']} 章）"
        )
        lines.append(f"- 简介：{bk.get('synopsis') or '无'}")
        for ch in bk.get("chapters", []):
            lines.append(f"- 第{ch['chapter']}章 {ch['title']}（节选）：{ch['text']}")
        if bk.get("missing"):
            lines.append(f"- 缺失章节：{bk['missing']}")
    lines.append("")
    lines.append("### 五、八大维度拆解必须覆盖（每维都要引用上面的真实书名/数据，不许空谈）")
    lines.append("1) 题材风口  2) 书名包装  3) 简介卖点  4) 开篇黄金三章  5) 金手指机制  6) 主角人设  7) 世界观规则  8) 剧情循环与爽点节奏")
    if meta.get("jjwxc_mode") == "light_reference":
        lines.append("（注：男频下晋江轻量参考只用于感情线/情感事件借鉴，不得把晋江书当作男频题材风口、金手指或世界观依据）")
    lines.append("")
    lines.append("### 六、数据侧市场分析参考（题材 / 脑洞 / 点子方向）")
    ref = meta.get("market_reference") or {}
    lines.append("- 题材：" + ("、".join(ref.get("themes", [])) or "无"))
    for x in ref.get("brainholes", []):
        lines.append(f"- 脑洞观察：{x}")
    for x in ref.get("idea_directions", []):
        lines.append(f"- 点子方向：{x}")
    lines.append(f"（{ref.get('note', '')}）")
    return "\n".join(lines)


async def build_market_cognition(
    *,
    story_length: str = "long",
    channel: str = "",
    category: str = "",
    genres: Optional[List[str]] = None,
    tags: Optional[List[str]] = None,
    chapter_start: int = 1,
    chapter_end: int = 10,
    benchmark_books: Optional[List[Dict[str, Any]]] = None,
    include_chapters: bool = True,
    include_trends: bool = True,
) -> Dict[str, Any]:
    """构建市场认知数据包（供 /api/incubate/market-cognition 与 AI 发散共用）。"""
    sl = _norm_story_length(story_length)
    # 无CP定位：榜单展示书/对标书先剔 CP 向并明示（B线污染修复），统计口径不变
    no_cp = is_no_cp_positioning(channel, category, genres or [], tags or [])
    cp_removed_total = 0
    terms = _build_terms(channel, category, genres or [], tags or [])
    start = max(1, int(chapter_start or 1))
    end = max(start, min(30, int(chapter_end or 10)))
    cache_key = json.dumps(
        [sl, channel, category, genres or [], tags or [], start, end,
         benchmark_books or [], include_chapters, include_trends],
        ensure_ascii=False, sort_keys=True,
    )
    now_ts = time.time()
    hit = _cache.get(cache_key)
    if hit and now_ts - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]

    today = datetime.now().date()
    warnings: List[str] = []
    boards: List[Tuple[str, str]] = resolve_boards(sl)
    jjwxc_mode = _jjwxc_capture_mode(sl, channel)
    board_meta: List[Dict[str, Any]] = []
    board_digest_lines: List[str] = []
    trends: List[Dict[str, Any]] = []
    jjwxc_light_rows: List[Dict[str, Any]] = []
    jjwxc_recent_cutoff = today - timedelta(days=JJWXC_RECENT_DAYS)
    jjwxc_light_filter: Optional[Dict[str, Any]] = None
    jjwxc_pub_map: Dict[str, str] = {}
    if jjwxc_mode == "light_reference":
        jjwxc_pub_map, jjwxc_pub_err = await asyncio.to_thread(_load_jjwxc_publish_dates)
        jjwxc_light_filter = {
            "rule": f"近两年在榜新书：发表时间不早于 {jjwxc_recent_cutoff.isoformat()}",
            "cutoff": jjwxc_recent_cutoff.isoformat(),
            "applied": bool(jjwxc_pub_map),
            "scanned": 0, "kept": 0, "dropped_old": 0, "dropped_unknown": 0,
            "per_board": [],
        }
        if not jjwxc_pub_map:
            warnings.append(
                f"晋江近两年过滤未生效（{jjwxc_pub_err or '发表时间不可用'}），暂按榜单头部取样"
            )
        elif jjwxc_pub_err:
            warnings.append(f"晋江发表时间{jjwxc_pub_err}，未命中的书按发表时间未知剔除")

    async with aiosqlite.connect(_crawler_db_path(), timeout=15.0) as db:
        db.row_factory = aiosqlite.Row
        # 各看板：最近完整日 + 取 TOP 行做摘要
        for platform, board in boards:
            dates = await _board_dates(db, platform, board)
            d, c, fallback = _pick_complete_date(dates, today)
            label = f"{PLATFORM_LABELS.get(platform, platform)}·{board}"
            if not d:
                warnings.append(f"{label} 没有任何快照，已跳过")
                continue
            is_light = platform == JJWXC_LIGHT_PLATFORM and jjwxc_mode == "light_reference"
            if is_light:
                # 男频下的晋江：不按男频过滤（晋江 channel=female）；全榜扫描后只保留近两年发表的书，再取头部少量样本
                scanned = await _board_rows(db, d, platform, board, limit=200, channel="")
                kept: List[Dict[str, Any]] = []
                st: Dict[str, Any] = {
                    "board": board, "scanned": len(scanned),
                    "kept": 0, "dropped_old": 0, "dropped_unknown": 0,
                }
                if jjwxc_pub_map:
                    for r in scanned:
                        pub_s = str(jjwxc_pub_map.get(r.get("book_id") or "") or "")
                        pub_d: Optional[date] = None
                        if pub_s:
                            try:
                                pub_d = date.fromisoformat(pub_s[:10])
                            except ValueError:
                                pub_d = None
                        if pub_d is None:
                            st["dropped_unknown"] += 1
                            continue
                        if pub_d < jjwxc_recent_cutoff:
                            st["dropped_old"] += 1
                            continue
                        item = dict(r)
                        item["publish_date"] = pub_d.isoformat()
                        kept.append(item)
                    kept = kept[:JJWXC_LIGHT_LIMIT_PER_BOARD]
                else:
                    kept = scanned[:JJWXC_LIGHT_LIMIT_PER_BOARD]
                st["kept"] = len(kept)
                if jjwxc_light_filter is not None:
                    for _k in ("scanned", "kept", "dropped_old", "dropped_unknown"):
                        jjwxc_light_filter[_k] += st[_k]
                    jjwxc_light_filter["per_board"].append(st)
                board_meta.append({
                    "platform": platform, "board": board, "date": d, "rows": len(kept),
                    "fallback": fallback, "channel": "female", "mode": "light_reference",
                    "scanned": len(scanned), "recent_filter": st,
                })
                if not kept:
                    if jjwxc_pub_map:
                        warnings.append(f"{label} 近两年在榜新书为 0（扫描 {len(scanned)} 本）")
                    else:
                        warnings.append(f"{label} 无可用样本（晋江轻量参考为空）")
                for r in kept:
                    item = dict(r)
                    item["board_label"] = label
                    jjwxc_light_rows.append(item)
                # 轻量参考不进竞品榜单摘要、不看趋势
                continue
            use_channel = channel if sl != "short" else ""
            rows = await _board_rows(db, d, platform, board, limit=1500, channel=use_channel)
            board_meta.append({"platform": platform, "board": board, "date": d, "rows": len(rows), "fallback": fallback,
                               "channel": use_channel,
                               "mode": "full" if platform == JJWXC_LIGHT_PLATFORM else ""})
            matched = [r for r in rows if _match_category(r, terms)]
            _pick_pool = matched or rows
            if no_cp:
                _pick_pool, _cp_removed = filter_cp_evidence(_pick_pool)
                cp_removed_total += len(_cp_removed)
            picks = _pick_pool[:5]
            if picks:
                board_digest_lines.append(
                    f"- {label}（{d}，在榜 {len(rows)} 本，展示{'匹配定位' if matched else '榜单头部'}前 {len(picks)} 本）："
                    + "；".join(f"《{r['title']}》{r['category']}" for r in picks)
                )
            if include_trends and board in ("新书榜", "阅读榜", "短故事", "热度榜", "盐气榜"):
                t = await _benchmark_trend(db, platform, board, dates, today, channel=(channel if sl != "short" else ""))
                t["label"] = label
                trends.append(t)

        debut_stats, debut_rows = await _debut_stats(db, sl, terms, today, channel=channel)
        if no_cp and debut_rows:
            debut_rows, _cp_removed_debut = filter_cp_evidence(debut_rows)
            cp_removed_total += len(_cp_removed_debut)

    # 男频晋江轻量参考：两榜合并去重（按 book_id，无 id 用书名），截断到总上限
    jjwxc_light_reference: Optional[Dict[str, Any]] = None
    if jjwxc_mode == "light_reference":
        dedup: List[Dict[str, Any]] = []
        seen: set = set()
        for r in jjwxc_light_rows:
            key = r.get("book_id") or r.get("title")
            if not key or key in seen:
                continue
            seen.add(key)
            syn = re.sub(r"\s+", " ", str(r.get("synopsis") or "")).strip()
            dedup.append({
                "book_id": r.get("book_id") or "",
                "title": r.get("title") or "",
                "category": r.get("category") or "",
                "tags": r.get("tags") or "",
                "synopsis": syn[:140],
                "rank": r.get("rank"),
                "board": r.get("board_label") or r.get("board") or "",
                "date": r.get("date") or "",
                "publish_date": r.get("publish_date") or "",
            })
        dedup = dedup[:JJWXC_LIGHT_TOTAL_LIMIT]
        jjwxc_light_reference = {
            "mode": "light_reference",
            "rows": dedup,
            "filter": jjwxc_light_filter,
            "purpose": "感情线推进节奏 / 人物关系张力 / 情感事件桥段借鉴",
            "note": JJWXC_LIGHT_NOTE,
        }
        if not dedup:
            warnings.append("晋江轻量参考为空（男频仅作感情线/事件参考，不影响竞品分析）")

    # 对标书正文
    benchmark_meta: List[Dict[str, Any]] = []
    if include_chapters:
        if benchmark_books:
            books = [
                {
                    "book_id": str(b.get("id") or b.get("book_id") or ""),
                    "title": str(b.get("name") or b.get("title") or ""),
                    "platform": str(b.get("platform") or "fanqie"),
                    "category": str(b.get("category") or ""),
                    "tags": str(b.get("tags") or ""),
                    "synopsis": str(b.get("synopsis") or ""),
                }
                for b in benchmark_books
                if (b.get("id") or b.get("book_id") or b.get("title"))
            ][:3]
        else:
            books = _pick_benchmark_books(debut_rows, terms, limit=3)
        benchmark_meta, chap_warns = await _fetch_benchmark_chapters(books, start, end)
        warnings.extend(chap_warns)

    if no_cp:
        warnings.append(
            f"无CP定位：榜单展示书与对标书已剔除 CP 向书目共 {cp_removed_total} 本，"
            "剩余样本只借题材热度与非感情线结构；若样本为空则按无榜单证据处理，禁止编造。"
        )
    ref = _build_market_reference(debut_stats if debut_stats.get("available") else {"top_categories": [], "top_tags": [], "top_risers": []}, {})
    pack: Dict[str, Any] = {
        "story_length": sl,
        "chapter_range": {"start": start, "end": end},
        "meta": {
            "story_length": sl,
            "channel": _norm_channel(channel),
            "jjwxc_mode": jjwxc_mode,
            "boards": board_meta,
            "yesterday_debut": debut_stats,
            "trends": trends,
            "board_digest_lines": board_digest_lines,
            "benchmark_chapters": benchmark_meta,
            "jjwxc_light_reference": jjwxc_light_reference,
            "market_reference": ref,
            "warnings": warnings,
            "cp_filter": {"no_cp": no_cp, "removed": cp_removed_total},
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "data_date": today.isoformat(),
            "note": "数据来自本地 crawler.db 的 daily_ranking_snapshots / ranking_books 与公开章节抓取；无平台官方接口数据时以实际日期标注",
        },
    }
    pack["markdown"] = _render_markdown(pack)
    _cache[cache_key] = (now_ts, pack)
    return pack

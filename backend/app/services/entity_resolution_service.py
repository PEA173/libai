# -*- coding: utf-8 -*-
"""
entity_resolution_service.py
跨平台同 IP 对齐与 30~90 天宏观题材大盘分析服务。

全部指标均基于本地已同步的真实 SQLite 榜单库（crawler.db 中的
`ranking_books` 与 `daily_ranking_snapshots`）实时聚合计算：
- 同书跨端对齐（归一化书名命中 ≥2 个平台）
- 同作者跨端作品对齐（同一作者同时登上 ≥2 个平台）
- 全网热点概念 / 衍生 IP 跨端矩阵（实测跨越 ≥2 个平台的核心题材与衍生词）
- 单站多榜霸榜作品（同时占领 ≥2 个细分榜的头部作品）
- 任意关键词跨平台实时穿透检索
- 30 天 / 90 天宏观题材大盘占比、前期对比趋势、平台分布与代表作
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.core.paths import CRAWLER_DB_PATH
from app.services.pinyin_search import is_latin_query, pinyin_match

logger = logging.getLogger(__name__)

# 轻量进程内缓存（60s TTL），点击弹窗或切换 Tab 时毫秒级响应；用户点「刷新」可传 force=True 穿透
_CACHE_TTL_SEC = 60.0
_ENTITY_CACHE: Dict[Tuple[str, str], Tuple[float, List["CrossPlatformIPEntity"], List[str]]] = {}
_MACRO_CACHE: Dict[str, Tuple[float, List["MacroGenreTrendItem"]]] = {}
_META_CACHE: Optional[Tuple[float, Dict[str, Any]]] = None


# 平台别名归一化与中文展示名
PLATFORM_ALIAS_MAP: Dict[str, str] = {
    "fanqie": "fanqie",
    "qidian": "qidian",
    "jjwxc": "jjwxc",
    "qimao": "qimao",
    "faloo": "faloo",
    "feilu": "faloo",
    "zhihu_yanyan": "zhihu_yanyan",
    "yanyue": "zhihu_yanyan",
    "zhihu": "zhihu_yanyan",
    "hongguo": "hongguo",
    "shortdramas": "hongguo",
}

PLATFORM_META: Dict[str, Dict[str, str]] = {
    "fanqie": {"name": "番茄小说", "short": "番茄"},
    "qidian": {"name": "起点中文网", "short": "起点"},
    "jjwxc": {"name": "晋江文学城", "short": "晋江"},
    "qimao": {"name": "七猫中文网", "short": "七猫"},
    "faloo": {"name": "飞卢小说", "short": "飞卢"},
    "zhihu_yanyan": {"name": "知乎盐言", "short": "盐言"},
    "hongguo": {"name": "红果短剧", "short": "红果"},
}

# 跨平台热点 IP / 高频概念种子（仅保留在真实库中同时覆盖 ≥2 个平台的项）
CONCEPT_IP_SEEDS: List[Tuple[str, str, List[str]]] = [
    ("ip_guimi", "诡秘 / 克苏鲁衍生", ["诡秘", "克苏鲁", "旧日", "诡异"]),
    ("ip_zhanshen", "斩神 / 守夜人衍生", ["斩神", "守夜人", "神明代理"]),
    ("ip_daogui", "道诡 / 民俗怪谈", ["道诡", "坐忘道", "民俗", "规则怪谈"]),
    ("ip_daomu", "盗墓 / 悬疑探险", ["盗墓", "摸金", "古墓", "九门"]),
    ("ip_zhutian", "诸天无限流", ["诸天", "无限流", "主神空间", "轮回"]),
    ("ip_gaowu", "高武与灵气复苏", ["高武", "灵气复苏", "武道", "气血"]),
    ("ip_xiuxian", "长生修仙与苟道", ["修仙", "长生", "苟道", "凡人流", "飞升"]),
    ("ip_niandai", "年代重生与致富", ["年代", "七零", "八零", "六零", "知青"]),
    ("ip_chuanshu", "穿书与快穿逆袭", ["穿书", "快穿", "炮灰", "女配", "反派"]),
    ("ip_daming", "大明 / 三国历史架空", ["大明", "三国", "大唐", "崇祯", "朱元璋"]),
    ("ip_anime", "热门动漫二创（火影/海贼/柯南）", ["火影", "海贼", "木叶", "柯南", "宝可梦", "斗罗"]),
    ("ip_moshi", "末世求生与天灾囤货", ["末世", "丧尸", "天灾", "囤货", "极寒"]),
    ("ip_honghuang", "洪荒神话与封神", ["洪荒", "封神", "西游", "圣人"]),
]

# 8 大宏观题材归类规则（按顺序匹配，互斥归口）
MACRO_GENRE_RULES: List[Tuple[str, List[str]]] = [
    ("悬疑灵异与规则怪谈", ["悬疑", "灵异", "推理", "惊悚", "刑侦", "怪谈", "恐怖", "盗墓", "侦探"]),
    ("科幻末世与游戏竞技", ["科幻", "末世", "游戏", "体育", "电竞", "网游", "机甲", "星际", "未来"]),
    ("衍生同人与快穿诸天", ["衍生", "同人", "快穿", "穿书", "二次元", "轻小说", "动漫", "诸天", "无限"]),
    ("历史架空与年代文", ["历史", "年代", "抗战", "谍战", "军事", "战争", "架空历史"]),
    ("古言宅斗与种田经商", ["古风", "古言", "宫斗", "宅斗", "种田", "古代言情", "民国", "穿越", "经商", "世情"]),
    ("现代言情与豪门甜宠", ["现言", "现代言情", "豪门", "总裁", "婚恋", "甜宠", "星光", "近代现代", "爱情", "纯爱", "言情", "青春", "女尊"]),
    ("玄幻仙侠与高武修仙", ["玄幻", "仙侠", "武侠", "奇幻", "修真", "修仙", "高武", "异世", "东方"]),
    ("都市脑洞与日常逆袭", ["都市", "职场", "娱乐", "神豪", "日常", "脑洞", "系统", "现实", "短篇", "故事"]),
]


class PlatformEntityItem(BaseModel):
    platform: str
    platform_name: str
    platform_short: str = ""
    role: str
    title: str
    author: str
    rank: int
    heat: int = 0
    words: int = 0
    category: str = ""
    rank_type: str = ""
    cover_url: str = ""


class TrendPointItem(BaseModel):
    date: str
    value: int


class CrossPlatformIPEntity(BaseModel):
    canonical_id: str
    canonical_title: str
    author: str
    match_type: str = "exact_book"  # exact_book | same_author | concept_ip | multi_board | search
    match_type_label: str = "同书跨端"
    origin_platform: str
    origin_platform_name: str
    platform_count: int = 1
    total_matched_books: int = 0
    breakout_score: int
    lifecycle_stage: str
    synergy_insight: str
    platforms: List[PlatformEntityItem]
    trend_90d: List[int] = Field(default_factory=list)
    trend_points: List[TrendPointItem] = Field(default_factory=list)


class MacroTopBook(BaseModel):
    title: str
    author: str = ""
    platform: str
    platform_short: str
    rank: int = 0
    category: str = ""


class MacroTrajectoryPoint(BaseModel):
    date: str
    share: float
    count: int


class MacroGenreTrendItem(BaseModel):
    genre: str
    book_count: int = 0
    share_30d: float
    share_90d: float
    active_share: float = 0.0
    delta_pct: float = 0.0
    trend_direction: str  # rising | stable | cooling
    momentum_label: str
    trajectory_points: List[int] = Field(default_factory=list)
    trajectory: List[MacroTrajectoryPoint] = Field(default_factory=list)
    platform_distribution: Dict[str, float] = Field(default_factory=dict)
    platform_distribution_named: List[Dict[str, Any]] = Field(default_factory=list)
    top_books: List[MacroTopBook] = Field(default_factory=list)
    strategic_advice: str = ""


def normalize_platform(raw: Optional[str]) -> str:
    key = (raw or "").strip().lower()
    return PLATFORM_ALIAS_MAP.get(key, key or "unknown")


def platform_name(code: str) -> str:
    norm = normalize_platform(code)
    return PLATFORM_META.get(norm, {}).get("name", norm or "未知平台")


def platform_short(code: str) -> str:
    norm = normalize_platform(code)
    return PLATFORM_META.get(norm, {}).get("short", norm or "其他")


def normalize_title(raw_title: str) -> str:
    """去除书名号、剧集标注、括号副标题与空白，用于精准对齐同书名。"""
    if not raw_title:
        return ""
    t = raw_title.strip()
    t = re.sub(r"[（(][^）)]*(?:剧集|影视|原著|精校|全本|完结|修订)[^）)]*[）)]", "", t)
    t = re.sub(r"[《》【】\[\]()（）·\-—:：\s]+", "", t)
    return t.strip().lower()


def classify_macro_genre(category: str, title: str = "", tags: str = "") -> str:
    """将各平台差异化的分类名归口到 8 大宏观题材。"""
    primary = (category or "").strip()
    if primary:
        for genre_name, keywords in MACRO_GENRE_RULES:
            if any(kw in primary for kw in keywords):
                return genre_name
    fallback = f"{title or ''} {tags or ''}"
    for genre_name, keywords in MACRO_GENRE_RULES:
        if any(kw in fallback for kw in keywords):
            return genre_name
    return "都市脑洞与日常逆袭"


def _open_crawler_db() -> Optional[sqlite3.Connection]:
    if not CRAWLER_DB_PATH.exists():
        return None
    try:
        conn = sqlite3.connect(str(CRAWLER_DB_PATH), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception as exc:
        logger.warning("[EntityResolution] 打开 crawler.db 失败: %s", exc)
        return None


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def get_dataset_meta(force: bool = False) -> Dict[str, Any]:
    """返回本地榜单库的真实统计概况（平台数、书籍数、历史快照天数与起止日期）。"""
    global _META_CACHE
    now_ts = time.monotonic()
    if not force and _META_CACHE and (now_ts - _META_CACHE[0] < _CACHE_TTL_SEC):
        return _META_CACHE[1]

    conn = _open_crawler_db()
    if conn is None:
        return {
            "totalBooks": 0,
            "platformCount": 0,
            "platforms": [],
            "snapshotDays": 0,
            "dateRange": "",
        }
    try:
        total_books = 0
        platform_counts: Dict[str, int] = defaultdict(int)
        if _table_exists(conn, "ranking_books"):
            rows = conn.execute(
                "SELECT platform, COUNT(DISTINCT name) AS cnt FROM ranking_books GROUP BY platform"
            ).fetchall()
            for r in rows:
                p = normalize_platform(r["platform"])
                cnt = int(r["cnt"] or 0)
                if cnt > 0:
                    platform_counts[p] += cnt
                    total_books += cnt

        snapshot_days = 0
        date_range = ""
        if _table_exists(conn, "daily_ranking_snapshots"):
            srow = conn.execute(
                """
                SELECT COUNT(DISTINCT snapshot_date) AS days,
                       MIN(snapshot_date) AS min_d,
                       MAX(snapshot_date) AS max_d
                FROM daily_ranking_snapshots
                """
            ).fetchone()
            if srow:
                snapshot_days = int(srow["days"] or 0)
                if srow["min_d"] and srow["max_d"]:
                    date_range = f"{srow['min_d']} ~ {srow['max_d']}"

        platforms_sorted = sorted(
            [
                {
                    "id": p,
                    "name": platform_name(p),
                    "short": platform_short(p),
                    "count": cnt,
                }
                for p, cnt in platform_counts.items()
            ],
            key=lambda x: x["count"],
            reverse=True,
        )
        res = {
            "totalBooks": total_books,
            "platformCount": len(platform_counts),
            "platforms": platforms_sorted,
            "snapshotDays": snapshot_days,
            "dateRange": date_range,
        }
        _META_CACHE = (now_ts, res)
        return res
    except Exception as exc:
        logger.warning("[EntityResolution] 读取数据集元信息失败: %s", exc)
        return {
            "totalBooks": 0,
            "platformCount": 0,
            "platforms": [],
            "snapshotDays": 0,
            "dateRange": "",
        }
    finally:
        conn.close()


def _load_ranking_books(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    if not _table_exists(conn, "ranking_books"):
        return []
    rows = conn.execute(
        """
        SELECT book_id, rank, name, author, category, words, platform,
               heat, tags, description, cover_url, rank_type, gender, updated_at
        FROM ranking_books
        WHERE name IS NOT NULL AND TRIM(name) != ''
        ORDER BY rank ASC
        """
    ).fetchall()
    # 直读 ranking_books 的旁路：IP 对齐/宏观大盘/跨平台机会三页签同源，
    # 在行→dict 边界统一过共享清洗真源（PUA 解密+形近纠偏）。
    from app.services.pua_mapping import clean_ranking_text as _clean

    result: List[Dict[str, Any]] = []
    for r in rows:
        plat = normalize_platform(r["platform"])
        clean_name = _clean(str(r["name"] or "")).strip()
        result.append(
            {
                "book_id": str(r["book_id"] or ""),
                "rank": int(r["rank"] or 999),
                "name": clean_name,
                "norm_name": normalize_title(clean_name),
                "author": _clean(str(r["author"] or "")).strip(),
                "category": _clean(str(r["category"] or "")).strip(),
                "words": int(r["words"] or 0),
                "platform": plat,
                "heat": int(r["heat"] or 0),
                "tags": _clean(str(r["tags"] or "")),
                "description": _clean(str(r["description"] or "")),
                "cover_url": str(r["cover_url"] or ""),
                "rank_type": str(r["rank_type"] or ""),
                "gender": str(r["gender"] or ""),
                "updated_at": str(r["updated_at"] or ""),
            }
        )
    return result


def _load_snapshot_rows(conn: sqlite3.Connection, days: int = 90) -> List[Tuple[str, str, str, int]]:
    """一次性加载近 N 天快照的精简四元组 (date, platform, title, rank)，避免循环内反复全表 LIKE。"""
    if not _table_exists(conn, "daily_ranking_snapshots"):
        return []
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        rows = conn.execute(
            """
            SELECT snapshot_date, platform, title, current_rank
            FROM daily_ranking_snapshots
            WHERE snapshot_date >= ?
            """,
            (cutoff,),
        ).fetchall()
        return [
            (
                str(r["snapshot_date"] or ""),
                normalize_platform(r["platform"]),
                str(r["title"] or ""),
                int(r["current_rank"] or 50),
            )
            for r in rows
        ]
    except Exception as exc:
        logger.debug("[EntityResolution] 预加载快照失败: %s", exc)
        return []


def _extract_trend_from_rows(
    snap_rows: List[Tuple[str, str, str, int]],
    titles: Optional[List[str]] = None,
    keywords: Optional[List[str]] = None,
) -> List[TrendPointItem]:
    """从内存快照行快速计算日期维度的上榜轨迹（最多 10 个日期点）。"""
    if not snap_rows:
        return []
    title_set = set(titles or [])
    kw_list = [k for k in (keywords or []) if k]

    by_date_hits: Dict[str, set] = defaultdict(set)
    by_date_rank: Dict[str, int] = {}

    for d, plat, title, rank in snap_rows:
        matched = False
        if title_set and title in title_set:
            matched = True
        elif kw_list and any(k in title for k in kw_list):
            matched = True
        if not matched:
            continue
        by_date_hits[d].add((plat, title))
        prev = by_date_rank.get(d)
        if prev is None or rank < prev:
            by_date_rank[d] = rank

    if not by_date_hits:
        return []

    dates = sorted(by_date_hits.keys())
    if len(dates) > 10:
        step = (len(dates) - 1) / 9.0
        sampled = [dates[round(i * step)] for i in range(10)]
    else:
        sampled = dates

    points: List[TrendPointItem] = []
    for d in sampled:
        label = d[5:] if len(d) >= 10 else d
        hits = len(by_date_hits[d])
        best_rank = by_date_rank.get(d, 50)
        score = min(100, max(15, 45 + min(30, hits * 6) + max(0, 25 - best_rank)))
        points.append(TrendPointItem(date=label, value=score))
    return points


def _to_platform_item(book: Dict[str, Any], role: str) -> PlatformEntityItem:
    plat = book["platform"]
    return PlatformEntityItem(
        platform=plat,
        platform_name=platform_name(plat),
        platform_short=platform_short(plat),
        role=role,
        title=book["name"],
        author=book["author"] or "佚名",
        rank=book["rank"] if book["rank"] < 999 else 0,
        heat=book["heat"],
        words=book["words"],
        category=book["category"] or "综合",
        rank_type=book["rank_type"],
        cover_url=book["cover_url"],
    )


def _compute_breakout_score(
    platform_count: int,
    best_rank: int,
    matched_count: int,
    snapshot_pts: int,
) -> int:
    score = 0
    score += min(48, platform_count * 24 if platform_count <= 2 else 48 + (platform_count - 2) * 10)
    score += max(0, 26 - min(26, max(1, best_rank) - 1))
    score += min(16, matched_count * 2)
    score += min(10, snapshot_pts)
    return max(0, min(99, score))  # 不设地板分：证据弱就低分


def _stage_from_score(score: int, platform_count: int) -> str:
    if platform_count >= 3 or score >= 88:
        return "全网多端渗透"
    if platform_count == 2 or score >= 75:
        return "跨端共振期"
    return "单站多榜霸榜"


def _pick_diverse_books(books: List[Dict[str, Any]], max_items: int = 8) -> List[Dict[str, Any]]:
    """按平台轮询挑选最高排位的去重作品，避免单一平台把其他平台挤掉。"""
    by_plat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_key = set()
    for b in sorted(books, key=lambda x: (x["rank"], x["name"])):
        k = (b["platform"], b["norm_name"] or b["name"])
        if k in seen_key:
            continue
        seen_key.add(k)
        by_plat[b["platform"]].append(b)

    # 平台按最佳排名排序
    plat_order = sorted(by_plat.keys(), key=lambda p: by_plat[p][0]["rank"])
    picked: List[Dict[str, Any]] = []
    idx = 0
    while len(picked) < max_items:
        added_any = False
        for p in plat_order:
            if idx < len(by_plat[p]) and len(picked) < max_items:
                picked.append(by_plat[p][idx])
                added_any = True
        if not added_any:
            break
        idx += 1
    return picked


def get_cross_platform_ip_entities(
    search: Optional[str] = None,
    match_type: str = "all",
    force: bool = False,
) -> Tuple[List[CrossPlatformIPEntity], List[str]]:
    """
    从本地真实 `crawler.db` 聚合同 IP / 同作者 / 热点概念跨端联动实体。
    同时返回实时发现的 `hot_keywords` 供前端一键快捷筛选。
    """
    cache_key = ((search or "").strip().lower(), (match_type or "all").strip().lower())
    now_ts = time.monotonic()
    if not force and cache_key in _ENTITY_CACHE:
        cached_ts, cached_ents, cached_hots = _ENTITY_CACHE[cache_key]
        if now_ts - cached_ts < _CACHE_TTL_SEC:
            return cached_ents, cached_hots

    conn = _open_crawler_db()
    if conn is None:
        return [], []

    try:
        all_books = _load_ranking_books(conn)
        if not all_books:
            return [], []
        snap_rows = _load_snapshot_rows(conn, days=90)

        entities: List[CrossPlatformIPEntity] = []
        hot_keywords: List[str] = []

        # === 模式 A：用户输入关键词进行全网跨端穿透搜索 ===
        if search and search.strip():
            kw = search.strip()
            kw_low = kw.lower()
            _latin = is_latin_query(kw)
            matched = [
                b
                for b in all_books
                if kw_low in b["name"].lower()
                or kw_low in b["author"].lower()
                or kw_low in b["category"].lower()
                or kw_low in b["description"].lower()
                or kw_low in b["tags"].lower()
                or (_latin and (pinyin_match(b["name"], kw) or pinyin_match(b["author"], kw)
                                or pinyin_match(b["category"], kw) or pinyin_match(b["tags"], kw)))
            ]
            if not matched:
                return [], []

            # 1) 先把完全同名的聚合出来
            by_norm: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for b in matched:
                if b["norm_name"]:
                    by_norm[b["norm_name"]].append(b)

            used_keys = set()
            for norm, grp in sorted(by_norm.items(), key=lambda kv: (-len({x["platform"] for x in kv[1]}), min(x["rank"] for x in kv[1]))):
                plats = {x["platform"] for x in grp}
                if len(plats) >= 2:
                    picked = _pick_diverse_books(grp, max_items=6)
                    for x in picked:
                        used_keys.add((x["platform"], x["name"]))
                    lead = picked[0]
                    t_pts = _extract_trend_from_rows(snap_rows, titles=[lead["name"]])
                    score = _compute_breakout_score(len(plats), lead["rank"], len(grp), len(t_pts))
                    plat_names = "、".join(platform_short(p) for p in sorted(plats))
                    entities.append(
                        CrossPlatformIPEntity(
                            canonical_id=f"search_book_{norm}",
                            canonical_title=lead["name"],
                            author=lead["author"] or "多位作者",
                            match_type="exact_book",
                            match_type_label="同书跨端",
                            origin_platform=lead["platform"],
                            origin_platform_name=platform_name(lead["platform"]),
                            platform_count=len(plats),
                            total_matched_books=len(grp),
                            breakout_score=score,
                            lifecycle_stage=_stage_from_score(score, len(plats)),
                            synergy_insight=(
                                f"在 {plat_names} 共 {len(plats)} 个平台同步上榜（累计上榜 {len(grp)} 次），"
                                f"最高排位 #{lead['rank']}。"
                            ),
                            platforms=[
                                _to_platform_item(b, "主榜首位" if i == 0 else "跨端同步")
                                for i, b in enumerate(picked)
                            ],
                            trend_90d=[pt.value for pt in t_pts],
                            trend_points=t_pts,
                        )
                    )

            # 2) 再汇总该关键词的全网跨端矩阵
            rest = [b for b in matched if (b["platform"], b["name"]) not in used_keys]
            if rest or not entities:
                pool = rest if rest else matched
                picked = _pick_diverse_books(pool, max_items=8)
                plats = {b["platform"] for b in pool}
                lead = picked[0]
                t_pts = _extract_trend_from_rows(
                    snap_rows, keywords=[kw] if not is_latin_query(kw) else [lead["name"]])
                score = _compute_breakout_score(len(plats), lead["rank"], len(pool), len(t_pts))
                plat_counts = Counter(b["platform"] for b in pool)
                dist_text = "、".join(f"{platform_short(p)} {c}本" for p, c in plat_counts.most_common(4))
                entities.append(
                    CrossPlatformIPEntity(
                        canonical_id=f"search_kw_{kw}",
                        canonical_title=f"「{kw}」全网关联作品矩阵",
                        author=f"覆盖 {len({b['author'] for b in pool if b['author']})} 位作者",
                        match_type="concept_ip",
                        match_type_label="跨端检索",
                        origin_platform=lead["platform"],
                        origin_platform_name=platform_name(lead["platform"]),
                        platform_count=len(plats),
                        total_matched_books=len({(b["platform"], b["name"]) for b in pool}),
                        breakout_score=score,
                        lifecycle_stage=_stage_from_score(score, len(plats)),
                        synergy_insight=f"全网已同步榜单中共有 {len({(b['platform'], b['name']) for b in pool})} 本相关作品，分布：{dist_text}。",
                        platforms=[
                            _to_platform_item(b, b["rank_type"] or "在榜作品")
                            for b in picked
                        ],
                        trend_90d=[pt.value for pt in t_pts],
                        trend_points=t_pts,
                    )
                )
            return entities, hot_keywords

        # === 模式 B：默认全景展示（按 同书跨端 → 同作者跨端 → 热点概念跨端 → 单站多榜霸榜 聚合） ===
        # 1. 同书跨端（不同平台同名）
        by_norm: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for b in all_books:
            if len(b["norm_name"]) >= 2:
                by_norm[b["norm_name"]].append(b)

        exact_book_authors = set()
        for norm, grp in sorted(
            by_norm.items(),
            key=lambda kv: (-len({x["platform"] for x in kv[1]}), min(x["rank"] for x in kv[1])),
        ):
            plats = {x["platform"] for x in grp}
            if len(plats) < 2:
                continue
            picked = _pick_diverse_books(grp, max_items=6)
            lead = picked[0]
            if lead["author"]:
                exact_book_authors.add(lead["author"])
            t_pts = _extract_trend_from_rows(snap_rows, titles=[lead["name"]])
            score = _compute_breakout_score(len(plats), lead["rank"], len(grp), len(t_pts))
            plat_names = "、".join(platform_short(p) for p in sorted(plats))
            hot_keywords.append(lead["name"])
            entities.append(
                CrossPlatformIPEntity(
                    canonical_id=f"exact_{norm}",
                    canonical_title=lead["name"],
                    author=lead["author"] or "佚名",
                    match_type="exact_book",
                    match_type_label="同书跨端",
                    origin_platform=lead["platform"],
                    origin_platform_name=platform_name(lead["platform"]),
                    platform_count=len(plats),
                    total_matched_books=len(grp),
                    breakout_score=score,
                    lifecycle_stage=_stage_from_score(score, len(plats)),
                    synergy_insight=(
                        f"同一部作品同时登上 {plat_names}（{len(plats)} 平台、累计 {len(grp)} 次上榜），"
                        f"最高排位 #{lead['rank']}，具备强跨平台读者通吃能力。"
                    ),
                    platforms=[
                        _to_platform_item(b, "最高排位" if i == 0 else "跨端同步")
                        for i, b in enumerate(picked)
                    ],
                    trend_90d=[pt.value for pt in t_pts],
                    trend_points=t_pts,
                )
            )

        # 2. 同作者跨端（作者在不同平台均有上榜作品）
        by_author: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for b in all_books:
            if b["author"] and len(b["author"]) >= 2 and b["author"] not in ("未知", "佚名"):
                by_author[b["author"]].append(b)

        for author, grp in sorted(
            by_author.items(),
            key=lambda kv: (-len({x["platform"] for x in kv[1]}), min(x["rank"] for x in kv[1])),
        ):
            plats = {x["platform"] for x in grp}
            if len(plats) < 2:
                continue
            uniq_titles = {x["norm_name"] for x in grp}
            if author in exact_book_authors and len(uniq_titles) <= 1:
                continue
            picked = _pick_diverse_books(grp, max_items=6)
            lead = picked[0]
            t_pts = _extract_trend_from_rows(snap_rows, titles=[b["name"] for b in picked[:4]])
            score = _compute_breakout_score(len(plats), lead["rank"], len(uniq_titles), len(t_pts))
            plat_names = "、".join(platform_short(p) for p in sorted(plats))
            if len(hot_keywords) < 8:
                hot_keywords.append(author)
            entities.append(
                CrossPlatformIPEntity(
                    canonical_id=f"author_{author}",
                    canonical_title=f"{author} · 跨平台代表作矩阵",
                    author=author,
                    match_type="same_author",
                    match_type_label="同作者跨端",
                    origin_platform=lead["platform"],
                    origin_platform_name=platform_name(lead["platform"]),
                    platform_count=len(plats),
                    total_matched_books=len(uniq_titles),
                    breakout_score=score,
                    lifecycle_stage=_stage_from_score(score, len(plats)),
                    synergy_insight=(
                        f"作者「{author}」在 {plat_names} 均有作品在榜（共 {len(uniq_titles)} 部不同作品），"
                        f"代表作《{lead['name']}》最高排位 #{lead['rank']}。"
                    ),
                    platforms=[
                        _to_platform_item(b, "代表作" if i == 0 else "同作者在榜")
                        for i, b in enumerate(picked)
                    ],
                    trend_90d=[pt.value for pt in t_pts],
                    trend_points=t_pts,
                )
            )

        # 3. 热点 IP / 核心概念跨平台联动（仅纳入实际跨越 ≥2 个平台的簇）
        concept_candidates: List[Tuple[int, int, CrossPlatformIPEntity, str]] = []
        for cid, label, kws in CONCEPT_IP_SEEDS:
            matched = [
                b
                for b in all_books
                if any(k in b["name"] or k in b["tags"] for k in kws)
            ]
            plats = {b["platform"] for b in matched}
            if len(plats) < 2:
                continue
            uniq_book_cnt = len({(b["platform"], b["norm_name"]) for b in matched})
            picked = _pick_diverse_books(matched, max_items=6)
            lead = picked[0]
            t_pts = _extract_trend_from_rows(snap_rows, keywords=kws[:3])
            score = _compute_breakout_score(len(plats), lead["rank"], min(15, uniq_book_cnt), len(t_pts))
            plat_counts = Counter(
                b["platform"]
                for b in {(x["platform"], x["norm_name"]): x for x in matched}.values()
            )
            dist_text = "、".join(f"{platform_short(p)} {c}本" for p, c in plat_counts.most_common(4))
            entity = CrossPlatformIPEntity(
                canonical_id=cid,
                canonical_title=label,
                author=f"跨 {len(plats)} 平台 · {uniq_book_cnt} 本在榜",
                match_type="concept_ip",
                match_type_label="IP / 概念联动",
                origin_platform=plat_counts.most_common(1)[0][0],
                origin_platform_name=platform_name(plat_counts.most_common(1)[0][0]),
                platform_count=len(plats),
                total_matched_books=uniq_book_cnt,
                breakout_score=score,
                lifecycle_stage=_stage_from_score(score, len(plats)),
                synergy_insight=f"该题材概念已渗透至 {len(plats)} 个平台，共 {uniq_book_cnt} 本在榜作品（{dist_text}），头部排位达 #{lead['rank']}。",
                platforms=[
                    _to_platform_item(b, "头部标杆" if b["rank"] <= 5 else "衍生/跟进")
                    for b in picked
                ],
                trend_90d=[pt.value for pt in t_pts],
                trend_points=t_pts,
            )
            concept_candidates.append((len(plats), uniq_book_cnt, entity, kws[0]))

        concept_candidates.sort(key=lambda x: (-x[0], -x[1]))
        for _, _, ent, seed_kw in concept_candidates[:8]:
            entities.append(ent)
            if len(hot_keywords) < 10 and seed_kw not in hot_keywords:
                hot_keywords.append(seed_kw)

        # 4. 单站多榜霸榜（同一部作品同时占领 ≥2 个榜单）
        by_plat_book: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for b in all_books:
            if b["norm_name"]:
                by_plat_book[(b["platform"], b["norm_name"])].append(b)

        multi_board_candidates = []
        existing_exact_norms = {e.canonical_id.replace("exact_", "") for e in entities if e.match_type == "exact_book"}
        for (plat, norm), grp in by_plat_book.items():
            if norm in existing_exact_norms:
                continue
            distinct_boards = list(dict.fromkeys([g["rank_type"] or g["category"] for g in grp if (g["rank_type"] or g["category"])]))
            if len(distinct_boards) >= 2:
                grp_sorted = sorted(grp, key=lambda x: x["rank"])
                multi_board_candidates.append((len(distinct_boards), grp_sorted[0]["rank"], grp_sorted))

        multi_board_candidates.sort(key=lambda x: (-x[0], x[1]))
        for board_cnt, best_rank, grp_sorted in multi_board_candidates[:5]:
            lead = grp_sorted[0]
            # 去重每个榜单只展示一条
            seen_rt = set()
            board_items: List[PlatformEntityItem] = []
            for b in grp_sorted:
                rt = b["rank_type"] or b["category"] or "主榜"
                if rt in seen_rt:
                    continue
                seen_rt.add(rt)
                board_items.append(_to_platform_item(b, rt))
                if len(board_items) >= 4:
                    break
            t_pts = _extract_trend_from_rows(snap_rows, titles=[lead["name"]])
            score = _compute_breakout_score(1, best_rank, board_cnt * 3, len(t_pts))
            entities.append(
                CrossPlatformIPEntity(
                    canonical_id=f"multiboard_{lead['platform']}_{lead['norm_name']}",
                    canonical_title=lead["name"],
                    author=lead["author"] or "佚名",
                    match_type="multi_board",
                    match_type_label="多榜霸榜",
                    origin_platform=lead["platform"],
                    origin_platform_name=platform_name(lead["platform"]),
                    platform_count=1,
                    total_matched_books=board_cnt,
                    breakout_score=score,
                    lifecycle_stage="单站多榜霸榜",
                    synergy_insight=(
                        f"在 {platform_name(lead['platform'])} 同时登上 {board_cnt} 个榜单，"
                        f"最高排位 #{best_rank}，站内长尾转化与留存强劲。"
                    ),
                    platforms=board_items,
                    trend_90d=[pt.value for pt in t_pts],
                    trend_points=t_pts,
                )
            )

        if match_type and match_type != "all":
            entities = [e for e in entities if e.match_type == match_type]

        hots_out = hot_keywords[:10]
        _ENTITY_CACHE[cache_key] = (now_ts, entities, hots_out)
        return entities, hots_out
    except Exception as exc:
        logger.warning("[EntityResolution] 聚合跨平台 IP 实体失败: %s", exc)
        return [], []
    finally:
        conn.close()


def _build_macro_advice(
    genre: str,
    active_share: float,
    delta_pct: float,
    plat_named: List[Dict[str, Any]],
) -> str:
    if not plat_named:
        return f"「{genre}」当前大盘占比 {active_share:.1f}%，建议先同步更多平台榜单后再比对。"
    top_p = plat_named[0]
    low_plats = [p["short"] for p in plat_named if p["share"] <= 8.0][:2]
    if delta_pct >= 1.2:
        trend_txt = f"近段大盘份额较前期上升 +{delta_pct:.1f}%，处于红利扩容阶段"
    elif delta_pct <= -1.2:
        trend_txt = f"近段大盘份额较前期回落 {delta_pct:.1f}%，竞争趋于存量博弈，需要做微创新破局"
    else:
        trend_txt = f"近段大盘份额保持平稳（{active_share:.1f}%），受众盘稳固"

    opp_txt = (
        f"；目前主力集中在 {top_p['short']}（{top_p['share']:.0f}%），"
        + (f"而在 {'/'.join(low_plats)} 仍属低渗透区，可考虑跨站差异化切入。" if low_plats else "，全网多端竞争充分，建议强化开篇钩子与人设辨识度。")
    )
    return trend_txt + opp_txt


def get_macro_genre_trends(period: str = "90d", force: bool = False) -> List[MacroGenreTrendItem]:
    """
    基于 `ranking_books` 与 `daily_ranking_snapshots` 真实数据计算 7 天 / 30 天 / 90 天宏观题材大盘走势。
    """
    norm_period = period if period in ("7d", "30d", "90d") else "90d"
    now_ts = time.monotonic()
    if not force and norm_period in _MACRO_CACHE:
        cached_ts, cached_items = _MACRO_CACHE[norm_period]
        if now_ts - cached_ts < _CACHE_TTL_SEC:
            return cached_items

    conn = _open_crawler_db()
    if conn is None:
        return []

    days = 7 if norm_period == "7d" else (30 if norm_period == "30d" else 90)
    cutoff_7 = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    cutoff_30 = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    cutoff_90 = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
    active_cutoff = cutoff_7 if days == 7 else (cutoff_30 if days == 30 else cutoff_90)

    try:
        all_books = _load_ranking_books(conn)

        # 1) 统计当前 ranking_books 各宏观题材的书目、平台分布与代表作
        genre_books: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        genre_plat_counts: Dict[str, Counter] = defaultdict(Counter)
        seen_book = set()
        for b in all_books:
            bk = (b["platform"], b["norm_name"] or b["name"])
            if bk in seen_book:
                continue
            seen_book.add(bk)
            g = classify_macro_genre(b["category"], b["name"], b["tags"])
            genre_books[g].append(b)
            genre_plat_counts[g][b["platform"]] += 1

        total_current_books = sum(len(v) for v in genre_books.values())

        # 2) 从 daily_ranking_snapshots 统计 7d / 30d / 90d 及每日占比轨迹
        daily_genre_counts: Dict[str, Counter] = defaultdict(Counter)
        daily_totals: Counter = Counter()
        counts_7: Counter = Counter()
        total_7 = 0
        counts_30: Counter = Counter()
        total_30 = 0
        counts_90: Counter = Counter()
        total_90 = 0

        if _table_exists(conn, "daily_ranking_snapshots"):
            snap_rows = conn.execute(
                """
                SELECT snapshot_date, platform, category_name, title
                FROM daily_ranking_snapshots
                WHERE snapshot_date >= ?
                """,
                (cutoff_90,),
            ).fetchall()
            for r in snap_rows:
                d = str(r["snapshot_date"] or "")
                g = classify_macro_genre(str(r["category_name"] or ""), str(r["title"] or ""))
                counts_90[g] += 1
                total_90 += 1
                if d >= cutoff_30:
                    counts_30[g] += 1
                    total_30 += 1
                if d >= cutoff_7:
                    counts_7[g] += 1
                    total_7 += 1
                if d >= active_cutoff:
                    daily_genre_counts[d][g] += 1
                    daily_totals[d] += 1

        all_genres = list(dict.fromkeys([rule[0] for rule in MACRO_GENRE_RULES]))
        raw_dates = sorted(daily_totals.keys())
        # 过滤掉仅同步了极少数样本的不完整日期（例如当日只同步了 1 个榜 20 本），避免拉歪走势斜率
        if len(raw_dates) >= 3:
            counts_sorted = sorted(daily_totals[d] for d in raw_dates)
            median_day = counts_sorted[len(counts_sorted) // 2]
            min_valid = max(30, int(median_day * 0.25))
            filtered = [d for d in raw_dates if daily_totals[d] >= min_valid]
            sorted_dates = filtered if len(filtered) >= 2 else raw_dates
        else:
            sorted_dates = raw_dates
        # 抽样最多 12 个日期绘制曲线
        if len(sorted_dates) > 12:
            step = (len(sorted_dates) - 1) / 11.0
            chart_dates = [sorted_dates[round(i * step)] for i in range(12)]
        else:
            chart_dates = sorted_dates

        mid_idx = max(1, len(sorted_dates) // 2)
        early_dates = sorted_dates[:mid_idx]
        late_dates = sorted_dates[mid_idx:] if len(sorted_dates) > 1 else sorted_dates

        items: List[MacroGenreTrendItem] = []
        for g in all_genres:
            books = genre_books.get(g, [])
            if not books and counts_90.get(g, 0) == 0:
                continue

            cur_share = round((len(books) / total_current_books * 100.0), 1) if total_current_books > 0 else 0.0
            share_7 = round((counts_7[g] / total_7 * 100.0), 1) if total_7 > 0 else cur_share
            share_30 = round((counts_30[g] / total_30 * 100.0), 1) if total_30 > 0 else cur_share
            share_90 = round((counts_90[g] / total_90 * 100.0), 1) if total_90 > 0 else cur_share
            active_share = share_7 if days == 7 else (share_30 if days == 30 else share_90)

            # 前半段 vs 后半段份额变化
            early_total = sum(daily_totals[d] for d in early_dates)
            late_total = sum(daily_totals[d] for d in late_dates)
            if early_total > 0 and late_total > 0 and len(sorted_dates) >= 2:
                early_share = sum(daily_genre_counts[d][g] for d in early_dates) / early_total * 100.0
                late_share = sum(daily_genre_counts[d][g] for d in late_dates) / late_total * 100.0
                delta_pct = round(late_share - early_share, 1)
            else:
                delta_pct = round(share_7 - share_90, 1)

            if delta_pct >= 1.2:
                direction = "rising"
                momentum = "红利上升"
            elif delta_pct <= -1.2:
                direction = "cooling"
                momentum = "高位回落" if active_share >= 15 else "热度降温"
            else:
                direction = "stable"
                momentum = "主力稳健" if active_share >= 15 else "细分蓝海"

            trajectory: List[MacroTrajectoryPoint] = []
            for d in chart_dates:
                dt = daily_totals[d]
                cnt = daily_genre_counts[d][g]
                sh = round((cnt / dt * 100.0), 1) if dt > 0 else 0.0
                trajectory.append(
                    MacroTrajectoryPoint(
                        date=d[5:] if len(d) >= 10 else d,
                        share=sh,
                        count=cnt,
                    )
                )

            # 平台分布（按当前去重书目占比）
            p_counts = genre_plat_counts.get(g, Counter())
            p_total = sum(p_counts.values())
            plat_dist: Dict[str, float] = {}
            plat_named: List[Dict[str, Any]] = []
            for p_code, p_cnt in p_counts.most_common():
                pct = round((p_cnt / p_total * 100.0), 1) if p_total > 0 else 0.0
                plat_dist[p_code] = pct
                plat_named.append(
                    {
                        "platform": p_code,
                        "name": platform_name(p_code),
                        "short": platform_short(p_code),
                        "share": pct,
                        "count": p_cnt,
                    }
                )

            # 代表作（跨平台优先，最多 3 本）
            picked_top = _pick_diverse_books(books, max_items=3)
            top_books = [
                MacroTopBook(
                    title=b["name"],
                    author=b["author"],
                    platform=b["platform"],
                    platform_short=platform_short(b["platform"]),
                    rank=b["rank"] if b["rank"] < 999 else 0,
                    category=b["category"],
                )
                for b in picked_top
            ]

            advice = _build_macro_advice(g, active_share, delta_pct, plat_named)
            items.append(
                MacroGenreTrendItem(
                    genre=g,
                    book_count=len(books),
                    share_30d=share_30,
                    share_90d=share_90,
                    active_share=active_share,
                    delta_pct=delta_pct,
                    trend_direction=direction,
                    momentum_label=momentum,
                    trajectory_points=[int(round(pt.share)) for pt in trajectory],
                    trajectory=trajectory,
                    platform_distribution=plat_dist,
                    platform_distribution_named=plat_named,
                    top_books=top_books,
                    strategic_advice=advice,
                )
            )

        items.sort(key=lambda x: (-x.active_share, -x.book_count))
        _MACRO_CACHE[norm_period] = (now_ts, items)
        return items
    except Exception as exc:
        logger.warning("[EntityResolution] 聚合宏观题材大盘失败: %s", exc)
        return []
    finally:
        conn.close()


def serialize_entity_camel(e: CrossPlatformIPEntity) -> Dict[str, Any]:
    """转为前端直接消费的 camelCase 字典，避免任何字段名不匹配。"""
    return {
        "canonicalId": e.canonical_id,
        "canonicalTitle": e.canonical_title,
        "author": e.author,
        "matchType": e.match_type,
        "matchTypeLabel": e.match_type_label,
        "originPlatform": e.origin_platform,
        "originPlatformName": e.origin_platform_name,
        "platformCount": e.platform_count,
        "totalMatchedBooks": e.total_matched_books,
        "breakoutScore": e.breakout_score,
        "lifecycleStage": e.lifecycle_stage,
        "synergyInsight": e.synergy_insight,
        "platforms": [
            {
                "platform": p.platform,
                "platformName": p.platform_name,
                "platformShort": p.platform_short,
                "role": p.role,
                "title": p.title,
                "author": p.author,
                "rank": p.rank,
                "heat": p.heat,
                "words": p.words,
                "category": p.category,
                "rankType": p.rank_type,
                "coverUrl": p.cover_url,
            }
            for p in e.platforms
        ],
        "trend90d": e.trend_90d,
        "trendPoints": [{"date": pt.date, "value": pt.value} for pt in e.trend_points],
    }


def serialize_macro_camel(t: MacroGenreTrendItem) -> Dict[str, Any]:
    """转为前端直接消费的 camelCase 字典。"""
    return {
        "genre": t.genre,
        "bookCount": t.book_count,
        "share30d": t.share_30d,
        "share90d": t.share_90d,
        "activeShare": t.active_share,
        "deltaPct": t.delta_pct,
        "trendDirection": t.trend_direction,
        "momentumLabel": t.momentum_label,
        "trajectoryPoints": t.trajectory_points,
        "trajectory": [{"date": pt.date, "share": pt.share, "count": pt.count} for pt in t.trajectory],
        "platformDistribution": t.platform_distribution,
        "platformDistributionNamed": t.platform_distribution_named,
        "topBooks": [
            {
                "title": b.title,
                "author": b.author,
                "platform": b.platform,
                "platformShort": b.platform_short,
                "rank": b.rank,
                "category": b.category,
            }
            for b in t.top_books
        ],
        "strategicAdvice": t.strategic_advice,
    }


_MIGRATION_STOP_TERMS = {
    "小说", "作品", "男频", "女频", "男生", "女生", "连载", "完结", "完本", "已完结",
    "免费", "热门", "推荐", "精品", "原创", "全部分类", "未分类", "全部", "盐言故事",
    "综合", "其他", "长篇", "短篇", "VIP", "签约", "热榜", "新书",
    # 过滤各平台命名口径不一的粗粒度一级大类，聚焦真正可迁移的细分热梗与卖点
    "言情", "纯爱", "衍生", "近代现代", "架空历史", "古代言情", "现代言情",
    "玄幻", "奇幻", "武侠", "仙侠", "都市", "历史", "军事", "游戏", "体育", "科幻", "悬疑", "轻小说",
}

_MIGRATION_HOT_TROPES = (
    "规则怪谈", "诡异复苏", "无限流", "死亡游戏", "读心术", "末世囤货", "天灾末世",
    "替身", "追妻火葬场", "真假千金", "重生复仇", "系统", "模拟器", "苟道",
    "凡人流", "无敌流", "反派", "幕后流", "国运", "直播", "克苏鲁", "民俗",
    "多子多福", "御兽", "灵气复苏", "废土", "年代", "权谋", "病娇", "种田",
    "快穿", "大女主", "宗门", "长生", "神豪", "奶爸", "盗墓", "职场", "娱乐圈",
    "玄学", "算命", "赶海", "修仙", "高武", "机甲", "星际", "宫斗", "宅斗",
    "马甲", "团宠", "先婚后爱", "破镜重圆", "双强", "迪化", "第四天灾", "领主",
    "诸天", "聊天群", "词条", "面板", "吞噬", "合成", "抽卡", "副本", "求生",
)

_PAIR_ADAPTATION_TIPS: Dict[Tuple[str, str], str] = {
    ("zhihu_yanyan", "fanqie"): "盐言强在短篇高浓度情绪反转：迁移到番茄需将核心冲突拆成多阶段爽点循环，前 3 章必须给出明确长线金手指或成长目标，拉长留存。",
    ("zhihu_yanyan", "qimao"): "盐言强在情绪拉扯与人设反差：迁移到七猫可强化家庭/职场/感情线冲突节奏，降低前文铺垫，突出直给打脸与身份揭晓。",
    ("qidian", "fanqie"): "起点重世界观与慢热推演：迁移到番茄需把核心设定与金手指前移到第 1~3 章，减少专有名词堆砌，强化每 3~5 章一次的即时正反馈。",
    ("qidian", "qimao"): "起点硬核设定迁移到七猫时，建议弱化复杂数值体系，突出主角人设魅力、清晰升级线与强情绪爽点。",
    ("faloo", "fanqie"): "飞卢擅长高概念脑洞与开局炸裂：迁移到番茄需在保住高钩子开局的同时，补足配角立体度与中后期主线承接，防 30 万字后疲软。",
    ("faloo", "qimao"): "飞卢快节奏爽文迁移到七猫，适合放缓前期数值膨胀速度，增加日常互动与情绪铺垫以提升长线阅读粘性。",
    ("jjwxc", "fanqie"): "晋江强在人设张力与独特脑洞：迁移到番茄女频可保留新颖设定，前 5 章加快矛盾爆发与爽感兑现，书名更直给卖点。",
    ("jjwxc", "qimao"): "晋江细腻情感线迁移到七猫女频，可强化强情节钩子与反转密度，降低慢热门槛。",
    ("fanqie", "qidian"): "番茄高钩子脑洞迁移到起点，需补足世界观底层自洽性、战力体系严谨度与人物智商博弈，避免套路化快餐感。",
    ("fanqie", "qimao"): "番茄与七猫同属免费长篇生态：重点差异化在于人设温度与中段剧情留存，可避开番茄最卷的头部同质写法。",
}


def _extract_book_trope_terms(book: Dict[str, Any]) -> List[str]:
    terms: List[str] = []
    seen = set()

    def _add(term: str) -> None:
        t = term.strip().strip("[](){}'\" ")
        if not t or len(t) < 2 or len(t) > 10 or t in _MIGRATION_STOP_TERMS or t in seen:
            return
        if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", t):
            return
        seen.add(t)
        terms.append(t)

    # 1. 解析 tags 字段
    raw_tags = str(book.get("tags") or "").strip()
    if raw_tags and raw_tags != "[]":
        parsed: List[str] = []
        json_ok = False
        if raw_tags.startswith("["):
            try:
                arr = json.loads(raw_tags)
                if isinstance(arr, list):
                    json_ok = True
                    parsed = [str(x).strip() for x in arr if str(x).strip()]
            except Exception:
                parsed = []
        if not json_ok and not parsed:
            parsed = [x.strip() for x in re.split(r"[,，/|、\-]+", raw_tags) if x.strip()]
        for tg in parsed[:6]:
            _add(tg)

    # 2. 解析 category 细分段
    cat = str(book.get("category") or "").strip()
    if cat:
        for seg in re.split(r"[-/·\s]+", cat):
            _add(seg)

    # 3. 书名 + 简介命中网文核心热梗词典
    blob = f"{book.get('name') or ''} {str(book.get('description') or '')[:160]}"
    for trope in _MIGRATION_HOT_TROPES:
        if trope in blob:
            _add(trope)

    return terms


def _score_short_drama_adaptation(
    trope: str,
    source_platform: str,
    target_platform: str,
    source_books: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """0-token 微短剧改编潜力评估（基于题材可视性、强情绪冲突、拍摄/特效成本与源平台节奏）。"""
    text = f"{trope} " + " ".join(
        f"{b.get('name', '')} {b.get('category', '')}" for b in source_books[:5]
    )
    score = 66
    # 高情绪/强反转/现代实景低成本题材：天然 S 级短剧胚子
    low_cost_high_drama = (
        "闪婚", "离婚", "退婚", "替嫁", "追妻", "火葬场", "真假千金", "萌宝", "团宠",
        "战神", "神医", "鉴宝", "赘婿", "首富", "豪门", "总裁", "马甲", "年代",
        "重生", "复仇", "打脸", "逆袭", "白月光", "替身", "读心", "弹幕", "娱乐圈",
        "职场", "婆媳", "出轨", "虐恋", "现言", "都市日常", "都市种田",
    )
    mid_cost_costume = (
        "宅斗", "宫斗", "古言", "权谋", "科举", "抄家", "流放", "侯府", "王爷",
        "太子", "皇叔", "和离", "世子", "种田", "历史", "大唐", "大明", "三国",
    )
    high_vfx_genre = (
        "玄幻", "仙侠", "修真", "修仙", "末世", "科幻", "星际", "机甲", "克苏鲁",
        "高武", "灵气复苏", "异能", "规则怪谈", "无限流", "诡异", "游戏", "西幻", "奥特曼",
    )

    is_low = any(k in text for k in low_cost_high_drama)
    is_mid = any(k in text for k in mid_cost_costume)
    is_high_vfx = any(k in text for k in high_vfx_genre)

    # 红果短剧受众年龄结构匹配度（中年+银发主力盘 vs 青年强反差盘）
    silver_middle_keywords = (
        "年代", "婆媳", "萌宝", "神医", "战神", "鉴宝", "赘婿", "首富", "豪门", "离婚",
        "闪婚", "替嫁", "真假千金", "宅斗", "宫斗", "古言", "种田", "抄家", "流放", "虐恋", "现言",
    )
    youth_keywords = (
        "病娇", "穿书", "反派", "系统", "脑洞", "弹幕", "读心", "无限流", "规则怪谈",
        "末世", "高武", "诡异", "动漫", "二次元", "游戏", "娱乐圈", "重生",
    )
    if any(k in text for k in silver_middle_keywords):
        audience_fit = "中老年/银发主力盘"
    elif any(k in text for k in youth_keywords):
        audience_fit = "青年强反差盘"
    else:
        audience_fit = "全龄下沉测试盘"

    if is_low:
        score += 18
        cost_level = "真人剧 · 低成本实景"
        selection_reason = f"契合红果「{audience_fit}」流量池，情绪冲突外化强、现代实景易控成本，进精品 IP 池后真人短剧承制方挑选意愿极高。"
        roi_risk = "收益分化点：同类套路在红果同 IP/同题材撞车激烈，若开篇反转不够新或中后段注水，极易出现买量 CTR 下滑、完播率腰斩导致分账/ROI 扑街。"
        drama_tip = "一书两吃要点：前 3 集把「身份错位/当众打脸/极限反转」前置到前 30 秒，核心人物控在 6 人内，第 15 集后切入新矛盾保后段完播。"
    elif is_mid:
        score += 14
        cost_level = "真人剧 / AI漫剧双适配"
        selection_reason = f"契合红果「{audience_fit}」高粘性受众，古装/历史强人设对立与阶层压迫感既适合真人口碑剧，也适合 AI 漫剧快速起量。"
        roi_risk = "收益分化点：若走真人剧服化道成本偏高，若节奏偏慢或前 5 集留存不足易拉长回本周期；权谋说教过多也会导致完播下滑。"
        drama_tip = "一书两吃要点：单集围绕「立威/反杀/揭秘」做明确情绪闭环；大场面权谋/历史题材可直接规划 AI 漫剧多季连载结构。"
    elif is_high_vfx:
        score += 14
        cost_level = "AI漫剧 / AI剧主力赛道"
        selection_reason = f"面向「{audience_fit}」，高概念玄幻/修真/脑洞/末世在 AI 漫剧与 AI 剧赛道已彻底解决特效成本问题，红果热播榜与预约榜头部表现极强。"
        roi_risk = "收益分化点：不再卡在特效成本，核心扑街风险在于「设定堆砌过多、前 3 集没进入核心爽点循环」或中后段战力/剧情注水导致完播崩塌。"
        drama_tip = "一书两吃要点：按 AI 漫剧多季连载节奏写——每集 90 秒落地一次视觉爽点/升级反转，减少纯心理独白，让金手指与战斗画面高度具象化。"
    else:
        cost_level = "真人剧 / AI漫剧轻量化试水"
        selection_reason = f"面向「{audience_fit}」，题材具备一定情绪张力与差异化切口，适合作为承制方避开红海撞车的轻量化试水 IP。"
        roi_risk = "收益分化点：缺少成熟买量模板，若开篇信息量过大或冲突不够直给，首日投流起量难、自然流推荐易断档。"
        drama_tip = "一书两吃要点：提炼 1 条最直给的强冲突主线、精简配角至 4~6 人以内，每集 90 秒内必须落地一次情绪起伏或信息差反转。"

    # 盐言/番茄/七猫本身强情绪快节奏，对微短剧天然加分
    if source_platform in ("zhihu_yanyan", "fanqie", "qimao") or target_platform in ("fanqie", "zhihu_yanyan"):
        score += 6
    if any(k in text for k in ("反转", "系统", "绑定", "重生", "穿书", "规则", "悬疑")):
        score += 5

    if not (is_low or is_mid or is_high_vfx):
        score -= 26  # 无任何适配信号不许停在 66 基线冒充 B 级上限
    score = max(0, min(98, score))
    if score >= 85:
        tier = "S 级短剧爆款胚"
    elif score >= 72:
        tier = "A 级高适配"
    else:
        tier = "B 级需降本改造"

    return {
        "dramaScore": score,
        "dramaTier": tier,
        "dramaCostLevel": cost_level,
        "dramaAudienceFit": audience_fit,
        "dramaSelectionReason": selection_reason,
        "dramaRoiRisk": roi_risk,
        "dramaTip": drama_tip,
    }


def _migration_diag(reason: str, **kw: Any) -> Dict[str, Any]:
    """跨平台机会空因诊断（前端空态按真因说话，不许一律提示同步）。"""
    base: Dict[str, Any] = {
        "reason": reason,
        "sourcePlatform": "",
        "targetPlatform": "",
        "sourceBookCount": 0,
        "targetBookCount": 0,
        "activePlatformCount": 0,
        "platformBookCounts": {},
        "evaluatedTermCount": 0,
        "nearestCandidates": [],
    }
    base.update(kw)
    return base


def get_cross_platform_migration_opportunities(
    source_platform: str = "",
    target_platform: str = "",
    limit: int = 24,
) -> List[Dict[str, Any]]:
    """兼容旧签名：只要机会列表。空因诊断走 *_with_diagnostics。"""
    items, _diag = get_cross_platform_migration_with_diagnostics(
        source_platform=source_platform,
        target_platform=target_platform,
        limit=limit,
    )
    return items


def get_cross_platform_migration_with_diagnostics(
    source_platform: str = "",
    target_platform: str = "",
    limit: int = 24,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """0-token 跨平台热梗/题材迁移机会分析 + 结构化空因。

    找出在来源平台已验证高热、但在目标平台尚属空白或早期萌芽的题材与热梗。
    零结果时 diag.reason 区分：no_database / no_books /
    insufficient_active_platforms / source_not_active / target_not_active /
    same_platform / no_evaluated_terms / below_threshold，并带来源/目标
    样本数、评估词数与最接近门槛的候选——前端据此说人话，真没同步
    才提示同步（2026-12-19 假空态事故：已聚合 7 平台 3004 本却提示
    「请先同步至少 2 个平台」）。
    """
    norm_src = normalize_platform(source_platform) if source_platform.strip() else ""
    norm_tgt = normalize_platform(target_platform) if target_platform.strip() else ""
    conn = _open_crawler_db()
    if conn is None:
        return [], _migration_diag(
            "no_database", sourcePlatform=norm_src, targetPlatform=norm_tgt)
    try:
        rows = _load_ranking_books(conn)
    finally:
        conn.close()

    if not rows:
        return [], _migration_diag(
            "no_books", sourcePlatform=norm_src, targetPlatform=norm_tgt)

    # 按 (platform, norm_name) 去重，避免同一本书在多榜重复计数
    plat_books: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_pb = set()
    for b in rows:
        p = b["platform"]
        key = (p, b["norm_name"] or b["book_id"])
        if key in seen_pb:
            continue
        seen_pb.add(key)
        plat_books[p].append(b)

    active_platforms = [p for p, blist in plat_books.items() if len(blist) >= 5]
    platform_counts = {p: len(blist) for p, blist in plat_books.items()}
    diag_base = {
        "sourcePlatform": norm_src,
        "targetPlatform": norm_tgt,
        "sourceBookCount": platform_counts.get(norm_src, 0) if norm_src else 0,
        "targetBookCount": platform_counts.get(norm_tgt, 0) if norm_tgt else 0,
        "activePlatformCount": len(active_platforms),
        "platformBookCounts": platform_counts,
    }
    if len(active_platforms) < 2:
        return [], _migration_diag("insufficient_active_platforms", **diag_base)
    if norm_src and norm_src not in active_platforms:
        return [], _migration_diag("source_not_active", **diag_base)
    if norm_tgt and norm_tgt not in active_platforms:
        return [], _migration_diag("target_not_active", **diag_base)
    if norm_src and norm_src == norm_tgt:
        return [], _migration_diag("same_platform", **diag_base)

    # 统计每个平台下各热梗/题材命中的去重书籍列表
    plat_term_books: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        p: defaultdict(list) for p in active_platforms
    }
    for p in active_platforms:
        for b in plat_books[p]:
            for term in _extract_book_trope_terms(b):
                plat_term_books[p][term].append(b)

    pairs: List[Tuple[str, str]] = []
    for sp in active_platforms:
        if norm_src and sp != norm_src:
            continue
        for tp in active_platforms:
            if sp == tp:
                continue
            if norm_tgt and tp != norm_tgt:
                continue
            pairs.append((sp, tp))

    opportunities: List[Dict[str, Any]] = []
    evaluated_terms = 0
    nearest: List[Dict[str, Any]] = []
    for sp, tp in pairs:
        src_total = max(1, len(plat_books[sp]))
        tgt_total = max(1, len(plat_books[tp]))
        for term, s_books in plat_term_books[sp].items():
            s_cnt = len(s_books)
            if s_cnt < 2:
                continue
            evaluated_terms += 1
            t_books = plat_term_books[tp].get(term, [])
            t_cnt = len(t_books)
            s_share = round(s_cnt / src_total * 100.0, 1)
            t_share = round(t_cnt / tgt_total * 100.0, 1)

            # 筛选条件：来源平台热、目标平台空白或明显低密度（套利空间）。
            # 2026-12-19 阈值校正（起点→番茄零条根因）：旧「早期萌芽」用
            # 绝对数 t_cnt<=3，目标平台样本越大越不可能满足——番茄在榜
            # 上千本时任何热梗都有 >3 本命中，该档对大样本目标恒为空；
            # 「高势能差」2.5 倍占比差同样过严。现按占比判：萌芽 =
            # 目标占比 <=0.5%（或绝对数 <=3，小样本目标仍适用）且来源
            # 占比 >=1% 且 >=目标 1.8 倍；高势能差 = 来源 >=4 本、
            # 占比 >=1% 且 >=目标 2.0 倍。仍是真门槛，不为凑数编机会。
            emerging_cap = max(3, round(tgt_total * 0.005))
            if t_cnt == 0:
                stage_code = "blue_ocean"
                stage_label = "蓝海空白"
            elif t_cnt <= emerging_cap and s_share >= max(t_share * 1.8, 1.0):
                stage_code = "emerging"
                stage_label = "早期萌芽"
            elif s_share >= t_share * 2.0 and s_cnt >= 4 and s_share >= 1.0:
                stage_code = "high_momentum"
                stage_label = "高势能差"
            else:
                nearest.append({
                    "trope": term,
                    "sourcePlatform": sp,
                    "targetPlatform": tp,
                    "sourceCount": s_cnt,
                    "sourceShare": s_share,
                    "targetCount": t_cnt,
                    "targetShare": t_share,
                    "shareRatio": round(s_share / max(t_share, 0.1), 2),
                })
                continue

            # 计算迁移机会分（0~99）
            gap_bonus = 24 if t_cnt == 0 else (14 if t_cnt <= 3 else 6)
            score = min(99, int(round(48 + min(28, s_share * 2.2 + s_cnt * 1.4) + gap_bonus - min(18, t_share * 2.0))))
            s_sorted = sorted(s_books, key=lambda x: x["rank"])
            t_sorted = sorted(t_books, key=lambda x: x["rank"])
            tip = _PAIR_ADAPTATION_TIPS.get(
                (sp, tp),
                f"该热梗在{platform_name(sp)}已有 {s_cnt} 本在榜验证；迁移至{platform_name(tp)}时建议贴合{platform_name(tp)}开篇节奏与读者阅读偏好做本土化改写。",
            )
            drama_info = _score_short_drama_adaptation(term, sp, tp, s_sorted)
            opportunities.append(
                {
                    "id": f"{sp}_to_{tp}_{term}",
                    "trope": term,
                    "sourcePlatform": sp,
                    "sourcePlatformName": platform_name(sp),
                    "sourcePlatformShort": platform_short(sp),
                    "targetPlatform": tp,
                    "targetPlatformName": platform_name(tp),
                    "targetPlatformShort": platform_short(tp),
                    "sourceCount": s_cnt,
                    "sourceShare": s_share,
                    "targetCount": t_cnt,
                    "targetShare": t_share,
                    "stageCode": stage_code,
                    "stageLabel": stage_label,
                    "opportunityScore": score,
                    "adaptationTip": tip,
                    **drama_info,
                    "sourceBooks": [
                        {
                            "title": b["name"],
                            "author": b["author"],
                            "rank": b["rank"] if b["rank"] < 999 else 0,
                            "category": b["category"],
                        }
                        for b in s_sorted[:3]
                    ],
                    "targetBooks": [
                        {
                            "title": b["name"],
                            "author": b["author"],
                            "rank": b["rank"] if b["rank"] < 999 else 0,
                            "category": b["category"],
                        }
                        for b in t_sorted[:2]
                    ],
                }
            )

    opportunities.sort(key=lambda x: (-x["opportunityScore"], -x["sourceCount"], x["targetCount"]))
    nearest.sort(key=lambda x: (-x["shareRatio"], -x["sourceCount"]))
    if not norm_src and not norm_tgt:
        deduped: List[Dict[str, Any]] = []
        trope_seen: Counter[str] = Counter()
        for op in opportunities:
            if trope_seen[op["trope"]] >= 2:
                continue
            trope_seen[op["trope"]] += 1
            deduped.append(op)
            if len(deduped) >= limit:
                break
        final = deduped
    else:
        final = opportunities[:limit]
    if final:
        reason = "ok"
    elif evaluated_terms == 0:
        reason = "no_evaluated_terms"
    else:
        reason = "below_threshold"
    diag = _migration_diag(
        reason,
        **diag_base,
        evaluatedTermCount=evaluated_terms,
        nearestCandidates=nearest[:5],
    )
    return final, diag


def get_entities_diagnostics(
    search: Optional[str],
    match_type: str,
    entity_count: int,
) -> Dict[str, Any]:
    """IP 对齐页签空因诊断：区分没数据/搜不到/无跨端匹配/被类型筛选滤掉。"""
    meta = get_dataset_meta()
    diag: Dict[str, Any] = {
        "reason": "ok" if entity_count else "no_cross_platform_match",
        "totalBooks": meta.get("totalBooks", 0),
        "platformCount": meta.get("platformCount", 0),
        "search": (search or "").strip(),
        "searchMatchedBooks": 0,
        "matchType": match_type or "all",
    }
    if entity_count:
        return diag
    if not meta.get("totalBooks"):
        diag["reason"] = "no_books"
        return diag
    if search and search.strip():
        kw = search.strip().lower()
        conn = _open_crawler_db()
        matched = 0
        if conn is not None:
            try:
                books = _load_ranking_books(conn)
                _latin = is_latin_query(kw)
                matched = sum(
                    1 for b in books
                    if kw in b["name"].lower() or kw in b["author"].lower()
                    or kw in b["category"].lower()
                    or kw in b["description"].lower() or kw in b["tags"].lower()
                    or (_latin and (pinyin_match(b["name"], kw) or pinyin_match(b["author"], kw)
                                    or pinyin_match(b["category"], kw) or pinyin_match(b["tags"], kw)))
                )
            finally:
                conn.close()
        diag["searchMatchedBooks"] = matched
        diag["reason"] = "search_no_cross_platform" if matched else "search_no_match"
    elif match_type and match_type != "all":
        diag["reason"] = "filtered_by_match_type"
    return diag


def get_macro_diagnostics(trend_count: int) -> Dict[str, Any]:
    """宏观大盘页签空因诊断：区分没数据与有书但无题材聚合。"""
    meta = get_dataset_meta()
    return {
        "reason": "ok" if trend_count else (
            "no_books" if not meta.get("totalBooks") else "no_genre_data"),
        "totalBooks": meta.get("totalBooks", 0),
        "platformCount": meta.get("platformCount", 0),
        "snapshotDays": meta.get("snapshotDays", 0),
    }

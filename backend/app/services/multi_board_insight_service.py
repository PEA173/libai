"""multi_board_insight_service.py — 跨平台多榜 AI 解读工作台服务。

支持同时选择多个不同平台、不同榜单、不同分类进行联合对比解读：
- 四阶段 SSE 事件流：取榜(fetching) → 读榜与统计卡片(boards_ready) → 思考(thinking) → 写报告(writing/done)
- 每条解读记录持久化落盘（遵循 LIZUI_DATA_DIR 数据自包含），支持随时回看与删除。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PLATFORM_NAMES: Dict[str, str] = {
    "fanqie": "番茄",
    "qimao": "七猫",
    "qidian": "起点",
    "faloo": "飞卢",
    "feilu": "飞卢",
    "jjwxc": "晋江",
    "jinjiang": "晋江",
    "zhihu_yanyan": "盐言",
    "yanyan": "盐言",
    "yanyue": "盐言",
    "hongguo": "红果短剧",
    "shortdramas": "红果短剧",
}

_STOP_TAGS = {
    "小说", "作品", "男生", "女生", "男频", "女频", "连载", "连载中", "完本", "已完结",
    "完结", "免费", "热门", "推荐", "精品", "签约", "VIP", "原创", "全部分类", "未分类",
}

_GENRE_COLORS = [
    "#2563eb",  # 蓝
    "#0ea5e9",  # 天蓝
    "#6366f1",  # 靛
    "#10b981",  # 翠绿
    "#f59e0b",  # 琥珀
    "#8b5cf6",  # 紫
]


def _records_dir() -> Path:
    env_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    base = Path(env_dir) if env_dir else (Path(__file__).resolve().parents[2] / "data")
    p = base / "multi_board_insights"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _crawler_db_path() -> Path:
    env_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir) / "crawler.db"
        if cand.exists():
            return cand
    return Path(__file__).resolve().parents[2] / "data" / "crawler.db"


def _norm_platform(p: str) -> str:
    raw = (p or "fanqie").strip().lower()
    if raw in ("feilu",):
        return "faloo"
    if raw in ("jinjiang",):
        return "jjwxc"
    if raw in ("yanyan", "yanyue", "zhihu-yanyan"):
        return "zhihu_yanyan"
    if raw in ("shortdramas", "hongguo_drama"):
        return "hongguo"
    return raw


_SYNTH_MODEL_SUFFIX_RE = re.compile(r"-\d{10,}-[a-z0-9]{2,10}$", re.I)


def _friendly_model_label(raw_model: str) -> str:
    """将内部合成模型 ID（如 nvidia-z-ai/glm-5.3-flash-1795921225039-wokh）洗成友好可读名。"""
    s = str(raw_model or "").strip()
    if not s:
        return "默认模型"
    s = _SYNTH_MODEL_SUFFIX_RE.sub("", s)
    for prefix in ("custom-", "nvidia-", "openai-", "deepseek-", "agnes-", "google-", "anthropic-"):
        if s.lower().startswith(prefix) and len(s) > len(prefix) + 2:
            s = s[len(prefix):]
            break
    if "/" in s:
        s = s.split("/")[-1]
    return s or raw_model


def _parse_heat(raw: Any) -> float:
    """将 heat 字段统一解析为数值（兼容整数、浮点及 '12.3万' 等中文单位字符串）。"""
    if raw is None or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else 0.0
    s = str(raw).strip().replace(",", "")
    if not s:
        return 0.0
    mult = 1.0
    if s.endswith("亿"):
        mult = 1e8
        s = s[:-1]
    elif s.endswith("万") or s.lower().endswith("w"):
        mult = 1e4
        s = s[:-1]
    elif s.lower().endswith("k"):
        mult = 1e3
        s = s[:-1]
    try:
        v = float(s) * mult
        return v if v > 0 else 0.0
    except ValueError:
        return 0.0


def _parse_tags(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                arr = json.loads(s)
                if isinstance(arr, list):
                    return [str(x).strip() for x in arr if str(x).strip()]
            except Exception as exc:
                logger.debug("[MultiBoardInsight] 标签 JSON 解析回退文本拆分: %s", exc)
        return [x.strip() for x in re.split(r"[,，/|、\-]+", s) if x.strip()]
    return []


def _query_db_books(
    platform: str,
    rank_type: str,
    gender: str,
    category: str,
    limit: int = 0,
) -> List[Dict[str, Any]]:
    """从本地 crawler.db 读取该榜书籍；limit <= 0 时读取全量（安全上限 5000），与选榜统计口径保持一致。"""
    db_path = _crawler_db_path()
    if not db_path.exists():
        return []
    norm_p = _norm_platform(platform)
    cat = "" if category in ("", "全部分类", "全部") else category.strip()
    eff_limit = limit if limit > 0 else 5000
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            if norm_p == "fanqie":
                where = ["(platform IN ('fanqie', '') OR platform IS NULL)"]
                params: List[Any] = []
            else:
                where = ["platform IN (?, ?)"]
                params = [norm_p, platform]
            if rank_type:
                rank_candidates = [rank_type]
                if norm_p == "qimao" and not rank_type.startswith("七猫"):
                    rank_candidates.append(f"七猫{rank_type}")
                elif norm_p == "jjwxc" and not rank_type.startswith("晋江"):
                    rank_candidates.append(f"晋江{rank_type}")
                placeholders = ", ".join(["?"] * len(rank_candidates))
                where.append(f"rank_type IN ({placeholders})")
                params.extend(rank_candidates)
            if gender in ("male", "female", "short"):
                where.append("gender = ?")
                params.append(gender)
            if cat:
                if gender == "short":
                    # 短故事的 category 是用户选中的频道标签，sub_category 才是书真实主分类。
                    # 只按频道标签匹配，否则「婚姻家庭」榜会混入其它标签下同主分类的书。
                    where.append("category = ?")
                    params.append(cat)
                else:
                    where.append("(category = ? OR sub_category = ?)")
                    params.extend([cat, cat])
            sql = f"SELECT * FROM ranking_books WHERE {' AND '.join(where)} ORDER BY rank ASC LIMIT ?"
            params.append(eff_limit)
            rows = conn.execute(sql, params).fetchall()
            # 直读 ranking_books 的旁路：统一过共享清洗真源（PUA+形近纠偏）
            from app.services.pua_mapping import clean_ranking_text as _clean

            out: List[Dict[str, Any]] = []
            for r in rows:
                out.append({
                    "book_id": str(r["book_id"] or ""),
                    "name": _clean(str(r["name"] or "")),
                    "author": _clean(str(r["author"] or "")),
                    "rank": int(r["rank"] or (len(out) + 1)),
                    "category": _clean(str(r["category"] or "")),
                    "sub_category": _clean(str(r["sub_category"] or "")),
                    "words": r["words"],
                    "status": _clean(str(r["status"] or "")),
                    "heat": r["heat"],
                    "tags": [_clean(t) for t in _parse_tags(r["tags"])],
                    "description": _clean(str(r["description"] or "")),
                    "cover_url": str(r["cover_url"] or ""),
                })
            return out
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("[MultiBoardInsight] 查库失败 (%s/%s/%s): %s", platform, rank_type, category, exc)
        return []


def get_candidate_board_stats(boards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """批量查询候选榜单在本地库中的书籍数量与最近更新时间戳（毫秒级）。"""
    out: List[Dict[str, Any]] = []
    if not boards:
        return out
    db_path = _crawler_db_path()
    if not db_path.exists():
        return [{"book_count": 0, "updated_at": ""} for _ in boards]
    try:
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
    except Exception:
        return [{"book_count": 0, "updated_at": ""} for _ in boards]
    try:
        for b in boards:
            platform = _norm_platform(b.get("platform") or "fanqie")
            rank_type = str(b.get("rank_type") or "").strip()
            gender = str(b.get("gender") or ("female" if platform in ("jjwxc", "zhihu_yanyan") else "male")).strip()
            cat = str(b.get("category") or "").strip()
            if cat in ("全部分类", "全部"):
                cat = ""
            if platform == "fanqie":
                where = ["(platform IN ('fanqie', '') OR platform IS NULL)"]
                params: List[Any] = []
            else:
                where = ["platform = ?"]
                params = [platform]
            if rank_type:
                rank_candidates = [rank_type]
                if platform == "qimao" and not rank_type.startswith("七猫"):
                    rank_candidates.append(f"七猫{rank_type}")
                elif platform == "jjwxc" and not rank_type.startswith("晋江"):
                    rank_candidates.append(f"晋江{rank_type}")
                placeholders = ", ".join(["?"] * len(rank_candidates))
                where.append(f"rank_type IN ({placeholders})")
                params.extend(rank_candidates)
            if gender in ("male", "female", "short"):
                where.append("gender = ?")
                params.append(gender)
            if cat:
                if gender == "short":
                    # 同 _query_db_books：短故事只按频道标签统计，避免分类串榜虚增本数
                    where.append("category = ?")
                    params.append(cat)
                else:
                    where.append("(category = ? OR sub_category = ?)")
                    params.extend([cat, cat])
            sql = f"SELECT COUNT(*) AS cnt, MAX(updated_at) AS max_ts FROM ranking_books WHERE {' AND '.join(where)}"
            try:
                row = conn.execute(sql, params).fetchone()
                out.append({
                    "book_count": int(row["cnt"] or 0) if row else 0,
                    "updated_at": str(row["max_ts"] or "") if row else "",
                })
            except Exception:
                out.append({"book_count": 0, "updated_at": ""})
        return out
    finally:
        conn.close()


async def _fetch_single_board_books(board: Dict[str, Any], limit: int = 0) -> List[Dict[str, Any]]:
    platform = _norm_platform(board.get("platform") or "fanqie")
    rank_type = str(board.get("rank_type") or "").strip()
    gender = str(board.get("gender") or ("female" if platform in ("jjwxc", "zhihu_yanyan") else "male")).strip()
    category = str(board.get("category") or "").strip()
    if category in ("全部分类", "全部"):
        category = ""

    # 0. 番茄短故事：先实时拉一次 App 短故事频道，再读本地库
    if platform == "fanqie" and (rank_type == "短故事" or gender == "short"):
        from app.services.fanqie_short_story import sync_short_story_channel

        short_category = category or "婚姻家庭"
        sync_failed = False
        try:
            sync_res = await sync_short_story_channel(short_category, limit=100)
            sync_failed = not bool((sync_res or {}).get("success"))
        except Exception as exc:
            sync_failed = True
            logger.warning("[MultiBoardInsight] 番茄短故事实时同步失败 (%s): %s", short_category, exc)
        books = await asyncio.to_thread(
            _query_db_books, platform, "短故事", "short", short_category, limit
        )
        if sync_failed and books:
            # 同步失败仍回退本地最近数据，但打标记让上层在阶段消息里如实提示，不冒充最新
            for b in books:
                b["_sync_failed"] = True
        return books or []

    # 1. 七猫 / 起点 / 飞卢 / 盐言 具体分类直接按分类 URL 拉取真实榜单
    if platform == "qimao" and category:
        try:
            from app.services.ranking_sources import qimao as qm
            raw_books = await asyncio.to_thread(qm.fetch_category_books, category, gender, rank_type)
            if raw_books:
                return raw_books[:limit] if limit > 0 else raw_books
        except Exception as exc:
            logger.warning("[MultiBoardInsight] 七猫分类抓取失败 (%s): %s", category, exc)
    elif platform in ("qidian", "faloo", "zhihu_yanyan") and category:
        try:
            from app.services.ranking_sources.registry import get_source
            src_lists = (get_source(platform) or {}).get("lists", [])
            list_def = next(
                (l for l in src_lists if l.get("list_key") == rank_type or l.get("name") == rank_type),
                None,
            )
            lk = list_def["list_key"] if list_def else rank_type
            if platform == "qidian":
                from app.services.ranking_sources import qidian as ext_mod
                raw_books = await asyncio.to_thread(ext_mod.fetch_list, lk or "yuepiao", gender, category=category)
            elif platform == "faloo":
                from app.services.ranking_sources import faloo as ext_mod
                raw_books = await asyncio.to_thread(ext_mod.fetch_list, lk or "yuepiao", category=category)
            else:
                from app.services.ranking_sources import yanyan as ext_mod
                raw_books = await asyncio.to_thread(ext_mod.fetch_list, lk or "hot", gender, category=category)
            if raw_books:
                return raw_books[:limit] if limit > 0 else raw_books
        except Exception as exc:
            logger.warning("[MultiBoardInsight] %s 分类抓取失败 (%s): %s", platform, category, exc)

    # 2. 优先读本地 crawler.db
    books = await asyncio.to_thread(_query_db_books, platform, rank_type, gender, category, limit)
    if books:
        return books

    # 3. 外部平台空榜时实时同步一次再查
    if platform != "fanqie":
        try:
            from app.services.ranking_sources import sync_source_list
            await sync_source_list(platform, rank_type or "hot", gender)
            books = await asyncio.to_thread(_query_db_books, platform, rank_type, gender, category, limit)
            if books:
                return books
        except Exception as exc:
            logger.warning("[MultiBoardInsight] 外部平台实时同步失败 (%s/%s): %s", platform, rank_type, exc)

    # 4. 兜底放宽 category/rank_type 查一次同平台样本
    if category:
        books = await asyncio.to_thread(_query_db_books, platform, rank_type, gender, "", limit)
    return books


def _build_board_card(
    code: str,
    board: Dict[str, Any],
    books: List[Dict[str, Any]],
) -> Dict[str, Any]:
    platform = _norm_platform(board.get("platform") or "fanqie")
    plat_name = PLATFORM_NAMES.get(platform, platform)
    rank_type = str(board.get("rank_type") or "综合榜").strip()
    gender = str(board.get("gender") or "").strip()
    category = str(board.get("category") or "").strip()
    cat_label = category if category and category not in ("全部分类", "全部") else "全部"
    gender_label = "男频" if gender == "male" else ("女频" if gender == "female" else "")
    display_label = str(board.get("label") or "").strip()
    if not display_label:
        parts = [f"{plat_name} · {rank_type}", cat_label]
        if gender_label and gender_label not in rank_type:
            parts.append(gender_label)
        display_label = " · ".join(parts)

    total = len(books)
    serial_count = sum(1 for b in books if "连载" in str(b.get("status") or ""))
    completed_count = sum(1 for b in books if any(k in str(b.get("status") or "") for k in ("完结", "完本")))

    # 题材分布（同时累计书量与在读热度；多分类等额抓样榜按热度占比展示真实头部赛道）
    is_short_board = gender == "short" or rank_type == "短故事"
    genre_counter: Counter[str] = Counter()
    genre_heat: Dict[str, float] = {}
    elem_counter: Counter[str] = Counter()
    for b in books:
        cat = str(b.get("category") or "").strip()
        sub = str(b.get("sub_category") or "").strip()
        heat_val = _parse_heat(b.get("heat"))
        if is_short_board:
            # 短故事整榜 category 都是同一个频道标签，真实题材主分类在 sub_category
            if sub and sub not in _STOP_TAGS:
                genre_counter[sub] += 1
                genre_heat[sub] = genre_heat.get(sub, 0.0) + heat_val
        elif cat and cat not in _STOP_TAGS:
            # 晋江类如 "原创-言情-近代现代-爱情" 取有效段
            if "-" in cat:
                segs = [s.strip() for s in cat.split("-") if s.strip() and s.strip() not in _STOP_TAGS]
                if segs:
                    genre_counter[segs[0]] += 1
                    genre_heat[segs[0]] = genre_heat.get(segs[0], 0.0) + heat_val
                    for seg in segs[1:3]:
                        elem_counter[seg] += 1
            else:
                genre_counter[cat] += 1
                genre_heat[cat] = genre_heat.get(cat, 0.0) + heat_val
        if (not is_short_board) and sub and sub not in _STOP_TAGS:
            elem_counter[sub] += 1
        for t in _parse_tags(b.get("tags")):
            if t and t not in _STOP_TAGS and len(t) <= 10:
                elem_counter[t] += 1

    # 检测是否为多分类等额采样榜（如番茄「全部」由 19 个分类各抓 30 本拼成，按书量算全都是 5%）
    top_counts = [cnt for _, cnt in genre_counter.most_common(5)]
    is_uniform_sample = (
        len(genre_counter) >= 5
        and len(top_counts) >= 4
        and top_counts[0] > 0
        and min(top_counts[:4]) >= top_counts[0] * 0.85
    )
    total_heat = sum(genre_heat.values())
    distribution_metric = "heat" if (is_uniform_sample and total_heat > 0) else "count"

    genre_dist: List[Dict[str, Any]] = []
    if total > 0 and genre_counter:
        if distribution_metric == "heat":
            ranked_genres = sorted(
                genre_counter.keys(),
                key=lambda k: (genre_heat.get(k, 0.0), genre_counter[k]),
                reverse=True,
            )[:4]
            for idx, gname in enumerate(ranked_genres):
                gheat = genre_heat.get(gname, 0.0)
                pct = max(1, round(gheat / total_heat * 100))
                genre_dist.append({
                    "name": gname,
                    "count": genre_counter[gname],
                    "percent": pct,
                    "color": _GENRE_COLORS[idx % len(_GENRE_COLORS)],
                })
        else:
            ranked_genres = sorted(
                genre_counter.keys(),
                key=lambda k: (genre_counter[k], genre_heat.get(k, 0.0)),
                reverse=True,
            )[:4]
            for idx, gname in enumerate(ranked_genres):
                gcnt = genre_counter[gname]
                pct = max(1, round(gcnt / total * 100))
                genre_dist.append({
                    "name": gname,
                    "count": gcnt,
                    "percent": pct,
                    "color": _GENRE_COLORS[idx % len(_GENRE_COLORS)],
                })

    shown_genres = {g["name"] for g in genre_dist}
    top_elements = [w for w, _ in elem_counter.most_common(10) if w not in shown_genres][:6]

    return {
        "code": code,
        "platform": platform,
        "platform_name": plat_name,
        "rank_type": rank_type,
        "gender": gender,
        "category": cat_label,
        "label": display_label,
        "book_count": total,
        "serial_count": serial_count,
        "completed_count": completed_count,
        "genre_distribution": genre_dist,
        "distribution_metric": distribution_metric,
        "top_elements": top_elements,
    }


def _balanced_sample_books(books: List[Dict[str, Any]], cap: int) -> List[Tuple[int, Dict[str, Any]]]:
    """按分类轮询均衡抽样，保证多分类榜单中每个分类都有头部作品带完整简介进入提示词。"""
    if len(books) <= cap:
        return [(idx, b) for idx, b in enumerate(books, start=1)]
    by_cat: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    cat_order: List[str] = []
    for idx, b in enumerate(books, start=1):
        cat = str(b.get("category") or "未分类").strip() or "未分类"
        if cat not in by_cat:
            by_cat[cat] = []
            cat_order.append(cat)
        by_cat[cat].append((idx, b))
    picked: List[Tuple[int, Dict[str, Any]]] = []
    picked_ids: set = set()
    # 先保底取总榜前 12 名
    for idx, b in enumerate(books[:min(12, cap)], start=1):
        picked.append((idx, b))
        picked_ids.add(idx)
    # 其余额度按分类轮询（Round-Robin）填满，确保所有分类都有代表样本
    round_i = 0
    while len(picked) < cap:
        added_this_round = False
        for cat in cat_order:
            bucket = by_cat[cat]
            if round_i < len(bucket):
                idx, b = bucket[round_i]
                if idx not in picked_ids:
                    picked.append((idx, b))
                    picked_ids.add(idx)
                    added_this_round = True
                    if len(picked) >= cap:
                        break
        if not added_this_round:
            break
        round_i += 1
    picked.sort(key=lambda x: x[0])
    return picked


def _build_multi_board_prompt(
    board_cards: List[Dict[str, Any]],
    board_books_map: Dict[str, List[Dict[str, Any]]],
    focus: str,
    *,
    depth: str = "standard",
    batch_digests: Optional[List[str]] = None,
) -> Tuple[str, str]:
    system = (
        "你是资深网文主编与跨平台市场分析师。用户为你提供了 1 个或多个真实榜单全量样本（已编号为 A、B、C...），"
        "请基于这些真实上榜作品做深度对比与创作趋势解读。\n"
        "严格要求：\n"
        "1. 只能引用提供列表中的真实书名与排名编号（如《书名》[A1]、[B5]），严禁编造列表之外的书名或数据。\n"
        "2. 请先在 `<think>...</think>` 标签内简要列出你的跨榜对比构思（200~400字，包括主导题材、差异点、备选选题推演），"
        "随后在 `</think>` 之后直接输出正式 Markdown 报告。\n"
        "3. 正式报告必须严格包含以下 7 个二级标题（顺序固定，便于右侧目录定位）：\n"
        "   - `## 核心结论`\n"
        "   - `## 题材风向`\n"
        "   - `## 高频卖点与设定`\n"
        "   - `## 书名与简介`\n"
        "   - `## 短剧改编分析`\n"
        "   - `## 提醒`\n"
        "   - `## 可切入的选题`（必须放在报告最后，作为最终交付）\n"
        "4. 每个章节都要给出具体可执行、能回指榜单案例（带 `[A1]` 编号）的判断；如果选了多个榜，必须显式对比 A/B 榜之间的异同与跨平台迁移机会；在 `## 短剧改编分析` 中，必须紧扣番茄/红果短剧创作者中心的真实选品逻辑，明确区分 **「真人剧」与「AI 漫剧/AI 剧」两条不同赛道**，从商业实盘视角拆解 3 件事：\n"
        "   ① **正向样本——为什么会被番茄/红果短剧承制方挑中（区分真人剧 vs AI 漫剧）**：点名挑出榜单中最适合进入红果「精品 IP」池并被承制方挑中的 2~3 部正向样本（带 `[A1]` 编号），明确标注各自更适合 **真人剧**（强情绪外化、现代实景/古装宅斗、高口碑、契合中老年/银发或女频主力盘）还是 **AI 漫剧/AI 剧**（高概念玄幻、都市修真、历史权谋、系统脑洞、多季连载——AI 漫剧已完全解决特效成本问题，无需再以“特效贵”否定高概念题材），并结合受众年龄结构、精品 IP 门槛、15~30 秒投流切片密度拆解被选中的底层原因；\n"
        "   ② **反面样本——书火剧扑与改编后数据分化现实（必须客观看待，不盲目吹捧）**：点名挑出榜单中 1~2 部虽然网文热度高、但无论改真人剧还是 AI 漫剧都容易扑街或分账低收益的反面样本（带 `[A1]` 编号），拆解其真正死穴（大量心理独白/慢热发育导致画面和台词干瘪、核心冲突不够直给导致前 10 集留存崩盘、同 IP/同套路严重撞车拉高买量成本导致 ROI < 1、中后段注水导致完播率与红果分账双扑）；严禁编造未提供的具体短剧播放量或分账金额；\n"
        "   ③ **「一书两吃」新书立项实操建议**：指导作者写新书时明确选定「真人剧」或「AI 漫剧」目标赛道，给出目标年龄层定位、前 3 集前 30 秒强视觉卡点、保后段完播防扑街策略（若走 AI 漫剧还可规划多季连载结构）。\n"
        "5. `## 可切入的选题` 必须给出 **3~5 个类型不同、非同质化**的脑洞（不能是同一本书/同一套路换皮）：类型、主角身份、核心冲突机制、情绪基底至少 3 项不同。每个脑洞严格按以下 Markdown 小标题与字段输出，便于系统解析并完整填入孵化项目：\n"
        "   `### 脑洞一｜类型：都市脑洞`\n"
        "   - 暂定书名：《……》\n"
        "   - 一句话梗概：……\n"
        "   - 核心冲突：……\n"
        "   - 开篇钩子：……\n"
        "   - 世界观方向：……\n"
        "   - 金手指/核心爽点：……\n"
        "   - 核心人设方向：……\n"
        "   - 主线走向：……\n"
        "   - 目标读者/平台适配：……\n"
        "   - 关键标签：标签1、标签2、标签3\n"
        "   - 差异化理由：……\n"
        "6. 每个脑洞的暂定书名与核心设定必须原创，不得与榜单作品同名或直接复制其专有设定；只允许借鉴可迁移的题材趋势、情绪钩子与结构技法。"
    )

    lines: List[str] = []
    if focus.strip():
        lines.append(f"【作者特别关注点】{focus.strip()}\n")

    lines.append("【参与解读的榜单全量概览】")
    for card in board_cards:
        code = card["code"]
        all_books = board_books_map.get(code, [])
        # 全量细分题材占比（等额采样榜按热度占比排序，真实综合榜按书量占比排序）
        full_cat_counter: Counter[str] = Counter()
        full_cat_heat: Dict[str, float] = {}
        for b in all_books:
            c = str(b.get("category") or "").strip()
            if c and c not in _STOP_TAGS:
                full_cat_counter[c] += 1
                full_cat_heat[c] = full_cat_heat.get(c, 0.0) + _parse_heat(b.get("heat"))
        total_b = max(1, len(all_books))
        total_h = sum(full_cat_heat.values())
        if card.get("distribution_metric") == "heat" and total_h > 0:
            ranked_cats = sorted(
                full_cat_counter.keys(),
                key=lambda k: (full_cat_heat.get(k, 0.0), full_cat_counter[k]),
                reverse=True,
            )[:20]
            full_genres_str = (
                " / ".join(
                    f"{k} {full_cat_counter[k]}本(热度{round(full_cat_heat.get(k, 0.0) / total_h * 100)}%)"
                    for k in ranked_cats
                )
                or "暂无题材细分"
            )
        else:
            ranked_cats = sorted(
                full_cat_counter.keys(),
                key=lambda k: (full_cat_counter[k], full_cat_heat.get(k, 0.0)),
                reverse=True,
            )[:20]
            full_genres_str = (
                " / ".join(f"{k} {full_cat_counter[k]}本({round(full_cat_counter[k] / total_b * 100)}%)" for k in ranked_cats)
                or "暂无题材细分"
            )
        elems_str = "、".join(card["top_elements"]) or "暂无"
        lines.append(
            f"- 榜 {code}：{card['label']}（全量样本 {card['book_count']} 本，连载 {card['serial_count']} 本，完结 {card['completed_count']} 本；"
            f"全量分类分布：{full_genres_str}；高频元素：{elems_str}）"
        )

    if batch_digests:
        lines.append("\n【全量作品逐批精读摘要（按批精读完整简介后汇总）】")
        # 预算保护：防止多榜超大样本的批次摘要撑爆模型上下文（硬上限 18,000 字）
        digest_budget = 18000
        per_digest_cap = max(300, digest_budget // max(1, len(batch_digests)))
        for b_idx, digest in enumerate(batch_digests, start=1):
            clipped = digest.strip()[:per_digest_cap]
            lines.append(f"\n### 精读批次 {b_idx}\n{clipped}")

    # 全量紧凑书单索引：让模型真实看到每一本上榜书的编号、书名、分类与标签
    # 单榜 563 本仍 100% 全量覆盖；多榜极限场景控在安全预算内，确保 64K 模型也不爆窗
    total_index_budget = 600 if batch_digests else 1200
    per_board_index_cap = max(100, total_index_budget // max(1, len(board_cards)))
    lines.append("\n【全量上榜书单索引（编号 / 书名 / 分类 / 标签）】")
    for card in board_cards:
        code = card["code"]
        all_books = board_books_map.get(code, [])
        lines.append(f"\n### 榜 {code} 书单（共 {len(all_books)} 本）")
        index_items: List[str] = []
        for idx, b in enumerate(all_books[:per_board_index_cap], start=1):
            cat_s = str(b.get("category") or "").strip()
            tags_s = ",".join(_parse_tags(b.get("tags"))[:3])
            meta_s = "|".join(x for x in (cat_s, tags_s) if x)
            index_items.append(f"[{code}{idx}]《{b.get('name', '')}》" + (f"({meta_s})" if meta_s else ""))
        lines.append("；".join(index_items))

    # 重点作品完整简介明细：deep 模式且总数 <= 100 时全量带简介；否则按分类轮询均衡抽样
    total_all = sum(len(v) for v in board_books_map.values())
    if depth == "deep" and total_all <= 100:
        per_board_detail_cap = 100
    elif batch_digests:
        per_board_detail_cap = max(8, 48 // max(1, len(board_cards)))
    else:
        per_board_detail_cap = max(12, 80 // max(1, len(board_cards)))

    lines.append("\n【重点作品完整简介明细（按分类均衡覆盖）】")
    for card in board_cards:
        code = card["code"]
        all_books = board_books_map.get(code, [])
        sampled = _balanced_sample_books(all_books, per_board_detail_cap)
        lines.append(f"\n### 榜 {code}：{card['label']}（带简介代表 {len(sampled)}/{len(all_books)} 本）")
        for idx, b in sampled:
            tags_s = "、".join(_parse_tags(b.get("tags"))[:4])
            cat_s = b.get("category") or ""
            desc_s = re.sub(r"\s+", " ", str(b.get("description") or "")).strip()[:120]
            lines.append(
                f"[{code}{idx}] 《{b.get('name', '')}》 作者:{b.get('author', '')} "
                f"| 分类:{cat_s} | 标签:{tags_s or '无'} | 状态:{b.get('status') or '未知'} | 简介:{desc_s or '无'}"
            )

    return system, "\n".join(lines)


def _split_thinking_and_report(raw: str) -> Tuple[str, str]:
    text = (raw or "").strip()
    m = re.search(r"<think>([\s\S]*?)</think>", text, flags=re.I)
    if m:
        thinking = m.group(1).strip()
        report = (text[: m.start()] + text[m.end() :]).strip()
        return thinking, report
    return "", text


def _save_record(record: Dict[str, Any]) -> None:
    p = _records_dir() / f"{record['id']}.json"
    try:
        p.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("[MultiBoardInsight] 保存解读记录失败: %s", exc)


def list_insight_records(limit: int = 50) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for p in _records_dir().glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            items.append({
                "id": data.get("id", p.stem),
                "title": data.get("title", "多榜 AI 解读"),
                "created_at": data.get("created_at", ""),
                "total_books": int(data.get("total_books") or 0),
                "board_count": len(data.get("board_cards") or []),
                "model": data.get("model", ""),
                "focus": data.get("focus", ""),
                "status": data.get("status", "done"),
            })
        except Exception:
            continue
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return items[:limit]


def get_insight_record(record_id: str) -> Optional[Dict[str, Any]]:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", record_id or "")
    if not safe_id:
        return None
    p = _records_dir() / f"{safe_id}.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def delete_insight_record(record_id: str) -> bool:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", record_id or "")
    if not safe_id:
        return False
    p = _records_dir() / f"{safe_id}.json"
    if p.is_file():
        p.unlink(missing_ok=True)
        return True
    return False


def _sse(event: str, payload: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def stream_multi_board_insight(
    boards: List[Dict[str, Any]],
    *,
    focus: str = "",
    model: str = "",
    models: Optional[List[str]] = None,
    provider: str = "",
    depth: str = "standard",
) -> AsyncIterator[str]:
    """四阶段 SSE 流式生成跨平台多榜 AI 解读报告并持久化保存。"""
    if not boards:
        yield _sse("error", {"message": "请至少选择一个榜单"})
        return

    # 批1B：超过上限的榜/模型不再静默截断——被舍弃的逐项点名进 notice 与报告头。
    dropped_boards = [str(b.get("label") or b.get("rank_type") or b.get("platform") or "未命名榜") for b in boards[6:]]
    eff_depth = "deep" if str(depth or "").strip().lower() == "deep" else "standard"
    record_id = f"mbi_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    yield _sse("stage", {
        "stage": "fetching",
        "percent": 12,
        "message": f"正在取榜（共 {len(boards)} 个榜）...",
    })

    # Stage 1: 并行拉取所有选中榜单的真实书籍（全量统计口径，与选榜页显示的本数一致）
    tasks = [_fetch_single_board_books(b, limit=0) for b in boards[:6]]
    fetched_lists = await asyncio.gather(*tasks, return_exceptions=True)

    board_cards: List[Dict[str, Any]] = []
    board_books_map: Dict[str, List[Dict[str, Any]]] = {}
    covers: List[Dict[str, str]] = []
    seen_covers = set()
    total_books = 0

    for idx, (board_req, res) in enumerate(zip(boards[:6], fetched_lists)):
        code = chr(ord("A") + idx)
        book_list = res if isinstance(res, list) else []
        board_books_map[code] = book_list
        card = _build_board_card(code, board_req, book_list)
        board_cards.append(card)
        total_books += len(book_list)
        for b in book_list:
            cov = str(b.get("cover_url") or "").strip()
            if cov and cov not in seen_covers and len(covers) < 16:
                seen_covers.add(cov)
                covers.append({
                    "book_id": str(b.get("book_id") or ""),
                    "name": str(b.get("name") or ""),
                    "cover_url": cov,
                    "board_code": code,
                })

    title = " + ".join(c["label"] for c in board_cards)
    if total_books == 0:
        yield _sse("error", {"message": "所选榜单暂未拉取到有效书籍数据，请先同步榜单后重试"})
        return

    stale_labels = [
        card["label"]
        for card in board_cards
        if any(b.get("_sync_failed") for b in board_books_map.get(card["code"], []))
    ]

    # Stage 2: 立即回传封面墙 + 多榜对比统计卡片
    yield _sse("boards_ready", {
        "stage": "reading",
        "percent": 32,
        "record_id": record_id,
        "title": title,
        "total_books": total_books,
        "covers": covers,
        "board_cards": board_cards,
        "notice": "；".join(filter(None, [
            (f"{'、'.join(stale_labels)} 实时同步失败，已使用本地最近一次数据" if stale_labels else ""),
            (f"最多联合解读 6 个榜，以下 {len(dropped_boards)} 个榜未纳入本次解读：{'、'.join(dropped_boards)}" if dropped_boards else ""),
        ])),
    })

    # Stage 3 & 4: 调用统一 AI 网关真流式输出（思考 + 正文实时推送）
    from app.core.llm_helper import (
        OPENAI_COMPATIBLE_PROVIDERS,
        call_llm,
        get_default_model_from_config,
        get_model_credentials,
        stream_openai_compatible,
    )

    # 解析多模型协同列表（去重，最多 4 个）
    collab_models: List[str] = []
    for m_item in (models or []):
        ms = str(m_item or "").strip()
        if ms and ms not in collab_models:
            collab_models.append(ms)
    dropped_models = collab_models[4:]
    if dropped_models:
        collab_models = collab_models[:4]
        yield _sse("stage", {
            "stage": "thinking",
            "percent": 36,
            "message": f"最多 4 个模型联合研判，以下模型未纳入本次解读：{'、'.join(dropped_models)}",
        })

    eff_model = (collab_models[0] if collab_models else (model or "").strip())
    eff_provider = (provider or "").strip() or None
    display_model = " + ".join(collab_models) if len(collab_models) >= 2 else eff_model
    if not eff_model or not eff_provider:
        try:
            def_p, def_m, _, _ = get_default_model_from_config()
            eff_model = eff_model or def_m or ""
            eff_provider = eff_provider or def_p or None
            if len(collab_models) < 2:
                display_model = eff_model
        except Exception as exc:
            logger.debug("[MultiBoardInsight] 获取默认模型回退为空: %s", exc)

    # 深度精读模式（depth="deep" 且样本 > 100 本）：先按每批 100 本温和并发 Map 精读完整简介
    # 鲁棒性保障：单次最多 30 批（3,000 本均衡分配）、2 路并发防 429/503、单批 90s 超时 + 1 次退避重试、客户端断开立即 cancel 全量 task
    batch_digests: List[str] = []
    deep_process_log = ""
    t_deep_start = time.monotonic()
    if eff_depth == "deep" and total_books > 100:
        max_deep_books = 3000
        per_board_deep_cap = max(100, max_deep_books // max(1, len(board_cards)))
        flat_entries: List[str] = []
        for card in board_cards:
            code = card["code"]
            for idx, b in enumerate(board_books_map.get(code, [])[:per_board_deep_cap], start=1):
                tags_s = "、".join(_parse_tags(b.get("tags"))[:4])
                cat_s = b.get("category") or ""
                desc_s = re.sub(r"\s+", " ", str(b.get("description") or "")).strip()[:140]
                flat_entries.append(
                    f"[{code}{idx}] 《{b.get('name', '')}》 | 分类:{cat_s} | 标签:{tags_s or '无'} | 状态:{b.get('status') or '未知'} | 简介:{desc_s or '无'}"
                )
        chunk_size = 100
        chunks = [flat_entries[i : i + chunk_size] for i in range(0, len(flat_entries), chunk_size)]
        total_chunks = len(chunks)
        deep_book_cnt = len(flat_entries)
        deep_process_log = f"已启动全量深度精读：共 {deep_book_cnt} 本作品，分为 {total_chunks} 批逐本读取完整简介，每完成一批将实时呈现提炼要点…"
        yield _sse("stage", {
            "stage": "reading",
            "percent": 34,
            "model": display_model,
            "message": f"深度精读：正在逐批精读 {deep_book_cnt} 本完整简介（0/{total_chunks} 批）...",
        })
        yield _sse("thinking", {
            "stage": "reading",
            "percent": 34,
            "elapsed_sec": 0,
            "text": deep_process_log,
        })
        # 多模型轮询分摊 + 超时自动切备用模型 + 连续失败模型自动降级
        digest_pool: List[str] = list(collab_models) if len(collab_models) >= 2 else ([eff_model] if eff_model else [""])
        model_failures: Dict[str, int] = {m: 0 for m in digest_pool}
        _bad_digest_re = re.compile(r"维护中|临时熔断|请稍后再试|service_unavailable|bad gateway|rate.?limit|http\s*50[234]", re.I)
        sem = asyncio.Semaphore(min(4, max(2, len(digest_pool) * 2)))

        async def _digest_chunk(c_idx: int, chunk_lines: List[str]) -> Tuple[int, str, str]:
            chunk_prompt = (
                "请精读以下这一批真实上榜网文（含完整简介），提炼 350~500 字的高密度分析要点：\n"
                "1. 本批主流题材与细分套路；\n"
                "2. 高频金手指机制、情绪钩子与书名公式；\n"
                "3. 列出 5~8 本最具代表性或差异化的作品（必须保留原编号如 [A12] 与真实书名）及一句话亮点。\n"
                "不要客套，直接分条输出。\n\n"
                + "\n".join(chunk_lines)
            )
            messages_chunk = [
                {"role": "system", "content": "你是严谨的网文榜单数据分析助理，只基于给定作品提炼要点，严禁编造书名。"},
                {"role": "user", "content": chunk_prompt},
            ]
            max_attempts = min(3, max(2, len(digest_pool)))
            tried: List[str] = []
            async with sem:
                for attempt in range(max_attempts):
                    # 优先选尚未连续超时 (>=2) 且本批未试过的健康模型，按批次轮询分摊压力
                    healthy = [m for m in digest_pool if model_failures.get(m, 0) < 2 and m not in tried]
                    if not healthy:
                        healthy = [m for m in digest_pool if m not in tried]
                    if not healthy:
                        healthy = list(digest_pool)
                    cand_model = healthy[(c_idx + attempt) % len(healthy)]
                    tried.append(cand_model)
                    cand_provider = eff_provider if (len(digest_pool) == 1 and cand_model == eff_model) else None
                    try:
                        txt = await asyncio.wait_for(
                            call_llm(
                                messages_chunk,
                                model=cand_model or None,
                                provider=cand_provider,
                                temperature=0.3,
                                # 2026-12-08：原 1100 太小——模型先写一段思考再列条目，
                                # 输出到一半就被截断（用户实测：第 2/3 批要点停在半句）。
                                # 这里按「思考 + 350~500 字要点 + 5~8 本清单」给足预算。
                                max_tokens=2600,
                                # 显式模型：关掉功能域映射，避免被 featureModelMapping 顶替
                                feature_domain=None,
                            ),
                            timeout=90.0,
                        )
                        cleaned = str(txt or "").strip()
                        if cleaned and not (len(cleaned) < 120 and _bad_digest_re.search(cleaned)):
                            model_failures[cand_model] = 0
                            return c_idx, cleaned, cand_model
                        model_failures[cand_model] = model_failures.get(cand_model, 0) + 1
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        model_failures[cand_model] = model_failures.get(cand_model, 0) + 1
                        logger.warning(
                            "[MultiBoardInsight] 深度精读批次 %d/%d 模型=%s 第 %d 次失败: %s",
                            c_idx + 1, total_chunks, cand_model or "default", attempt + 1, exc,
                        )
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(1.0)
                return c_idx, "", ""

        chunk_tasks = [asyncio.create_task(_digest_chunk(i, ch)) for i, ch in enumerate(chunks)]
        indexed_results: Dict[int, str] = {}
        done_chunks = 0
        ok_chunks = 0
        try:
            for fut in asyncio.as_completed(chunk_tasks):
                c_idx, txt, used_model = await fut
                done_chunks += 1
                elapsed_deep = max(1, int(time.monotonic() - t_deep_start))
                if txt:
                    indexed_results[c_idx] = txt
                    ok_chunks += 1
                    m_tag = f" · {_friendly_model_label(used_model)}" if used_model and len(digest_pool) >= 2 else ""
                    deep_process_log += f"\n\n【第 {c_idx + 1}/{total_chunks} 批精读要点（本批 {len(chunks[c_idx])} 本{m_tag}）】\n{txt}"
                else:
                    deep_process_log += f"\n\n【第 {c_idx + 1}/{total_chunks} 批】本批响应超时已跳过，其余批次继续精读。"
                pct = 34 + int(done_chunks / max(1, total_chunks) * 18)
                fail_note = f"（{done_chunks - ok_chunks} 批跳过）" if ok_chunks < done_chunks else ""
                yield _sse("stage", {
                    "stage": "reading",
                    "percent": min(52, pct),
                    "model": display_model,
                    "message": f"深度精读：已完成 {done_chunks}/{total_chunks} 批{fail_note}（共 {deep_book_cnt} 本）...",
                })
                yield _sse("thinking", {
                    "stage": "reading",
                    "percent": min(52, pct),
                    "elapsed_sec": elapsed_deep,
                    "text": deep_process_log,
                })
        finally:
            for t in chunk_tasks:
                if not t.done():
                    t.cancel()
        batch_digests = [indexed_results[i] for i in range(total_chunks) if indexed_results.get(i)]

    system_prompt, user_prompt = _build_multi_board_prompt(
        board_cards,
        board_books_map,
        focus,
        depth=eff_depth,
        batch_digests=batch_digests or None,
    )

    # 多模型联合研判阶段（当用户选择 >= 2 个模型时）：
    # 各模型基于同一份榜单数据并发给出独立研判，再由主审模型融合共识与分歧，生成一份统一终稿
    _bad_collab_re = re.compile(r"维护中|临时熔断|请稍后再试|service_unavailable|bad gateway|rate.?limit|http\s*50[234]", re.I)
    if len(collab_models) >= 2:
        t_collab_start = time.monotonic()
        collab_header = f"已启动多模型联合研判（共 {len(collab_models)} 个模型协同分析，随后汇总共识生成统一报告）…"
        deep_process_log = f"{deep_process_log}\n\n{collab_header}".strip() if deep_process_log else collab_header
        yield _sse("stage", {
            "stage": "thinking",
            "percent": 50 if batch_digests else 40,
            "model": display_model,
            "message": f"多模型联合研判：正在并行征集 {len(collab_models)} 个模型的独立观点（0/{len(collab_models)}）...",
        })
        yield _sse("thinking", {
            "stage": "thinking",
            "percent": 50 if batch_digests else 40,
            "elapsed_sec": max(1, int(time.monotonic() - t_deep_start)) if batch_digests else 0,
            "text": deep_process_log,
        })

        collab_user_prompt = (
            f"{user_prompt}\n\n"
            "【本次任务：多模型联合研判 · 你的独立观点】\n"
            "你正在与其他 AI 模型一起完成这份跨榜解读。请基于上述真实榜单数据，用 500~750 字输出你的独立高密度研判：\n"
            "1. 核心趋势判断与最大共识信号（带具体编号如 [A1] 与书名佐证）；\n"
            "2. 你发现的差异化盲区或被低估的细分切入机会；\n"
            "3. 推荐 2~3 个类型不同、非同质化的爆款选题（含暂定书名、类型、一句话梗概、核心冲突、开篇钩子、世界观方向、金手指/核心爽点、核心人设方向、主线走向、目标读者/平台适配、关键标签、差异化理由）；\n"
            "4. 必须规避的红海雷区。\n"
            "直接输出结构化要点即可，不要写客套话。"
        )

        async def _ask_collab_model(m_idx: int, mid: str) -> Tuple[int, str, str]:
            try:
                reply = await asyncio.wait_for(
                    call_llm(
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": collab_user_prompt},
                        ],
                        model=mid,
                        provider=None,
                        temperature=0.45,
                        # 2026-12-08：原 1400 会把独立研判截断在半句（用户实测）；
                        # 500~750 字研判 + 推理前缀按 2600 给足。
                        max_tokens=2600,
                        novel_id="system_market_radar",
                        feature_domain=None,
                        skip_auto_injection=True,
                        use_cache=False,
                    ),
                    timeout=120.0,
                )
                raw_t = reply if isinstance(reply, str) else str((reply or {}).get("content", ""))
                _, clean_md = _split_thinking_and_report(raw_t)
                clean_md = clean_md.strip()
                if not clean_md or (len(clean_md) < 120 and _bad_collab_re.search(clean_md)):
                    return (m_idx, mid, "")
                # 字符兜底同步放宽：研判本体就要求 500~750 字，1800 字会在结尾处截断条目
                return (m_idx, mid, clean_md[:3000])
            except Exception as exc:
                logger.warning("[MultiBoardInsight] 协同模型 %s 研判失败: %s", mid, exc)
                return (m_idx, mid, "")

        collab_tasks = [asyncio.create_task(_ask_collab_model(i, mid)) for i, mid in enumerate(collab_models)]
        collab_opinions: Dict[int, Tuple[str, str]] = {}
        done_collab = 0
        try:
            for fut in asyncio.as_completed(collab_tasks):
                m_idx, mid, opinion = await fut
                done_collab += 1
                elapsed_c = max(1, int(time.monotonic() - (t_deep_start if batch_digests else t_collab_start)))
                if opinion:
                    collab_opinions[m_idx] = (mid, opinion)
                    deep_process_log += f"\n\n【模型 {m_idx + 1}/{len(collab_models)} · {_friendly_model_label(mid)} 独立研判】\n{opinion}"
                else:
                    deep_process_log += f"\n\n【模型 {m_idx + 1}/{len(collab_models)} · {_friendly_model_label(mid)}】响应异常已跳过，其余模型继续协同。"
                pct_c = (50 if batch_digests else 40) + int(done_collab / len(collab_models) * 18)
                yield _sse("stage", {
                    "stage": "thinking",
                    "percent": min(68, pct_c),
                    "elapsed_sec": elapsed_c,
                    "model": display_model,
                    "message": f"多模型联合研判：已完成 {done_collab}/{len(collab_models)} 个模型...",
                })
                yield _sse("thinking", {
                    "stage": "thinking",
                    "percent": min(68, pct_c),
                    "elapsed_sec": elapsed_c,
                    "text": deep_process_log,
                })
        finally:
            for t in collab_tasks:
                if not t.done():
                    t.cancel()

        ordered_opinions = [collab_opinions[i] for i in range(len(collab_models)) if i in collab_opinions]
        if ordered_opinions:
            # 主审模型：优先用第一个成功响应的模型（若首模型成功则用首模型，否则自动顺延到可用模型）
            eff_model = ordered_opinions[0][0]
            eff_provider = None
            opinions_block = "\n\n".join(
                f"### 参与模型 {idx + 1}（{_friendly_model_label(mid)}）的独立研判\n{op}"
                for idx, (mid, op) in enumerate(ordered_opinions)
            )
            user_prompt = (
                f"{user_prompt}\n\n"
                "【多模型联合研判汇总（共 "
                f"{len(ordered_opinions)}/{len(collab_models)} 个模型参与）】\n"
                f"{opinions_block}\n\n"
                "【总编融合撰写要求】\n"
                "请你作为主审总编，充分吸收以上所有模型的独立研判，将它们融合成**一份统一、完整、结构化的最终解读报告**：\n"
                "1. 在「核心结论」中优先提炼跨模型高度共识的趋势，并指出不同模型的互补洞察或分歧裁决；\n"
                "2. 在「可切入的选题」「书名与简介」与「短剧改编分析」中择优融合各模型最具爆款潜力的网文与微短剧一书两吃方案，去重提纯，并客观保留对短剧改编被选中逻辑与数据扑街/低收益风险的冷静判断（严禁编造具体短剧播放/分账数字）；\n"
                "3. 严格保留原有全部 7 个二级标题结构（核心结论 / 题材风向 / 高频卖点与设定 / 书名与简介 / 短剧改编分析 / 提醒 / 可切入的选题），所有引用作品必须真实来自上述榜单。\n"
                "4. 「可切入的选题」必须融合去重后保留 **3~5 个类型不同、非同质化**的脑洞，并严格保留每个脑洞的字段小标题：\n"
                "   `### 脑洞一｜类型：……`，其后逐行给出「暂定书名 / 一句话梗概 / 核心冲突 / 开篇钩子 / 世界观方向 / 金手指或核心爽点 / 核心人设方向 / 主线走向 / 目标读者或平台适配 / 关键标签 / 差异化理由」。\n"
                "   严禁把多个模型的观点揉成同一套换皮方案，也不得减少到 3 个以下（除非确实无法产出）。"
            )

    t_think_start = time.monotonic()
    think_prefix = f"{deep_process_log}\n\n【主审融合构思】\n" if (len(collab_models) >= 2 and deep_process_log) else (f"{deep_process_log}\n\n【跨榜汇总构思】\n" if deep_process_log else "")
    yield _sse("stage", {
        "stage": "thinking",
        "percent": 68 if len(collab_models) >= 2 else (55 if batch_digests else 42),
        "elapsed_sec": max(1, int(time.monotonic() - t_deep_start)) if deep_process_log else 0,
        "model": display_model,
        "message": (
            f"已完成 {len(collab_models)} 个模型独立研判，正在融合共识撰写统一报告..."
            if len(collab_models) >= 2
            else ("已完成全量分批精读，正在跨榜对比与汇总思考..." if batch_digests else "正在跨榜对比与深度思考...")
        ),
    })

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    thinking_text = ""
    report_md = ""
    think_elapsed = 1

    use_real_stream = bool(
        eff_provider and (eff_provider in OPENAI_COMPATIBLE_PROVIDERS or eff_provider == "custom")
    )

    if use_real_stream:
        api_key, base_url, actual_model = get_model_credentials(eff_provider, eff_model)
        if actual_model and len(collab_models) < 2:
            display_model = actual_model
        reasoning_buf = ""
        raw_content_buf = ""
        think_closed = False
        writing_started = False
        last_think_emit = 0.0

        try:
            async for frame in stream_openai_compatible(
                api_key=api_key,
                base_url=base_url,
                model=actual_model or eff_model,
                messages=messages,
                temperature=0.45,
                max_tokens=16384,
                provider=eff_provider or "",
            ):
                line = frame.strip()
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                ev_type = ev.get("type")
                if ev_type == "error":
                    yield _sse("error", {"message": ev.get("content") or "AI 解读生成失败，请检查模型配置或稍后重试"})
                    return
                if ev_type == "thinking":
                    chunk_t = str(ev.get("content") or "")
                    if chunk_t:
                        reasoning_buf += chunk_t
                        now_m = time.monotonic()
                        if now_m - last_think_emit >= 0.25:
                            last_think_emit = now_m
                            elapsed = max(1, int(now_m - t_think_start))
                            yield _sse("thinking", {
                                "stage": "thinking",
                                "percent": min(68, (55 if batch_digests else 42) + elapsed),
                                "elapsed_sec": elapsed,
                                "text": f"{think_prefix}{reasoning_buf}",
                            })
                    continue
                if ev_type != "content":
                    continue
                delta = str(ev.get("content") or "")
                if not delta:
                    continue

                if not think_closed:
                    raw_content_buf += delta
                    if "</think>" in raw_content_buf:
                        idx_end = raw_content_buf.index("</think>")
                        tag_part = raw_content_buf[:idx_end].replace("<think>", "").strip()
                        after_part = raw_content_buf[idx_end + len("</think>"):].lstrip()
                        think_closed = True
                        if tag_part:
                            merged_t = f"{reasoning_buf}\n{tag_part}".strip() if reasoning_buf else tag_part
                            thinking_text = f"{think_prefix}{merged_t}".strip()
                        else:
                            thinking_text = reasoning_buf.strip()
                        think_elapsed = max(1, int(time.monotonic() - t_think_start))
                        if thinking_text:
                            yield _sse("thinking", {
                                "stage": "thinking",
                                "percent": 70,
                                "elapsed_sec": think_elapsed,
                                "text": thinking_text,
                            })
                        writing_started = True
                        yield _sse("stage", {
                            "stage": "writing",
                            "percent": 74,
                            "message": "正在实时撰写结构化报告...",
                        })
                        if after_part:
                            report_md += after_part
                            yield _sse("content", {"delta": after_part, "percent": 76})
                        continue

                    stripped = raw_content_buf.lstrip()
                    if stripped.startswith("<think>") or (len(stripped) < 7 and "<think>".startswith(stripped)):
                        now_m = time.monotonic()
                        if now_m - last_think_emit >= 0.25:
                            last_think_emit = now_m
                            elapsed = max(1, int(now_m - t_think_start))
                            tag_body = stripped[len("<think>"):] if stripped.startswith("<think>") else ""
                            cur_think = f"{reasoning_buf}\n{tag_body}".strip() if reasoning_buf else tag_body
                            if cur_think:
                                yield _sse("thinking", {
                                    "stage": "thinking",
                                    "percent": min(68, 42 + elapsed),
                                    "elapsed_sec": elapsed,
                                    "text": cur_think,
                                })
                        continue

                    think_closed = True
                    thinking_text = reasoning_buf.strip()
                    think_elapsed = max(1, int(time.monotonic() - t_think_start))
                    if thinking_text:
                        yield _sse("thinking", {
                            "stage": "thinking",
                            "percent": 70,
                            "elapsed_sec": think_elapsed,
                            "text": thinking_text,
                        })
                    writing_started = True
                    yield _sse("stage", {
                        "stage": "writing",
                        "percent": 74,
                        "message": "正在实时撰写结构化报告...",
                    })
                    report_md += raw_content_buf
                    yield _sse("content", {"delta": raw_content_buf, "percent": 76})
                    continue

                if not writing_started:
                    writing_started = True
                    yield _sse("stage", {
                        "stage": "writing",
                        "percent": 74,
                        "message": "正在实时撰写结构化报告...",
                    })
                report_md += delta
                pct = min(98, 74 + int(len(report_md) / 45))
                yield _sse("content", {"delta": delta, "percent": pct})
        except Exception as exc:
            logger.warning("[MultiBoardInsight] 流式生成失败: %s", exc)
            # 终稿阶段自动退避重试一次（复用已完成的分批精读摘要，不重跑前面的 Map 批次）
            yield _sse("stage", {
                "stage": "writing",
                "percent": 72,
                "message": "模型响应中断，正在自动重试撰写报告...",
            })
            await asyncio.sleep(2.5)
            try:
                retry_reply = await call_llm(
                    messages=messages,
                    model=eff_model or None,
                    provider=eff_provider,
                    temperature=0.45,
                    max_tokens=16384,
                    novel_id="system_market_radar",
                    feature_domain=None,
                    skip_auto_injection=True,
                    use_cache=False,
                )
                retry_text = retry_reply if isinstance(retry_reply, str) else str((retry_reply or {}).get("content", ""))
                _, retry_md = _split_thinking_and_report(retry_text)
                if retry_md.strip():
                    report_md = retry_md.strip()
                    think_closed = True
                    yield _sse("content", {"delta": report_md, "percent": 95})
                else:
                    yield _sse("error", {"message": "模型服务暂时不可用，请切换模型或稍后点击重试"})
                    return
            except Exception as retry_exc:
                logger.warning("[MultiBoardInsight] 终稿自动重试仍失败: %s", retry_exc)
                yield _sse("error", {"message": "模型服务暂时不可用，请切换模型或稍后点击重试"})
                return

        if not think_closed:
            thinking_text = reasoning_buf.strip()
            report_md = raw_content_buf.replace("<think>", "").replace("</think>", "").strip()
            think_elapsed = max(1, int(time.monotonic() - t_think_start))
            if thinking_text:
                yield _sse("thinking", {
                    "stage": "thinking",
                    "percent": 70,
                    "elapsed_sec": think_elapsed,
                    "text": thinking_text,
                })
            if report_md:
                yield _sse("stage", {"stage": "writing", "percent": 80, "message": "正在整理结构化报告..."})
                yield _sse("content", {"delta": report_md, "percent": 95})
        elif reasoning_buf and not thinking_text:
            thinking_text = reasoning_buf.strip()

        # 拦截上游维护/熔断短句（如「77625路由站正维护中，请稍后再试」），绝不伪装成成功报告
        _bad_reply_re = re.compile(r"维护中|临时熔断|请稍后再试|service_unavailable|bad gateway|rate.?limit|http\s*50[234]", re.I)
        if not report_md.strip() or (len(report_md.strip()) < 160 and "## " not in report_md and _bad_reply_re.search(report_md)):
            yield _sse("stage", {
                "stage": "writing",
                "percent": 75,
                "message": "上游模型返回维护/异常提示，正在自动重试撰写报告...",
            })
            await asyncio.sleep(2.5)
            try:
                retry_reply = await call_llm(
                    messages=messages,
                    model=eff_model or None,
                    provider=eff_provider,
                    temperature=0.45,
                    max_tokens=16384,
                    novel_id="system_market_radar",
                    feature_domain=None,
                    skip_auto_injection=True,
                    use_cache=False,
                )
                retry_text = retry_reply if isinstance(retry_reply, str) else str((retry_reply or {}).get("content", ""))
                _, retry_md = _split_thinking_and_report(retry_text)
                if retry_md.strip() and not (len(retry_md.strip()) < 160 and "## " not in retry_md and _bad_reply_re.search(retry_md)):
                    report_md = retry_md.strip()
                    yield _sse("content", {"delta": f"\n\n{report_md}", "percent": 95})
                else:
                    yield _sse("error", {"message": "当前模型服务正在维护或暂时不可用，请切换其他模型后点击重试"})
                    return
            except Exception as retry_exc:
                logger.warning("[MultiBoardInsight] 维护短句自动重试失败: %s", retry_exc)
                yield _sse("error", {"message": "当前模型服务正在维护或暂时不可用，请切换其他模型后点击重试"})
                return
    else:
        _bad_synth_re = re.compile(r"维护中|临时熔断|请稍后再试|service_unavailable|bad gateway|rate.?limit|http\s*50[234]", re.I)
        synth_candidates: List[str] = []
        if len(collab_models) >= 2:
            for mid, _op in locals().get("ordered_opinions", []):
                if mid and mid not in synth_candidates:
                    synth_candidates.append(mid)
            for mid in collab_models:
                if mid and mid not in synth_candidates:
                    synth_candidates.append(mid)
        if not synth_candidates:
            synth_candidates = [eff_model or ""]

        last_err: Optional[Exception] = None
        for cand_idx, cand_model in enumerate(synth_candidates):
            if cand_idx > 0:
                yield _sse("stage", {
                    "stage": "writing",
                    "percent": 72,
                    "model": display_model,
                    "message": f"主审模型响应异常，正在自动切换 {_friendly_model_label(cand_model)} 撰写终稿...",
                })
            cand_provider = eff_provider if (len(synth_candidates) == 1 and cand_model == eff_model) else None
            llm_task = asyncio.create_task(
                asyncio.wait_for(
                    call_llm(
                        messages=messages,
                        model=cand_model or None,
                        provider=cand_provider,
                        temperature=0.45,
                        max_tokens=16384,
                        novel_id="system_market_radar",
                        feature_domain=None,
                        skip_auto_injection=True,
                        use_cache=False,
                    ),
                    timeout=120.0,
                )
            )

            while not llm_task.done():
                await asyncio.sleep(1.2)
                if llm_task.done():
                    break
                elapsed = int(time.monotonic() - t_think_start)
                pct = min(74, 68 + elapsed // 5)
                yield _sse("stage", {
                    "stage": "thinking",
                    "percent": pct,
                    "elapsed_sec": elapsed,
                    "model": display_model,
                    "message": f"正在由 {_friendly_model_label(cand_model)} 融合撰写报告（{elapsed} 秒）...",
                })

            try:
                raw_reply = await llm_task
            except Exception as exc:
                last_err = exc
                logger.warning("[MultiBoardInsight] 终稿模型 %s 生成失败: %s", cand_model, exc)
                continue

            raw_text = raw_reply if isinstance(raw_reply, str) else str((raw_reply or {}).get("content", ""))
            t_txt, r_md = _split_thinking_and_report(raw_text)
            r_md = r_md.strip()
            if r_md and not (len(r_md) < 160 and "## " not in r_md and _bad_synth_re.search(r_md)):
                thinking_text = t_txt
                report_md = r_md
                break
            logger.warning("[MultiBoardInsight] 终稿模型 %s 返回空内容或维护短句，尝试切换备用模型", cand_model)

        # 终极兜底：如果所有终稿汇总调用均失败，但多模型独立研判已产出内容，绝不留空页面
        if not report_md.strip():
            fallback_ops = locals().get("ordered_opinions", [])
            if fallback_ops:
                parts = ["## 核心结论\n\n> 注：终稿汇总阶段上游模型短暂波动，以下为已成功完成的各参与模型联合研判实录。\n"]
                for idx, (mid, op) in enumerate(fallback_ops):
                    parts.append(f"## 参与模型 {idx + 1}（{_friendly_model_label(mid)}）研判\n\n{op}")
                report_md = "\n\n".join(parts)
            else:
                logger.warning("[MultiBoardInsight] AI 生成失败: %s", last_err)
                yield _sse("error", {"message": "AI 解读生成失败，请检查模型配置或稍后重试"})
                return

        think_elapsed = max(1, int(time.monotonic() - t_think_start))

        if thinking_text:
            yield _sse("thinking", {
                "stage": "thinking",
                "percent": 76,
                "elapsed_sec": think_elapsed,
                "text": thinking_text,
            })

        yield _sse("stage", {
            "stage": "writing",
            "percent": 80,
            "message": "正在整理结构化报告...",
        })
        chunks = [report_md[i : i + 180] for i in range(0, len(report_md), 180)] or [""]
        for i, ck in enumerate(chunks):
            pct = 80 + int((i + 1) / max(1, len(chunks)) * 18)
            yield _sse("content", {"delta": ck, "percent": min(98, pct)})
            if len(chunks) > 1:
                await asyncio.sleep(0.02)

    # 多模型协同或非流式路径下，确保 think_prefix（包含深度精读日志与各模型独立研判）不会在最终入库时丢失
    if think_prefix and thinking_text and not thinking_text.startswith(deep_process_log[:30]):
        thinking_text = f"{think_prefix}{thinking_text}".strip()
    elif deep_process_log and not thinking_text:
        thinking_text = deep_process_log.strip()

    record = {
        "id": record_id,
        "title": title,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_books": total_books,
        "focus": focus.strip(),
        "model": display_model,
        "models": collab_models if len(collab_models) >= 2 else ([display_model] if display_model else []),
        "think_elapsed_sec": think_elapsed,
        "covers": covers,
        "board_cards": board_cards,
        "thinking": thinking_text,
        "report_markdown": report_md,
        "status": "done",
    }
    _save_record(record)

    yield _sse("done", {
        "stage": "done",
        "percent": 100,
        "record_id": record_id,
        "record": record,
    })

"""hongguo_signal.py — 红果短剧信号源（选题灵感信号，非榜单搬运）。

定位：把红果/抖音短剧热播榜当作「市场信号」给小说选题提供灵感参考——
看什么题材、什么爽点结构正在被观众买单，再融合出自己的选题。
不提供防查重、过签、流量之类的任何宣称；差异化清单是创作层面的
主动避同建议，相似度自检只是文本重合提示。

数据源诚实性：
- 上游 shortdramas.com 需创作者本人登录短剧创作者中心，无公开免登录通道
  （2026-12-19 无登录实测返回 code=-3 需开通头条号）。
  未登录时 sync 返回 auth_required，绝不编造榜单数据。
- 5 个信号榜均为「热播榜」口径（rank_type=1），按 genre_type 切分
  漫剧/AI剧/真人；不冒充「新剧榜」——新上榜靠每日快照 diff 得出
  （is_new = 今日在榜、上一快照日不在榜），无上一日时明示 baseline。
- 原著/集数/上线日期/受众性别取不到就留空/unknown，不猜。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import Counter
from datetime import date as _date
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from app.core.paths import CRAWLER_DB_PATH
from app.services.ranking_sources import hongguo

logger = logging.getLogger(__name__)

# board_key -> 信号榜定义。rank_channel: 1 红果 / 2 抖音；
# rank_type: 1 热播；genre_type: 0 全部 / 1 真人 / 2 漫剧 / 3 AI。
SIGNAL_BOARDS: Dict[str, Dict[str, Any]] = {
    "manju_hot": {
        "name": "漫剧热播",
        "rank_channel": 1, "rank_type": 1, "genre_type": 2,
        "description": "红果漫剧热播榜（热播口径，非新剧榜）",
    },
    "ai_hot": {
        "name": "AI剧热播",
        "rank_channel": 1, "rank_type": 1, "genre_type": 3,
        "description": "红果AI剧热播榜（热播口径，非新剧榜）",
    },
    "real_hot": {
        "name": "真人热播",
        "rank_channel": 1, "rank_type": 1, "genre_type": 1,
        "description": "红果真人短剧热播榜（热播口径，非新剧榜）",
    },
    "hg_all_hot": {
        "name": "红果全站热播",
        "rank_channel": 1, "rank_type": 1, "genre_type": 0,
        "description": "红果全站热播榜（全部形态，热播口径，非新剧榜）",
    },
    "dy_hot": {
        "name": "抖音热播",
        "rank_channel": 2, "rank_type": 1, "genre_type": 0,
        "description": "抖音短剧热播榜（全部形态，热播口径，非新剧榜）",
    },
}

_SIMILARITY_WARN_THRESHOLD = 0.30
_DbPath = Optional[Union[str, Path]]


# ---------------------------------------------------------------- 快照存储

def _connect(db_path: _DbPath = None) -> sqlite3.Connection:
    path = str(db_path or CRAWLER_DB_PATH)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15.0)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hongguo_signal_snapshots (
            date         TEXT NOT NULL,
            board_key    TEXT NOT NULL,
            book_id      TEXT NOT NULL,
            title        TEXT NOT NULL DEFAULT '',
            heat         INTEGER NOT NULL DEFAULT 0,
            rank         INTEGER NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (date, board_key, book_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hongguo_signal_board_date "
        "ON hongguo_signal_snapshots (board_key, date)"
    )
    return conn


def _safe_int(v: Any) -> int:
    try:
        return int(float(v)) if v not in (None, "") else 0
    except (TypeError, ValueError):
        return 0


def _safe_float(v: Any) -> float:
    try:
        return float(v) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def normalize_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    """hongguo 作品榜条目 → 信号条目（字段取不到留空/unknown，不编）。"""
    raw_tags = raw.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [t.strip() for t in re.split(r"[,，、/|]", raw_tags) if t.strip()]
    elif not isinstance(raw_tags, list):
        raw_tags = []
    return {
        "book_id": str(raw.get("book_id") or ""),
        "title": str(raw.get("name") or raw.get("title") or ""),
        "rank": _safe_int(raw.get("rank")),
        "heat": _safe_int(raw.get("heat")),
        "rating": _safe_float(raw.get("rating")),
        "genre_type": _safe_int(raw.get("genre_type")),
        "genre_label": str(raw.get("genre_label") or raw.get("sub_category") or ""),
        "category": str(raw.get("category") or ""),
        "tags": [str(t) for t in raw_tags if str(t).strip()],
        "description": str(raw.get("description") or ""),
        "cover_url": str(raw.get("cover_url") or ""),
        "producer": str(raw.get("author") or raw.get("producer") or ""),
        "original_book_name": str(raw.get("original_book_name") or ""),
        "original_book_id": str(raw.get("original_book_id") or ""),
        "episode_count": _safe_int(raw.get("episode_count")),
        "online_date": str(raw.get("online_date") or ""),
        "audience_gender": str(raw.get("audience_gender") or "unknown"),
    }


def save_snapshot(
    board_key: str,
    items: List[Dict[str, Any]],
    snapshot_date: Optional[str] = None,
    db_path: _DbPath = None,
) -> int:
    """落当日快照（同日同榜覆盖重写）。items 为 normalize 后的信号条目。"""
    day = snapshot_date or _date.today().isoformat()
    seen: set = set()
    deduped = []
    for it in sorted(items, key=lambda x: _safe_int(x.get("rank")) or 10**9):
        bid = str(it.get("book_id") or "")
        if not bid or bid in seen:
            continue
        seen.add(bid)
        deduped.append(it)
    rows = [
        (day, board_key, it["book_id"], it["title"], _safe_int(it.get("heat")),
         _safe_int(it.get("rank")), json.dumps(it, ensure_ascii=False))
        for it in deduped
    ]
    with _connect(db_path) as conn:
        conn.execute(
            "DELETE FROM hongguo_signal_snapshots WHERE date=? AND board_key=?",
            (day, board_key),
        )
        conn.executemany(
            "INSERT INTO hongguo_signal_snapshots "
            "(date, board_key, book_id, title, heat, rank, payload_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
    return len(rows)


def snapshot_dates(board_key: str, db_path: _DbPath = None) -> List[str]:
    with _connect(db_path) as conn:
        cur = conn.execute(
            "SELECT DISTINCT date FROM hongguo_signal_snapshots "
            "WHERE board_key=? ORDER BY date DESC",
            (board_key,),
        )
        return [r[0] for r in cur.fetchall()]


def load_snapshot(
    board_key: str,
    snapshot_date: str,
    db_path: _DbPath = None,
) -> List[Dict[str, Any]]:
    with _connect(db_path) as conn:
        cur = conn.execute(
            "SELECT payload_json FROM hongguo_signal_snapshots "
            "WHERE board_key=? AND date=? ORDER BY rank ASC",
            (board_key, snapshot_date),
        )
        items = []
        for (payload,) in cur.fetchall():
            try:
                items.append(json.loads(payload))
            except (json.JSONDecodeError, TypeError):
                continue
        return items


# ---------------------------------------------------------------- diff

def compute_diff(
    current: List[Dict[str, Any]],
    previous: Optional[List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """与上一快照日 diff。previous 为 None（无上一日）→ baseline：
    is_new=None、各项 delta=None，明示无从比较，不把全榜说成新上榜。"""
    prev_by_id = {it["book_id"]: it for it in previous} if previous is not None else None
    out: List[Dict[str, Any]] = []
    for it in current:
        row = dict(it)
        if prev_by_id is None:
            row.update({
                "is_new": None, "heat_delta": None,
                "heat_growth_pct": None, "rank_delta": None,
            })
        else:
            prev = prev_by_id.get(it["book_id"])
            if prev is None:
                row.update({
                    "is_new": True, "heat_delta": None,
                    "heat_growth_pct": None, "rank_delta": None,
                })
            else:
                prev_heat = int(prev.get("heat") or 0)
                heat_delta = int(it.get("heat") or 0) - prev_heat
                row.update({
                    "is_new": False,
                    "heat_delta": heat_delta,
                    "heat_growth_pct": (
                        round(heat_delta / prev_heat * 100, 1) if prev_heat >= 10 else None
                    ),
                    # rank_delta > 0 表示排名上升（名次数字变小）
                    "rank_delta": int(prev.get("rank") or 0) - int(it.get("rank") or 0),
                })
        out.append(row)
    return out


# ---------------------------------------------------------------- 筛选

def apply_filters(
    items: List[Dict[str, Any]],
    gender: str = "all",
    min_heat: int = 0,
    q: str = "",
    tag: str = "",
    only_new: bool = False,
    sort: str = "rank",
) -> List[Dict[str, Any]]:
    """gender=male/female 时只留明示该受众的（unknown 不猜、不混入）。"""
    result = list(items)
    if gender in ("male", "female"):
        result = [it for it in result if it.get("audience_gender") == gender]
    if min_heat and min_heat > 0:
        result = [it for it in result if int(it.get("heat") or 0) >= min_heat]
    if q:
        needle = q.strip().lower()
        result = [
            it for it in result
            if needle in str(it.get("title") or "").lower()
            or needle in str(it.get("original_book_name") or "").lower()
            or any(needle in str(t).lower() for t in (it.get("tags") or []))
        ]
    if tag:
        result = [it for it in result if any(tag.lower() in str(t).lower() for t in (it.get("tags") or []))]
    if only_new:
        result = [it for it in result if it.get("is_new") is True]
    if sort == "heat":
        result.sort(key=lambda it: -int(it.get("heat") or 0))
    elif sort == "growth":
        result.sort(key=lambda it: (
            it.get("heat_growth_pct") is None,
            -(it.get("heat_growth_pct") or 0),
        ))
    else:  # rank
        result.sort(key=lambda it: int(it.get("rank") or 0) or 10**9)
    return result


def get_board(
    board_key: str,
    gender: str = "all",
    min_heat: int = 0,
    q: str = "",
    tag: str = "",
    only_new: bool = False,
    sort: str = "rank",
    snapshot_date: Optional[str] = None,
    db_path: _DbPath = None,
) -> Dict[str, Any]:
    if board_key not in SIGNAL_BOARDS:
        raise ValueError(f"未知信号榜: {board_key}")
    if gender not in ("all", "male", "female"):
        gender = "all"
    if sort not in ("rank", "heat", "growth"):
        sort = "rank"
    dates = snapshot_dates(board_key, db_path=db_path)
    if snapshot_date and snapshot_date not in dates:
        return {
            "board": {"board_key": board_key, **SIGNAL_BOARDS[board_key]},
            "date": None, "prev_date": None, "baseline": True,
            "items": [], "total": 0,
            "note": f"{snapshot_date} 无该榜快照（已有快照日：{'、'.join(dates[:5]) or '无'}）",
        }
    day = snapshot_date or (dates[0] if dates else None)
    board = {"board_key": board_key, **SIGNAL_BOARDS[board_key]}
    if not day:
        return {
            "board": board, "date": None, "prev_date": None,
            "baseline": True, "items": [], "total": 0,
            "note": "尚无快照：请先同步（请登录短剧创作者中心）",
        }
    current = load_snapshot(board_key, day, db_path=db_path)
    prev_dates = [d for d in dates if d < day]
    prev_day = prev_dates[0] if prev_dates else None
    previous = load_snapshot(board_key, prev_day, db_path=db_path) if prev_day else None
    diffed = compute_diff(current, previous)
    filtered = apply_filters(
        diffed, gender=gender, min_heat=min_heat, q=q, tag=tag,
        only_new=only_new, sort=sort,
    )
    return {
        "board": board,
        "date": day,
        "prev_date": prev_day,
        "baseline": prev_day is None,
        "items": filtered,
        "total": len(filtered),
        "note": (
            "首个快照日（baseline）：无上一日可比，is_new/涨幅为空，不代表全是新剧"
            if prev_day is None else ""
        ),
    }


def list_boards(db_path: _DbPath = None) -> List[Dict[str, Any]]:
    boards = []
    for key, cfg in SIGNAL_BOARDS.items():
        dates = snapshot_dates(key, db_path=db_path)
        boards.append({
            "board_key": key, **cfg,
            "latest_date": dates[0] if dates else None,
            "snapshot_days": len(dates),
        })
    return boards


# ---------------------------------------------------------------- 同步

def sync_board(
    board_key: str,
    fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
    snapshot_date: Optional[str] = None,
    db_path: _DbPath = None,
) -> Dict[str, Any]:
    """抓一个信号榜并落当日快照。未登录 → auth_required，不编数据、不落空快照。"""
    if board_key not in SIGNAL_BOARDS:
        raise ValueError(f"未知信号榜: {board_key}")
    cfg = SIGNAL_BOARDS[board_key]
    fetch = fetcher or hongguo.fetch_work_ranking
    try:
        raw_items = fetch(
            cfg["rank_channel"], cfg["rank_type"],
            genre_type=cfg["genre_type"], board_name=cfg["name"],
        )
    except hongguo.HongguoAuthRequiredError as exc:
        return {
            "board_key": board_key, "status": "auth_required",
            "message": str(exc), "count": 0,
        }
    except Exception as exc:  # noqa: BLE001 - 单榜失败不拖垮全线、不落快照
        logger.warning("[HongguoSignal] %s 同步失败: %s", board_key, exc)
        return {
            "board_key": board_key, "status": "error",
            "message": f"同步失败：{exc}", "count": 0,
        }
    items = [normalize_item(r) for r in (raw_items or []) if isinstance(r, dict)]
    items = [it for it in items if it.get("book_id") and it.get("title")]
    if not items:
        # 空结果不覆盖已有当日快照（上游空榜/参数不被认时保住好数据并明示）
        return {
            "board_key": board_key, "status": "empty", "count": 0,
            "message": "上游返回空榜，未覆盖已有快照；请确认账号权限后重试",
        }
    day = snapshot_date or _date.today().isoformat()
    saved = save_snapshot(board_key, items, snapshot_date=day, db_path=db_path)
    return {"board_key": board_key, "status": "ok", "date": day, "count": saved}


def sync_all(
    fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
    snapshot_date: Optional[str] = None,
    db_path: _DbPath = None,
) -> Dict[str, Any]:
    results = [
        sync_board(key, fetcher=fetcher, snapshot_date=snapshot_date, db_path=db_path)
        for key in SIGNAL_BOARDS
    ]
    if results and all(r["status"] == "auth_required" for r in results):
        return {
            "status": "auth_required",
            "message": results[0].get("message", ""),
            "boards": results,
        }
    ok = [r for r in results if r["status"] == "ok"]
    if not ok:
        first = next((r for r in results if r.get("message")), {})
        return {"status": "error", "message": first.get("message", "同步失败"),
                "boards": results}
    partial = [r for r in results if r["status"] != "ok"]
    return {"status": "ok", "boards": results,
            "message": (f"{len(ok)}/5 榜同步成功，{len(partial)} 榜未成（见各榜状态）"
                        if partial else "")}


# ---------------------------------------------------------------- 灵感篮

def _tokens(text: str) -> set:
    """CJK 双字组 + 拉丁词，用于文本重合率粗检。"""
    text = (text or "").lower()
    toks = set(re.findall(r"[a-z0-9]+", text))
    cjk = re.findall(r"[一-鿿]", text)
    toks.update("".join(pair) for pair in zip(cjk, cjk[1:]))
    return toks


def similarity_check(card_text: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """选题卡文本与各源剧（剧名+原著+简介）的 token 重合率（Jaccard）。
    超阈值给出警告，提示改写——只是创作自检，不构成任何查重结论。"""
    card_tokens = _tokens(card_text)
    checks = []
    for it in items:
        source_text = " ".join([
            str(it.get("title") or ""),
            str(it.get("original_book_name") or ""),
            str(it.get("description") or ""),
        ])
        src_tokens = _tokens(source_text)
        union = card_tokens | src_tokens
        overlap = round(len(card_tokens & src_tokens) / len(union), 3) if union else 0.0
        checks.append({
            "book_id": it.get("book_id", ""),
            "title": it.get("title", ""),
            "overlap": overlap,
            "warning": overlap >= _SIMILARITY_WARN_THRESHOLD,
        })
    return checks


def build_basket(items: List[Dict[str, Any]], manga_pacing: bool = False) -> Dict[str, Any]:
    """多选 2-3 条信号生成融合选题卡（确定性模板，只用所选真实字段）。

    定位是选题灵感：提炼母题/爽点结构/节奏信号，强制给出差异化清单，
    并做相似度自检。不承诺过签、流量或任何平台结果。
    """
    if not (2 <= len(items) <= 3):
        raise ValueError("灵感篮需选择 2-3 条信号")
    _ids = [str(it.get("book_id") or it.get("title") or it.get("name") or "") for it in items]
    if len(set(_ids)) != len(_ids) or not all(_ids):
        raise ValueError("灵感篮需选择 2-3 条互不相同的信号（同条目不能自融）")
    items = [normalize_item(it) if "name" in it and "title" not in it else it for it in items]

    tag_counter: Counter = Counter()
    for it in items:
        tag_counter.update(t for t in (it.get("tags") or []) if t)
    common_tags = [t for t, c in tag_counter.most_common() if c >= 2]
    top_tags = [t for t, _ in tag_counter.most_common(6)]
    categories = [it.get("category") for it in items if it.get("category")]
    motif_tags = common_tags or top_tags[:3]
    motif = (
        "、".join(motif_tags) if motif_tags
        else (categories[0] if categories else "（所选条目无标签/分类，母题待人工提炼）")
    )

    episodes = [int(it.get("episode_count") or 0) for it in items if int(it.get("episode_count") or 0) > 0]
    avg_episodes = round(sum(episodes) / len(episodes)) if episodes else 0
    genders = [it.get("audience_gender") for it in items if it.get("audience_gender") in ("male", "female")]
    if genders and len(set(genders)) == 1:
        target_reader = "男频读者" if genders[0] == "male" else "女频读者"
    elif genders:
        target_reader = "男女频信号混合，建议先定一个主受众再收窄爽点"
    else:
        target_reader = "受众性别信号缺失（unknown），目标读者待人工判断，不猜"
    heats = [int(it.get("heat") or 0) for it in items]

    if avg_episodes:
        pacing = (
            f"所选剧平均 {avg_episodes} 集，节奏信号偏短平快：建议每 2-3 章一个小爽点兑现、章末留钩"
        )
        length = (
            f"篇幅建议：参考所选剧集数（平均 {avg_episodes} 集）对应的短篇/中篇体量，"
            "先写 30-60 章可完结结构验证反响"
        )
    else:
        pacing = "所选条目无集数信号，节奏按题材常规推进，不编造集数依据"
        length = "篇幅建议：无集数信号，先按 30-60 章可完结结构规划"
    if manga_pacing:
        pacing += "；【可选·漫改向节奏预设】每章一个小高潮、少心理独白、多画面感动作与对白推进"

    card = {
        "motif": f"融合母题：{motif}",
        "pleasure_structure": (
            "爽点结构（提炼自所选标签，非照搬剧情）："
            + ("、".join(top_tags) if top_tags else "无标签信号，待人工提炼")
            + "。建议按「压抑/误判 → 能力或身份揭晓 → 当场兑现打脸/逆袭」三段循环排布，"
              "每轮换对手与场景升级。"
        ),
        "pacing": pacing,
        "target_reader": target_reader,
        "length": length,
        "first_three_chapters_hook": (
            f"前三章钩子：第1章用「{motif}」相关的强冲突开场并抛出核心悬念；"
            "第2章主角亮出与源剧不同的核心机制并小胜一场；"
            "第3章把胜利代价/更大对手摆上台面，章末留反转钩。"
        ),
        "signal_basis": [
            {
                "book_id": it.get("book_id", ""), "title": it.get("title", ""),
                "heat": int(it.get("heat") or 0), "rank": int(it.get("rank") or 0),
                "genre_label": it.get("genre_label", ""),
                "original_book_name": it.get("original_book_name", ""),
                "episode_count": int(it.get("episode_count") or 0),
                "audience_gender": it.get("audience_gender", "unknown"),
                "tags": it.get("tags") or [],
            }
            for it in items
        ],
        "heat_range": {"min": min(heats) if heats else 0, "max": max(heats) if heats else 0},
    }

    titles = "、".join(f"《{it.get('title')}》" for it in items if it.get("title"))
    differentiation = [
        {
            "dimension": "世界观",
            "requirement": "与所选源剧的世界观设定至少一项根本不同",
            "hint": f"源剧分类信号：{'、'.join(categories) or '无'}。改法：换时代/地域/力量体系来源（如现代都市→架空县城、系统流→家传手艺），保留的只是母题情绪。",
        },
        {
            "dimension": "主角身份关系",
            "requirement": "主角身份与核心关系网不得与任一源剧重合",
            "hint": "改法：换职业、家庭结构与对手关系（如赘婿→返乡创业者、婆媳冲突→合伙人内斗），关系张力来源要换。",
        },
        {
            "dimension": "核心机制",
            "requirement": "金手指/核心机制的触发与代价规则必须自创",
            "hint": "改法：保留「爽点兑现」结构，但机制换载体、换限制条件、换升级路径，写清代价避免无脑碾压。",
        },
        {
            "dimension": "关键桥段",
            "requirement": "标志性桥段（开场冲突、揭晓场面、高潮对决）逐个换场景与解法",
            "hint": f"对照 {titles} 的简介桥段逐项排查：同一母题可用不同事件承载，解法路径不同即是新故事。",
        },
        {
            "dimension": "书名与包装",
            "requirement": "书名/简介不得与源剧或其原著近似",
            "hint": "改法：书名从自己的核心机制与主角处境提炼，不借用源剧名句式与原著书名。",
        },
    ]

    card_text = " ".join([
        card["motif"], card["pleasure_structure"], card["pacing"],
        card["first_three_chapters_hook"],
    ])
    checks = similarity_check(card_text, items)
    warnings = [c for c in checks if c["warning"]]

    return {
        "card": card,
        "differentiation_checklist": differentiation,
        "differentiation_rule": "世界观/主角身份关系/核心机制/关键桥段至少多项与源剧不同，逐项对照清单改完再开写",
        "similarity_checks": checks,
        "similarity_warning": bool(warnings),
        "similarity_note": (
            "选题卡与源剧文本重合偏高，建议按差异化清单改写后再用"
            if warnings else "选题卡与源剧文本重合在阈值内（仅文本粗检，非查重结论）"
        ),
        "positioning": "选题灵感参考：信号来自热播榜真实字段，融合与改写由作者完成；不承诺过签或流量结果",
        "manga_pacing_preset": bool(manga_pacing),
    }


# ---------------------------------------------------------------- 熔炼/对话采用
# 三处同口径：扫榜页展示、熔炼市场证据、对话脑洞工具共用同一证据结构：
# 来源标注（红果信号榜+快照日）+ 差异化清单随行 + 无数据明说不编造。

def save_basket_card(result: Dict[str, Any], db_path: _DbPath = None) -> int:
    """灵感篮选题卡落库，供熔炼/对话显式采用（不是只在扫榜页闪一下）。"""
    import json as _json
    from datetime import datetime as _dt
    conn = _connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hongguo_basket_cards ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, payload_json TEXT)")
        cur = conn.execute(
            "INSERT INTO hongguo_basket_cards (created_at, payload_json) VALUES (?, ?)",
            (_dt.now().isoformat(timespec="seconds"), _json.dumps(result, ensure_ascii=False)))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def delete_basket_card(card_id: int, db_path: _DbPath = None) -> bool:
    conn = _connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hongguo_basket_cards ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, payload_json TEXT)")
        cur = conn.execute("DELETE FROM hongguo_basket_cards WHERE id=?", (int(card_id),))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def list_basket_cards(limit: int = 5, db_path: _DbPath = None) -> List[Dict[str, Any]]:
    import json as _json
    conn = _connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hongguo_basket_cards ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, payload_json TEXT)")
        rows = conn.execute(
            "SELECT id, created_at, payload_json FROM hongguo_basket_cards "
            "ORDER BY id DESC LIMIT ?", (max(1, min(limit, 20)),)).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        try:
            payload = _json.loads(r[2])
        except (ValueError, TypeError):
            continue
        out.append({"card_id": r[0], "created_at": r[1], **payload})
    return out


def evidence_items(terms: Optional[List[str]] = None, limit: int = 15,
                   db_path: _DbPath = None) -> Dict[str, Any]:
    """跨 5 榜最新快照的结构化证据（熔炼/对话共用）。terms 按标签/分类/剧名过滤。"""
    terms = [str(t).strip() for t in (terms or []) if str(t).strip()]
    items: List[Dict[str, Any]] = []
    dates = []
    for key in SIGNAL_BOARDS:
        board = get_board(key, sort="growth", db_path=db_path)
        if board.get("date"):
            dates.append(board["date"])
        for it in board.get("items", []):
            hay = " ".join([str(it.get("title") or ""), str(it.get("category") or ""),
                            " ".join(it.get("tags") or [])])
            if terms and not any(t in hay for t in terms):
                continue
            items.append({
                "book_id": it.get("book_id") or "",
                "source": f"红果信号/{SIGNAL_BOARDS[key]['name']}",
                "snapshot_date": board.get("date"),
                "title": it.get("title"), "heat": it.get("heat"), "rank": it.get("rank"),
                "is_new": it.get("is_new"), "heat_growth_pct": it.get("heat_growth_pct"),
                "tags": it.get("tags") or [], "category": it.get("category"),
                "original_book_name": it.get("original_book_name") or "",
                "audience_gender": it.get("audience_gender") or "unknown",
            })
    # 同剧多榜去重：保留增速最高一条，来源合并，避免重复占位挤掉真信号
    by_key: Dict[str, Dict[str, Any]] = {}
    for it in items:
        k = str(it.get("book_id") or it.get("title") or "")
        cur = by_key.get(k)
        if cur is None:
            by_key[k] = it
        else:
            if it["source"] not in cur["source"]:
                cur["source"] = cur["source"] + "+" + it["source"].split("/")[-1]
            if (it.get("heat_growth_pct") or -10**9) > (cur.get("heat_growth_pct") or -10**9):
                keep_source = cur["source"]
                by_key[k] = {**it, "source": keep_source}
    items = list(by_key.values())
    items.sort(key=lambda x: (x.get("heat_growth_pct") is None,
                              -(x.get("heat_growth_pct") or 0), -(x.get("heat") or 0)))
    return {
        "items": items[:limit],
        "snapshot_date": max(dates) if dates else None,
        "has_data": bool(items),
        "terms": terms,
    }


def evidence_block(terms: Optional[List[str]] = None, limit: int = 15,
                   include_cards: bool = True, db_path: _DbPath = None) -> str:
    """给模型的结构化证据块：来源标注+差异化要求随行；无数据明说。"""
    ev = evidence_items(terms=terms, limit=limit, db_path=db_path)
    cards = list_basket_cards(limit=3, db_path=db_path) if include_cards else []
    # 选题卡只带近 14 天的，旧卡不再永久注入（用户可在扫榜页删除）
    from datetime import datetime as _dt2, timedelta as _td2
    _cutoff = (_dt2.now() - _td2(days=14)).isoformat()
    cards = [c for c in cards if str(c.get("created_at") or "") >= _cutoff]
    if not ev["has_data"] and not cards:
        return ("【红果短剧/漫剧信号】当前无红果快照数据（需在扫榜页连接短剧创作者账号并同步），"
                "本轮没有跨媒介信号证据，严禁编造红果剧名/热度/增速。")
    _today = _date.today().isoformat()
    _stale = bool(ev["snapshot_date"] and ev["snapshot_date"] < _today)
    lines = [f"【红果短剧/漫剧信号证据（快照日 {ev['snapshot_date'] or '无'}"
             + ("，非今日快照，信号已过期、引用须标注日期" if _stale else "")
             + "，跨媒介题材先行指标，只作选题灵感）】"]
    for it in ev["items"]:
        extra = []
        if it.get("is_new"):
            extra.append("今日新上榜" if it.get("snapshot_date") == _today
                         else f"{it.get('snapshot_date')} 新上榜")
        if it.get("heat_growth_pct") is not None:
            extra.append(f"热度增速{it['heat_growth_pct']:+.1f}%")
        if it.get("original_book_name"):
            extra.append(f"关联原著《{it['original_book_name']}》")
        lines.append(
            f"- [{it['source']}] 《{it['title']}》第{it['rank']}名 热度{it['heat']} "
            f"{it.get('category') or ''} {'、'.join(it['tags'][:4])}"
            + (f"（{'；'.join(extra)}）" if extra else ""))
    for c in cards:
        card = c.get("card") or {}
        lines.append(
            f"【灵感篮选题卡#{c.get('card_id')}（{c.get('created_at')}，作者在扫榜页显式生成）】"
            f"{card.get('motif', '')}；{card.get('pleasure_structure', '')}；"
            f"{card.get('pacing', '')}；{card.get('first_three_chapters_hook', '')}")
        diff = c.get("differentiation_checklist") or []
        if diff:
            lines.append("差异化清单（采用此卡必须逐项落实）："
                         + "；".join(f"{d.get('dimension')}：{d.get('requirement')}" for d in diff))
    lines.append("采用纪律：红果信号只提炼母题/爽点结构/节奏，世界观/主角身份关系/核心机制/"
                 "关键桥段至少多项与源剧不同；引用时标注来源榜与快照日，不宣称过签或流量。")
    return "\n".join(lines)


def resolve_basket_items(items: List[Dict[str, Any]], db_path: _DbPath = None) -> List[Dict[str, Any]]:
    """篮子条目来源校验：book_id 必须存在于任一信号榜最新快照，
    且以快照条目为准（客户端传的热度/剧名不作数，防伪造信号落库注入）。"""
    by_id: Dict[str, Dict[str, Any]] = {}
    for key in SIGNAL_BOARDS:
        board = get_board(key, db_path=db_path)
        for it in board.get("items", []):
            by_id.setdefault(str(it.get("book_id") or ""), it)
    resolved = []
    for it in items or []:
        bid = str((it or {}).get("book_id") or "")
        if not bid or bid not in by_id:
            raise ValueError("灵感篮条目不在红果快照中，请先同步榜单后从榜单勾选（不接受手填信号）")
        resolved.append(by_id[bid])
    return resolved

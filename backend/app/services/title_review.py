"""起书名评测层：榜池画像抽样 → 虚拟读者投票 → 与本地结构分融合（T-199）。

为什么单独成服务：incubate.py 已有 4200 行，评测层要能被 pytest 直接导入（不经 FastAPI），
也要能被别的入口复用；LLM 调用走注入的 ask 回调，所以本模块零网络依赖、可离线复算。

数据支撑纪律（用户 2026-10-28 裁定，逐条可验证）：
1. 人设只由榜池**真实存在**的列推出来：rank / category / words / status / tags / name / gender。
   weekly_clicks / heat / heat_trend / rating / collection_count 是我们自己填过的旧列
   （T-107 已判为假数据并删掉写入），**禁止**参与人设与权重 —— SQL 只按 USABLE_COLUMNS
   白名单取列，永不 select *。
2. 语料不足即明确不可用：空表 pool_empty / 样本 <30 本或分类 <3 个 pool_too_small /
   快照超 30 天 pool_stale。不可用时**不返回任何 voters/tally**（不造票、不编人设）。
3. 抽样分层 category × words_band × rank_band，固定 seed，两次跑出的人设逐字相同。
   人设不随机漂移是"票数可回归"的前提。
4. 语料里没有的维度就留空并写明来源：没有年龄列就不给 age_band（None + provenance 说明），
   不拿"18-24 岁"这种编出来的数字充数。

融合口径（权重取值依据见 docs/audit/T-199-起名机制改造.md）：
    final = 0.6 * 本地结构分 + 0.4 * 归一化票数
结构分是榜上 2210 本实测分布算出来的客观量（可复算、可回归），票是 6 个抽样画像的主观代理
（样本小、方差大）；而且撞梗/相似度不合格的候选**先被闸门排除**，票救不回来 ——
所以权重只决定"合格候选之间谁排前面"，不决定"谁能进推荐"。
"""

from __future__ import annotations

import json
import os
import random
import re
import sqlite3
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# ---------- 语料纪律常量 ----------

#: 允许参与人设与权重的列（真实存在、且不是我们自己灌过的假指标）
USABLE_COLUMNS: Tuple[str, ...] = (
    "rank", "category", "words", "status", "tags", "name", "gender", "updated_at",
)

#: 明确禁止参与计算的列：历史上是我们自己写入的假数据（T-107）
FORBIDDEN_COLUMNS: Tuple[str, ...] = (
    "weekly_clicks", "heat", "heat_trend", "rating", "collection_count",
)

POOL_MIN_BOOKS = 30
POOL_MIN_CATEGORIES = 3
POOL_MAX_AGE_DAYS = 30
DEFAULT_SEED = 20261028
DEFAULT_VOTER_COUNT = 6

#: 融合权重（0.6 / 0.4）—— 取值依据写在 docs/audit/T-199-起名机制改造.md「权重取值依据」。
W_LOCAL = 0.6
W_VOTE = 0.4

WORDS_BANDS: Tuple[Tuple[int, Optional[int], str], ...] = (
    (0, 300_000, "30 万字以下"),
    (300_000, 1_000_000, "30-100 万字"),
    (1_000_000, 3_000_000, "100-300 万字"),
    (3_000_000, None, "300 万字以上"),
)
RANK_BANDS: Tuple[Tuple[int, Optional[int], str], ...] = (
    (1, 50, "前 50 名"),
    (51, 100, "51-100 名"),
    (101, None, "100 名以后"),
)

TITLE_ONLY_MODE = "title_only"
TITLE_INTRO_MODE = "title_intro"
VOTE_MODES = (TITLE_ONLY_MODE, TITLE_INTRO_MODE)

#: title_intro 的决策优先级写死（借竞品机制，文案是我们自己的）
MODE_WEIGHT_LINE = "决策优先级（写死，不许改）：书名吸引力 > 简介吸引力 > 类型偏好。"

_CAND_LINE = re.compile(r"^候选 (\d+)：《(.+?)》(?:｜简介：(.+))?$", re.M)


def _row_iter(rows: Sequence[Sequence[Any]], columns: Sequence[str]) -> Iterable[Dict[str, Any]]:
    return (dict(zip(columns, row)) for row in rows)


def _parse_ts(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt, cut in (("%Y-%m-%d %H:%M:%S.%f", 26), ("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(text[:cut], fmt)
        except ValueError:
            continue
    return None


def _band_of(value: Optional[float], bands) -> Optional[str]:
    if value is None:
        return None
    for lo, hi, label in bands:
        if value >= lo and (hi is None or value < hi):
            return label
    return None


def _connect(db_path: Optional[str] = None) -> Optional[sqlite3.Connection]:
    """只读连接。路径**每次调用时**从 app.core.paths 取，才能被测试的 monkeypatch 换掉。"""
    if db_path is None:
        from app.core import paths as _paths

        db_path = str(getattr(_paths, "CRAWLER_DB_PATH", "") or "")
    path = str(db_path or "")
    if not path or not os.path.exists(path):
        return None
    try:
        return sqlite3.connect("file:%s?mode=ro" % path.replace(os.sep, "/"), uri=True)
    except sqlite3.Error:
        return None


def board_pool_stats(
    db_path: Optional[str] = None, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """榜池可支撑性体检：有表吗、多少本、几个分类、快照多新、哪些列可用。

    返回值里的 unavailable 就是出口契约：非 None 时调用方必须**不投票**。
    """
    now = now or datetime.now()
    stats: Dict[str, Any] = {
        "pool_size": 0,
        "categories": 0,
        "columns": [],
        "newest_snapshot": None,
        "age_days": None,
        "unavailable": None,
    }
    con = _connect(db_path)
    if con is None:
        stats["unavailable"] = {"reason": "pool_empty", "pool_size": 0,
                                "detail": "榜单库不存在：先同步榜单再启用人设抽样"}
        return stats
    select_cols: List[str] = []
    try:
        cols = {str(r[1]) for r in con.execute("pragma table_info(ranking_books)")}
        select_cols = [c for c in USABLE_COLUMNS if c in cols]
        stats["columns"] = select_cols
        if "name" not in cols:
            stats["unavailable"] = {"reason": "pool_empty", "pool_size": 0,
                                    "detail": "榜单库里没有 ranking_books.name 列"}
            return stats
        rows = con.execute(
            "select %s from ranking_books" % ", ".join('"%s"' % c for c in select_cols)
        ).fetchall()
    except sqlite3.Error as exc:
        stats["unavailable"] = {"reason": "pool_empty", "pool_size": 0,
                                "detail": "榜单库不可查询：%s" % exc}
        return stats
    finally:
        con.close()
    records = [r for r in _row_iter(rows, select_cols) if str(r.get("name") or "").strip()]
    stats["pool_size"] = len(records)
    stats["categories"] = len({
        str(r.get("category") or "").strip() for r in records if str(r.get("category") or "").strip()
    })
    newest = None
    for r in records:
        ts = _parse_ts(r.get("updated_at"))
        if ts and (newest is None or ts > newest):
            newest = ts
    stats["newest_snapshot"] = newest.strftime("%Y-%m-%d %H:%M") if newest else None
    stats["age_days"] = round((now - newest).total_seconds() / 86400.0, 1) if newest else None
    if stats["pool_size"] <= 0:
        stats["unavailable"] = {"reason": "pool_empty", "pool_size": 0,
                                "detail": "榜单里 0 本书：没有读者画像可用"}
    elif stats["pool_size"] < POOL_MIN_BOOKS or stats["categories"] < POOL_MIN_CATEGORIES:
        stats["unavailable"] = {
            "reason": "pool_too_small",
            "pool_size": stats["pool_size"],
            "categories": stats["categories"],
            "detail": "榜池只有 %d 本 / %d 个分类，低于 %d 本 & %d 个分类的抽样下限" % (
                stats["pool_size"], stats["categories"], POOL_MIN_BOOKS, POOL_MIN_CATEGORIES),
        }
    elif newest is None:
        stats["unavailable"] = {"reason": "pool_stale", "pool_size": stats["pool_size"],
                                "detail": "榜单快照没有时间戳，无法判断新旧"}
    elif stats["age_days"] is not None and stats["age_days"] > POOL_MAX_AGE_DAYS:
        stats["unavailable"] = {
            "reason": "pool_stale",
            "pool_size": stats["pool_size"],
            "detail": "最新快照 %s，已过去 %.0f 天（上限 %d 天）" % (
                stats["newest_snapshot"], stats["age_days"], POOL_MAX_AGE_DAYS),
        }
    return stats


def _load_pool_rows(db_path: Optional[str] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """按 USABLE_COLUMNS 白名单取行（不 select *，不碰 FORBIDDEN_COLUMNS）"""
    con = _connect(db_path)
    if con is None:
        return [], []
    try:
        cols = {str(r[1]) for r in con.execute("pragma table_info(ranking_books)")}
        usable = [c for c in USABLE_COLUMNS if c in cols]
        rows = con.execute(
            "select %s from ranking_books" % ", ".join('"%s"' % c for c in usable)
        ).fetchall()
    except sqlite3.Error:
        return [], []
    finally:
        con.close()
    records = [r for r in _row_iter(rows, usable) if str(r.get("name") or "").strip()]
    # 排序是"可复现"的一部分：同一份库无论查询顺序如何，人设都按同一顺序生成
    records.sort(key=lambda r: (str(r.get("category") or ""), str(r.get("rank") or 0),
                                str(r.get("name") or "")))
    return records, usable


def build_personas(
    stats: Dict[str, Any],
    count: int = DEFAULT_VOTER_COUNT,
    seed: int = DEFAULT_SEED,
    personas_source: str = "board_corpus",
    brief: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """分层抽样生成读者画像。**确定性**：同一份榜池 + 同一个 seed，逐字相同。

    分层维度全部来自真实列：category（阅读口味）× words_band（体量）× rank_band（翻榜深度）。
    身份/性别/年龄的口径见 persona["provenance"]，没有真实来源的一律 None + 说明。
    """
    brief = brief or {}
    source = str(personas_source or "board_corpus")
    if source == "fixed":
        return _fixed_personas(count)
    empty_source = {
        "kind": "board_corpus",
        "pool_size": stats.get("pool_size", 0),
        "seed": seed,
        "synthetic": False,
    }
    if stats.get("unavailable"):
        return {"personas": [], "persona_source": empty_source,
                "unavailable": dict(stats["unavailable"])}
    records, _cols = _load_pool_rows(db_path)
    if not records:
        return {"personas": [], "persona_source": empty_source,
                "unavailable": {"reason": "pool_empty", "pool_size": 0,
                                "detail": "榜单里 0 本书：没有读者画像可用"}}
    # ---- 分层：category × words_band × rank_band ----
    strata: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for r in records:
        cat = str(r.get("category") or "").strip() or "未分类"
        words = r.get("words")
        try:
            words_v = float(words) if words not in (None, "") else None
        except (TypeError, ValueError):
            words_v = None
        wb = _band_of(words_v, WORDS_BANDS) or "体量未知"
        try:
            rank_v = float(r.get("rank")) if r.get("rank") not in (None, "") else None
        except (TypeError, ValueError):
            rank_v = None
        rb = _band_of(rank_v, RANK_BANDS) or "位置未知"
        strata.setdefault((cat, wb, rb), []).append(r)
    keys = sorted(strata.keys(), key=lambda k: (-len(strata[k]), k))
    random.Random(seed).shuffle(keys)
    # 分层轮转：让 6 个人设尽量落在不同层，而不是全挤在最大那一层
    ordered: List[Tuple[str, str, str]] = []
    idx = 0
    while len(ordered) < count and keys:
        ordered.append(keys[idx % len(keys)])
        idx += 1
    # ---- 语料里真实存在的性别分布（列不存在就留空，不编） ----
    gender_counts: Dict[str, int] = {}
    for r in records:
        g = str(r.get("gender") or "").strip()
        if g:
            gender_counts[g] = gender_counts.get(g, 0) + 1
    gender_slot: List[Optional[str]] = [None] * count
    if gender_counts:
        total = sum(gender_counts.values())
        male = gender_counts.get("male", 0) + gender_counts.get("男", 0)
        female = gender_counts.get("female", 0) + gender_counts.get("女", 0)
        n_male = int(round(count * male / total)) if total else 0
        n_male = max(0, min(count, n_male))
        for i in range(count):
            gender_slot[i] = "男" if i < n_male else "女"
    status_counts: Dict[str, int] = {}
    for r in records:
        s = str(r.get("status") or "").strip()
        if s:
            status_counts[s] = status_counts.get(s, 0) + 1
    identity_tail = "追更党" if status_counts.get("连载中", 0) >= status_counts.get("已完结", 0) else "补完党"
    personas: List[Dict[str, Any]] = []
    for i, key in enumerate(ordered):
        cat, wb, rb = key
        personas.append({
            "id": "v%d" % (i + 1),
            "identity": "%s · %s · %s 的%s" % (cat, wb, rb, identity_tail),
            "taste": [cat, wb, rb],
            "age_band": None,
            "gender": gender_slot[i],
            "stratum": {"category": cat, "words_band": wb, "rank_band": rb,
                        "books": len(strata[key])},
            "constraints": [cat, wb, rb],
            "provenance": {
                "identity": "rank/category/words/status 分层抽样",
                "taste": "category × words_band × rank_band（真实列）",
                "gender": ("gender 列计数：" + ", ".join("%s=%d" % (k, v) for k, v in sorted(gender_counts.items())))
                          if gender_counts else "榜池没有 gender 列：不设性别，不编造",
                "age_band": "榜池没有年龄列：留空，不编造",
            },
            "synthetic": False,
        })
    dist_cat: Dict[str, int] = {}
    dist_wb: Dict[str, int] = {}
    dist_rb: Dict[str, int] = {}
    for (cat, wb, rb), bucket in strata.items():
        dist_cat[cat] = dist_cat.get(cat, 0) + len(bucket)
        dist_wb[wb] = dist_wb.get(wb, 0) + len(bucket)
        dist_rb[rb] = dist_rb.get(rb, 0) + len(bucket)
    source_block = dict(empty_source)
    source_block["distributions"] = {
        "category": dict(sorted(dist_cat.items(), key=lambda kv: -kv[1])[:8]),
        "words_band": dict(sorted(dist_wb.items(), key=lambda kv: -kv[1])),
        "rank_band": dict(sorted(dist_rb.items(), key=lambda kv: -kv[1])),
    }
    source_block["columns_used"] = list(USABLE_COLUMNS)
    source_block["brief_channel"] = str(brief.get("channel") or "")
    return {"personas": personas, "persona_source": source_block, "unavailable": None}


def _fixed_personas(count: int) -> Dict[str, Any]:
    """固定人设：**只给离线对照用**，输出里必须带 synthetic=True，默认路径不用它。"""
    base = [
        ("男频老书虫", "都市高武", "100-300 万字", "前 50 名", "男"),
        ("女频追更党", "古代言情", "30-100 万字", "51-100 名", "女"),
        ("泛读到爽党", "都市脑洞", "30 万字以下", "前 50 名", "男"),
        ("卡文弃书党", "科幻末世", "30-100 万字", "100 名以后", "女"),
        ("数据流读者", "游戏体育", "100-300 万字", "51-100 名", "男"),
        ("慢热耐受党", "东方仙侠", "300 万字以上", "前 50 名", "女"),
    ]
    personas = []
    for i in range(count):
        ident, cat, wb, rb, gender = base[i % len(base)]
        personas.append({
            "id": "v%d" % (i + 1),
            "identity": ident,
            "taste": [cat, wb, rb],
            "age_band": None,
            "gender": gender,
            "stratum": {"category": cat, "words_band": wb, "rank_band": rb, "books": 0},
            "constraints": [cat, wb, rb],
            "provenance": {"identity": "固定人设表（synthetic）", "taste": "固定人设表（synthetic）",
                           "gender": "固定人设表（synthetic）", "age_band": "固定人设表（synthetic）"},
            "synthetic": True,
        })
    return {
        "personas": personas,
        "persona_source": {"kind": "fixed", "pool_size": 0, "seed": DEFAULT_SEED,
                           "synthetic": True,
                           "detail": "固定人设只作离线对照，界面不得默认用它"},
        "unavailable": None,
    }


# ---------- 投票 ----------

def _candidate_view(c: Dict[str, Any], index: int, mode: str) -> str:
    name = str(c.get("title") or c.get("name") or "").strip()
    if mode == TITLE_INTRO_MODE:
        intro = str(c.get("intro") or c.get("sell") or "").strip()
        return "候选 %d：《%s》｜简介：%s" % (index, name, intro or "（无）")
    return "候选 %d：《%s》" % (index, name)


def voter_messages(
    persona: Dict[str, Any],
    candidates: Sequence[Dict[str, Any]],
    brief: Optional[Dict[str, Any]] = None,
    mode: str = TITLE_ONLY_MODE,
    correction: bool = False,
) -> List[Dict[str, str]]:
    """一个选民看到的东西：只有候选（+ 简介），没有榜单书名、没有参考书名原文。"""
    brief = brief or {}
    mode = mode if mode in VOTE_MODES else TITLE_ONLY_MODE
    taste = "、".join(str(t) for t in (persona.get("taste") or []) if str(t).strip())
    lines = [
        "你是一位网文读者的抽样画像：%s。" % persona.get("identity", ""),
        "你的阅读偏好（来自榜池真实分布）：%s。" % (taste or "未指定"),
        "频道：%s；题材：%s；这本书的卖点：%s；核心对立：%s；世界/舞台：%s。" % (
            brief.get("channel") or "未指定", brief.get("category") or "未指定",
            brief.get("sell_point") or "未指定", brief.get("core_conflict") or "未指定",
            brief.get("hook_world") or "未指定"),
    ]
    if mode == TITLE_INTRO_MODE:
        lines.append(MODE_WEIGHT_LINE)
    else:
        lines.append("本轮只看得到书名（没有简介、没有类型），请纯粹根据书名吸引力判断。")
    lines.append("候选项：")
    for i, c in enumerate(candidates):
        lines.append(_candidate_view(c, i, mode))
    if correction:
        lines.append("上一次的理由没有体现你自己的偏好，这次必须写出来（例如「我常看 %s」）。"
                     % str((persona.get("constraints") or ["该分类"])[0]))
    lines.append(
        '只输出一个合法 JSON：{"chosenIndex": 数字, "reason": "理由（40 字以内，'
        '必须提到你自己的偏好：分类/字数带/排名段里的任意一项）"}。'
        "chosenIndex 从 0 开始。"
    )
    return [
        {"role": "system", "content": "你是网文读者抽样画像，只输出 JSON，不要解释。"},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_vote(text: str) -> Optional[Dict[str, Any]]:
    """从模型输出里取出 chosenIndex/reason（容忍围栏、裸数字、中文键名）"""
    raw = (text or "").strip()
    if not raw:
        return None
    obj: Any = None
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except (ValueError, TypeError):
                obj = None
    if isinstance(obj, list) and obj:
        obj = obj[0] if isinstance(obj[0], dict) else None
    if not isinstance(obj, dict):
        m = re.search(r"\d+", raw)
        return {"chosenIndex": int(m.group(0)), "reason": raw[:80]} if m else None
    idx = obj.get("chosenIndex", obj.get("chosen_index", obj.get("index", obj.get("选择"))))
    try:
        idx_i = int(idx)
    except (TypeError, ValueError):
        return None
    reason = str(obj.get("reason") or obj.get("理由") or "").strip()
    return {"chosenIndex": idx_i, "reason": reason[:120]}


def reason_grounded(reason: str, persona: Dict[str, Any]) -> bool:
    """理由必须落到这个人设自己的约束上（分类/字数带/排名段任一），否则就是在说空话"""
    text = str(reason or "")
    return any(str(tok) and str(tok) in text for tok in (persona.get("constraints") or []))


async def collect_votes(
    candidates: Sequence[Dict[str, Any]],
    personas: Sequence[Dict[str, Any]],
    ask: Callable[[List[Dict[str, str]]], Any],
    brief: Optional[Dict[str, Any]] = None,
    mode: str = TITLE_ONLY_MODE,
) -> Dict[str, Any]:
    """逐个画像独立投票。失败**不编票**：记 error 并从 tally 里剔除。

    ask 由调用方注入（生产是 llm_helper，测试是桩），本模块不做网络。
    """
    import asyncio

    async def one(persona: Dict[str, Any]) -> Dict[str, Any]:
        try:
            text = await ask(voter_messages(persona, candidates, brief, mode))
        except Exception as exc:  # noqa: BLE001 - 逐票失败要能降级成 unavailable
            return {"voter": persona.get("id"), "chosenIndex": None, "reason": "",
                    "error": "call_failed: %s" % exc}
        parsed = parse_vote(text if isinstance(text, str) else str(text))
        if parsed is None:
            return {"voter": persona.get("id"), "chosenIndex": None, "reason": "",
                    "error": "unparsable_output"}
        if not (0 <= parsed["chosenIndex"] < len(candidates)):
            return {"voter": persona.get("id"), "chosenIndex": None, "reason": "",
                    "error": "index_out_of_range"}
        if not reason_grounded(parsed["reason"], persona):
            # 一次纠正重试：不追问用户，也不替模型编理由
            try:
                text2 = await ask(voter_messages(persona, candidates, brief, mode, correction=True))
                parsed2 = parse_vote(text2 if isinstance(text2, str) else str(text2))
            except Exception:  # noqa: BLE001
                parsed2 = None
            if parsed2 and 0 <= parsed2["chosenIndex"] < len(candidates) \
                    and reason_grounded(parsed2["reason"], persona):
                parsed = parsed2
        return {
            "voter": persona.get("id"),
            "chosenIndex": parsed["chosenIndex"],
            "reason": parsed["reason"],
            "grounded": reason_grounded(parsed["reason"], persona),
            "error": None,
        }

    votes = list(await asyncio.gather(*[one(p) for p in personas])) if personas else []
    errors = ["%s: %s" % (v.get("voter"), v["error"]) for v in votes if v.get("error")]
    valid = [v for v in votes if v.get("error") is None]
    return {"votes": votes, "valid": valid, "errors": errors}


def cluster_reasons(reasons: Sequence[str], title: str) -> Dict[str, List[str]]:
    """理由聚簇：按"这条理由夸的是书名的哪个部件"归类（可解释、可复算）。"""
    clusters: Dict[str, List[str]] = {}
    digits = {d for d in re.findall(r"\d+", title)}
    for reason in reasons:
        tags: List[str] = []
        if any(d in reason for d in digits):
            tags.append("数字")
        if re.search(r"我|咱", title):
            tags.append("第一人称")
        if re.search(r"爽|无敌|满级|碾压|打脸|横行|登顶", reason):
            tags.append("直给爽感")
        if re.search(r"题|类|题材", reason):
            tags.append("题材契合")
        if not tags:
            tags.append("其他")
        clusters.setdefault("+".join(sorted(tags)), []).append(reason)
    return clusters


def tally_votes(
    candidates: Sequence[Dict[str, Any]],
    votes: Sequence[Dict[str, Any]],
    voter_count: int,
) -> Dict[str, Any]:
    """票数榜 + 理由聚簇。合计必须等于有效票数（测试 e 断言）"""
    per_index: Dict[int, List[str]] = {}
    for v in votes:
        idx = v.get("chosenIndex")
        if idx is None:
            continue
        per_index.setdefault(int(idx), []).append(str(v.get("reason") or ""))
    tally: List[Dict[str, Any]] = []
    for idx, reasons in sorted(per_index.items(), key=lambda kv: -len(kv[1])):
        title = str(candidates[idx].get("title") or candidates[idx].get("name") or "")
        tally.append({
            "index": idx,
            "title": title,
            "votes": len(reasons),
            "vote_share": round(len(reasons) / voter_count, 4) if voter_count else 0.0,
            "reasons": list(reasons),
            "reason_clusters": cluster_reasons(reasons, title),
        })
    return {
        "tally": tally,
        "voter_count": voter_count,
        "votes_cast": sum(t["votes"] for t in tally),
    }


# ---------- 闸门 + 融合 ----------

def _norm(text: str) -> str:
    return re.sub(r"[\s《》〈〉“”\"'、，,。.：:！!？?—\-·]", "", str(text or ""))


def one_char_diff(a: str, b: str) -> bool:
    """同名 / 一字之差（同长度只差一个字）"""
    x, y = _norm(a), _norm(b)
    if not x or not y or len(x) != len(y) or x == y:
        return False
    return sum(1 for p, q in zip(x, y) if p != q) == 1


def _char_bigrams(text: str) -> set:
    t = _norm(text)
    return {t[i:i + 2] for i in range(max(0, len(t) - 1))} or ({t} if t else set())


def similarity(a: str, b: str) -> float:
    """二元组 Jaccard：与商业基准层的撞梗口径同源（0.38 判废）"""
    A, B = _char_bigrams(a), _char_bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


REF_CLASH_THRESHOLD = 0.38


def guards_report(
    candidates: Sequence[Dict[str, Any]],
    reference_titles: Sequence[str] = (),
    board_titles: Sequence[str] = (),
    threshold: float = REF_CLASH_THRESHOLD,
) -> Dict[str, Any]:
    """撞梗/相似度硬闸门：同名、一字之差直接判负；相似度过阈值也判负。

    榜池书名只用来**判负**（榜单书是已成功过的成品，混进候选就是抄榜）。
    """
    dup_hits: List[Dict[str, Any]] = []
    ref_max = 0.0
    board_max = 0.0
    for i, c in enumerate(candidates):
        title = str(c.get("title") or c.get("name") or "")
        for ref in reference_titles:
            if _norm(title) == _norm(ref):
                dup_hits.append({"index": i, "title": title, "against": "参考书名《%s》" % ref,
                                 "kind": "同名"})
            elif one_char_diff(title, ref):
                dup_hits.append({"index": i, "title": title, "against": "参考书名《%s》" % ref,
                                 "kind": "一字之差"})
            else:
                sim = similarity(title, ref)
                ref_max = max(ref_max, sim)
                if sim >= threshold:
                    dup_hits.append({"index": i, "title": title, "against": "参考书名《%s》" % ref,
                                     "kind": "高度相似", "sim": round(sim, 4)})
        for bt in board_titles:
            if _norm(title) == _norm(bt):
                dup_hits.append({"index": i, "title": title, "against": "榜书《%s》" % bt,
                                 "kind": "同名"})
                continue
            sim = similarity(title, bt)
            board_max = max(board_max, sim)
            if sim >= threshold:
                dup_hits.append({"index": i, "title": title, "against": "榜书《%s》" % bt,
                                 "kind": "换皮", "sim": round(sim, 4)})
    blocked = sorted({int(h["index"]) for h in dup_hits})
    return {
        "dup_hit": dup_hits[:20],
        "blocked_indexes": blocked,
        "similarity": {
            "threshold": threshold,
            "reference_max": round(ref_max, 4),
            "board_max": round(board_max, 4),
            "passed": not blocked,
        },
    }


def quota_check(
    candidates: Sequence[Dict[str, Any]],
    lengths_band: Optional[Tuple[int, int]] = None,
    threshold: float = REF_CLASH_THRESHOLD,
) -> Dict[str, Any]:
    """八股配额的机器可核部分：五大公式覆盖、长度带、批内同质。

    只判**能判的**：候选没带 formula 字段就报 checked=False + 原因，不假装通过。
    """
    titles = [str(c.get("title") or c.get("name") or "") for c in candidates]
    formulas = [str(c.get("formula") or "") for c in candidates]
    mix = {"A": 0, "B": 0, "C": 0, "D": 0}
    for f in formulas:
        m = re.match(r"\s*([ABCD])", f)
        if m:
            mix[m.group(1)] += 1
    checked = bool(titles) and any(formulas)
    n = len(titles)
    missing: List[str] = []
    if not checked:
        missing.append("候选没带 formula 字段：公式配额未检查（不当作通过）")
    else:
        need_formula = 6 if n >= 12 else max(1, (n + 1) // 2)
        if sum(mix.values()) < need_formula:
            missing.append("命中五大公式 %d/%d，低于 %d" % (sum(mix.values()), n, need_formula))
        zero = [k for k, v in mix.items() if v == 0]
        if n >= 4 and zero:
            missing.append("手法覆盖缺：" + "、".join(zero))
    length_ok = None
    if lengths_band and titles:
        lo, hi = lengths_band
        inside = [t for t in titles if lo <= len(t) <= hi]
        length_ok = len(inside) >= max(1, (n + 1) // 2)
        if not length_ok:
            missing.append("落在本分类长度带 [%d,%d] 的只有 %d/%d" % (lo, hi, len(inside), n))
    homo_pairs = []
    for i in range(len(titles)):
        for j in range(i + 1, len(titles)):
            sim = similarity(titles[i], titles[j])
            if sim >= threshold:
                homo_pairs.append({"a": i, "b": j, "sim": round(sim, 4)})
    if homo_pairs:
        missing.append("批内同质 %d 对（相似度 >=%.2f 等于只给了一个方案）" % (len(homo_pairs), threshold))
    return {
        "checked": checked,
        "count": n,
        "formula_mix": mix,
        "length_band": list(lengths_band) if lengths_band else None,
        "length_ok": length_ok,
        "homogeneous_pairs": homo_pairs,
        "passed": not missing,
        "missing": missing,
    }


def fuse(
    candidates: Sequence[Dict[str, Any]],
    local: Sequence[Dict[str, Any]],
    tally: Sequence[Dict[str, Any]],
    voter_count: int,
    blocked_indexes: Sequence[int] = (),
    w_local: float = W_LOCAL,
    w_vote: float = W_VOTE,
) -> List[Dict[str, Any]]:
    """final = w_local*本地结构分 + w_vote*归一化票数。

    local 每项形如 {"index": i, "score": 5, "max_score": 7, "percentile": 84}。
    结构性不合格（撞梗/相似度闸门拦下）的候选**不参与融合**：票不能救它。
    """
    blocked = {int(i) for i in blocked_indexes}
    by_index = {int(x["index"]): x for x in local}
    votes_by_index = {int(t["index"]): t for t in tally}
    max_votes = max([int(t["votes"]) for t in tally], default=0)
    rows: List[Dict[str, Any]] = []
    for i, c in enumerate(candidates):
        title = str(c.get("title") or c.get("name") or "")
        if i in blocked:
            rows.append({
                "index": i, "title": title, "admitted": False,
                "local_score": None, "vote_norm": None, "final": None,
                "why": "闸门拦下（撞梗/高度相似）：票数不参与排序，先换掉这一条",
            })
            continue
        item = by_index.get(i) or {}
        score = item.get("score")
        max_score = item.get("max_score") or 0
        if score is None or not max_score:
            local_score = 0.0
        else:
            local_score = round(float(score) / float(max_score), 4)
        votes = int((votes_by_index.get(i) or {}).get("votes") or 0)
        vote_norm = round(votes / max_votes, 4) if max_votes else 0.0
        final = round(w_local * local_score + w_vote * vote_norm, 4)
        why = "结构分 %s/%s（%s）=%.2f × %.1f + 票数 %d/%d 归一化 %.2f × %.1f = %.3f" % (
            score if score is not None else "无基准",
            max_score or "-",
            ("榜上 %s 百分位" % item.get("percentile")) if item.get("percentile") is not None else "无百分位",
            local_score, w_local, votes, max(voter_count, 1), vote_norm, w_vote, final,
        )
        rows.append({
            "index": i, "title": title, "admitted": True,
            "local_score": local_score, "vote_norm": vote_norm, "final": final,
            "votes": votes, "why": why,
        })
    rows.sort(key=lambda r: (not r["admitted"], -(r["final"] or 0.0), r["index"]))
    for rank, row in enumerate(rows, 1):
        row["rank"] = rank
    return rows


def vote_disclaimer(pool_size: int) -> str:
    """界面文案契约：不许说"真实读者"，只能说画像抽样（N = pool_size）。"""
    return "来自 %d 本上榜书的画像抽样投票，不是真实读者" % int(pool_size)

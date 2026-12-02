# -*- coding: utf-8 -*-
"""
source_overlap.py — 仿写查重（对标原文 vs 你的稿子），纯算术、0 token

为什么需要它：`_REWRITE_SYSTEM_PROMPT` 让模型自报 `similarity_self_check: 低/中`，
但模型自评的是「我觉得像不像」，不是「撞了多少字」——它会一边输出「低」一边把原句
平移过来。思想/表达二分法下，能定性的恰恰是表达层面的重合，所以要量出来。

两项指标：
1. **最长连续相同字数**（本模块主事）：表达层面是否被整句搬走。
   阈值取自仿写提示词自己立的规矩——连读超过 30 字必须重写。
2. **专名重合**：对标书的人名/势力/功法出现在你的正文里，就是换皮没换干净的硬证据。
   专名表不另做抽取，直接从已入库的拆书结果汇总（entities / factions_analysis /
   world_building / relations / character_timelines），因此对存量拆书记录同样可用。

注意： longest-common-run 需要**对标正文**。拆书不把全文写进 cov，
但整本正文一直在 novel_assistant.db（cov.novel_id 指向它），由调用方取来传进来。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence, Tuple

# 提示词里给写作者立的规矩：连读超过 30 字必须重写
LITERAL_RISK_CHARS = 30
# 低于这个长度的连续相同，中文里属于 coincidental 重叠，不报
MIN_REPORT_RUN = 12
# 最多回传多少处片段
MAX_SPANS = 10

# 专名表里的噪声词：从拆书实体汇总时会混进这些通用概念
NOUN_STOPWORDS = {
    "主角", "男主", "女主", "系统", "反派", "配角", "路人", "读者", "作者",
    "世界观", "金手指", "本书", "该角色", "未知", "无", "组织", "势力",
}

_WS_RE = re.compile(r"\s+")


def _squeeze(text: str) -> str:
    """去掉所有空白：换行/缩进差异不该打断「连续相同」的判定。"""
    return _WS_RE.sub("", text or "")


# ══════════════════════════════════════════════════
# 一、专名表（从已入库的拆书结果汇总）
# ══════════════════════════════════════════════════

def _clean_noun(raw: str) -> str:
    """拆书实体常把名字写成「【骸骨之息】」「《紫霄剑宗》」，而去掉包裹符号才能命中：
    正文里出现的是 骸骨之息，不带括号。"""
    return raw.strip().strip("【】《》「」『』“”\"'（）() 　")


def collect_proper_nouns(cov: Dict[str, Any]) -> List[Dict[str, str]]:
    """从一本书的 coverage 汇总专名表。

    返回 [{"name","kind","from"}]，按 name 去重（先到先得，保留更具体的 kind）。
    """
    out: List[Dict[str, str]] = []
    seen: set[str] = set()

    def _add(name: Any, kind: str, src: str) -> None:
        n = _clean_noun(name) if isinstance(name, str) else ""
        if len(n) < 2 or n in seen or n in NOUN_STOPWORDS:
            return
        if _WS_RE.search(n) or len(n) > 12:
            # 带空格/超长的多半是一句描述被当成了名字，不是专名
            return
        seen.add(n)
        out.append({"name": n, "kind": kind, "from": src})

    for e in cov.get("entities") or []:
        if isinstance(e, dict):
            _add(e.get("name"), str(e.get("kind") or "实体"), "entities")
    for f in cov.get("factions_analysis") or []:
        if isinstance(f, dict):
            _add(f.get("name"), "势力", "factions_analysis")
    for w in cov.get("world_building") or []:
        if isinstance(w, dict):
            _add(w.get("rule_name"), "设定", "world_building")
    for r in cov.get("relations") or []:
        if isinstance(r, dict):
            _add(r.get("from"), "实体", "relations")
            _add(r.get("to"), "实体", "relations")
    for name in (cov.get("character_timelines") or {}):
        _add(name, "角色", "character_timelines")
    rep = cov.get("report") or {}
    gf = rep.get("golden_finger") or {}
    if isinstance(gf, dict):
        _add(gf.get("name"), "金手指", "report.golden_finger")

    return out


def find_noun_hits(draft: str, nouns: Sequence[Dict[str, str]]) -> List[Dict[str, Any]]:
    """稿子里出现了哪些对标专名，各出现几次、首次出现在什么上下文。"""
    text = draft or ""
    hits: List[Dict[str, Any]] = []
    for item in nouns:
        name = item["name"]
        cnt = text.count(name)
        if not cnt:
            continue
        at = text.find(name)
        hits.append({
            "name": name,
            "kind": item.get("kind", ""),
            "from": item.get("from", ""),
            "count": cnt,
            "context": _context(text, at, name),
        })
    hits.sort(key=lambda h: -h["count"])
    return hits


def _context(text: str, pos: int, needle: str, window: int = 18) -> str:
    lo = max(0, pos - window)
    hi = min(len(text), pos + len(needle) + window)
    return ("…" if lo > 0 else "") + text[lo:hi].replace("\n", " ") + ("…" if hi < len(text) else "")


# ══════════════════════════════════════════════════
# 二、最长连续相同字数
# ══════════════════════════════════════════════════

def find_common_runs(
    draft: str,
    source: str,
    *,
    min_len: int = MIN_REPORT_RUN,
    max_spans: int = MAX_SPANS,
) -> List[Dict[str, Any]]:
    """找出稿子与对标原文的连续相同片段（≥ min_len 字），按长度降序。

    做法：以较小的稿子建 n-gram 索引，扫原文定位种子后向两边扩展。
    只扫一遍原文，300 万字级也在一秒量级——用二分+全量切片会退化到几十秒。
    """
    a = _squeeze(draft)   # 稿子（建索引侧）
    b = _squeeze(source)  # 原文（扫描侧）
    if min_len < 2 or len(a) < min_len or len(b) < min_len:
        return []

    index: Dict[str, int] = {}
    for i in range(len(a) - min_len + 1):
        index.setdefault(a[i:i + min_len], i)
    if not index:
        return []

    spans: List[Tuple[int, int, int]] = []  # (len, draft_pos, src_pos)
    claimed: List[Tuple[int, int]] = []      # 已报告的原文区间，避免重复计同一处
    m = len(b)
    for j in range(m - min_len + 1):
        i0 = index.get(b[j:j + min_len])
        if i0 is None:
            continue
        if any(lo <= j < hi for lo, hi in claimed):
            continue
        # 向左扩
        i, k = i0, j
        while i > 0 and k > 0 and a[i - 1] == b[k - 1]:
            i -= 1
            k -= 1
        # 向右扩
        i2, k2 = i0 + min_len - 1, j + min_len - 1
        while i2 + 1 < len(a) and k2 + 1 < m and a[i2 + 1] == b[k2 + 1]:
            i2 += 1
            k2 += 1
        length = i2 - i + 1
        if length >= min_len:
            spans.append((length, i, k))
            claimed.append((k, k2 + 1))

    spans.sort(key=lambda x: -x[0])
    return [
        {
            "length": ln,
            "text": a[i:i + ln],
            "draft_pos": i,
            "source_pos": k,
        }
        for ln, i, k in spans[:max_spans]
    ]


# ══════════════════════════════════════════════════
# 三、总入口
# ══════════════════════════════════════════════════

def check_draft(
    draft: str,
    *,
    sources: Sequence[Dict[str, Any]],
    min_run: int = MIN_REPORT_RUN,
    risk_run: int = LITERAL_RISK_CHARS,
) -> Dict[str, Any]:
    """对多本对标书做一次仿写查重。

    sources: [{"book":"书名", "text":对标正文(可空), "nouns":[{name,kind,from}](可空)}]
    返回 guard 口径的结论。text/nouns 都缺的书会进「未检测」而不是静默算通过——
    没有比对标原文就没有结论，报 pass 是假绿。
    """
    per_book: List[Dict[str, Any]] = []
    unchecked: List[str] = []
    worst_run = 0
    noun_hit_total: List[Dict[str, Any]] = []

    for src in sources:
        book = str(src.get("book") or "未命名")
        text = src.get("text") or ""
        nouns = src.get("nouns") or []
        entry: Dict[str, Any] = {"book": book}
        checked = False

        if text:
            runs = find_common_runs(draft, text, min_len=min_run)
            longest = runs[0]["length"] if runs else 0
            entry["runs"] = runs[:5]
            entry["longest_run"] = longest
            entry["overlap_chars"] = sum(r["length"] for r in runs)
            worst_run = max(worst_run, longest)
            checked = True
        else:
            entry["runs"] = []
            entry["longest_run"] = None

        if nouns:
            hits = find_noun_hits(draft, nouns)
            entry["noun_hits"] = hits
            entry["noun_total"] = len(nouns)
            noun_hit_total.extend(
                {**h, "book": book} for h in hits if h["kind"] != "设定"
            )
            checked = True
        else:
            entry["noun_hits"] = []
            entry["noun_total"] = 0

        if not checked:
            unchecked.append(book)
        per_book.append(entry)

    hard_nouns = [h for h in noun_hit_total if h["count"] >= 2]
    if not sources:
        # 跑在默认守卫模式里时最容易撞这个：一个来源都没传，各项指标天然为 0。
        # 报 pass 等于「没查 = 没问题」，那是假绿。
        return {
            "guard": "source_overlap",
            "status": "warning",
            "score": 60,
            "max_score": 100,
            "metrics": {
                "longest_run": None, "risk_run": risk_run, "noun_hits": [],
                "noun_hit_count": 0, "per_book": [], "unchecked_books": [],
            },
            "findings": [{
                "level": "warning",
                "category": "source_overlap_no_target",
                "message": "未传入对标来源，本次未做查重——未检测不等于通过",
            }],
            "summary": "仿写查重：未传入对标来源，未检测",
        }
    if worst_run >= risk_run:
        status = "fail"
    elif worst_run >= min_run or hard_nouns:
        status = "warning"
    elif unchecked:
        status = "warning"
    else:
        status = "pass"

    findings: List[Dict[str, Any]] = []
    if worst_run >= risk_run:
        findings.append({
            "level": "error",
            "category": "source_overlap",
            "message": f"与对标原文存在 {worst_run} 字连续相同（规矩是连读超过 {risk_run} 字必须重写）",
        })
    elif worst_run >= min_run:
        findings.append({
            "level": "warning",
            "category": "source_overlap",
            "message": f"与对标原文最长连续相同 {worst_run} 字，尚未越过 {risk_run} 字红线，建议改写",
        })
    if hard_nouns:
        top = "、".join(f"「{h['name']}」×{h['count']}" for h in hard_nouns[:6])
        findings.append({
            "level": "error" if len(hard_nouns) >= 3 else "warning",
            "category": "source_noun",
            "message": f"对标书专名出现在正文里（换皮没换干净的硬证据）：{top}",
        })
    if unchecked:
        findings.append({
            "level": "warning",
            "category": "source_overlap_unchecked",
            "message": f"《{'》《'.join(unchecked)}》没有可比对正文（本地无留存全文），本次未检测——"
                       "未检测不等于通过",
        })

    return {
        "guard": "source_overlap",
        "status": status,
        "score": _score(worst_run, len(hard_nouns), bool(unchecked)),
        "max_score": 100,
        "metrics": {
            "longest_run": worst_run,
            "risk_run": risk_run,
            "noun_hits": noun_hit_total[:20],
            "noun_hit_count": len(hard_nouns),
            "per_book": per_book,
            "unchecked_books": unchecked,
        },
        "findings": findings,
        "summary": _summary(worst_run, risk_run, len(hard_nouns), len(unchecked)),
    }


def _score(worst_run: int, noun_hits: int, has_unchecked: bool) -> int:
    """把两项指标压成 0–100 一个分——只用于守卫总览，明细看 metrics。"""
    if worst_run >= LITERAL_RISK_CHARS * 2:
        base = 20
    elif worst_run >= LITERAL_RISK_CHARS:
        base = 50
    elif worst_run >= MIN_REPORT_RUN:
        base = 78
    else:
        base = 100
    base -= min(25, noun_hits * 5)
    if has_unchecked:
        base = min(base, 85)
    return max(0, base)


def _summary(worst_run: int, risk_run: int, noun_hits: int, unchecked: int) -> str:
    bits = [f"最长连续相同 {worst_run} 字（红线 {risk_run}）", f"专名命中 {noun_hits} 个"]
    if unchecked:
        bits.append(f"{unchecked} 本无正文可比对")
    return "仿写查重：" + "，".join(bits)

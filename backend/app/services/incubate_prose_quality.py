"""incubate_prose_quality.py — 孵化成品的"质感"评估（第三道门的判分入口）

为什么要有这条链：机械门只查"填没填"，AI 门只查"自不自洽"。一部实测 25 处设定腔套话、
抽象词密度是真人正文 5.5 倍的拼贴方案，两道门都给绿灯（2026-09-24 复盘）。本模块把已有
的质感守卫 + 仿写查重 + 书名撞梗合成一份黄牌清单。

约定：
- **只提示，不阻断**（用户 2026-09-24 拍定）。所以本模块不返回 passed/blocking。
- **零 token**：全部本地计算，任何时候可跑，不产生调用费用。
- **没有输入就不给分**：内容不足、没有对标来源时显式标 skipped/未检测，绝不返回 pass 或满分。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional, Sequence

from app.services.guards.human_texture_quality import (
    CLICHE_FIX_HINTS,
    run_cliche_sentence_check,
    run_emotion_summary_check,
    run_prompt_specificity_check,
)
from app.services.source_overlap import check_draft

# 少于此字数不做判定：三格空模板也能算出"很低"的密度，那是噪声不是结论
MIN_CHARS = 200
# 书名撞梗阈值：与前端 utils/titleClashCheck.ts 同一口径（bigram Dice + ≥4 字连续片段加成）
TITLE_DICE_FAIL = 0.38
_PUNCT_RE = re.compile(r"[《》【】\s：:，,。.!！?？…·—\-「」『』“”\"'（）()]")


def _clean(s: str) -> str:
    return _PUNCT_RE.sub("", s or "")


def _bigrams(s: str) -> set:
    t = _clean(s)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _dice(a: str, b: str) -> float:
    A, B = _bigrams(a), _bigrams(b)
    if not A or not B:
        return 0.0
    return 2 * len(A & B) / (len(A) + len(B))


def _has_long_run(a: str, b: str, min_len: int = 4) -> bool:
    ca, cb = _clean(a), _clean(b)
    return any(cb.find(ca[i:i + min_len]) >= 0 for i in range(len(ca) - min_len + 1))


def _card(key: str, name: str, status: str, score: Optional[int], headline: str,
          evidence: Sequence[str] = (), metrics: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "key": key, "name": name, "status": status,
        "score": score, "headline": headline,
        "evidence": [str(e)[:60] for e in list(evidence)[:5]],
        "metrics": metrics or {},
    }


def _from_guard(key: str, name: str, raw: Dict[str, Any], headline: str) -> Dict[str, Any]:
    ev = [e for f in raw.get("flags", []) for e in (f.get("evidence") or [])]
    return _card(key, name, raw["status"], raw["score"], headline, ev, raw.get("metrics", {}))


def _worst_label(fields: Dict[str, str]) -> str:
    """定位到最烂的那一格：只报全案总分，作者不知道该改哪儿。"""
    worst, ratio = "", 0.0
    for label, text in fields.items():
        t = str(text or "").strip()
        if len(t) < 80:
            continue
        c = run_cliche_sentence_check(t, 1)["metrics"]
        s = run_prompt_specificity_check(t, 1)["metrics"]
        r = max(c["per_kilo"] / max(c["fail_threshold"], 1e-9),
                s["abstract_per_kilo"] / max(s["fail_threshold"], 1e-9))
        if r > ratio:
            worst, ratio = label, r
    return worst


def _title_clash_card(probe: str, titles: Sequence[str]) -> Dict[str, Any]:
    """书名撞梗与"内容够不够多"无关：10 个字也足够判同名复读。"""
    sims = sorted(
        ((_dice(probe, t) + (0.08 if _has_long_run(probe, t) else 0.0), t) for t in titles),
        key=lambda x: -x[0],
    )
    best_sim, best_title = sims[0] if sims else (0.0, "")
    status = "fail" if best_sim >= TITLE_DICE_FAIL else "pass"
    return _card(
        "title_clash", "书名撞梗", status,
        0 if status == "fail" else 100,
        f"与素材《{best_title}》相似度 {best_sim:.2f}，超阈值 {TITLE_DICE_FAIL}——书名基本是换字复读"
        if status == "fail" else
        f"与 {len(titles)} 本素材书名最高相似度 {best_sim:.2f}（阈值 {TITLE_DICE_FAIL}）",
        [] if status == "pass" else [f"《{probe}》 ↔ 《{best_title}》"],
        {"best_sim": round(best_sim, 3), "best_title": best_title, "threshold": TITLE_DICE_FAIL},
    )


def assess_prose_quality(
    fields: Dict[str, str],
    source_blurbs: Iterable[str] = (),
    source_titles: Optional[Sequence[str]] = None,
    blurb_kind: str = "intro",
) -> Dict[str, Any]:
    """把孵化蓝图跑一遍本地质感检测，返回黄牌清单（不阻断）。

    blurb_kind: "intro" = 手上只有榜单简介；"full" = 有对标正文。
    只有简介时报"最长连续相同 0 字"是必然结果，不能算一次干净的查重。
    """
    labels = {k: str(v or "").strip() for k, v in (fields or {}).items() if str(v or "").strip()}
    text = "\n".join(f"{k}：{v}" for k, v in labels.items())
    chars = len(text)
    blurbs = [str(b or "").strip() for b in (source_blurbs or []) if str(b or "").strip()]
    titles = [str(t or "").strip() for t in (source_titles or []) if str(t or "").strip()]
    notes: list[str] = []

    if chars < MIN_CHARS:
        short_cards = [_title_clash_card(labels.get("书名", ""), titles)] if titles else []
        if titles and any(c["status"] == "fail" for c in short_cards):
            notes.append("内容太少，总分不做判定；但书名这一项已经能定罪")
        return {
            "score": None, "chars": chars, "cards": short_cards, "worst_label": "",
            "fix_hints": {},  # 密度类判定没跑，就没有"扣在哪一类"可说
            "notes": [f"可检测内容不足 {MIN_CHARS} 字（当前 {chars} 字），密度类判定不启用——未检测不等于通过"] + notes,
        }

    cards: list[Dict[str, Any]] = []

    cl = run_cliche_sentence_check(text, 1)
    cards.append(_from_guard(
        "cliche_sentence", "陈词滥调", cl,
        f"设定腔套话 {cl['metrics']['hits']} 处 = {cl['metrics']['per_kilo']}/千字"
        f"（真人正文 p99 为 {cl['metrics']['corpus_p99']}/千字）",
    ))
    # 扣了哪一类，就必须答"那换成什么"——只报类名的黄牌新手看不懂
    fix_hints = {
        label: CLICHE_FIX_HINTS[label]
        for label in (cl["metrics"].get("by_pattern") or {})
        if label in CLICHE_FIX_HINTS
    }
    sp = run_prompt_specificity_check(text, 1)
    cards.append(_from_guard(
        "prompt_specificity", "具体度", sp,
        f"抽象词 {sp['metrics']['abstract_per_kilo']}/千字＝真人正文 p99 的 {sp['metrics']['vs_corpus_p99']} 倍",
    ))
    em = run_emotion_summary_check(text, 1)
    cards.append(_from_guard(
        "emotion_summary", "情感摘要", em,
        f"{em['metrics']['empty_count']}/{em['metrics']['sentence_count']} 句是纯结论句"
        f"（真人正文中位 {em['metrics']['corpus_median']:.0%}）",
    ))

    if blurbs:
        ov = check_draft(text, sources=[
            {"book": f"素材{i + 1}", "text": b} for i, b in enumerate(blurbs)
        ])
        intro_only = blurb_kind != "full"
        headline = ("只比对了榜单简介（未比对正文），" if intro_only else "") + ov["summary"]
        cards.append(_card(
            "source_overlap", "仿写查重", ov["status"], ov["score"], headline,
            [str(f.get("message") or f.get("sample") or "") for f in ov.get("findings", [])],
            {**ov.get("metrics", {}), "books_compared": len(blurbs), "intro_only": intro_only},
        ))
        if intro_only:
            notes.append("对标书只有榜单简介可比对，未拿到正文——这一项查不出概念级拼贴")
    else:
        cards.append(_card(
            "source_overlap", "仿写查重", "skipped", None,
            "未提供对标书正文——未检测不等于通过", [], {"books_compared": 0},
        ))
        notes.append("没传对标书简介/正文，查重这一项是空的")

    if titles:
        cards.append(_title_clash_card(labels.get("书名", "") or next(iter(labels.values()), ""), titles))
    else:
        notes.append("未提供素材书名，书名撞梗未比对")

    scored = [c for c in cards if c["score"] is not None]
    score = round(sum(c["score"] for c in scored) / len(scored)) if scored else None
    # 任一项判 fail 必须体现在总分上：只取平均会被其他项稀释成"还行"，
    # 而 fail 的含义就是"这一项已经不像人写的"，不该被平均掉。
    if any(c["status"] == "fail" for c in cards) and score is not None:
        score = min(score, 55)
    for c in cards:
        if c["status"] == "skipped":
            notes.append(f"{c['name']}：未执行")
    return {
        "score": score, "chars": chars, "cards": cards,
        "worst_label": _worst_label(labels), "notes": notes,
        "fix_hints": fix_hints,
    }

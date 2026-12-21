"""incubate_prose_quality.py — 孵化成品的"质感"评估（第三道门的判分入口）

为什么要有这条链：机械门只查"填没填"，AI 门只查"自不自洽"。一部实测 25 处设定腔套话、
抽象词密度是真人正文 5.5 倍的拼贴方案，两道门都给绿灯（2026-09-24 复盘）。本模块把已有
的质感守卫 + 仿写查重 + 书名撞梗合成一份黄牌清单。

约定：
- **只提示，不阻断**（用户 2026-09-24 拍定）。所以本模块不返回 passed/blocking。
- **零 token**：全部本地计算，任何时候可跑，不产生调用费用。
- **没有输入就不给分**：内容不足、没有对标来源时显式标 skipped/未检测，绝不返回 pass 或满分。
- **分数校准（2026-12-20 P0）**：旧版只有「没踩套话/抽象词」这类负面项，
  「他很厉害、一招打败敌人、大家很惊讶」复读三遍也能 100 分全 pass——
  没犯错不等于有干货。现加复读与叙事干货两维（具体锚点/冲突代价/词汇多样/
  句长节奏），总分封顶 92（本地启发式未经市场校准，不配满分），
  有未检项封顶 84、只有简介查重封顶 89、黄牌封顶 74、红牌封顶 55。
  分数是本地规则参考分，不是上榜/过签预测。
"""
from __future__ import annotations

import re
import statistics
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
# 分数封顶：本地启发式没有市场校准，满分/近满分都是虚高
SCORE_CEILING = 92
SCORE_CAP_SKIPPED = 84
SCORE_CAP_INTRO_ONLY = 89
SCORE_CAP_WARNING = 74
SCORE_CAP_FAIL = 55
SCORE_BASIS = (
    "本地规则参考分：陈词滥调/具体度/情感摘要/复读/叙事干货/仿写查重/书名撞梗七维，"
    "未经榜单或读者数据校准，不是上榜或过签预测；封顶 92，有未检项封顶 84，"
    "黄牌封顶 74，红牌封顶 55"
)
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
    raw_score = raw["score"]
    return _card(key, name, raw["status"],
                 min(95, raw_score) if isinstance(raw_score, (int, float)) else raw_score,
                 headline, ev, raw.get("metrics", {}))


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
        0 if status == "fail" else 90,
        f"与素材《{best_title}》相似度 {best_sim:.2f}，超阈值 {TITLE_DICE_FAIL}——书名基本是换字复读"
        if status == "fail" else
        f"与 {len(titles)} 本素材书名最高相似度 {best_sim:.2f}（阈值 {TITLE_DICE_FAIL}）",
        [] if status == "pass" else [f"《{probe}》 ↔ 《{best_title}》"],
        {"best_sim": round(best_sim, 3), "best_title": best_title, "threshold": TITLE_DICE_FAIL},
    )


# --- 复读 / 叙事干货（平庸与流水账的拦截维）---
_VAGUE_EVAL_RE = re.compile(
    r"很厉害|太厉害|厉害|很强|更强|最强|强大|惊讶|震惊|佩服|不敢相信|"
    r"所有人|大家|众人|敌人|对手|成为了最强|觉得他太"
)
_ANCHOR_RE = re.compile(
    r"\d+(?:\.\d+)?%?|"
    r"[一二三四五六七八九十百千万两半]+(?:块|枚|个|人|天|年|次|章|米|斤|瓶|袋|把|条|层|步|下|眼|口|手|时辰|分钟|小时)|"
    r"【[^】]{1,20}】|《[^》]{1,30}》"
)
_RULE_RE = re.compile(r"上限|代价|限制|不能|必须|每日|每次|否则|规则|条件|消耗|冷却|门槛|额度")
_CONFLICT_RE = re.compile(
    r"被赶|赶出|扔出|踩|压价|悬赏|袭击|反杀|危机|发烧|不见|别回来|威胁|拒绝|"
    r"抢|夺|逼|陷害|退婚|嘲讽|冷笑|跪下|吐血|重伤|死期|杀意|偷|欠|债|罚|"
    r"不换|少一枚|买不起|只有十七|退烧药|通行牌"
)
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n]+")


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in _SENT_SPLIT_RE.split(text or "") if len(x.strip()) >= 4]


def _repetition_card(text: str) -> Dict[str, Any]:
    sents = _sentences(text)
    dup_ratio = 1 - len(set(sents)) / max(1, len(sents))
    clean = _clean(text)
    bigrams = [clean[i:i + 2] for i in range(len(clean) - 1)]
    diversity = len(set(bigrams)) / max(1, len(bigrams))
    if dup_ratio >= 0.3 or diversity < 0.4:
        status, score = "fail", 20
    elif dup_ratio >= 0.15 or diversity < 0.6:
        status, score = "warning", 55
    else:
        status, score = "pass", 90
    seen: set[str] = set()
    evidence = []
    for sent in sents:
        if sent in seen and sent not in evidence:
            evidence.append(sent)
        seen.add(sent)
    return _card(
        "repetition", "复读", status, score,
        f"重复句占比 {dup_ratio:.0%}、词汇多样度 {diversity:.2f}"
        + ("——同一批句子在复读，换说法重写而不是复制" if status != "pass" else "（未见成段复读）"),
        evidence[:3],
        {"duplicate_sentence_ratio": round(dup_ratio, 3),
         "bigram_diversity": round(diversity, 3), "sentence_count": len(sents)},
    )


def _substance_card(text: str) -> Dict[str, Any]:
    """叙事干货：有没有具体锚点、冲突/代价、词汇与节奏变化。

    流水账（起床吃饭上班睡觉）和空泛评价（很厉害/大家惊讶）不踩套话词表，
    旧版因此满分；这一维看的是「有没有可感知的具体内容」，不是文笔审美。
    """
    chars = max(1, len(text))
    sents = _sentences(text)
    clean = _clean(text)
    bigrams = [clean[i:i + 2] for i in range(len(clean) - 1)]
    diversity = len(set(bigrams)) / max(1, len(bigrams))
    anchors = len(_ANCHOR_RE.findall(text)) + len(_RULE_RE.findall(text))
    dialogue = text.count("“") + text.count("「")
    anchor_per_kilo = (anchors + dialogue * 2) * 1000 / chars
    conflict_per_kilo = len(_CONFLICT_RE.findall(text)) * 1000 / chars
    vague_per_kilo = len(_VAGUE_EVAL_RE.findall(text)) * 1000 / chars
    lengths = [len(x) for x in sents]
    cv = (statistics.pstdev(lengths) / statistics.mean(lengths)) if len(lengths) > 1 else 0.0

    diversity_pts = 30 if diversity >= 0.85 else 22 if diversity >= 0.7 else 14 if diversity >= 0.55 else 6 if diversity >= 0.4 else 0
    anchor_pts = 25 if anchor_per_kilo >= 20 else 18 if anchor_per_kilo >= 12 else 10 if anchor_per_kilo >= 6 else 4 if anchor_per_kilo > 0 else 0
    conflict_pts = 25 if conflict_per_kilo >= 15 else 17 if conflict_per_kilo >= 8 else 9 if conflict_per_kilo >= 3 else 0
    rhythm_pts = 20 if cv >= 0.4 else 14 if cv >= 0.25 else 8 if cv >= 0.15 else 3
    vague_penalty = 25 if vague_per_kilo >= 40 else 15 if vague_per_kilo >= 20 else 8 if vague_per_kilo >= 8 else 0
    score = max(5, min(95, diversity_pts + anchor_pts + conflict_pts + rhythm_pts - vague_penalty))
    status = "pass" if score >= 70 else "warning" if score >= 45 else "fail"
    headline = (
        f"具体锚点 {anchor_per_kilo:.1f}/千字、冲突代价信号 {conflict_per_kilo:.1f}/千字、"
        f"空泛评价 {vague_per_kilo:.1f}/千字、词汇多样度 {diversity:.2f}"
    )
    if status == "fail":
        headline += "——平庸/流水账：多是空泛评价或日常罗列，缺具体数字、物件、代价与冲突"
    elif status == "warning":
        headline += "——干货偏薄：补具体数字/物件/代价，让冲突落到可感知的细节上"
    evidence = [x for x in sents if _VAGUE_EVAL_RE.search(x)][:3]
    return _card(
        "narrative_substance", "叙事干货", status, score, headline, evidence,
        {"anchor_per_kilo": round(anchor_per_kilo, 1),
         "conflict_per_kilo": round(conflict_per_kilo, 1),
         "vague_eval_per_kilo": round(vague_per_kilo, 1),
         "bigram_diversity": round(diversity, 3),
         "sentence_length_cv": round(cv, 2),
         "components": {"diversity": diversity_pts, "anchors": anchor_pts,
                        "conflict": conflict_pts, "rhythm": rhythm_pts,
                        "vague_penalty": vague_penalty}},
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
            "score_basis": SCORE_BASIS, "score_cap": None,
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

    cards.append(_repetition_card(text))
    cards.append(_substance_card(text))

    if blurbs:
        ov = check_draft(text, sources=[
            {"book": f"素材{i + 1}", "text": b} for i, b in enumerate(blurbs)
        ])
        intro_only = blurb_kind != "full"
        headline = ("只比对了榜单简介（未比对正文），" if intro_only else "") + ov["summary"]
        cards.append(_card(
            "source_overlap", "仿写查重", ov["status"],
            min(95, ov["score"]) if isinstance(ov.get("score"), (int, float)) else ov.get("score"),
            headline,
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
    # 校准封顶：任一红牌/黄牌/未检项都必须压住总分，只取平均会被其他项稀释；
    # 未检项此前被排除在平均之外，等于「没查的那项默认满分」，是满分放行的主因。
    cap = SCORE_CEILING
    cap_reasons = [f"本地启发式封顶 {SCORE_CEILING}"]
    if any(c["status"] == "skipped" for c in cards) or not titles:
        cap = min(cap, SCORE_CAP_SKIPPED)
        cap_reasons.append(f"有未检项封顶 {SCORE_CAP_SKIPPED}")
    if blurbs and blurb_kind != "full":
        cap = min(cap, SCORE_CAP_INTRO_ONLY)
        cap_reasons.append(f"查重只有简介封顶 {SCORE_CAP_INTRO_ONLY}")
    if any(c["status"] == "warning" for c in cards):
        cap = min(cap, SCORE_CAP_WARNING)
        cap_reasons.append(f"有黄牌封顶 {SCORE_CAP_WARNING}")
    if any(c["status"] == "fail" for c in cards):
        cap = min(cap, SCORE_CAP_FAIL)
        cap_reasons.append(f"有红牌封顶 {SCORE_CAP_FAIL}")
    if score is not None:
        score = min(score, cap)
    for c in cards:
        if c["status"] == "skipped":
            notes.append(f"{c['name']}：未执行")
    notes.append("分数口径：" + SCORE_BASIS + "（本次" + "、".join(cap_reasons) + "）")
    return {
        "score": score, "chars": chars, "cards": cards,
        "worst_label": _worst_label(labels), "notes": notes,
        "fix_hints": fix_hints, "score_basis": SCORE_BASIS, "score_cap": cap,
    }

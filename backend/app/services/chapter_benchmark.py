# -*- coding: utf-8 -*-
"""
阶段 B：章节级 Benchmark 创作质量引擎（纯可编程硬指标，无 LLM 调用）。

对单章文本测量 8 类密度/推进指标，并支持多章节横向对比（compare）。
所有指标均可用同一批文本复算（确定性），不依赖模型自评，符合
「评估分层：可编程硬指标 vs AI 语义评估」的验收约束。

指标（全部按千字归一化，短章返回 insufficient 标记）：
- dup_ratio            重复率（滚动窗口 5-gram Dice + 句内自重复）
- new_info_density     新信息密度（名词首次出现数 / 千字）
- event_density        事件密度（行动/关系/状态/决定叙事单元 / 千字）
- conflict_density     冲突密度（冲突词命中 / 千字）
- emotion_density      情绪密度（情绪词命中 / 千字）
- action_density       动作密度（动词命中 / 千字）
- pacing               推进速度（含事件段落占比 + 平均段事件数 + 最长静默段链）
- ending_hook          结尾钩子（最后一句 HOOK 信号 / 空泛收尾检定）
"""
from typing import Any, Dict, List, Optional

from app.core import narrative_engine as ne

# ---------------- 阈值表（verdict 判定，可按品类调整） ----------------
VERDICT_RULES: Dict[str, Dict[str, float]] = {
    "dup_ratio":        {"pass": 0.15, "warn": 0.30},
    "new_info_density": {"pass": 20.0, "warn": 8.0},
    "event_density":    {"pass": 6.0,  "warn": 2.5},
    "conflict_density": {"pass": 1.5,  "warn": 0.5},
    "emotion_density":  {"pass": 3.0,  "warn": 1.0},
    "action_density":   {"pass": 25.0, "warn": 10.0},
    "pacing":           {"pass": 0.50, "warn": 0.35},
    "ending_hook":      {"pass": 1.0,  "warn": 0.0},
    "long_para_ratio":  {"pass": 0.10, "warn": 0.18},   # 超长段（>200字）占比，越小越好
    "single_para_ratio": {"pass": 0.35, "warn": 0.50},  # 短单句段（碎段）占比，越小越好
}
# 越小越好的指标（其余越大越好）
_LOWER_IS_BETTER = {"dup_ratio", "long_para_ratio", "single_para_ratio"}
MIN_TEXT_CHARS = 300          # 低于此长度的章节不给出密度判定（文字不足）
DUP_WINDOW_SENTS = 8          # 滚动重复检测窗口（前 N 句）
HOOK_TAIL_CHARS = 100         # 结尾钩子判定窗口
LONG_PARA_ABS = 200           # Benchmark 无作品历史时的绝对超长警戒线（字）

# 冲突词表（独立于叙事动词族，专供冲突密度）
_CONFLICT_WORDS = (
    "战", "斗", "攻", "守", "杀", "敌", "争", "夺", "怒", "斥", "对峙",
    "拦", "阻", "败", "胜", "威胁", "逼", "斩", "剑气", "杀气", "剑光",
    "复仇", "报仇", "围", "困", "陷阱", "危机", "血", "重伤", "倒下",
    "撕", "撞", "轰", "爆", "炸", "吼", "震", "退", "进逼", "死战",
)
# 情绪词补充表（情感词族之外的口语化情绪词）
_EMOTION_WORDS = (
    "高兴", "喜悦", "兴奋", "激动", "忐忑", "紧张", "害怕", "恐惧",
    "愤怒", "生气", "委屈", "难过", "伤心", "绝望", "希望", "期待",
    "安心", "释然", "震撼", "震惊", "惊讶", "心动", "温暖", "冰冷",
)


def _verdict(metric: str, value: float) -> str:
    if value is None:
        return "insufficient"
    rules = VERDICT_RULES.get(metric, {})
    if metric in _LOWER_IS_BETTER:  # 越小越好（重复率/超长段/碎段）
        if value <= rules["pass"]:
            return "pass"
        if value <= rules.get("warn", rules["pass"]):
            return "warn"
        return "fail"
    # 其余指标越大越好
    if value >= rules["pass"]:
        return "pass"
    if value >= rules.get("warn", rules["pass"]):
        return "warn"
    return "fail"


def _is_pass(metric: str, value: float) -> bool:
    return _verdict(metric, value) == "pass"


def _percentile_sorted(sorted_lens: List[int], p: float) -> float:
    if not sorted_lens:
        return 0.0
    idx = min(int(p * (len(sorted_lens) - 1)), len(sorted_lens) - 1)
    return float(sorted_lens[idx])


class ChapterBenchmark:
    """单章测量 + 多章横向对比。"""

    @staticmethod
    def measure(text: str, title: str = "", chapter_id: str = "") -> Dict[str, Any]:
        text = (text or "").strip()
        if not text:
            return {"chapter_id": chapter_id, "title": title, "insufficient": "empty"}

        total = len(text)
        sents = [s for s in ne.NarrativeEngine._split_sents(text) if ne._clean_sent(s)]

        # ---- 重复率：滚动窗口 5-gram Dice + 句内自重复 ----
        dup_chars = 0
        clean_sents = [ne._clean_sent(s) for s in sents]
        grams = [ne._char_ngrams(s) for s in clean_sents]
        for i, g in enumerate(grams):
            window_start = max(0, i - DUP_WINDOW_SENTS)
            is_dup = any(ne._dice(g, grams[j]) >= ne.DUP_DICE_HIGH
                         for j in range(window_start, i) if grams[j])
            if not is_dup and len(sents[i]) >= 10:
                # 句内自重复（机器循环）：未去重 gram 列表
                s = clean_sents[i]
                gl = [s[k:k + 5] for k in range(len(s) - 4)]
                if gl and 1.0 - len(set(gl)) / len(gl) >= ne.SELF_DUP_RATIO:
                    is_dup = True
            if is_dup:
                dup_chars += len(sents[i])
        dup_ratio = dup_chars / total if total else 0.0

        # ---- 人名集合 + 叙事单元（复用 NarrativeEngine 提取） ----
        engine = ne.NarrativeEngine(text, "推进章", 0)
        paras = [p for p in text.split("\n") if p.strip()]
        units_per_para: List[int] = []
        unit_counts: Dict[Any, int] = {}
        all_units = 0
        for p in paras:
            n = 0
            for s in ne.NarrativeEngine._split_sents(p):
                for u in engine._units_in_sentence(s):
                    all_units += 1
                    unit_counts[u] = unit_counts.get(u, 0) + 1
                    n += 1
            units_per_para.append(n)
        family_event = ("行动", "关系", "状态", "决定")
        # 事件密度按「去重的叙事单元」计——同组合（人物/词族/宾语）重复出现不算新事件，
        # 否则机器循环复读会把密度顶到虚高
        event_units = len({u for u in unit_counts if u[1] in family_event})

        # ---- 词性统计（名词/动词/冲突/情绪） ----
        words = ne._content_words(text)
        pos_map = {w: p for w, p in ne._pos_tags(text) if len(w) > 1}
        nouns: List[str] = [w for w in words if pos_map.get(w, "").startswith("n")]
        verbs: List[str] = [w for w in words if pos_map.get(w, "").startswith("v")]
        noun_seen: set = set()
        new_info = 0
        for w in nouns:  # 首次出现即新信息
            if w not in noun_seen:
                noun_seen.add(w)
                new_info += 1
        conflict_hits = sum(1 for w in words if w in _CONFLICT_WORDS)
        emotion_hits = sum(
            1 for w in words
            if ne._match_family(w) == "情感" or w in _EMOTION_WORDS
        )

        # ---- 推进速度：含事件段落占比 / 平均段事件数 / 最长静默链 ----
        gain_paras = sum(1 for n in units_per_para if n > 0)
        gain_ratio = gain_paras / len(units_per_para) if units_per_para else 0.0
        max_silent = 0
        cur = 0
        for n in units_per_para:
            cur = 0 if n > 0 else cur + 1
            max_silent = max(max_silent, cur)

        # ---- 结尾钩子 ----
        tail = text[-HOOK_TAIL_CHARS:]
        hits = [s for s in ne.HOOK_SIGNAL if s in tail]
        cliches = [s for s in ne.HOOK_CLICHE if s in tail]
        hook_score = len(hits) - len(cliches)
        if tail.rstrip().endswith(("？", "…", "……")):
            hook_score += 1

        # ---- 段落节奏（第九门禁：结构与阅读节奏） ----
        from app.core.paragraph_engine import _paragraphs, _para_len, _sent_count, _is_dialogue_para, _is_short_single_para
        plens = [_para_len(p) for p in _paragraphs(text)]
        plens = [n for n in plens if n >= 4]
        long_paras = sum(1 for n in plens if n > LONG_PARA_ABS) if plens else 0
        single_paras = sum(1 for p in _paragraphs(text) if _is_short_single_para(p))
        dialogue_paras = sum(1 for p in _paragraphs(text) if _is_dialogue_para(p))
        np = len(plens) if plens else 1

        per_thousand = 1000.0 / total
        metrics = {
            "dup_ratio": round(dup_ratio, 4),
            "new_info_density": round(new_info * per_thousand, 2),
            "event_density": round(event_units * per_thousand, 2),
            "conflict_density": round(conflict_hits * per_thousand, 2),
            "emotion_density": round(emotion_hits * per_thousand, 2),
            "action_density": round(len(verbs) * per_thousand, 2),
            "pacing": round(gain_ratio, 3),
            "ending_hook": hook_score,
            "long_para_ratio": round(long_paras / np, 3),
            "single_para_ratio": round(single_paras / np, 3),
        }
        verdicts: Dict[str, str] = {}
        for k, v in metrics.items():
            verdicts[k] = _verdict(k, v) if total >= MIN_TEXT_CHARS else "insufficient"
        if len(paras) <= 3:
            for k in ("pacing", "long_para_ratio", "single_para_ratio"):
                if verdicts.get(k) in ("pass", "warn"):
                    verdicts[k] = "insufficient"  # 无换行长文：段落级指标失真
        pass_count = sum(1 for k, v in metrics.items() if _is_pass(k, v))
        # overall：重复率是硬底线（必须达标），其余至少 6/10 项达标
        verdicts["overall"] = (
            "pass"
            if _is_pass("dup_ratio", metrics["dup_ratio"]) and pass_count >= 6
            else "revise"
        )

        return {
            "chapter_id": chapter_id,
            "title": title,
            "net_chars": total,
            "avg_sent_len": round(sum(len(s) for s in sents) / len(sents), 1) if sents else 0.0,
            "para_count": len(paras),
            "sent_count": len(sents),
            "max_silent_paras": max_silent,
            "avg_events_per_para": round(all_units / len(units_per_para), 2) if units_per_para else 0.0,
            "para_p50": _percentile_sorted(sorted(plens), 0.50) if plens else 0.0,
            "para_p90": _percentile_sorted(sorted(plens), 0.90) if plens else 0.0,
            "hook_note": (
                f"钩子信号: {'/'.join(hits)}" if hook_score >= 1
                else (f"空泛收尾: {'/'.join(cliches)}" if cliches else "结尾无新问题/新危机/新目标/新秘密/新反转")
            ),
            "metrics": metrics,
            "verdicts": verdicts,
        }

    @staticmethod
    def compare(chapters: List[Dict[str, str]]) -> Dict[str, Any]:
        """多章节横向对比：输入 [{chapter_id, title, text}]，输出逐章报告 + 汇总。"""
        reports = [
            ChapterBenchmark.measure(c.get("text", ""), c.get("title", ""), c.get("chapter_id", ""))
            for c in chapters
        ]
        valid = [r for r in reports if r.get("net_chars", 0) >= MIN_TEXT_CHARS]
        summary: Dict[str, Any] = {"valid_chapters": len(valid)}
        if valid:
            keys = list(VERDICT_RULES.keys())
            for k in keys:
                vals = [r["metrics"][k] for r in valid]
                summary[k] = {
                    "avg": round(sum(vals) / len(vals), 3),
                    "best": max(vals) if k != "dup_ratio" else min(vals),
                    "worst": min(vals) if k != "dup_ratio" else max(vals),
                    "pass_count": sum(1 for r in valid if _is_pass(k, r["metrics"][k])),
                }
            summary["overall_pass_count"] = sum(
                1 for r in valid if r["verdicts"].get("overall") == "pass"
            )
        return {"chapters": reports, "summary": summary}


def benchmark_chapter_from_db(chapter_id: str, get_content) -> Optional[Dict[str, Any]]:
    """从数据库读章（get_content 回调注入，便于测试与适配不同存储），返回 measure 结果。"""
    text = get_content(chapter_id)
    if not text:
        return None
    return ChapterBenchmark.measure(text, chapter_id=chapter_id)
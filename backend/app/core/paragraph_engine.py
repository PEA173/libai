# -*- coding: utf-8 -*-
"""
P0-3 第九门禁：Paragraph Structure & Rhythm（段落结构与阅读节奏）引擎。

- ParagraphStyleProfile.learn()：从作品历史章节自动学习「本书段落风格画像」——
  段落长度分布（P25/P50/P75/P90/均值/最长）、超长段阈值与占比、单句段占比、
  对话独立段占比。每本作品一份基线，禁止硬编码「每 N 字换行」。
- ParagraphEngine.check()：对新生成章节做段落节奏检查：
  * 超长段（> 本书 long_threshold）：出现即标记
  * 连续 ≥3 个异常超长段 → fail（REVISE 硬门禁）
  * 超长段占比偏离本书历史基线 ≥ +10pp → fail / +5pp → warn
  * 单句段占比 > 45% → warn（碎段警戒；单句成段本身是正常节奏手段）
- ParagraphStreamMonitor：流式过程中监视当前段落累积长度，超过本书阈值时
  触发一次「定向断段」，不等整章写完再修。

边界：无换行结构的长文（段落数 ≤3）不参与学习/检查（视为无段落结构样本）；
「编辑器实际呈现的视觉阅读体验」由视觉/UX Agent 评判，属后续增强项。
"""
from typing import Any, Dict, List, Optional

from app.core import narrative_engine as ne

MIN_SAMPLE_PARAS = 5          # 少于该段落数的章节视为「无段落结构」，不参与学习
LONG_CHAIN_LIMIT = 3          # 连续 ≥3 个异常超长段 → REVISE（硬门禁）
LONG_RATIO_DEVIATION = 0.10   # 超长占比偏离历史基线 +10pp → fail
LONG_RATIO_WARN = 0.05        # +5pp → warn
SHORT_SINGLE_WARN = 0.35      # 短单句段占比 >35% → warn（碎段：每段一句超短句，无节奏起伏）
MIN_LONG_THRESHOLD = 150      # 超长阈值下限（防历史全是短段时阈值过低）
DIALOGUE_QUOTES = ("“", "”", '"', "'", "「", "」")


# ---------------- 工具 ----------------

def _paragraphs(text: str) -> List[str]:
    """按换行切段，剔除纯空白行；无换行结构时返回单元素列表。"""
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def _para_len(p: str) -> int:
    return len(ne._clean_sent(p))


def _percentile(sorted_lens: List[int], p: float) -> float:
    if not sorted_lens:
        return 0.0
    idx = min(int(p * (len(sorted_lens) - 1)), len(sorted_lens) - 1)
    return float(sorted_lens[idx])


def _is_dialogue_para(p: str) -> bool:
    return bool(p and p[0] in DIALOGUE_QUOTES)


def _sent_count(p: str) -> int:
    return len([s for s in ne.NarrativeEngine._split_sents(p) if ne._clean_sent(s)])


def _is_short_single_para(p: str) -> bool:
    """碎段信号：单句且 ≤15 个有效字（「走。」「看。」式的无节奏堆句）。"""
    return _sent_count(p) == 1 and _para_len(p) <= 15


# ---------------- 作品段落风格画像 ----------------

class ParagraphStyleProfile:
    """从作品历史章节学习的段落风格基线（每本作品一份）。"""

    @staticmethod
    def learn(chapter_texts: List[str], title: str = "") -> Dict[str, Any]:
        lens: List[int] = []
        dialogues = 0
        single_sents = 0
        para_total = 0
        skipped = 0
        for text in chapter_texts:
            paras = _paragraphs(text)
            if len(paras) <= 3:  # 无段落结构样本（无换行长文）不参与学习
                skipped += 1
                continue
            for p in paras:
                n = _para_len(p)
                if n < 4:  # 章节标题行/分隔线等不计
                    continue
                lens.append(n)
                para_total += 1
                if _is_dialogue_para(p):
                    dialogues += 1
                if _sent_count(p) == 1:
                    single_sents += 1
        if len(lens) < MIN_SAMPLE_PARAS:
            return {"available": False, "title": title, "skipped": skipped}

        s = sorted(lens)
        p50 = _percentile(s, 0.50)
        p90 = _percentile(s, 0.90)
        long_threshold = max(int(p90 * 1.8), MIN_LONG_THRESHOLD)
        long_paras = [n for n in lens if n > long_threshold]
        return {
            "available": True,
            "title": title,
            "sample_paras": len(lens),
            "skipped_chapters": skipped,
            "avg": round(sum(lens) / len(lens), 1),
            "p25": _percentile(s, 0.25),
            "p50": p50,
            "p75": _percentile(s, 0.75),
            "p90": p90,
            "max": float(s[-1]),
            "min": float(s[0]),
            "long_threshold": long_threshold,
            "long_ratio": round(len(long_paras) / len(lens), 4),
            "single_sent_ratio": round(single_sents / para_total, 4) if para_total else 0.0,
            "dialogue_ratio": round(dialogues / para_total, 4) if para_total else 0.0,
        }


# ---------------- 段落节奏检查 ----------------

# V2 §8 P0：段落节奏策略档 → 检查阈值调档（smart 为基线，其余档相对缩放）
# long_scale: 超长阈值缩放（compact 更严 → 更小阈值；relaxed 更宽 → 更大阈值）
# short_warn: 短单句段（碎段）上限（compact 容忍更多短段；conservative 更反对碎段）
# deviation_fail/warn: 超长段占比偏离本书基线的 FAIL/WARN 阈值
PARAGRAPH_POLICY_TUNING = {
    "smart":        {"long_scale": 1.00, "short_warn": 0.35, "deviation_fail": 0.10, "deviation_warn": 0.05},
    "conservative": {"long_scale": 1.15, "short_warn": 0.25, "deviation_fail": 0.10, "deviation_warn": 0.05},
    "compact":      {"long_scale": 0.75, "short_warn": 0.45, "deviation_fail": 0.08, "deviation_warn": 0.04},
    "relaxed":      {"long_scale": 1.30, "short_warn": 0.30, "deviation_fail": 0.12, "deviation_warn": 0.06},
}


class ParagraphEngine:
    @staticmethod
    def check(text: str, profile: Optional[Dict[str, Any]] = None, policy: str = "smart") -> Dict[str, Any]:
        """段落节奏检查。

        policy: smart | conservative | compact | relaxed（V2 §8 P0 段落节奏档）。
        向后兼容：policy 缺省/未知 → smart 基线行为（现有调用方不受影响）。
        """
        tuning = PARAGRAPH_POLICY_TUNING.get(policy, PARAGRAPH_POLICY_TUNING["smart"])
        paras = _paragraphs(text)
        lens = [_para_len(p) for p in paras if _para_len(p) >= 4]
        if len(paras) <= 3 or not lens:
            return {"checked": False, "note": "无段落结构（无换行长文），不判定节奏"}

        # 超长段与连续链（阈值随段落节奏档缩放）
        base_threshold = profile.get("long_threshold", MIN_LONG_THRESHOLD) if profile else MIN_LONG_THRESHOLD
        threshold = max(int(base_threshold * tuning["long_scale"]), MIN_LONG_THRESHOLD)
        long_flags = [n > threshold for n in lens]
        long_count = sum(long_flags)
        max_chain = 0
        cur = 0
        for f in long_flags:
            cur = cur + 1 if f else 0
            max_chain = max(max_chain, cur)
        long_ratio = long_count / len(lens)

        single_sents = sum(1 for p in paras if _sent_count(p) == 1)
        single_ratio = single_sents / len(paras)
        dialogues = sum(1 for p in paras if _is_dialogue_para(p))
        dialogue_ratio = dialogues / len(paras)
        short_singles = sum(1 for p in paras if _is_short_single_para(p))
        short_ratio = short_singles / len(paras)

        issues: List[str] = []
        verdict = "pass"
        if max_chain >= LONG_CHAIN_LIMIT:
            verdict = "fail"
            issues.append(f"连续 {max_chain} 个超长段落（> {threshold} 字）")
        if profile and profile.get("available"):
            deviation = long_ratio - profile.get("long_ratio", 0.0)
            if deviation >= tuning["deviation_fail"]:
                verdict = "fail"
                issues.append(
                    f"超长段占比 {long_ratio:.0%} 偏离本书历史基线 "
                    f"{profile['long_ratio']:.0%}（+{deviation:.0%}）"
                )
            elif deviation >= tuning["deviation_warn"]:
                if verdict != "fail":
                    verdict = "warn"
                issues.append(
                    f"超长段占比 {long_ratio:.0%} 略高于本书历史基线 {profile['long_ratio']:.0%}"
                )
        if short_ratio > tuning["short_warn"]:
            if verdict != "fail":
                verdict = "warn"
            issues.append(f"短单句段占比 {short_ratio:.0%} 过高（碎段，无节奏起伏）")

        return {
            "checked": True,
            "para_count": len(paras),
            "avg_len": round(sum(lens) / len(lens), 1),
            "p50": _percentile(sorted(lens), 0.50),
            "p90": _percentile(sorted(lens), 0.90),
            "long_threshold": threshold,
            "long_count": long_count,
            "long_ratio": round(long_ratio, 4),
            "max_chain": max_chain,
            "single_sent_ratio": round(single_ratio, 4),
            "short_single_ratio": round(short_ratio, 4),
            "dialogue_ratio": round(dialogue_ratio, 4),
            "verdict": verdict,
            "issues": issues,
            "paragraph_policy": policy,
        }


# ---------------- 流中段落监视（定向断段） ----------------

class ParagraphStreamMonitor:
    """流式过程中监视当前段落累积长度；超过本书阈值且句子完整 → 建议断段一次。"""

    def __init__(self, profile: Optional[Dict[str, Any]] = None):
        self.threshold = (
            profile.get("long_threshold", MIN_LONG_THRESHOLD)
            if profile and profile.get("available")
            else MIN_LONG_THRESHOLD
        )
        self.cur_chars = 0
        self.breaks = 0  # 已触发断段次数（引擎实际执行时递增）

    def feed(self, delta: str) -> None:
        for ch in delta:
            if ch == "\n":
                self.cur_chars = 0
            else:
                self.cur_chars += 1

    def should_break(self, newline_pending: bool = True) -> bool:
        """当前段已超过阈值 → 建议在此处断段（newline_pending=True 表示可在句后换行）。"""
        return newline_pending and self.cur_chars > self.threshold

    def on_break(self) -> None:
        self.breaks += 1
        self.cur_chars = 0
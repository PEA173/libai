# -*- coding: utf-8 -*-
"""P0-3 第九门禁 Paragraph Structure & Rhythm 单元测试（纯规则可复算）。"""
import pytest

from app.core.paragraph_engine import (
    ParagraphStyleProfile,
    ParagraphEngine,
    ParagraphStreamMonitor,
    LONG_CHAIN_LIMIT,
    MIN_LONG_THRESHOLD,
)

# 正常节奏章节：混合段落（2-3 句为主，动作/对话短段点缀，无超长无碎段）
NORMAL_CHAPTER = """泰山脚下，暮色四合。苏旷站在武馆大门外，怀里揣着那封除名书，纸角被攥得发皱。

山风卷过碑林，传来一阵若有似无的低语，像是有人在他耳边念着诗句。他抬起头，月色下，一道虚影自碑顶浮现。

青衫仗剑，正是诗仙李白的残念。

“少年，你愿接我一剑吗？”

苏旷心头一震，握紧那封除名书。他意识到这一刻的际遇不只是命运的安排，更是自己的转折点。

碑林的世族视英灵契约为特权，将这些残念视为稀世之物，而他，似乎被选中接收这份传承。

世族少主沈烈出现在他面前，目光如炬，寒气逼人，显然对苏旷的存在感到不解和警惕。

“你不是窃取传承的窃贼。”

“而是碑林选择的传承者。”

苏旷的声音平静，每一个字都充满力量与信念。

剑光在月色下闪烁，青莲剑诀如流水般流畅，与李白的残念相呼应。沈烈的剑势被化解，他停下剑锋，眼中流露出一丝复杂。

沈烈收剑，目光深深看了苏旷一眼：“明天武馆见，我等你证明自己。”

苏旷望着他离去的背影，心中既惊又喜。新的试炼，就要开始了？
"""

# 超长坨段章：5 个段落全部 300+ 字（连续超长链=5 → REVISE 硬门禁）
BLOCK_CHAPTER = "\n".join(
    ("苏旷站在武馆大门外，怀里揣着那封除名书，纸角被攥得发皱。他抬起头，" * 8
     + "山风卷过碑林，传来一阵低语。那一瞬间他意识到自己的命运即将改变，握紧了拳头。")
    for _ in range(5)
)

# 碎段章：全部为短单句段（≤15 字 → 碎段 warn）
FRAGMENT_CHAPTER = "\n".join(
    f"第{i}句。"
    for i in range(20)
)


def _learn(texts):
    return ParagraphStyleProfile.learn(texts, title="测试作")


class TestProfileLearn:
    def test_learn_normal_chapter(self):
        p = _learn([NORMAL_CHAPTER] * 4)
        assert p["available"] is True
        assert p["sample_paras"] >= 5
        assert 10 <= p["p50"] <= 120
        assert p["long_threshold"] >= MIN_LONG_THRESHOLD

    def test_learn_skips_no_newline_text(self):
        p = _learn(["这是一个没有换行结构的超长文本。" * 50])
        assert p["available"] is False

    def test_learn_long_ratio_measured(self):
        p = _learn([NORMAL_CHAPTER] * 3 + [BLOCK_CHAPTER])
        assert p["long_ratio"] > 0.0


class TestCheck:
    def test_normal_chapter_pass(self):
        r = ParagraphEngine.check(NORMAL_CHAPTER)
        assert r["checked"] is True
        assert r["verdict"] == "pass"

    def test_block_chapter_hard_gate(self):
        """连续 ≥3 个异常超长段 → fail（REVISE 硬门禁）。"""
        r = ParagraphEngine.check(BLOCK_CHAPTER)
        assert r["checked"] is True
        assert r["max_chain"] >= LONG_CHAIN_LIMIT
        assert r["verdict"] == "fail"
        assert any("连续" in i for i in r["issues"])

    def test_single_long_para_not_fail(self):
        text = NORMAL_CHAPTER + "\n" + "他沉默了很久，想着所有这些年来发生的一切，" * 10 + "终于开口。"
        r = ParagraphEngine.check(text)
        assert r["max_chain"] < LONG_CHAIN_LIMIT
        assert r["verdict"] != "fail"

    def test_deviation_from_profile_fails(self):
        """超长占比偏离书历史基线 +10pp → fail。"""
        profile = _learn([NORMAL_CHAPTER] * 5)
        assert profile["long_ratio"] == 0.0
        r = ParagraphEngine.check(BLOCK_CHAPTER, profile)
        assert r["verdict"] == "fail"
        assert any("偏离" in i or "高于" in i for i in r["issues"])

    def test_fragment_chapter_warn(self):
        r = ParagraphEngine.check(FRAGMENT_CHAPTER)
        assert r["checked"] is True
        assert r["short_single_ratio"] > 0.35
        assert r["verdict"] == "warn"

    def test_no_newline_not_checked(self):
        r = ParagraphEngine.check("没有换行的超长文本。" * 200)
        assert r["checked"] is False


class TestStreamMonitor:
    def test_break_after_threshold(self):
        m = ParagraphStreamMonitor({"available": True, "long_threshold": 200})
        assert m.should_break() is False
        m.feed("字" * 250)
        assert m.should_break() is True
        m.on_break()
        assert m.breaks == 1
        assert m.should_break() is False  # 断段后复位

    def test_newline_resets_counter(self):
        m = ParagraphStreamMonitor({"available": True, "long_threshold": 50})
        m.feed("字" * 40 + "\n" + "字" * 10)
        assert m.should_break() is False

    def test_no_profile_default_threshold(self):
        m = ParagraphStreamMonitor(None)
        assert m.threshold == MIN_LONG_THRESHOLD
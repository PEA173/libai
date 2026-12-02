# -*- coding: utf-8 -*-
"""阶段 B 章节 Benchmark 引擎单元测试（纯规则可复算，不依赖 LLM）。"""
import pytest

from app.services.chapter_benchmark import ChapterBenchmark, MIN_TEXT_CHARS, VERDICT_RULES

REPEAT_LOOP = (
    "苏旷紧紧抱着那封除名书，心中默念着誓言：我苏旷，虽被除名，但我要证明自己的价值。"
    "这一刻，碑林的秩序被打破，沈烈的杀局被阻止，他意识到真正的传承不在于权势的积累。"
) * 30  # 机器循环复读

NORMAL_CHAPTER = (
    "泰山脚下，暮色四合。苏旷站在武馆大门外，怀里揣着那封除名书，纸角被攥得发皱。"
    "山风卷过碑林，传来一阵若有似无的低语。他抬起头，月色下，一道虚影自碑顶浮现，"
    "青衫仗剑，正是诗仙李白的残念。少年，你愿接我一剑吗？"
    "苏旷心头一震，握紧那封除名书，他意识到这一刻的际遇不仅是命运的安排，更是转折点。"
    "碑林的世族将英灵契约为特权，而他被选中接收这份传承，这让他既紧张又期待。"
    "世族少主沈烈出现在他面前，目光如炬，寒气逼人，显然对苏旷的存在感到不解和警惕。"
    "沈烈拔剑指向苏旷，剑光在月色下闪烁。苏旷没有退缩，他深吸一口气，迎向沈烈。"
    "两人的剑光交错，青莲剑诀如流水般流畅，与李白的残念相呼应。"
    "沈烈的剑势被化解，他停下剑锋，眼中流露出一丝难以言喻的复杂。"
    "你不是窃取传承的窃贼，而是碑林选择的传承者。苏旷的声音平静，却充满信念。"
    "沈烈收剑，目光深深看了苏旷一眼：那么，我们明天武馆见，我等你证明自己。"
    "苏旷望着沈烈离去的背影，心中既惊又喜——新的试炼，就要开始了？"
)


def _measure(text: str):
    return ChapterBenchmark.measure(text, title="t", chapter_id="c")


def test_measure_returns_expected_shape():
    r = _measure(NORMAL_CHAPTER)
    assert r["net_chars"] > MIN_TEXT_CHARS
    assert set(VERDICT_RULES) <= set(r["metrics"])
    assert r["verdicts"]["overall"] in ("pass", "revise")
    assert 0.0 <= r["metrics"]["dup_ratio"] <= 1.0


def test_repeat_loop_hard_fail():
    """机器循环复读：重复率必须硬性未达标，且新信息密度远低于正常章。"""
    r = _measure(REPEAT_LOOP)
    assert r["metrics"]["dup_ratio"] > VERDICT_RULES["dup_ratio"]["pass"]
    assert r["verdicts"]["dup_ratio"] in ("fail", "warn")
    assert r["metrics"]["new_info_density"] < 10.0


def test_normal_chapter_low_dup():
    r = _measure(NORMAL_CHAPTER)
    assert r["metrics"]["dup_ratio"] <= VERDICT_RULES["dup_ratio"]["pass"]


def test_compare_ranks_repeat_loop_worst():
    res = ChapterBenchmark.compare([
        {"chapter_id": "a", "title": "正常章", "text": NORMAL_CHAPTER},
        {"chapter_id": "b", "title": "复读章", "text": REPEAT_LOOP},
    ])
    by_id = {r["chapter_id"]: r for r in res["chapters"]}
    assert by_id["b"]["metrics"]["dup_ratio"] > by_id["a"]["metrics"]["dup_ratio"]
    assert res["summary"]["valid_chapters"] >= 1
    assert res["summary"]["dup_ratio"]["worst"] == by_id["b"]["metrics"]["dup_ratio"]


def test_empty_and_short_text():
    assert _measure("").get("insufficient") == "empty"
    r = _measure("一句很短的话。")
    assert r["net_chars"] < MIN_TEXT_CHARS
    assert all(v == "insufficient" for k, v in r["verdicts"].items() if k != "overall")
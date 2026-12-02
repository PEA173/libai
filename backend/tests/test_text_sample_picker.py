"""原文样本 + 文风统计量的回归。

这两样东西存在的意义：仿语气只有 few-shot 原文起作用，描述性风格卡传不了句式节奏
（09-24 调研结论）。而它们此前从来没被填过 —— L2 提示词无调用点、
`_genes_from_report` 把 sample_texts 写死成 {}。

除了"取得对"，更要钉住"投喂时不会被静默砍掉"：注入侧每维度每本只给 300 字，
且 capSection 按整行累加、放不下就整行丢。
"""
import pytest

from app.services.text_sample_picker import (
    INJECT_SAMPLES,
    MAX_SAMPLES,
    SLICE_CHARS,
    compute_style_stats,
    pick_text_samples,
    _clean_lead,
    _flat,
)

NARRATION = "他站在雨里想了很久，什么都没有说，只是把手里的剑握紧了一些。"
DIALOGUE = "「你算什么东西，也配跟我谈条件？」\n「我数到三，你自己滚。」"
FIGHT = "剑光炸开，他侧身闪过一记重劈，脚下青石碎裂，反手一肘撞在对方喉结上。"
LAUGH = "全场愣住，随即哄堂大笑，这人说的是人话吗，居然当着师姐的面这么离谱。"


def _text(paras):
    return "\n\n".join(paras)


# ── 样本 ────────────────────────────────────────────────────
def test_empty_and_blank_input_yields_nothing():
    assert pick_text_samples("") == []
    assert pick_text_samples("   \n\t 　 ") == []


def test_opening_is_always_first_and_taken_from_the_head():
    samples = pick_text_samples(_text([NARRATION * 10, DIALOGUE * 6]))
    assert samples[0]["scene"] == "开篇"
    assert samples[0]["text"].startswith("他站在雨里")


def test_dialogue_window_is_selected_for_the_dialogue_scene():
    samples = pick_text_samples(_text([NARRATION * 20, DIALOGUE * 12, NARRATION * 20]))
    by_scene = {s["scene"]: s for s in samples}
    assert "对白" in by_scene, f"没取到对白段：{list(by_scene)}"
    assert "「" in by_scene["对白"]["text"]


def test_each_scene_uses_a_different_window():
    body = _text([NARRATION * 12, DIALOGUE * 8, FIGHT * 8, LAUGH * 8])
    samples = pick_text_samples(body)
    texts = [s["text"] for s in samples]
    assert len(texts) == len(set(texts)), "同一窗口被当成两个场景返回了"


def test_short_text_returns_only_the_opening():
    assert len(pick_text_samples("只有一句话。")) == 1


def test_text_without_any_scene_marker_returns_only_the_opening():
    """刻意挑一段不含任何词表字符的正文：此时不该硬凑场景样本。

    注意词表里有「打」「空」「地」这类单字，噪声不小（写这段测试时我先用了
    "纯叙述没有打斗"，结果「打」被命中，反而证明启发式会误报）。误报的兜底是
    每条样本都带 score，展示与投喂时能看出它是几分货，而不是静默当真。
    """
    body = "他坐下来，端起杯子，把纸摊开在桌上，一笔一划写着什么。" * 30
    assert [s["scene"] for s in pick_text_samples(body)] == ["开篇"]


def test_sample_count_is_capped():
    body = _text([NARRATION * 30, DIALOGUE * 30, FIGHT * 30, LAUGH * 30])
    assert len(pick_text_samples(body)) <= MAX_SAMPLES


@pytest.mark.parametrize("body", [
    _text([NARRATION * 12, DIALOGUE * 8, FIGHT * 8, LAUGH * 8]),
    _text([DIALOGUE * 40]),
    NARRATION * 50,
])
def test_every_sample_fits_two_into_the_injection_cap(body):
    """最关键的不变量：任意两条样本连标签一起，必须塞得进 300 字的维度额度。

    否则"存了 6 条"在投喂时其实只剩 1 条 —— 那这个功能只做了一半却看起来是全的。
    """
    samples = pick_text_samples(body)
    assert samples

    for s in samples:
        assert len(_flat(s["text"])) <= SLICE_CHARS, f"{s['scene']} 样本超单条额度"

    # 模拟前端：取前 INJECT_SAMPLES 条，拼成〔标签〕正文 的两行
    picked = samples[:INJECT_SAMPLES]
    lines = [f"〔{s['label']}〕{_flat(s['text'])}" for s in picked]
    assert sum(len(ln) for ln in lines) + len(lines) - 1 <= 300, (
        f"{len(lines)} 行合计 {sum(len(ln) for ln in lines)} 字，会被 capSection 砍"
    )


# ── 文风统计量 ──────────────────────────────────────────────
def test_style_stats_on_blank_text_is_safe():
    stats = compute_style_stats("")
    assert stats["chars"] == 0
    assert stats["avg_sentence_len"] == 0.0
    assert stats["dialogue_char_ratio"] == 0.0


def test_style_stats_dialogue_ratio_is_measurable():
    body = "「跟我走。」他说完就转身。" * 20
    stats = compute_style_stats(body)
    assert stats["chars"] > 0
    # 每段里引号内是 4 字，整段 12 字左右 → 比例应落在可辨识区间而不是 0 或 1
    assert 0.1 < stats["dialogue_char_ratio"] < 0.9, stats


def test_style_stats_separates_short_punchy_from_long_flow_prose():
    short = "他来了。她笑了。刀出。血落。" * 60
    long = ("他慢慢想起很多年前的那个黄昏，雨也是这样下着，青石板上全是反光，"
            "而那个人就站在巷口，好像已经等了很久很久。") * 20

    s_short, s_long = compute_style_stats(short), compute_style_stats(long)
    assert s_short["avg_sentence_len"] < s_long["avg_sentence_len"], (s_short, s_long)
    assert s_short["median_sentence_len"] < s_long["median_sentence_len"], (s_short, s_long)


def test_style_stats_sentence_length_ordering_is_sane():
    stats = compute_style_stats(_text([NARRATION * 20, DIALOGUE * 10]))
    assert stats["median_sentence_len"] <= stats["sentence_len_p90"]
    assert stats["avg_sentence_len"] > 0
    assert stats["paragraph_count"] >= 1


# ── 残头清洗 + 出处章号（09-24 实测样本质量时补）────────────────
# 滑窗是机械切的，实证样本会以「答应。/……/第45章 地下有脏东西！」或「，“你想想…」起手。
# 300 字额度里第一行是残句，等于白吃预算，也毁掉「一眼可读」。
NOISE_HEAD = "......\n。\n----\n"
FILLER_A = "金城大学，这里是金城最好的医疗大学，今天新生军训。"
FILLER_B = "远处的天色灰雾蒙蒙，风很大，云很低，山雨欲来。"


def test_lead_noise_lines_are_dropped():
    s = pick_text_samples((NOISE_HEAD + "真正的内容从这里开始，前面全是分隔线。") * 3)
    assert s[0]["text"].startswith("真正的内容"), s[0]["text"]


def test_chapter_header_does_not_count_as_prose():
    s = pick_text_samples("第1章 嘉豪成神系统\n\n金城大学，这里是金城最好的医疗大学。" * 2)
    assert s[0]["text"].startswith("金城大学"), s[0]["text"]
    assert s[0]["chapter_no"] == 1


def test_trailing_fragment_keeps_content_but_loses_the_comma():
    """整窗就一行且以逗号起手：只切标点，不能把内容清空。"""
    text, lead = _clean_lead("，“你想想当官的哪有本事挣钱钱？那不是民脂民膏收上来的么？")
    assert text.startswith("“你想想"), text
    assert lead == 1, lead


def test_sample_chapter_follows_the_cleaned_start_not_the_window():
    """清洗跳过了「第2章」整行 → 章号必须是 2，不能按窗口起点算成 1。"""
    body = (
        "第1章 起点\n\n" + FILLER_A * 4
        + "\n\n第2章 山雨\n\n" + FILLER_B * 6
    )
    samples = pick_text_samples(body, slice_chars=60)
    env = next((x for x in samples if x["scene"] == "环境"), None)
    assert env is not None, samples
    assert env["chapter_no"] == 2, (env["chapter_no"], env["text"])


def test_all_noise_window_does_not_return_empty():
    text, _ = _clean_lead(NOISE_HEAD.rstrip("\n"))
    assert text == NOISE_HEAD.rstrip("\n")

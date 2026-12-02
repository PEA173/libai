# -*- coding: utf-8 -*-
"""source_overlap：仿写查重（最长连续相同字数 + 对标专名重合）

纯算术，不调模型。这里守的是「量出来的数可不可信」，
因为整个模块存在的理由就是替掉模型自报的 similarity_self_check。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.source_overlap import (  # noqa: E402
    LITERAL_RISK_CHARS,
    check_draft,
    collect_proper_nouns,
    find_common_runs,
    find_noun_hits,
)


# ────────────── 最长连续相同 ──────────────

def test_literal_transplant_is_detected():
    src = "叶玄握紧了手中的铁剑，剑身上浮现出一道道暗金色的纹路，那是家族禁制的痕迹。"
    draft = "开头一句自己的话。" + src + "结尾一句自己的话。"
    runs = find_common_runs(draft, src, min_len=12)
    assert runs, "整句平移必须被抓到"
    assert runs[0]["length"] == len(src)


def test_whitespace_does_not_break_the_run():
    src = "第一段内容一样只是换行不同第二段内容也一样"
    a = "第一段内容一样\n\n只是换行不同\n   第二段内容也一样"
    runs = find_common_runs(a, src, min_len=12)
    assert runs and runs[0]["length"] >= 18, "换行/空格差异不该打断连续相同判定"


def test_coincidental_short_overlap_is_not_reported():
    src = "他缓缓抬起头，看向远处那座被云雾笼罩的山峰，久久没有说话。"
    draft = "他缓缓抬起头，望向远方的城市，心中一阵茫然，久久没有说话。"
    runs = find_common_runs(draft, src, min_len=12)
    assert [r for r in runs if r["length"] >= LITERAL_RISK_CHARS] == []


def test_too_short_inputs_return_empty():
    assert find_common_runs("很短", "也很短呀", min_len=12) == []
    assert find_common_runs("", "任意原文", min_len=12) == []


def test_spans_are_deduped_and_sorted():
    block = "这一段是被整段照搬的文字内容" * 20
    draft = block + "自己的创作" + block
    runs = find_common_runs(draft, block, min_len=12)
    assert runs[0]["length"] >= 30
    lengths = [r["length"] for r in runs]
    assert lengths == sorted(lengths, reverse=True)


# ────────────── 专名表 ──────────────

def _cov():
    return {
        "entities": [
            {"name": "叶玄", "kind": "角色"},
            {"name": "系统", "kind": "设定"},     # 通用词，该滤
            {"name": "  ", "kind": "角色"},        # 空名，该滤
            {"name": "一个长达十几个字的描述性短语", "kind": "角色"},  # 描述，该滤
        ],
        "factions_analysis": [{"name": "苍云宗"}, {"name": "黑水商会"}],
        "world_building": [{"rule_name": "血脉共鸣"}, {"rule_name": "血脉共鸣"}],
        "relations": [{"from": "叶玄", "to": "柳烟"}],
        "character_timelines": {"叶玄": [], "陈九": []},
        "report": {"golden_finger": {"name": "衍天图"}},
    }


def test_collect_proper_nouns_filters_and_dedupes():
    nouns = collect_proper_nouns(_cov())
    names = [n["name"] for n in nouns]
    assert "叶玄" in names and "苍云宗" in names and "衍天图" in names
    assert "系统" not in names, "通用概念不该进专名表"
    assert names.count("叶玄") == 1, "跨表重复名要去重"
    assert all(len(n["name"]) <= 12 for n in nouns)


def test_collect_proper_nouns_tolerates_empty_cov():
    assert collect_proper_nouns({}) == []


def test_bracket_wrapped_entity_names_still_match_plain_prose():
    """拆书实体常写成「【骸骨之息】」，正文里出现的是不带括号的名字。"""
    nouns = collect_proper_nouns({"entities": [{"name": "【骸骨之息】", "kind": "器物"}]})
    assert [n["name"] for n in nouns] == ["骸骨之息"]
    hits = find_noun_hits("他催动骸骨之息，骨雾弥漫。", nouns)
    assert hits and hits[0]["count"] == 1


def test_find_noun_hits_counts_and_snippets():
    nouns = collect_proper_nouns(_cov())
    draft = "叶玄踏入苍云宗山门，叶玄握紧了衍天图。"
    hits = find_noun_hits(draft, nouns)
    by = {h["name"]: h for h in hits}
    assert by["叶玄"]["count"] == 2
    assert by["苍云宗"]["count"] == 1
    assert "叶玄踏入苍云宗" in by["叶玄"]["context"]


# ────────────── 总入口 ──────────────

def _plagiarised():
    return (
        "夜色如墨，叶玄站在断崖边缘，掌心灵器震颤不止，他深吸一口气，"
        "将全部灵力灌注进那柄布满裂纹的长剑之中，剑鸣响彻整座山谷。"
    )


def test_check_draft_fails_on_literal_transplant():
    src = "前文铺垫。" + _plagiarised() + "后文铺垫。"
    res = check_draft("开头。\n" + _plagiarised(), sources=[{"book": "样本书", "text": src, "nouns": []}])
    assert res["status"] == "fail"
    assert res["metrics"]["longest_run"] >= LITERAL_RISK_CHARS
    assert any(f["level"] == "error" for f in res["findings"])


def test_check_draft_warns_on_reused_proper_nouns():
    nouns = collect_proper_nouns(_cov())
    draft = "叶玄与柳烟在苍云宗与黑水商会之间周旋。叶玄再度出手，苍云宗震动。"
    res = check_draft(draft, sources=[{"book": "样本书", "text": "", "nouns": nouns}])
    assert res["status"] == "warning"
    hit_names = {h["name"] for h in res["metrics"]["noun_hits"]}
    assert {"叶玄", "苍云宗"} <= hit_names
    assert any(f["category"] == "source_noun" for f in res["findings"])


def test_check_draft_passes_on_clean_text():
    res = check_draft(
        "沈砚把算盘一推，笑着把契约推到对方面前，说的是另一桩生意。",
        sources=[{"book": "样本书", "text": _plagiarised(), "nouns": collect_proper_nouns(_cov())}],
    )
    assert res["status"] == "pass", res["findings"]
    assert res["score"] == 100


def test_missing_source_text_is_not_reported_as_pass():
    """没有对标正文就没有结论——报 pass 是假绿，必须显式标未检测。"""
    res = check_draft("任意稿子内容。", sources=[{"book": "无正文的书", "text": "", "nouns": []}])
    assert res["status"] == "warning"
    assert res["metrics"]["unchecked_books"] == ["无正文的书"]
    assert any("未检测不等于通过" in f["message"] for f in res["findings"])


def test_no_targets_at_all_is_not_reported_as_pass():
    """source_overlap 注册进 level-3 守卫后，`/guard/run-level` 会不带来源地调它。
    此时各项指标天然为 0，若照实算就是 pass=满分——假绿。"""
    res = check_draft("任意稿子内容。", sources=[])
    assert res["status"] == "warning"
    assert res["metrics"]["longest_run"] is None
    assert any(f["category"] == "source_overlap_no_target" for f in res["findings"])

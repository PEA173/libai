"""T-381：全网 GGUF 检索的相关性排序（分词 AND / 放宽 / 排序 / matches / 去重）。

用户原话：「目前大部分是模糊搜索，且没有关键字符高亮显示」。
这些用例全部走桩数据（不打网络），断言的是「检索质量」本身：
进不进结果、排第几、分多少、命中词落在哪个字段。
"""
import pytest

from app.services.model_recommend_engine import (
    dedupe_gguf_candidates,
    rank_gguf_candidates,
    score_gguf_candidate,
    tokenize_search_query,
)


def _model(name, repo_id=None, provider="Hugging Face", **kwargs):
    return {
        "name": name,
        "repo_id": repo_id or "someone/" + name,
        "provider": provider,
        "downloads": kwargs.pop("downloads", 0),
        "gguf_files": [],
        **kwargs,
    }


# ── 分词 ────────────────────────────────────────────────────────────
def test_tokenize_splits_on_whitespace_and_dedupes():
    assert tokenize_search_query("qwen 3b gguf") == ["qwen", "3b", "gguf"]
    assert tokenize_search_query("  QWEN   Qwen  ") == ["qwen"]
    assert tokenize_search_query("") == []


# ── a. AND 语义：两个词都要命中 ─────────────────────────────────────
def test_and_semantics_keeps_only_rows_with_every_term():
    pool = [
        _model("Qwen2.5-3B-Instruct-GGUF"),
        _model("Qwen2.5-3B-Instruct-q4_k_m-GGUF"),
        _model("Qwen3-3B-GGUF"),
        _model("Qwen2.5-7B-Instruct-GGUF"),      # 只有 qwen
        _model("Llama-3B-Instruct-GGUF"),        # 只有 3b
    ]

    ranked = rank_gguf_candidates(pool, "qwen 3b", limit=5)

    assert ranked["terms"] == ["qwen", "3b"]
    assert ranked["relaxed"] is False
    names = [row["name"] for row in ranked["results"]]
    assert len(names) == 3
    for name in names:
        assert "qwen" in name.lower() and "3b" in name.lower()
    assert "Qwen2.5-7B-Instruct-GGUF" not in names
    assert "Llama-3B-Instruct-GGUF" not in names


# ── b. 放宽：AND 结果 < 3 条 ⇒ OR + relaxed: true ──────────────────
def test_relaxes_to_or_and_flags_when_and_hits_are_fewer_than_three():
    pool = [
        _model("Qwen3-3B-GGUF"),                 # 两词都中
        _model("Qwen2.5-7B-Instruct-GGUF"),      # 只有 qwen
        _model("Llama-3B-Instruct-GGUF"),        # 只有 3b
        _model("Gemma-3-4B-IT-GGUF"),            # 一个都不中
    ]

    strict = rank_gguf_candidates(pool, "qwen 3b", limit=5)
    assert strict["relaxed"] is True
    assert len(strict["results"]) > 1
    names = [row["name"] for row in strict["results"]]
    assert names[0] == "Qwen3-3B-GGUF"           # 全中的仍排第一
    assert "Gemma-3-4B-IT-GGUF" not in names      # 一个词都不中的不进结果


def test_not_relaxed_when_nothing_extra_gained():
    """放宽没多出任何结果时不许打 relaxed 标记（不编安慰话）。"""
    pool = [_model("Qwen3-3B-GGUF"), _model("Qwen3-3B-Instruct-GGUF")]
    ranked = rank_gguf_candidates(pool, "qwen 3b", limit=5)
    assert ranked["relaxed"] is False
    assert len(ranked["results"]) == 2


# ── c. 排序：完全匹配 > 前缀 > 名内 > 作者/简介 ────────────────────
def test_score_tiers_sort_exactly_prefix_contains_then_related():
    pool = [
        _model("Llama-4-Scout-17B", author="qwen3"),                     # 只命中作者
        _model("Mistral-Qwen3-Mix-8B"),                                   # 名内命中
        _model("Qwen3-4B-Instruct-GGUF"),                                 # 名前缀命中
        _model("Qwen3"),                                                  # 完全等于查询
    ]

    ranked = rank_gguf_candidates(pool, "qwen3", limit=5)
    rows = ranked["results"]

    assert [row["name"] for row in rows] == [
        "Qwen3",
        "Qwen3-4B-Instruct-GGUF",
        "Mistral-Qwen3-Mix-8B",
        "Llama-4-Scout-17B",
    ]
    scores = [row["match_score"] for row in rows]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] == 100                       # 完全匹配
    assert 90 <= scores[1] < 100                  # 前缀
    assert 80 <= scores[2] < 90                   # 名内
    assert scores[3] < 60                         # 作者/简介降权


def test_quant_and_gguf_bonus_does_not_break_tiers():
    """规格词/GGUF 加权只在本档内加分，不会把低档顶到高档上去。"""
    prefix = score_gguf_candidate(_model("Qwen3-4B-GGUF"), ["qwen3"], "qwen3")[0]
    contains = score_gguf_candidate(_model("Mistral-Qwen3-8B-GGUF"), ["qwen3"], "qwen3")[0]
    assert prefix >= contains


# ── d. matches：命中词落位 ─────────────────────────────────────────
def test_matches_reports_field_and_terms_per_row():
    pool = [
        _model("Qwen2.5-3B-Instruct-GGUF"),
        _model("Gemma-2-9B-IT", description="从 Qwen 蒸馏而来"),
    ]

    ranked = rank_gguf_candidates(pool, "qwen 3b", limit=5)
    by_name = {row["name"]: row for row in ranked["results"]}

    qwen_row = by_name["Qwen2.5-3B-Instruct-GGUF"]
    assert {"field": "name", "terms": ["qwen", "3b"]} in qwen_row["matches"]
    for match in qwen_row["matches"]:
        assert match["field"] in {"name", "id", "author", "description"}
        assert set(match["terms"]).issubset({"qwen", "3b"})
        assert match["terms"], "空 matches 没有意义"

    gemma_row = by_name["Gemma-2-9B-IT"]
    fields = {match["field"] for match in gemma_row["matches"]}
    assert "description" in fields                 # 简介命中要如实告诉前端
    assert gemma_row["match_score"] < 60


def test_every_result_carries_normalized_display_fields():
    ranked = rank_gguf_candidates([{"repo_id": "unsloth/gemma-3-4b-it-GGUF",
                                    "provider": "Hugging Face"}], "gemma", limit=5)
    row = ranked["results"][0]
    assert row["name"] == "gemma-3-4b-it-GGUF"
    assert row["author"] == "unsloth"
    assert row["description"] == ""
    assert row["match_score"] > 0


# ── e. 去重：同名同来源只留一条 ────────────────────────────────────
def test_dedupe_keeps_one_row_per_name_and_provider():
    pool = [
        _model("Qwen3-4B-GGUF", repo_id="qwen/Qwen3-4B-GGUF"),
        _model("Qwen3-4B-GGUF", repo_id="qwen/Qwen3-4B-GGUF-copy"),
        _model("Qwen3-4B-GGUF", repo_id="other/Qwen3-4B-GGUF", provider="ModelScope"),
    ]

    assert len(dedupe_gguf_candidates(pool)) == 2
    ranked = rank_gguf_candidates(pool, "qwen3", limit=5)
    assert len(ranked["results"]) == 2
    assert {row["provider"] for row in ranked["results"]} == {"Hugging Face", "ModelScope"}


def test_limit_is_enforced_after_sorting():
    pool = [_model("Qwen3-%dB-GGUF" % n) for n in range(3, 12)]
    ranked = rank_gguf_candidates(pool, "qwen3", limit=5)
    assert len(ranked["results"]) == 5


def test_empty_query_does_not_crash():
    ranked = rank_gguf_candidates([_model("Qwen3-4B")], "   ", limit=5)
    assert ranked["terms"] == []
    assert ranked["relaxed"] is False

"""P0 线 C：审稿思维链剥离/截断明示/无分明示/非正文上下文默认接通/句段无对白不评分。"""
import pytest

from app.services.micro_aesthetic_service import MicroAestheticService
from app.services.unified_review_service import (
    UnifiedReviewService,
    parse_review_score,
    sanitize_review_report,
)


def test_sanitize_strips_think_and_format_monologue():
    raw = (
        "<think>先想想结构</think>"
        "综合分：75/100，总评：钩子弱。\n\n"
        "用户要求的输出格式是 JSON，JSON 不能有第一行评级，"
        "这两个要求有冲突，我选择先写评级。\n\n"
        + "问题一：人物动机缺证据，原文只有动作没有欲望。\n" * 10
    )
    out = sanitize_review_report(raw)
    assert out["reasoning_stripped"] is True
    assert "think" not in out["report"]
    assert "输出格式" not in out["report"]
    assert "综合分：75/100" in out["report"]


def test_sanitize_unclosed_think_and_truncation_marked():
    raw = "综合分：60/100。" + "问题：节奏拖沓，证据在第三段。" * 20 + "另外人物关系因为"
    out = sanitize_review_report(raw)
    assert out["truncated"] is True
    assert "报告未完成" in out["report"]

    out2 = sanitize_review_report("<think>还没想完就断了")
    assert out2["truncated"] is True
    assert out2["report"] == ""


def test_parse_score_none_when_unparsed():
    assert parse_review_score("综合分：未评分，证据不足。") is None
    assert parse_review_score("没有分数的报告。") is None
    assert parse_review_score("综合分：82/100") == 82.0


def test_structured_report_no_sabc_grade():
    audit = UnifiedReviewService.run_deterministic_audit("他推门而入。雨停了。")
    report = UnifiedReviewService.build_structured_report(audit, "review_chief_editor", 1)
    assert "过签评级" not in report
    assert "规则参考分" in report
    assert "不可直接比较" in report


@pytest.mark.asyncio
async def test_review_chapter_strips_and_injects_non_body_context(monkeypatch):
    import app.services.unified_review_service as svc

    captured = {}

    async def fake_call_llm(messages, **kwargs):
        captured["messages"] = messages
        return (
            "<thinking>自言自语</thinking>综合分：未评分，证据不足。\n\n"
            "用户要求的输出格式有冲突，我选择这样写。\n\n"
            + "问题：开篇无冲突，证据为第一段纯景物描写。\n" * 10
        )

    async def fake_context(novel_id):
        return (
            "本书目标平台准则（非正文，默认带入）：番茄准则",
            {"platform_preset": True, "outline_count": 1, "character_count": 2,
             "body_text": "explicit_review_sample_only"},
        )

    monkeypatch.setattr(svc, "call_llm", fake_call_llm)
    monkeypatch.setattr(svc, "_load_non_body_context", fake_context)
    result = await svc.UnifiedReviewService.review_chapter(
        content="雨下了一夜，他站在桥头。" * 20,
        persona="review_chief_editor",
        chapter_no=1,
        novel_id="42",
    )
    assert "番茄准则" in captured["messages"][0]["content"]
    assert "不要给 S/A/B/C" in captured["messages"][0]["content"]
    assert result["reasoning_stripped"] is True
    assert "自言自语" not in result["report"]
    assert "输出格式" not in result["report"]
    assert result["overall_score"] is None
    assert result["score_status"] == "unparsed"
    assert "editorial_grade" not in result
    assert result["context_manifest"]["platform_preset"] is True


def test_micro_no_dialogue_unscored_not_full_marks():
    short = MicroAestheticService.audit_text("他推门而入。雨停了。")
    assert short["aesthetic_score"] is None
    assert short["score_status"] == "insufficient_data"
    assert short["dialogue_analysis"]["data_status"] == "insufficient_dialogue"
    assert short["dialogue_analysis"]["homogeneity_score"] is None

    long_no_dialogue = MicroAestheticService.audit_text(
        "他推门而入，雨水顺着伞骨落下，屋里一片安静，只有钟摆在响。" * 20
    )
    assert long_no_dialogue["score_status"] == "partial_dialogue_unscored"
    assert long_no_dialogue["aesthetic_score"] <= 89
    assert long_no_dialogue["level"] != "excellent"


def test_parse_score_ignores_rule_reference_and_body_numbers():
    """2026-12-20 P0：规则参考分/正文引用的 X/100 不许冒充 AI 综合分。"""
    report = UnifiedReviewService.build_structured_report(
        {"overall_score": 100.0, "dimensions": {}}, "review_chief_editor", 1)
    assert parse_review_score(report) is None
    assert parse_review_score("报告正文提到文风体检 92/100，但没给综合分。") is None
    assert parse_review_score("【综合分：未评分】证据不足。\n正文 92/100") is None
    assert parse_review_score("【综合分：73/100】钩子弱。") == 73.0


def test_structured_report_unscored_when_no_score():
    report = UnifiedReviewService.build_structured_report(
        {"overall_score": None, "dimensions": {}}, "review_chief_editor", 1)
    assert "未评分" in report
    assert "85" not in report.splitlines()[1]


@pytest.mark.asyncio
async def test_review_fallback_rule_score_not_claimed_as_ai(monkeypatch):
    """模型只回思维链 → AI 未评分，规则分单独标口径。"""
    import app.services.unified_review_service as svc

    async def fake_call_llm(messages, **kwargs):
        return "<think>想了很久</think>"

    monkeypatch.setattr(svc, "call_llm", fake_call_llm)
    result = await UnifiedReviewService.review_chapter(
        content="他推门而入。雨停了。门外有人喊他的名字，他攥紧刀没有回头。" * 3,
        persona="review_chief_editor", chapter_no=1, novel_id="", use_ai=True)
    assert result["fallback"] is True
    assert result["score_status"] in ("rule_heuristic", "unparsed")
    assert "AI 审稿未评分" in result["score_note"]

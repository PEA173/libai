# -*- coding: utf-8 -*-
"""推理模型高质量生成试点单测（思考稿泄漏、截断、瘦身提示词、证据校验、重写降级、短篇两步法）。"""

from __future__ import annotations

import json
import pytest

from app.core.reasoning_quality_pilot import (
    build_focused_generation_messages,
    check_prose_section_guard,
    detect_thinking_leak,
    detect_truncation,
    mechanical_hard_vetoes,
    run_focused_pilot,
    run_short_section_pilot,
    strip_thinking_blocks,
    verify_evidence_in_source,
    verify_independent_review,
)


def test_thinking_strip_and_leak_detection():
    assert strip_thinking_blocks("<think>草稿</think>\n正文开始。") == "正文开始。"
    assert detect_thinking_leak("<think>没闭合的思考稿正文") is not None
    assert detect_thinking_leak("Thinking Process:\n1. Analyze the Request\n接下来写正文") is not None
    assert detect_thinking_leak("思考过程：我需要先分析主角动机，然后再写第一段。") is not None
    assert detect_thinking_leak("账房门被踹开时，沈清正把最后一页假账按进炭盆。") is None


def test_truncation_and_prose_section_guard():
    assert detect_truncation("", min_chars=100) is not None
    assert detect_truncation("太短了。", min_chars=100) is not None
    assert detect_truncation("这是一段长度足够但结尾突然在半句话被截断的" * 10, min_chars=50) is not None
    good = "我推开铁门，看见桌上放着那张被撕掉一半的借条。" * 35
    cleaned, issues = check_prose_section_guard(good, target_words=1000)
    assert issues == []
    assert cleaned == good
    leaked = "Thinking Process: 1. Analyze the Request\n" + good
    _, leak_issues = check_prose_section_guard(leaked, target_words=1000)
    assert any("思考稿泄漏" in i for i in leak_issues)


def test_focused_prompts_are_short_and_have_examples():
    facts = {"channel": "女频", "category": "古代言情", "no_cp": True, "premise": "庶女管账查出全族假账"}
    for stage in ("title", "intro", "opening"):
        msgs = build_focused_generation_messages(stage, facts)
        total = sum(len(m["content"]) for m in msgs)
        assert total < 1200, f"{stage} 聚焦提示词不应臃肿: {total} 字"
        assert "好样板" in msgs[-1]["content"] and "坏样板" in msgs[-1]["content"]


def test_evidence_verification_and_mechanical_vetoes():
    src = "不嫁人，我靠查假账盘空全族"
    assert verify_evidence_in_source("查假账盘空全族", src)
    assert not verify_evidence_in_source("不存在的引文", src)
    assert not verify_evidence_in_source("我", src)

    # 模板书名 + 无CP暗示CP + 简介讲述腔 + 开篇楔子
    assert mechanical_hard_vetoes("title", "沈小姐，你的马甲又掉了")
    assert mechanical_hard_vetoes("title", "和离后，权臣夫君红眼求宠", no_cp=True)
    assert mechanical_hard_vetoes("intro", "本书讲述了一个少年在大陆成长的故事，他该何去何从？" * 3)
    assert mechanical_hard_vetoes("opening", "楔子：太初大陆分为九大境界，宗门林立。" * 5)


def test_fabricated_evidence_invalidates_review():
    intro = "狱警林野值夜班第一天，探监名单上赫然写着三年前死去的自己。只要按规矩拒签探监单，就能剥走怪异一条规则。"
    forged = json.dumps(
        {
            "stage": "intro",
            "items": [
                {"id": "lead_selling_point", "status": "pass", "evidence": "编造的不存在句子", "missing": ""},
                {"id": "concrete_conflict_and_payoff", "status": "pass", "evidence": "剥走怪异一条规则", "missing": ""},
                {"id": "consistent_with_premise", "status": "pass", "evidence": "狱警林野值夜班第一天", "missing": ""},
                {"id": "no_meta_or_hollow_ending", "status": "pass", "evidence": "剥走怪异一条规则。", "missing": ""},
            ],
        },
        ensure_ascii=False,
    )
    verdict = verify_independent_review("intro", forged, intro)
    assert verdict["review_valid"] is False
    assert verdict["passed"] is False


@pytest.mark.asyncio
async def test_focused_pilot_rewrites_and_converges():
    calls = 0

    async def fake_llm(msgs, kw):
        nonlocal calls
        calls += 1
        assert kw.get("reasoning_effort") == "low"
        user = msgs[-1]["content"]
        if "【待评审原文】" in user:
            if "不嫁人，我靠查假账盘空全族" in user:
                return json.dumps(
                    {
                        "stage": "title",
                        "items": [
                            {"id": "genre_signal", "status": "pass", "evidence": "查假账盘空全族", "missing": ""},
                            {"id": "unique_selling_point", "status": "pass", "evidence": "靠查假账盘空全族", "missing": ""},
                            {"id": "action_or_contrast", "status": "pass", "evidence": "不嫁人，我靠查假账", "missing": ""},
                            {"id": "no_template_or_false_hint", "status": "pass", "evidence": "不嫁人，我靠查假账盘空全族", "missing": ""},
                        ],
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "stage": "title",
                    "items": [
                        {"id": "genre_signal", "status": "fail", "evidence": "", "missing": "缺品类信号"},
                        {"id": "unique_selling_point", "status": "fail", "evidence": "", "missing": "缺具体卖点"},
                        {"id": "action_or_contrast", "status": "fail", "evidence": "", "missing": "缺动作"},
                        {"id": "no_template_or_false_hint", "status": "pass", "evidence": "微光之城", "missing": ""},
                    ],
                },
                ensure_ascii=False,
            )
        if calls == 1:
            return json.dumps(["微光之城"], ensure_ascii=False)
        return json.dumps(["不嫁人，我靠查假账盘空全族"], ensure_ascii=False)

    res = await run_focused_pilot("title", {"channel": "女频", "category": "古代言情", "no_cp": True}, fake_llm, max_rewrites=2)
    assert res["passed"] is True
    assert res["degraded"] is False
    assert res["rewrite_count"] == 1
    assert res["output_text"] == "不嫁人，我靠查假账盘空全族"


@pytest.mark.asyncio
async def test_short_section_pilot_blocks_leak_and_rewrites():
    step = 0

    async def fake_llm(msgs, kw):
        nonlocal step
        step += 1
        if step == 1:
            return "1. 账房门被踹开\n2. 我反锁门掏出暗账\n3. 二叔带人砸门威胁\n4. 我当众亮出官府印信"
        if step == 2:
            # 第 1 次正文故意返回思考稿泄漏
            return "Thinking Process:\n1. Analyze the Request\nLet me write section 1..."
        return "账房门被踹开时，我正把最后一页假账按进炭盆。" * 35

    res = await run_short_section_pilot(
        title="不嫁人，我靠查假账盘空全族",
        genre="古代言情",
        premise="庶女掌账查假账反杀全族",
        sec_idx=1,
        total_sections=4,
        beat="开篇危机",
        call_fn=fake_llm,
        target_words=1000,
    )
    assert res["passed"] is True
    assert res["rewrite_count"] == 1
    assert res["llm_calls"] == 3

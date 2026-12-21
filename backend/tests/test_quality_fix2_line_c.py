# -*- coding: utf-8 -*-
"""线C要害修复：①爽点兑现质检加强（承诺-兑现账）②短篇成稿思考泄漏
拦截复核补强（推理标记/元叙述/JSON污染，泄漏节不计完成可重试）。

样本形态来自真实回放：线A章纲第1章围观变色/第2章算清/第3章兑现
主角不在场；线C短篇泄漏尾巴字数算术行、英文推理、指令回声。
"""
from app.core.fusion_quality import validate_fusion_stage1
from app.core.wangwen_checks import check_chapter_outline_fields, check_payoff_ledger
from app.services.prose_quality_gate import validate_prose

BODY = "我把协议推回去，他盯着我，半天没说话。婆婆在旁边骂，我只把录音笔放在桌上，那点红光一闪一闪。" * 12

# 线A实测章纲形态（节录重构，非原文整段）
OUTLINE_A = (
"**第 1 章**\n目标：立压迫规则。冲突：豪门强占摊位。爽点兑现：当众开单，"
"围观老郑变色，倒计时亮起。章末钩：三天后午时到期，第3章兑现。\n"
"**第 2 章**\n目标：研究规则。冲突：强者威胁。爽点兑现：他算清诉求越具体"
"兑现越稳，把诉求栏写到最具体。章末钩：名单升档。\n"
"**第 3 章**\n目标：首兑现。冲突：强者硬刚。爽点兑现：回执到期，执法按"
"诉求形式把强者拉回制度一侧，围观认知反转。章末钩：名单+1。\n"
)


def test_outline_weak_payoff_flagged_per_chapter():
    issues = check_payoff_ledger(OUTLINE_A)
    weak = [i for i in issues if "弱兑现" in i["rule"]]
    # 第1章（围观变色+倒计时，大兑现已延期但本章无小兑现）、第2章（算清）
    assert len(weak) == 2
    assert "第1章" in weak[0]["evidence"] and "延期" in weak[0]["evidence"]
    assert "第2章" in weak[1]["evidence"]
    # 字段齐全不等于兑现：章纲字段检同样报弱兑现
    assert any("弱兑现" in i["rule"] for i in check_chapter_outline_fields(OUTLINE_A))


def test_outline_settlement_payoff_passes():
    clean = ("第1章 目标a 冲突b 爽点兑现：沈砚当众开单，黑褂人按实价赔偿摊主，"
    "围观老郑改口 章末钩：名单+1")
    assert check_payoff_ledger(clean) == []


def test_chapter_promise_not_landed_and_no_defer_flagged():
    outline = "第1章 目标a 冲突b 爽点兑现：当众清算打脸，他赔钱道歉 章末钩：新敌出现"
    issues = check_payoff_ledger(
    outline, [{"number": 1, "text": "他坐在屋里喝茶，看了一下午的雨，什么也没发生。"}])
    assert any("章内未兑现" in i["rule"] for i in issues)
    # 明示延期带期限则不报未兑现
    deferred = check_payoff_ledger(
    outline, [{"number": 1, "text": "他把账本合上：清算延期到第3章，三天后午时当众算。"}])
    assert not any("章内未兑现" in i["rule"] for i in deferred)


def test_pressure_free_resolve_flagged():
    issues = check_payoff_ledger(
    "", [{"number": 1, "text": "强者突然莫名忌惮，退后一步放过他，转身走了。"}])
    assert any("压力免费化解" in i["rule"] for i in issues)
    # 有因果的退让不误报
    ok = check_payoff_ledger(
    "", [{"number": 1, "text": "沈砚把回执拍在摊板上，黑褂人看见诉求栏写死了，"
    "按实价赔偿后退开。"}])
    assert ok == []


def test_payoff_not_on_protagonist_flagged():
    text = "沈砚没去现场，坐在后屋等。执法的人到了，黑褂人按实价赔偿摊主，围观的人让开一条道。"
    issues = check_payoff_ledger("", [{"number": 3, "text": text}], protagonist="沈砚")
    assert any("不在主角身上" in i["rule"] for i in issues)


def test_blueprint_stage_checks_payoff_ledger():
    issues = validate_fusion_stage1(OUTLINE_A, expected_stage="blueprint")
    assert sum("弱兑现" in i for i in issues) == 2


def test_validate_prose_payoff_degrading_not_blocking():
    check = validate_prose(BODY, 550, payoff_promise="当众清算打脸，他赔钱道歉",
    protagonist="我")
    codes = {i["code"]: i["severity"] for i in check["issues"]}
    assert codes.get("payoff_missing") == "degrading"
    assert check["blocking"] is False # 降级触发重写/不计完成，不整章作废


LEAK_CASES = {
"json_fence": '```json\n{"section":1,"content":"' + BODY + '","word_count":900}\n```',
"json_bare": '{"content": "' + BODY + '", "issues": []}',
"unclosed_think": "<think>用户要第一人称，我先规划节拍，再写。" + BODY,
"english_plan": "Let me think about this section. The user wants first person.\n\n" + BODY,
"meta_reader": BODY + "\n\n这一节要让读者先委屈，下一节再反转，钩子留在这里。",
"meta_arrange": BODY + "\n\n为了制造付费卡点，我安排他在这里抢手机。",
"arith": BODY + "\n\n3\n+36=119\n+2",
"single_meta": BODY + "\n\n让我数一下字数，大约九百字。",
"sys_echo": BODY + "\n\n不写排比与升华总结，对话带潜台词。",
"bracket_think": "\u3010\u601d\u8003\u3011先承接导语，再让他抢手机。\n\n" + BODY,
"paren_plan": BODY + "\n\n（这里埋伏笔，后面回收）",
}


def test_leak_variants_all_blocking():
    for name, text in LEAK_CASES.items():
        check = validate_prose(text, 550)
        assert check["blocking"] is True, (name, check["issues"])


def test_clean_and_brief_preamble_not_blocked():
    assert validate_prose(BODY, 550)["blocking"] is False
    check = validate_prose("好的，以下是本节正文。\n\n" + BODY, 550)
    assert check["blocking"] is False
    assert not check["content"].startswith("好的")

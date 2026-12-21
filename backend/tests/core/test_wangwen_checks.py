from app.core.wangwen_checks import (
    check_compliance, check_cover, check_opening, check_packaging, verification_milestone,
)


def test_packaging_title_too_long_and_no_tags():
    issues = check_packaging("这是一个超过十五个字的非常长的书名啊啊啊", "简介", [], "都市")
    rules = [i["rule"] for i in issues]
    assert any("15" in r for r in rules)
    assert any("标签" in r for r in rules)


def test_packaging_ok():
    assert check_packaging("狱警不许怪异探监", "狱警林野守着怪异监狱，今晚有人来探监。", ["都市", "悬疑"], "都市") == []


def test_cover_template_blocked():
    issues = check_cover("书名", "笔名", has_cover=True, is_template=True)
    assert issues and issues[0]["level"] == "P1"
    assert check_cover("书名", "笔名", has_cover=True, title_on_cover=True) == []


def test_opening_setting_dump():
    text = "这片大陆分为九大境界，修炼体系森严，宗门林立，世界历史悠久，传说中的等级划分如下。" * 8
    issues = check_opening(text)
    assert any("设定倾倒" in i["rule"] for i in issues)


def test_opening_with_hook():
    text = "林野刚推开牢门，忽然愣住——探监的人，竟然是三年前死去的自己？" * 3
    assert not any("设定倾倒" in i["rule"] for i in check_opening(text))


def test_verification_milestones():
    before = verification_milestone(50_000)
    assert before["stage"] == "before"
    assert before["word_count"] == 50_000
    assert before["gap_to_apply"] == 30_000
    assert before["gap_to_auto"] == 100_000
    apply_ = verification_milestone(80_000)
    assert apply_["stage"] == "apply"
    assert apply_["gap_to_apply"] == 0
    assert apply_["gap_to_auto"] == 70_000
    auto = verification_milestone(150_000)
    assert auto["stage"] == "auto"
    assert auto["gap_to_auto"] == 0
    assert verification_milestone(200_000, platform="qidian") is None


def test_compliance_hint_only():
    issues = check_compliance("这段照搬了旧书")
    assert issues and issues[0]["level"] == "P2"


from app.core.wangwen_checks import (
    check_complete_signing, check_platform_dynamics, check_rating_comparison,
    check_safety_content,
)


def test_platform_dynamics_expiring_and_expired():
    near = check_platform_dynamics(today="2026-12-19")
    assert any("万象新章" in i["evidence"] and "临近截止" in i["rule"] for i in near)
    assert not any("妙笔生花" in i["evidence"] for i in near)  # 截止还远不提醒
    after = check_platform_dynamics(today="2027-02-01")
    assert after and all("已过期须复核" in i["rule"] for i in after)
    assert check_platform_dynamics(today="2026-12-19", platform="qidian") == []


def test_complete_signing_rules():
    low = check_complete_signing(1, 200_000, mode="serial")
    assert any("只能走完本" in i["fix"] for i in low)
    short = check_complete_signing(0, 100_000, mode="complete")
    assert any("字数门槛" in i["rule"] for i in short)
    ok = check_complete_signing(3, 320_000, mode="complete")
    assert [i["level"] for i in ok] == ["P2"]  # 只剩申报纪律提醒


def test_rating_comparison_across_upgrade():
    assert check_rating_comparison("2026-12-01", "2026-12-19")
    assert check_rating_comparison("2026-12-19", "2026-12-25") == []


def test_safety_content_hint_only():
    issues = check_safety_content("这段写了未成年恋爱")
    assert issues and issues[0]["level"] == "P2"
    assert check_safety_content("正常剧情") == []


from app.core.wangwen_checks import (
    check_climax_duration, check_cover_typography, check_daily_conflict,
    check_dna_gate, check_excluded_content, check_formula_card, check_unit_five,
    ranking_metrics,
)


def test_unit_five_missing():
    issues = check_unit_five({"pressure": "被举报", "info_gap": "主角知真相"})
    assert issues and "公开验证场" in issues[0]["evidence"]
    full = {k: "x" for k in ("pressure", "info_gap", "public_verify", "settlement", "next_stage")}
    assert check_unit_five(full) == []


def test_formula_card_fields():
    assert check_formula_card({"trigger": "赶海"})[0]["level"] == "P1"
    full = {k: "x" for k in ("trigger", "role_slots", "beats", "emotion_curve", "variables",
                              "variants", "linkage", "start_state", "end_state")}
    assert check_formula_card(full) == []


def test_dna_gate():
    assert check_dna_gate(1, True)  # 命中不足淘汰
    assert check_dna_gate(3, False)  # 核心维未命中淘汰
    assert check_dna_gate(2, True) == []
    short = check_dna_gate(2, True, candidates=3, target=5, head_book=True)
    assert len(short) == 2  # 供给不足+头部标注


def test_ranking_metrics_median_and_no_fabrication():
    books = [
        {"reading": 1000, "days": 10, "words": 100_000, "tag": "都市"},
        {"reading": 3000, "days": 10, "words": 100_000, "tag": "都市"},
        {"reading": 2000, "days": 20, "words": 200_000, "tag": "玄幻"},
        {"tag": "玄幻"},  # 缺字段不进样本
    ]
    m = ranking_metrics(books)
    assert m["daily_reading_median"] == 100  # 100/300/100 中位数
    assert m["daily_sample"] == 3
    assert m["tag_output_multiple"]["都市"] == 1.0  # 都市中位2000/全榜中位2000
    empty = ranking_metrics([])
    assert empty["daily_reading_median"] is None and empty["tag_output_multiple"] == {}


def test_climax_and_daily():
    assert check_climax_duration(8, "big") == []
    assert check_climax_duration(20, "big")
    assert check_climax_duration(3, "small") == []
    scenes = [{"text": "吃饭睡觉"}, {"text": "逛街买菜"}, {"text": "忽然收到威胁消息"}]
    assert len(check_daily_conflict(scenes)) == 1
    assert check_daily_conflict([{"has_conflict": True}, {"has_conflict": False}]) == []


def test_cover_typography_and_excluded():
    stacked = check_cover_typography("巨字印章描边渐变烫金浮雕", "狱警探监")
    assert any("去堆词" in i["rule"] for i in stacked)
    assert any("逐字验字" in i["rule"] for i in stacked)
    assert check_cover_typography("巨字书名", "") == []
    assert check_excluded_content("逻辑无所谓先爽")[0]["level"] == "P2"
    assert check_excluded_content("正常大纲") == []


def test_brainhole_419_unit_goldfinger_bone():
    from app.core.wangwen_checks import check_brainhole_framework
    bad = check_brainhole_framework("单元剧：打怪升级。金手指：无限合成。差异化清单：换个职业。")
    rules = [i["rule"] for i in bad]
    assert any("单元三件套(4.19)" in r for r in rules)
    assert any("金手指边界(4.19)" in r for r in rules)
    assert any("抄骨不抄皮(4.19)" in r for r in rules)
    good = check_brainhole_framework(
        "单元剧痛点步数结果一集一问题场景冲突行动结局；金手指代价边界不能失效；差异化抄骨换皮骨架")
    assert not any("(4.19)" in i["rule"] for i in good)


def test_brainhole_420_golden_sentence():
    from app.core.wangwen_checks import check_brainhole_framework
    bad = check_brainhole_framework("适配赛道：玄幻。开篇设计：慢慢铺垫。差异化清单：换境界名。爽点：打怪升级。")
    rules = [i["rule"] for i in bad]
    assert any("黄金一句(4.20)" in r for r in rules)
    assert any("代入感三要素(4.20)" in r for r in rules)
    assert any("创新在人物剧情(4.20)" in r for r in rules)
    assert any("爽点关系反馈(4.20)" in r for r in rules)
    good = check_brainhole_framework(
    "适配赛道平台适配选站；开篇设计黄金一句第一句代入感；差异化人物剧情关系抄骨换皮；爽点关系反馈羡慕崇拜")
    assert not any("(4.20)" in i["rule"] for i in good)


def test_opening_420_prologue_and_long_first_sentence():
    assert any("楔子序章(4.20)" in i["rule"] for i in check_opening("楔子\n很久以前的故事。"))
    long_first = "这是一个" + "非常遥远而古老的大陆上流传着许多传说与故事的" * 6 + "世界。"
    assert any(i["rule"] == "黄金一句(4.20)" for i in check_opening(long_first))
    assert not any("(4.20)" in i["rule"] for i in check_opening("他刚睁眼，刀已经架在脖子上了。忽然有人喊他的名字？"))

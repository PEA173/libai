"""
微观文字美学审读矩阵单测
"""

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.micro_aesthetic_service import MicroAestheticService
from app.services.guards.guard_registry import run_guard


def test_micro_aesthetic_detection():
    # 构造同时具有：
    # 1. 连续段首撞车（第 1, 2, 3 段均以“然而”起笔）
    # 2. 句式同构排比（三段均是 3 个分句，且长度极其对称）
    # 3. 角色对白千人一面（林天、苏清雪、黑袍老者台词句式与字数完全一致）
    sample_text = (
        "然而，林天看着前方的迷雾，心中微微一震，长剑悄然出鞘。\n"
        "然而，苏清雪拔出了腰间的长剑，眼神冰冷如霜，身形随之而动。\n"
        "然而，远处的黑袍老者冷笑一声，杀气弥漫虚空，威压轰然降临。\n\n"
        "林天冷笑道：“区区雕虫小技，也敢班门弄斧，真是不知死活！”\n"
        "林天又道：“既然你要找死，那我便成全你，纳命来吧！”\n"
        "苏清雪冷笑道：“区区雕虫小技，也敢班门弄斧，真是不知死活！”\n"
        "苏清雪又道：“既然你要找死，那我便成全你，纳命来吧！”\n"
    )

    result = MicroAestheticService.audit_text(sample_text)
    print("Aesthetic Score:", result["aesthetic_score"])
    print("Total Warnings:", len(result["warnings"]))
    for w in result["warnings"]:
        print("  -", w)

    # 断言有告警
    assert len(result["warnings"]) >= 2
    assert result["aesthetic_score"] < 80.0
    assert len(result["leading_echo_analysis"]["leading_echo_clusters"]) >= 1
    assert result["dialogue_analysis"]["dialogue_total"] >= 4

    # 验证 Guard 适配器正常工作
    guard_res = run_guard("micro_aesthetic", sample_text)
    print("Guard Status:", guard_res["status"])
    print("Findings count:", len(guard_res["findings"]))
    assert guard_res["guard"] == "micro_aesthetic"
    assert guard_res["status"] in ["warning", "fail"]
    assert len(guard_res["findings"]) >= 2

    # 验证优秀文本通过测试（无同构、角色对白反差强烈、无段首撞车）
    good_text = (
        "烈日炙烤着荒漠的碎石。\n"
        "风沙席卷而过，带走最后一丝水分。\n"
        "林天咧嘴笑了起来：“老头，借你项上人头一用，如何？”\n"
        "林天啐了一口血沫。\n"
        "黑袍老者双目紧闭，手中的佛珠缓缓转动，良久才叹道：“施主执念太深，若是此刻离去，贫道尚可留你全尸。苦海无涯，回头是岸啊。”\n"
        "“放屁！”林天暴喝一声，身影化作一道狂雷暴射而出。\n"
    )
    good_result = MicroAestheticService.audit_text(good_text)
    print("Good Text Score:", good_result["aesthetic_score"])
    assert good_result["aesthetic_score"] >= 85.0

    # 【G-30 闭环验证】白名单与免检机制测试
    # 构造作者正常网文打斗段首排比（连续段首均以“林天”起笔）
    combat_text = (
        "林天身形一晃，脚踏七星步法瞬间横移三尺。\n"
        "林天反手拔出重剑，赤金剑罡如惊涛骇浪般席卷而出。\n"
        "林天冷哼一声，凌空踏步，直逼对手咽喉！\n"
    )
    # 未加白名单时，会误报段首撞车
    unexempted = MicroAestheticService.audit_text(combat_text)
    assert len(unexempted["leading_echo_analysis"]["leading_echo_clusters"]) >= 1

    # 加入作者白名单 ["林天"] 后，段首撞车告警消除，美学分回升
    exempted = MicroAestheticService.audit_text(combat_text, whitelist_patterns=["林天"])
    assert len(exempted["leading_echo_analysis"]["leading_echo_clusters"]) == 0
    assert not any("林天" in w for w in exempted["warnings"])
    assert exempted["aesthetic_score"] >= 85.0

    # Guard 运行白名单传递测试
    guard_exempted = run_guard("micro_aesthetic", combat_text, whitelist_patterns=["林天"])
    assert len(guard_exempted["findings"]) == 0
    assert guard_exempted["status"] == "pass"

    print("=== ALL MICRO AESTHETIC TESTS PASSED ===")


if __name__ == "__main__":
    test_micro_aesthetic_detection()

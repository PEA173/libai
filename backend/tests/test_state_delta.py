"""
状态增量版本机（State Delta Machine）单测
"""

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.state_delta_service import StateDeltaService


def test_state_delta_machine():
    novel_id = "test_novel_delta_001"

    # 1. 抽取第 1 章增量：突破筑基、获得天雷令、左肩骨碎裂
    ch1_text = (
        "天地灵气倒灌而来，林天深吸一口气，轰然踏入了筑基一层！\n"
        "而在那洞府石台上，林天顺势收纳了一枚天雷令。\n"
        "然而黑袍人的临死反扑非同小可，一记魔掌轰至，震碎了左肩骨，鲜血狂涌。\n"
        "距离三个月后的宗门大比期限，已越来越近了。\n"
    )
    p1 = StateDeltaService.extract_delta_heuristic(novel_id, 1, ch1_text, "初入筑基")
    print("Patch 1 Summary:", p1["summary"])
    assert "筑基" in str(p1["realm_delta"])
    assert any(i["item"] == "天雷令" and i["action"] == "gain" for i in p1["inventory_delta"])
    assert any("骨" in inj for inj in p1["health_delta"])
    StateDeltaService.save_patch(p1)

    # 2. 抽取第 2 章增量：消耗天雷令
    ch2_text = (
        "面对铺天盖地的阴魂大阵，林天冷哼一声，当场捏碎了天雷令！\n"
        "万道雷霆轰鸣而下，魔阵化为飞灰。\n"
    )
    p2 = StateDeltaService.extract_delta_heuristic(novel_id, 2, ch2_text, "雷霆破阵")
    print("Patch 2 Summary:", p2["summary"])
    assert any(i["item"] == "天雷令" and i["action"] == "consume" for i in p2["inventory_delta"])
    StateDeltaService.save_patch(p2)

    # 3. 验证截至第 2 章的累积物理镜像
    accum = StateDeltaService.get_accumulated_state(novel_id, up_to_chapter_no=2)
    print("Accumulated Realms:", accum["current_realms"])
    print("Inventory Status of 天雷令:", accum["inventory_ledger"].get("天雷令"))
    print("Active Injuries:", accum["active_injuries"])
    assert accum["inventory_ledger"]["天雷令"]["status"] == "consumed"
    assert len(accum["active_injuries"]) >= 1

    # 4. 刚性物理前置核验：第 3 章写出物理吃书（明明左肩碎裂却双臂一震，明明已消耗天雷令却再次祭出）
    bad_ch3 = (
        "林天双臂一震，身形如电冲向大殿。\n"
        "他从储物袋中祭出天雷令，雷光再次闪耀！\n"
    )
    bad_report = StateDeltaService.verify_physical_consistency(novel_id, 3, bad_ch3)
    print("Bad Report Passed:", bad_report["passed"])
    print("Bad Report Violations Count:", bad_report["violations_count"])
    for v in bad_report["violations"]:
        print("  - [VIOLATION]", v["type"], v["message"])
    assert bad_report["passed"] is False
    assert bad_report["violations_count"] >= 2  # 包含道具复活与重伤秒愈

    # 5. 刚性物理前置核验：第 3 章合规描写（先疗伤、换用其他武器）
    good_ch3 = (
        "林天取出疗伤丹药服下生骨丹，运功疗伤良久，左肩的剧痛才稍稍缓解。\n"
        "他没有再用已毁的雷令，而是单手拔出了腰间的断尘剑。\n"
    )
    good_report = StateDeltaService.verify_physical_consistency(novel_id, 3, good_ch3)
    print("Good Report Passed:", good_report["passed"])
    assert good_report["passed"] is True

    # 6. 生成提示词注入片段
    prompt_inj = StateDeltaService.generate_prompt_injection(novel_id, 3)
    print("=== PROMPT INJECTION ===\n", prompt_inj)
    assert "天雷令" in prompt_inj
    assert "未愈身体状态" in prompt_inj

    print("=== ALL STATE DELTA MACHINE TESTS PASSED ===")


if __name__ == "__main__":
    test_state_delta_machine()

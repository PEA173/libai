# -*- coding: utf-8 -*-
"""
test_information_gap.py
针对【差距 2：多角色信息知情差沙盘与冲突反应链 (Information Asymmetry & Conflict Reaction Chain)】的专项全覆盖自动化测试
"""
import os
import sys
import asyncio
import sqlite3

# 注入项目根目录
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from app.core.paths import DATABASE_PATH
from app.services.information_gap_service import InformationGapService

async def main():
    test_novel_id = "test_gap_novel_888"

    print("=== 1. 初始化秘密情报与多角色知情差数据 ===")
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()
    cur.execute("DELETE FROM secret_events WHERE novel_id=?", (test_novel_id,))
    cur.execute("DELETE FROM character_knowledge_states WHERE novel_id=?", (test_novel_id,))
    con.commit()
    con.close()

    # 登记核心秘密：【星辰天碑与天雷令】
    sec1 = InformationGapService.create_secret(
        novel_id=test_novel_id,
        title="星辰天碑认主与天雷令",
        secret_content="林云在后山古洞以精血认主星辰天碑，突破筑基并获赠天阶护道古符天雷令",
        origin_chapter=1,
        severity="critical",
        initial_knowledge={
            "林云": {"status": "known", "detail": "亲身经历，本命底牌"},
            "赵执事": {"status": "misunderstood", "detail": "误以为林云只是服用了透支寿元的嗜血邪丹"},
            "大师姐": {"status": "unknown", "detail": "完全不知晓后山异变"}
        }
    )
    assert sec1["secret_id"]
    print(f"  [OK] 登记秘密成功: {sec1['title']}, secret_id={sec1['secret_id']}")

    print("=== 2. 测试获取全书知情差全息矩阵 ===")
    matrix_data = InformationGapService.get_matrix(test_novel_id)
    assert matrix_data["secrets_count"] == 1
    assert "林云" in matrix_data["characters"]
    assert "赵执事" in matrix_data["characters"]
    assert "大师姐" in matrix_data["characters"]

    char_states = matrix_data["matrix"][0]["character_states"]
    assert char_states["林云"]["status"] == "known"
    assert char_states["赵执事"]["status"] == "misunderstood"
    assert char_states["大师姐"]["status"] == "unknown"
    print(f"  [OK] 知情差全息矩阵验证通过: 林云={char_states['林云']['status']}, 赵执事={char_states['赵执事']['status']}, 大师姐={char_states['大师姐']['status']}")

    print("=== 3. 测试知情状态动态流转与更新 ===")
    # 模拟剧情推进：大师姐在第3章起疑，状态由 unknown 变为 misunderstood
    up_ok = InformationGapService.set_character_knowledge(
        secret_id=sec1["secret_id"],
        novel_id=test_novel_id,
        character_name="大师姐",
        status="misunderstood",
        knowledge_detail="怀疑林云得到了某种古代剑修残篇"
    )
    assert up_ok is True
    updated_matrix = InformationGapService.get_matrix(test_novel_id)
    assert updated_matrix["matrix"][0]["character_states"]["大师姐"]["status"] == "misunderstood"
    print("  [OK] 角色知情状态更新生效: 大师姐 ➔ misunderstood")

    print("=== 4. 测试刚性防透视外挂核验引擎 (Anti-God-View Guard) ===")
    # 场景 A: 存在严重上帝视角穿帮的正文（赵执事明明不知情，却在正文中直接点破）
    bad_chapter_content = (
        "演武场上，狂风呼啸。\n"
        "赵执事居高临下，心中冷笑一声道这小畜生身怀天雷令，早已得知星辰天碑的秘密，今日定要将他碎尸万段！\n"
        "林云深吸一口气，拔出长剑。"
    )
    bad_report = InformationGapService.verify_information_leakage(
        novel_id=test_novel_id,
        chapter_content=bad_chapter_content,
        current_chapter_no=2
    )
    assert bad_report["passed"] is False, "必须刚性拦截赵执事的透视外挂！"
    assert bad_report["violations_count"] >= 1
    print(f"  [OK 刚性拦截成功] 成功捕获透视泄密违规: {bad_report['violations'][0]['reason']}")

    # 场景 B: 合格的守卫正文（赵执事遵从自己的误解，言行充满试探与误判）
    good_chapter_content = (
        "演武场上，狂风呼啸。\n"
        "赵执事眼神阴鸷，冷笑道：『林云，你靠吞服嗜血丹药强行提升修为，药效一过必死无疑！』\n"
        "林云神色冷漠，并不辩驳，掌心悄然扣住一张底牌。"
    )
    good_report = InformationGapService.verify_information_leakage(
        novel_id=test_novel_id,
        chapter_content=good_chapter_content,
        current_chapter_no=2
    )
    assert good_report["passed"] is True, "遵从信息差的合格正文应当予以放行！"
    print(f"  [OK 放行成功] 合格正文核验结论: {good_report['advice']}")

    print("=== 5. 测试突发危机冲突反应链骨牌推演器 ===")
    simulate_res = await InformationGapService.simulate_conflict_reaction_chain(
        novel_id=test_novel_id,
        incident_text="杂役大比擂台上，林云一招击退外门榜首，暴露出筑基威压",
        involved_characters=["林云", "赵执事", "大师姐"]
    )
    assert "chain" in simulate_res
    chain_steps = simulate_res["chain"].get("chain_steps", [])
    assert len(chain_steps) >= 3, "骨牌反应链至少应包含3步多方博弈反应"
    print("  [OK] 冲突骨牌反应链推演成功:")
    for step in chain_steps:
        print(f"    第{step.get('step')}步 [{step.get('actor')}]: 触发={step.get('trigger')} -> 本能={step.get('instinct_reaction')} -> 行动={step.get('blind_action')}")

    print("=== 6. 测试知情差约束 Prompt 注入生成 ===")
    injection = InformationGapService.generate_prompt_injection(test_novel_id)
    assert "严禁全员上帝视角" in injection
    assert "星辰天碑认主与天雷令" in injection
    print(f"  [OK] 注入提示词生成成功:\n{injection}")

    print("\n=== ALL INFORMATION GAP & CONFLICT CHAIN TESTS PASSED! ===")

import pytest

@pytest.mark.asyncio
async def test_information_gap_suite():
    await main()

if __name__ == "__main__":
    asyncio.run(main())

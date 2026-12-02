# -*- coding: utf-8 -*-
"""
test_dreaming_engine.py
针对【差距 3：系统闲时夜间自演化与梦境推演引擎 (Dreaming Engine / Idle Evolution)】的全覆盖自动化单元测试
"""
import os
import sys
import asyncio
import sqlite3
import pytest

# 注入项目根目录
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from app.core.paths import DATABASE_PATH
from app.services.dreaming_engine_service import DreamingEngineService

async def main():
    test_novel_id = "test_dream_novel_999"

    print("=== 1. 初始化测试数据库环境 ===")
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()
    cur.execute("DELETE FROM dream_evolutions WHERE novel_id=?", (test_novel_id,))
    cur.execute("DELETE FROM dream_settings WHERE novel_id=?", (test_novel_id,))
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mobile_inspiration_memos (
            memo_id TEXT PRIMARY KEY,
            novel_id TEXT,
            title TEXT NOT NULL,
            category TEXT DEFAULT 'plot',
            content TEXT NOT NULL,
            tags TEXT,
            created_at TEXT,
            synced_at TEXT,
            merged_to_novel INTEGER DEFAULT 0
        )
    """)
    cur.execute("DELETE FROM mobile_inspiration_memos WHERE novel_id=?", (test_novel_id,))
    con.commit()
    con.close()

    print("=== 2. 测试获取与更新梦境引擎偏好设置 ===")
    init_settings = DreamingEngineService.get_settings(test_novel_id)
    assert init_settings["novel_id"] == test_novel_id
    assert init_settings["auto_enabled"] is True

    update_ok = DreamingEngineService.update_settings(test_novel_id, {
        "auto_enabled": True,
        "idle_minutes_threshold": 20,
        "focus_direction": "radical_twist",
        "nightly_schedule_time": "04:30"
    })
    assert update_ok is True
    saved_settings = DreamingEngineService.get_settings(test_novel_id)
    assert saved_settings["idle_minutes_threshold"] == 20
    assert saved_settings["focus_direction"] == "radical_twist"
    assert saved_settings["nightly_schedule_time"] == "04:30"
    print(f"  [OK] 梦境引擎偏好设置更新生效: {saved_settings}")

    print("=== 3. 测试执行梦境自演化推演 (Dreaming Evolution) ===")
    evolve_res = await DreamingEngineService.execute_dreaming_evolution(
        novel_id=test_novel_id,
        trigger_type="idle_auto",
        custom_focus="宗门大比前夕，探寻身世旧案与灵兽异动"
    )
    assert evolve_res["dream_id"].startswith("dream_")
    assert evolve_res["trigger_type"] == "idle_auto"

    dream_data = evolve_res["data"]
    assert "base_summary" in dream_data
    assert "parallel_paths" in dream_data
    parallel_paths = dream_data["parallel_paths"]
    assert len(parallel_paths) == 3, "必须推演出 3 套平行剧情梦境裂变分支（激进/反转/稳健）"

    # 验证三条平行分支
    types = [p["type"] for p in parallel_paths]
    assert "radical" in types
    assert "shadow_twist" in types
    assert "strategic" in types

    print("  [OK] 三套平行剧情裂变梦境推演成功:")
    for idx, p in enumerate(parallel_paths):
        print(f"    分支 {idx + 1} [{p['type']}]: {p['path_name']} -> 核心设定: {p['core_premise'][:40]}...")

    # 验证伏笔自愈方案与晨报
    assert len(dream_data.get("foreshadowing_proposals", [])) >= 1
    assert dream_data.get("morning_briefing")
    print(f"  [OK] 未收伏笔自愈方案验证通过: {dream_data['foreshadowing_proposals'][0]['foreshadow_title']}")
    print(f"  [OK] 晨间灵感晨报生成成功: {dream_data['morning_briefing'][:60]}...")

    print("=== 4. 测试历史梦境推演列表读取与持久化 ===")
    history = DreamingEngineService.list_dream_history(test_novel_id, limit=5)
    assert len(history) >= 1
    first_dream = history[0]
    assert first_dream["id"] == evolve_res["dream_id"]
    assert first_dream["status"] == "pending"
    print(f"  [OK] 成功从数据库读取历史梦境记录: id={first_dream['id']}, 状态={first_dream['status']}")

    print("=== 5. 测试采纳指定梦境分支并自动沉淀至灵感备忘箱 ===")
    # 采纳第 0 个分支 (激进破局线)
    adopt_res = DreamingEngineService.adopt_dream_path(
        novel_id=test_novel_id,
        dream_id=first_dream["id"],
        path_index=0,
        target_destination="memo"
    )
    assert adopt_res["success"] is True
    print(f"  [OK] 采纳梦境分支成功: {adopt_res['message']}")

    # 验证数据库状态更新
    updated_history = DreamingEngineService.list_dream_history(test_novel_id, limit=5)
    assert updated_history[0]["status"] == "adopted"
    assert updated_history[0]["adopted_path_index"] == 0

    # 验证已沉淀至 mobile_inspiration_memos 表
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()
    cur.execute("SELECT title, content FROM mobile_inspiration_memos WHERE novel_id=?", (test_novel_id,))
    memo_row = cur.fetchone()
    con.close()
    assert memo_row is not None
    assert "激进冲突破局线" in memo_row[0]
    print(f"  [OK] 梦境分支已成功无缝沉淀至灵感备忘箱: {memo_row[0]}")

    print("=== 6. 测试删除梦境推演历史 ===")
    del_ok = DreamingEngineService.delete_dream(test_novel_id, first_dream["id"])
    assert del_ok is True
    left_history = DreamingEngineService.list_dream_history(test_novel_id, limit=5)
    assert len(left_history) == 0
    print("  [OK] 历史梦境记录删除验证通过")

    print("\n=== ALL DREAMING EVOLUTION ENGINE TESTS PASSED! ===")

@pytest.mark.asyncio
async def test_dreaming_engine_suite():
    await main()

if __name__ == "__main__":
    asyncio.run(main())

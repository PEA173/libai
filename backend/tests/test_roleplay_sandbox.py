# -*- coding: utf-8 -*-
"""
test_roleplay_sandbox.py
针对【差距 1：角色人格拟真促膝对谈与心理软肋逼问沙盒 (Roleplay Deep-Dive Sandbox)】的专项全覆盖自动化测试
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
from app.services.roleplay_sandbox_service import (
    PSYCHOLOGICAL_PROBES,
    get_character_full_profile,
    assemble_roleplay_system_prompt,
    chat_with_character,
    extract_monologue_archive,
    save_monologue_to_character
)
from app.services.state_delta_service import StateDeltaService

async def main():
    test_novel_id = "998877"
    test_char_name = "楚天阔"

    print("=== 1. 初始化测试角色与物理状态数据 ===")
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            role TEXT DEFAULT '',
            personality TEXT DEFAULT '',
            background TEXT DEFAULT '',
            description TEXT DEFAULT '',
            monologues TEXT DEFAULT '[]',
            created_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT ''
        )
    """)
    # 检查已存在字段并动态插入测试角色
    existing_cols = [c[1] for c in cur.execute("PRAGMA table_info(characters)").fetchall()]
    print("Existing characters columns:", existing_cols)
    cur.execute("DELETE FROM characters WHERE novel_id=?", (int(test_novel_id),))

    insert_data = {
        "id": 99887701,
        "novel_id": int(test_novel_id),
        "name": test_char_name,
        "personality": "孤傲冷漠，追求无暇剑道，表面光风霁月，实则对昔日仇敌怀有深仇",
        "background": "少年时家族被灭，为复仇隐忍多年拜入仇敌门下，每至月圆之夜旧伤噬心",
        "description": "身负天生剑骨，一袭白衣胜雪，眼神锋锐如寒星"
    }
    if "role" in existing_cols:
        insert_data["role"] = "青阳宗内门第一剑道真传"

    cols = [k for k in insert_data.keys() if k in existing_cols]
    vals = [insert_data[k] for k in cols]
    placeholders = ", ".join(["?"] * len(cols))
    col_str = ", ".join(cols)
    cur.execute(f"INSERT INTO characters ({col_str}) VALUES ({placeholders})", vals)
    con.commit()
    con.close()

    # 注入物理状态：楚天阔当前境界【金丹中期】，未愈伤势【心脉剑气逆流旧伤】，随身法宝【霜华古剑】
    StateDeltaService.save_patch({
        "patch_id": "patch_rp_001",
        "novel_id": test_novel_id,
        "chapter_no": 1,
        "chapter_title": "第1章",
        "summary": "楚天阔强压心脉剑气逆流，斩落霜华剑意",
        "realm_delta": {test_char_name: "金丹中期"},
        "inventory_delta": [{"item": "霜华古剑", "action": "gain", "detail": "本命佩剑"}],
        "health_delta": ["心脉剑气逆流旧伤"],
        "active_deadlines": ["十日后月圆之夜剑煞暴动"]
    })

    print("=== 2. 测试角色全息档案装配（基础人设 + 物理法则联动） ===")
    acc_check = StateDeltaService.get_accumulated_state(test_novel_id)
    print("DIRECT ACC CHECK:", acc_check)
    profile = get_character_full_profile(test_novel_id, test_char_name)
    print("DEBUG PROFILE:", profile)
    assert profile["name"] == test_char_name
    assert "金丹中期" in profile["current_realm"]
    assert any("心脉剑气逆流旧伤" in inj for inj in profile["active_injuries"]), "必须包含物理未愈伤势"
    assert "霜华古剑" in profile["holding_items"], "必须包含随身道具"
    print(f"  [OK] 角色全息档案装配成功: 境界={profile['current_realm']}, 伤势={profile['active_injuries']}, 道具={profile['holding_items']}")

    print("=== 3. 测试 4 套工业级心理审讯探针 ===")
    assert len(PSYCHOLOGICAL_PROBES) == 4
    probe_ids = [p["probe_id"] for p in PSYCHOLOGICAL_PROBES]
    assert "core_fear" in probe_ids
    assert "secret_desire" in probe_ids
    assert "crisis_sacrifice" in probe_ids
    assert "unreconciled_obsession" in probe_ids
    print(f"  [OK] 4套心理审讯探针就绪: {probe_ids}")

    print("=== 4. 测试促膝长谈对话流（探针注入 + 第一人称自洽） ===")
    # 模拟作者使用【核心恐惧探针】逼问楚天阔
    chat_res1 = await chat_with_character(
        novel_id=test_novel_id,
        character_name=test_char_name,
        user_message="你当年究竟是如何从灭门血案中活下来的？",
        interrogator_role="天道观察者",
        probe_id="core_fear"
    )
    assert chat_res1["session_id"]
    assert len(chat_res1["reply"]) > 0
    print(f"  [对谈实录 1] 角色回话: {chat_res1['reply'][:120]}...")

    # 第二轮：继续步步紧逼
    chat_res2 = await chat_with_character(
        novel_id=test_novel_id,
        character_name=test_char_name,
        user_message="如果杀掉你的灭门仇人需要牺牲整个青阳宗无辜弟子，你会拔剑吗？",
        session_id=chat_res1["session_id"],
        interrogator_role="天道观察者",
        probe_id="crisis_sacrifice"
    )
    assert len(chat_res2["history"]) == 4  # 两轮对话共4条消息
    print(f"  [对谈实录 2] 角色回话: {chat_res2['reply'][:120]}...")

    print("=== 5. 测试内心潜意识独白 (Monologue Lore) 智能抽取 ===")
    extract_res = await extract_monologue_archive(chat_res1["session_id"])
    assert extract_res["success"] is True
    archive = extract_res["archive"]
    assert "core_fear" in archive
    assert "secret_desire" in archive
    assert "fatal_weakness" in archive
    assert "monologue_text" in archive
    print(f"  [OK] 成功萃取心理独白档案:")
    print(f"    - 核心恐惧: {archive['core_fear']}")
    print(f"    - 隐秘欲望: {archive['secret_desire']}")
    print(f"    - 致命软肋: {archive['fatal_weakness']}")
    print(f"    - 午夜独白: {archive['monologue_text']}")

    print("=== 6. 测试固化沉淀至角色卡 ===")
    save_ok = save_monologue_to_character(test_novel_id, test_char_name, archive, chat_res1["session_id"])
    assert save_ok is True

    # 再次读取 profile，验证独白已挂载
    updated_profile = get_character_full_profile(test_novel_id, test_char_name)
    assert len(updated_profile["monologues"]) > 0
    print(f"  [OK] 角色卡沉淀生效，最新独白记录数: {len(updated_profile['monologues'])}")

    print("\n=== ALL ROLEPLAY SANDBOX TESTS PASSED SUCCESSFULLY! ===")

import pytest

@pytest.mark.asyncio
async def test_roleplay_sandbox_suite():
    await main()

if __name__ == "__main__":
    asyncio.run(main())

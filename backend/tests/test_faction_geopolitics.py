"""
test_faction_geopolitics.py
单元测试：全书多阵营势力地缘政治推演沙盘引擎 (Faction Geopolitics Engine)
"""

import pytest
import json
import aiosqlite
from app.core.paths import DATABASE_PATH
from app.services.faction_geopolitics_service import (
    init_faction_geopolitics_tables,
    get_or_seed_factions,
    get_geopolitical_overview,
    simulate_geopolitical_shock,
    adopt_simulation_wave
)


@pytest.mark.asyncio
async def test_faction_geopolitics_suite():
    novel_id = "test_novel_geo_001"

    # 1. 确保基础关联表存在
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS three_tier_outlines (
                outline_id TEXT,
                novel_id TEXT,
                plan_data TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS foreshadowings (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_chapter INTEGER DEFAULT 1,
                target_chapter INTEGER DEFAULT NULL,
                resolved_chapter INTEGER DEFAULT NULL,
                status TEXT DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        cursor = await db.execute("PRAGMA table_info(three_tier_outlines)")
        t_cols = {r[1] for r in await cursor.fetchall()}
        for col_name in ["plan_data", "updated_at", "chapter_number", "surface_events", "inner_intents", "core_causality"]:
            if col_name not in t_cols:
                await db.execute(f"ALTER TABLE three_tier_outlines ADD COLUMN {col_name} TEXT DEFAULT ''")

        # 预置初始三层大纲
        initial_plan = {
            "novelId": novel_id,
            "volumes": [
                {
                    "volumeIndex": 1,
                    "volumeTitle": "东荒风云",
                    "chunks": [
                        {
                            "chunkIndex": 1,
                            "chunkName": "剑断玄阴",
                            "chapters": [
                                {
                                    "chapterIndex": 3,
                                    "chapterTitle": "剑碎虚空",
                                    "confrontation": "初始对抗",
                                    "causalStatement": "初始因果句"
                                }
                            ]
                        }
                    ]
                }
            ]
        }
        await db.execute(
            "INSERT OR REPLACE INTO three_tier_outlines (novel_id, plan_data, updated_at, chapter_number, surface_events, inner_intents, core_causality) VALUES (?, ?, datetime('now'), 0, '', '', '')",
            (novel_id, json.dumps(initial_plan, ensure_ascii=False))
        )
        await db.commit()

    # 2. 初始化与势力种子测试
    factions = await get_or_seed_factions(novel_id)
    assert len(factions) >= 4, "初始势力应至少包含 4 大标杆阵营"
    assert any(f["name"] == "青云天宗" for f in factions), "应包含青云天宗"

    # 3. 获取地缘态势全貌测试
    overview = await get_geopolitical_overview(novel_id)
    assert overview["novel_id"] == novel_id
    assert overview["total_factions"] >= 4
    assert "avg_tension" in overview
    assert len(overview["relations"]) >= 5
    assert len(overview["flashpoints"]) >= 1, "应侦测出至少一个临界火药桶摩擦点"

    # 4. 模拟地缘事件冲击测试
    shock_event = "主角在古仙秘境强行斩杀魔道九煞冥君座下真传弟子，并当众缴获天道纯阳镜！"
    sim_res = await simulate_geopolitical_shock(novel_id, shock_event, target_chapter=3)
    assert sim_res["simulation_id"].startswith("sim_")
    assert sim_res["target_chapter"] == 3
    assert len(sim_res["waves"]) == 3, "应输出标准的三波次地缘连锁反应"
    assert sim_res["waves"][0]["wave_index"] == 1
    assert "causal_statement" in sim_res["waves"][0]

    # 5. 一键采纳波次结果测试
    adopt_res = await adopt_simulation_wave(
        novel_id=novel_id,
        simulation_id=sim_res["simulation_id"],
        wave_index=1,
        target_chapter=3
    )
    assert adopt_res["success"] is True
    assert adopt_res["adopted_wave"] == 1
    assert adopt_res["updated_outline"] is True, "应成功回写进三层章节因果句"
    assert adopt_res["foreshadow_id"] is not None, "应在伏笔池记录地缘暗线伏笔"

    # 6. 验证回写后的大纲与势力关系状态
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT plan_data FROM three_tier_outlines WHERE novel_id = ?", (novel_id,))
        row = await cur.fetchone()
        assert row is not None
        saved_plan = json.loads(row["plan_data"])
        chap_3 = saved_plan["volumes"][0]["chunks"][0]["chapters"][0]
        assert "【地缘政治冲击】" in chap_3["confrontation"]
        assert chap_3["causalStatement"] == adopt_res["causal_statement"]

        # 验证伏笔
        cur = await db.execute("SELECT * FROM foreshadowings WHERE novel_id = ? AND title LIKE '%地缘暗线%'", (novel_id,))
        fs_row = await cur.fetchone()
        assert fs_row is not None
        assert "地缘暗线" in fs_row["title"]

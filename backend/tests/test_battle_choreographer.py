"""
test_battle_choreographer.py
单元测试：全书高潮大决战多线战场时序交织编排仪 (Climax Multi-Track Battle Choreographer)
"""

import pytest
import json
import aiosqlite
from app.core.paths import DATABASE_PATH
from app.services.battle_choreographer_service import (
    init_battle_choreographer_tables,
    get_or_create_campaign,
    auto_choreograph_climax,
    apply_battle_to_outline
)


@pytest.mark.asyncio
async def test_battle_choreographer_suite():
    novel_id = "test_novel_battle_001"

    # 1. 确保三层细纲表存在，并预设第 1~5 章细纲
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS three_tier_outlines (
                outline_id TEXT,
                novel_id TEXT,
                plan_data TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
        """)

        cursor = await db.execute("PRAGMA table_info(three_tier_outlines)")
        t_cols = {r[1] for r in await cursor.fetchall()}
        for col_name in ["plan_data", "updated_at", "chapter_number", "surface_events", "inner_intents", "core_causality"]:
            if col_name not in t_cols:
                await db.execute(f"ALTER TABLE three_tier_outlines ADD COLUMN {col_name} TEXT DEFAULT ''")

        chapters = [
            {"chapterIndex": i, "chapterTitle": f"决战第{i}幕", "confrontation": "旧冲突", "causalStatement": "旧因果"}
            for i in range(1, 6)
        ]
        initial_plan = {
            "novelId": novel_id,
            "volumes": [
                {
                    "volumeIndex": 1,
                    "volumeTitle": "决战天渊",
                    "chunks": [
                        {
                            "chunkIndex": 1,
                            "chunkName": "总攻大幕",
                            "chapters": chapters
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

    # 2. 获取或初始化战役档案
    battle_data = await get_or_create_campaign(
        novel_id=novel_id,
        title="天渊关生死总决战",
        start_chapter=1,
        end_chapter=5
    )
    assert "campaign" in battle_data
    camp = battle_data["campaign"]
    assert camp["title"] == "天渊关生死总决战"
    assert len(battle_data["tracks"]) >= 4, "应具备至少 4 条并发战场轨道（主攻/奇兵/后方/外围）"
    assert len(battle_data["slices"]) == 5, "应包含初始的 5 大时间切片"

    # 3. 智能时序交织编排测试
    choreographed = await auto_choreograph_climax(
        campaign_id=camp["id"],
        novel_id=novel_id,
        custom_climax_brief="必须突出奇兵破阵与正面出剑在毫厘之间的生死呼应！"
    )
    assert len(choreographed["slices"]) >= 4
    slice_3 = next(s for s in choreographed["slices"] if s["slice_index"] == 3)
    assert "events" in slice_3
    assert len(slice_3["assembled_plan"]) > 0

    # 4. 一键回写章节细纲测试
    apply_res = await apply_battle_to_outline(
        campaign_id=camp["id"],
        novel_id=novel_id
    )
    assert apply_res["success"] is True
    assert apply_res["updated_chapters_count"] >= 3, "应成功回写多章因果句"

    # 5. 验证大纲中的因果句已成功打上大决战多线交织标记
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT plan_data FROM three_tier_outlines WHERE novel_id = ?", (novel_id,))
        row = await cur.fetchone()
        assert row is not None
        plan = json.loads(row["plan_data"])
        chap_3 = plan["volumes"][0]["chunks"][0]["chapters"][2]
        assert "【大决战多线交织】" in chap_3["confrontation"]
        assert len(chap_3["causalStatement"]) > 0

"""
test_dormant_awakening.py
单元测试：百万字伏笔暗线长跨度休眠与唤醒雷达引擎 (Dormant Plot Thread Awakening Radar)
"""

import pytest
import json
import aiosqlite
from app.core.paths import DATABASE_PATH
from app.services.dormant_awakening_service import (
    init_dormant_awakening_tables,
    scan_dormant_threads,
    generate_micro_awakening,
    adopt_awakening_beat
)


@pytest.mark.asyncio
async def test_dormant_awakening_suite():
    novel_id = "test_novel_dormant_001"

    # 1. 确保三层细纲表与预置大纲存在
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0) as db:
        await db.execute("PRAGMA journal_mode = WAL;")
        await db.execute("PRAGMA busy_timeout = 30000;")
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

        plan = {
            "novelId": novel_id,
            "volumes": [
                {
                    "volumeIndex": 1,
                    "volumeTitle": "东荒篇",
                    "chunks": [
                        {
                            "chunkIndex": 1,
                            "chunkName": "黑市风云",
                            "chapters": [
                                {
                                    "chapterIndex": 35,
                                    "chapterTitle": "茶坊偶遇",
                                    "confrontation": "旧冲突",
                                    "causalStatement": "旧因果"
                                }
                            ]
                        }
                    ]
                }
            ]
        }
        await db.execute(
            "INSERT OR REPLACE INTO three_tier_outlines (novel_id, plan_data, updated_at, chapter_number, surface_events, inner_intents, core_causality) VALUES (?, ?, datetime('now'), 0, '', '', '')",
            (novel_id, json.dumps(plan, ensure_ascii=False))
        )
        await db.commit()

    # 2. 扫描伏笔休眠状态测试（当前位于第 35 章）
    radar_data = await scan_dormant_threads(novel_id=novel_id, current_chapter_no=35)
    assert radar_data["novel_id"] == novel_id
    assert radar_data["current_chapter_no"] == 35
    assert len(radar_data["threads"]) >= 3, "应至少包含 3 条长线伏笔"
    assert "health_score" in radar_data

    # 验证是否包含待唤醒或昏迷伏笔
    target_thread = radar_data["threads"][0]
    assert "dormant_span" in target_thread
    assert "health_status" in target_thread

    # 3. 生成微震唤醒方案测试
    propose_res = await generate_micro_awakening(
        foreshadow_id=target_thread["id"],
        novel_id=novel_id,
        current_chapter_no=35
    )
    assert "options" in propose_res
    options = propose_res["options"]
    assert len(options) == 3, "应提供 3 种网文级微震唤醒方案"
    assert "chapter_beat" in options[0]

    # 4. 一键采纳微震方案测试
    selected_option = options[0]
    adopt_res = await adopt_awakening_beat(
        foreshadow_id=target_thread["id"],
        novel_id=novel_id,
        chapter_no=35,
        awakening_beat=selected_option["chapter_beat"],
        awakening_type=selected_option["awakening_type"]
    )
    assert adopt_res["success"] is True
    assert adopt_res["chapter_no"] == 35
    assert adopt_res["updated_outline"] is True, "应成功回写进第 35 章大纲"

    # 5. 验证数据库状态更新
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM foreshadow_awakenings WHERE id = ?", (adopt_res["awakening_id"],))
        aw_row = await cur.fetchone()
        assert aw_row is not None
        assert aw_row["chapter_no"] == 35

        cur_o = await db.execute("SELECT plan_data FROM three_tier_outlines WHERE novel_id = ?", (novel_id,))
        o_row = await cur_o.fetchone()
        assert o_row is not None
        saved_plan = json.loads(o_row["plan_data"])
        chap_35 = saved_plan["volumes"][0]["chunks"][0]["chapters"][0]
        assert "【伏笔微震唤醒】" in chap_35["confrontation"]
        assert selected_option["chapter_beat"] in chap_35["causalStatement"]

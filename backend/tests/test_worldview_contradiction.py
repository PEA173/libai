"""
test_worldview_contradiction.py
单元测试：全书主线伏笔与世界观冲突智能消解矩阵 (Worldview Contradiction Resolution Matrix)
"""

import pytest
import aiosqlite
from unittest.mock import patch, AsyncMock
from app.core.paths import DATABASE_PATH
from app.services.worldview_contradiction_service import (
    init_worldview_contradiction_tables,
    scan_worldview_contradictions,
    propose_resolutions,
    apply_resolution
)


@pytest.mark.asyncio
@patch("app.services.worldview_contradiction_service.call_llm", new_callable=lambda: AsyncMock(side_effect=RuntimeError("Test offline fallback")))
async def test_worldview_contradiction_suite(mock_llm):
    novel_id = "test_novel_wv_001"

    # 1. 确保基础关联表存在
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS world_settings (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                category TEXT DEFAULT '法则',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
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
        # 预置一条严苛的世界观铁律
        await db.execute("""
            INSERT OR REPLACE INTO world_settings (id, novel_id, title, content, category, created_at, updated_at)
            VALUES ('rule_001', ?, '大境界天堑铁律', '筑基修士绝不可凭虚御风超过三炷香时间', '境界体系', datetime('now'), datetime('now'))
        """, (novel_id,))
        await db.commit()

    # 2. 扫描世界观法则冲突测试
    test_content = "筑基期执事在半空御风凌虚，悬浮俯瞰主角，真元激荡数个时辰，追杀千里不休。"
    conflicts = await scan_worldview_contradictions(
        novel_id=novel_id,
        chapter_no=5,
        chapter_content=test_content
    )
    assert len(conflicts) >= 1, "应至少扫描出 1 处世界观冲突"
    target_conflict = conflicts[0]
    assert "id" in target_conflict
    assert target_conflict["status"] == "pending"
    assert "diagnosis" in target_conflict

    # 3. 推演三向消解矩阵方案测试
    propose_res = await propose_resolutions(
        contradiction_id=target_conflict["id"],
        novel_id=novel_id
    )
    assert "resolutions" in propose_res
    resolutions = propose_res["resolutions"]
    assert len(resolutions) == 3, "应生成三维消解矩阵方案（补丁/微修/反转）"

    # 检查方案类型
    res_types = [r["resolution_type"] for r in resolutions]
    assert "world_patch" in res_types
    assert "narrative_tuning" in res_types
    assert "twist_foreshadow" in res_types

    # 4. 一键采纳方案 A（设定打补丁法）
    patch_res = next(r for r in resolutions if r["resolution_type"] == "world_patch")
    apply_patch_result = await apply_resolution(
        resolution_id=patch_res["id"],
        novel_id=novel_id
    )
    assert apply_patch_result["success"] is True
    assert apply_patch_result["contradiction_id"] == target_conflict["id"]

    # 5. 验证数据库状态已标记为 resolved，且 world_settings 写入了法则补丁
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT status FROM worldview_contradictions WHERE id = ?", (target_conflict["id"],))
        c_row = await cur.fetchone()
        assert c_row["status"] == "resolved", "冲突状态应更新为已解决"

        cur = await db.execute("SELECT * FROM world_settings WHERE novel_id = ? AND category = '法则补丁'", (novel_id,))
        patch_row = await cur.fetchone()
        assert patch_row is not None, "应成功向 world_settings 写入法则补丁"

    # 6. 一键采纳方案 C（反转伏笔法）
    twist_res = next(r for r in resolutions if r["resolution_type"] == "twist_foreshadow")
    apply_twist_result = await apply_resolution(
        resolution_id=twist_res["id"],
        novel_id=novel_id
    )
    assert apply_twist_result["success"] is True

    # 验证 foreshadowings 表写入了反转暗线
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM foreshadowings WHERE novel_id = ?", (novel_id,))
        fs_row = await cur.fetchone()
        assert fs_row is not None, "应成功向伏笔池写入反转暗线伏笔"

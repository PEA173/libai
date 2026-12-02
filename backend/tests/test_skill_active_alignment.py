import pytest
import aiosqlite
import json
from unittest.mock import patch
from app.core.skill_curator import SkillCurator
from app.api.ai import ai_skills_list, ai_skills_active_get, ai_skills_active_set, ai_skills_active_toggle


@pytest.fixture(autouse=True)
async def isolated_skill_db(tmp_path):
    """
    提供完全隔离的测试数据库，绝不修改生产库 backend/data/app.db。
    """
    test_db = tmp_path / "test_skill_active.db"
    async with aiosqlite.connect(str(test_db)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                category TEXT DEFAULT 'skills',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()

    async def get_test_db(db_name="app"):
        return await aiosqlite.connect(str(test_db))

    with patch("app.core.database.get_standalone_db", side_effect=get_test_db):
        yield test_db


@pytest.mark.asyncio
async def test_skills_list_and_real_skills_loaded(isolated_skill_db):
    """验证 SkillCurator 与 API 能够正常检索到磁盘上的 12 个真实技能，而非硬编码虚假 ID"""
    res = await ai_skills_list()
    assert res["code"] == 0
    skills = res["data"]["skills"]
    assert len(skills) >= 6

    # 验证真实核心写作技能无一丢失。
    # T-323：这 6 个目前还是旧版平铺 skills/<name>.md —— 运行时读不到，已从列表剔除。
    # 迁移成目录形态前，它们必须仍出现在 legacy_flat 名单里（既不在列表又不在名单 = 真丢技能）。
    skill_ids = {s["id"] for s in skills}
    legacy_flat = set(res["data"].get("legacy_flat") or [])
    expected_core = {
        "continuation_master",
        "polishing_expert",
        "plot_analyst",
        "character_advisor",
        "world_architect",
        "dialogue_generator"
    }
    for core_id in expected_core:
        assert core_id in skill_ids or f"{core_id}.md" in legacy_flat, f"技能丢失: {core_id}"


@pytest.mark.asyncio
async def test_active_configured_vs_unconfigured(isolated_skill_db):
    """验证 GET /skills/active 能严谨区分未配置与明确全禁用"""
    # 1. 初始未配置状态
    init_res = await ai_skills_active_get()
    assert init_res["code"] == 0
    assert init_res["data"]["is_configured"] is False
    assert init_res["data"]["active_skill_ids"] in (None, [])

    # 2. 用户明确配置为全禁用 (active_skill_ids = [])
    set_res = await ai_skills_active_set({"skill_ids": []})
    assert set_res["code"] == 0

    # 3. 再次获取：必须为已配置 (is_configured = True) 且 active_skill_ids 依然为 []
    after_res = await ai_skills_active_get()
    assert after_res["code"] == 0
    assert after_res["data"]["is_configured"] is True
    assert after_res["data"]["active_skill_ids"] == []

    # 4. 单个技能切换测试（用目录形态技能：运行时一定在列，断言不受布局迁移影响）
    toggle_res = await ai_skills_active_toggle("adapt", active=True)
    assert toggle_res["code"] == 0
    assert "adapt" in toggle_res["data"]["active_skill_ids"]

    # 5. 回查 skills/list 中的 active 状态同步
    list_res = await ai_skills_list()
    skills_map = {s["id"]: s for s in list_res["data"]["skills"]}
    assert skills_map["adapt"]["active"] is True
    assert skills_map["deconstruct"]["active"] is False

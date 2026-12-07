"""技能体系 P0-1~P0-6 回归测试（分层隔离、系统只读保护、JSON契约校验、品牌清理）。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest


def test_p0_1_skill_tier_classification():
    from app.api.skill_api import _classify_skill_category, _classify_skill_tier

    # 面向作者的创作技能归 product
    for sid in ("trend_wind_vane", "cover_prompt_designer", "humanizer_de_ai_audit", "deconstruct", "douyin-open-cli"):
        assert _classify_skill_tier(sid, is_builtin=True) == "product", sid
        assert _classify_skill_category(sid, "product") != "系统规则"

    # 后端内部 Prompt 模板归 system
    for sid in ("agent_grounding_hard_constraint", "agent_plan_service_system", "aggregator_system", "extract_system"):
        assert _classify_skill_tier(sid, is_builtin=True) == "system", sid
        assert _classify_skill_category(sid, "system") == "系统规则"

    # 自定义与自动学习一律归 product
    assert _classify_skill_tier("my_custom_skill", is_builtin=False) == "product"
    assert _classify_skill_tier("skill_abc", is_builtin=True, is_gepa=True) == "product"


@pytest.mark.asyncio
async def test_p0_2_option_a_system_skill_save_rejected():
    from app.api.skill_api import BuiltinSkillSaveRequest, save_skill_body

    res = await save_skill_body(
        "agent_plan_service_system",
        BuiltinSkillSaveRequest(content="随便乱改系统底层规则"),
    )
    assert res["code"] == 403
    assert "只读保护" in res["message"]


@pytest.mark.asyncio
async def test_p0_3_json_contract_missing_fields_blocked():
    from app.api.skill_api import (
        BuiltinSkillSaveRequest,
        _extract_json_contract_fields,
        _validate_json_contract_preserved,
        save_skill_body,
    )

    repo_root = Path(__file__).resolve().parents[2]
    twv_body = (repo_root / "skills" / "trend_wind_vane" / "SKILL.md").read_text(encoding="utf-8")
    fields = _extract_json_contract_fields(twv_body)
    assert "report.headline" in fields
    assert "hotWords" in fields

    missing = _validate_json_contract_preserved(twv_body, "你是一个风向标助手，随便写一段中文总结。")
    assert "report.headline" in missing

    res = await save_skill_body(
        "trend_wind_vane",
        BuiltinSkillSaveRequest(content="你是一个风向标助手，随便写一段中文总结，不要输出任何字段。"),
    )
    assert res["code"] == 400
    assert "保存被拦截" in res["message"]
    assert res["data"]["missing_fields"]


def test_p0_5_brand_leak_and_empty_descriptions_fixed():
    from app.api.skill_api import _parse_skill_frontmatter

    repo_root = Path(__file__).resolve().parents[2]
    skills_dir = repo_root / "skills"

    plan_text = (skills_dir / "agent_plan_service_system" / "SKILL.md").read_text(encoding="utf-8")
    for bad in ("Trae", "Claude Code", "Antigravity", "Antigrav"):
        assert bad not in plan_text

    cover_json = (skills_dir / "cover_prompt_json" / "SKILL.md").read_text(encoding="utf-8")
    assert "agnes-image-2.5-flash" not in cover_json

    for sid in ("trend_analysis", "default_market_analysis", "default_ranking_analysis"):
        meta = _parse_skill_frontmatter((skills_dir / sid / "SKILL.md").read_text(encoding="utf-8"))
        assert meta.get("description") and not str(meta["description"]).startswith("#"), sid


def test_p0_7_no_config_prompts_shadowing_and_p1_4_p1_5_p1_7_p1_8():
    """P0-7 + P1-4 + P1-5 + P1-7 + P1-8：无旧目录截胡、缺失技能已迁入、死技能已删、笔误与空壳已修。"""
    repo_root = Path(__file__).resolve().parents[2]
    skills_dir = repo_root / "skills"
    config_prompts = repo_root / "backend" / "app" / "config" / "prompts"

    # P0-7 & P1-6: config/prompts/ 不再存在 .md 截胡文件
    assert list(config_prompts.glob("*.md")) == []
    planner = (skills_dir / "assistant_tool_planner" / "SKILL.md").read_text(encoding="utf-8")
    assert len(planner) >= 1800 and "ask_user_question" in planner

    # P1-4: 3 个确认死技能已删
    for dead in ("worldview_analyst", "aris_identity_default", "plan_system_template"):
        assert not (skills_dir / dead).exists(), dead

    # P1-5: 2 个反向缺失技能已迁入
    for migrated in ("fusion_candidates", "ranking_board_insight"):
        assert (skills_dir / migrated / "SKILL.md").is_file(), migrated

    # P1-7: 6 处笔误已修
    assert "multilated" not in (skills_dir / "default_negative" / "SKILL.md").read_text(encoding="utf-8")
    assert "散文" not in (skills_dir / "review_prose" / "SKILL.md").read_text(encoding="utf-8")
    assert "《《" not in (skills_dir / "method_card_1" / "SKILL.md").read_text(encoding="utf-8")
    assert "以下 9 种操作" in (skills_dir / "world_structure_update" / "SKILL.md").read_text(encoding="utf-8")
    assert "- agnes" not in (skills_dir / "cover_prompt_json" / "SKILL.md").read_text(encoding="utf-8")

    # P1-8: rhythm_pacing 已补实
    rp = (skills_dir / "rhythm_pacing" / "SKILL.md").read_text(encoding="utf-8")
    assert len(rp) >= 400 and "三幕推进" in rp


@pytest.mark.asyncio
async def test_p1_1_and_p1_2_readonly_loop_and_english_json_plus_placeholders():
    """P1-1 系统规则禁止关闭/停用/回滚；P1-2 英文 strict JSON 与 {占位符} 集合保护。"""
    from app.api.skill_api import (
        BuiltinSkillSaveRequest,
        SkillRollbackRequest,
        _extract_json_contract_fields,
        _validate_placeholders_preserved,
        disable_builtin_skill,
        rollback_skill_version,
        save_skill_body,
        toggle_skill_active,
    )

    # P1-1: system 规则禁止关闭、停用、回滚
    r_toggle = await toggle_skill_active("agent_plan_service_system", active=False)
    assert r_toggle["code"] == 403
    r_disable = await disable_builtin_skill("agent_plan_service_system")
    assert r_disable["code"] == 403
    r_rb = await rollback_skill_version(
        "agent_plan_service_system", "1", SkillRollbackRequest(actor="test", reason="test")
    )
    assert r_rb["code"] == 403

    # P1-2: 英文 strict JSON（cover_prompt_json）提取与拦截
    repo_root = Path(__file__).resolve().parents[2]
    cpj = (repo_root / "skills" / "cover_prompt_json" / "SKILL.md").read_text(encoding="utf-8")
    fields = _extract_json_contract_fields(cpj)
    assert "prompt" in fields and "negative_prompt" in fields

    # P1-2: {focus} 占位符删除或改名均被拦截
    missing, added = _validate_placeholders_preserved(
        "请润色以下文本，重点关注：{focus}。",
        "请润色以下文本，重点关注：{wrong_var}。",
    )
    assert missing == ["focus"] and added == ["wrong_var"]

    r_ph = await save_skill_body(
        "ai_polish_editor",
        BuiltinSkillSaveRequest(content="你是一位专业的小说编辑，请直接润色以下文本，保持原意不变。"),
    )
    assert r_ph["code"] == 400
    assert "占位符" in r_ph["message"]


@pytest.mark.asyncio
async def test_p1_1_batch_set_active_skills_preserves_system_tier():
    """P1-1 纵深保护：批量 PUT /active 即使遗漏 system 规则，服务端也强制保留。"""
    from unittest.mock import AsyncMock, MagicMock
    from app.api.skill_api import ActiveSkillsRequest, set_active_skills

    fake_db = MagicMock()
    fake_db.execute = AsyncMock()
    fake_db.commit = AsyncMock()
    fake_db.close = AsyncMock()

    with (
        patch("app.core.database.get_standalone_db", new=AsyncMock(return_value=fake_db)),
        patch("app.core.dsh_skill_catalog.sync", return_value=(True, "ok")),
    ):
        resp = await set_active_skills(ActiveSkillsRequest(skill_ids=["trend_wind_vane"]))

    assert resp["code"] == 0
    saved = resp["data"]["active_skill_ids"]
    assert "trend_wind_vane" in saved
    assert "agent_plan_service_system" in saved
    assert "agent_grounding_hard_constraint" in saved

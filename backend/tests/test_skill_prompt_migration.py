# backend/tests/test_skill_prompt_migration.py
"""Skill 迁移不变式（2026-10-22，对标 OpenWrite SKILL.md 体系）。

25 条 config/prompts 提示词已迁移为 config/skills/<id>/SKILL.md（唯一事实源）：
- get_prompt 解析序：旧文件（迁移期/测试注入）→ 技能正文 → 代码 default
- prompt_versioning 发布路由到 SKILL.md（保留 frontmatter，只换正文）
- skill_curator 合并内置技能源（include_builtin=True；同名用户技能覆盖）
- 磁盘同步纳入内置技能包（读正文剥 frontmatter）

棘轮意义：任何一条技能包被删/正文清空 = 生产真源回退，本文件与
test_prompt_coverage_v 的 A 桶判定会一起失败。
"""
from pathlib import Path

import pytest

from app.core.prompt_registry import (
    SKILLS_DIR as PR_SKILLS_DIR,
    get_prompt,
    get_skill_body,
)
from app.core.skill_curator import SkillCurator
from app.services import prompt_versioning as pv


EXPECTED_SKILL_IDS = frozenset({
    "ai_prose_generation_skeleton", "ai_prose_candidate_skeleton",
    "incubate_stage_title", "incubate_stage_intro", "incubate_stage_outline",
    "incubate_stage_world", "incubate_stage_gold_finger", "incubate_stage_characters",
    "incubate_stage_category", "incubate_assistant_chat", "incubate_assistant_draft",
    "incubate_ranking_scan", "review_chief_editor", "review_prose", "review_plot",
    "review_character", "review_detail", "review_continuity", "review_reader",
    "market_analysis_prompt", "ranking_analysis_prompt", "layer1_output_format",
    "agent_grounding_hard_constraint", "aris_identity", "assistant_tool_planner",
})

INFRA_NOT_AGENT_VISIBLE = {"layer1_output_format", "agent_grounding_hard_constraint",
                           "aris_identity", "assistant_tool_planner"}


class TestBuiltinSkillPackages:
    """内置技能包存在性 + 格式完整性（生产真源在位判定）。"""

    def test_all_25_skill_packages_exist_with_body(self):
        for pid in EXPECTED_SKILL_IDS:
            body = get_skill_body(pid)
            assert body, f"技能包缺失或正文为空: {pid}"

    def test_frontmatter_not_leaking_into_prompt_body(self):
        body = get_skill_body("review_prose") or ""
        assert "agent_visible:" not in body
        assert "origin_prompt:" not in body
        assert not body.startswith("---")

    def test_infra_skills_agent_visible_policy(self):
        """2026-10-23 用户口径变更：所有技能一律可被 AI 选用（agent_visible=true），
        基础设施技能也不再屏蔽；本用例从「标记不可见」改为「全量可见」断言。"""
        for pid in INFRA_NOT_AGENT_VISIBLE:
            text = (PR_SKILLS_DIR / pid / "SKILL.md").read_text(encoding="utf-8")
            assert "agent_visible: true" in text, pid

    def test_get_prompt_serves_skill_body(self):
        body = get_skill_body("incubate_stage_title") or ""
        served = get_prompt("incubate_stage_title", "FALLBACK_SENTINEL_X")
        assert served == body.strip()
        assert "FALLBACK_SENTINEL_X" not in served


class TestGetPromptFallbackChain:
    """回退链：旧文件 → 技能 → default（旧文件缺失时技能接管）。"""

    def test_missing_everywhere_falls_back_to_default(self, tmp_path, monkeypatch):
        from app.core import prompt_registry as pr
        monkeypatch.setattr(pr, "PROMPTS_DIR", tmp_path / "nope")
        monkeypatch.setattr(pr, "SKILLS_DIR", tmp_path / "nope_skills")
        pr._cache.clear()
        try:
            assert get_prompt("totally_unknown_pid", "内置默认") == "内置默认"
        finally:
            pr._cache.clear()

    def test_legacy_file_shadows_skill_for_test_isolation(self, tmp_path, monkeypatch):
        from app.core import prompt_registry as pr
        prompts_dir = tmp_path / "prompts"
        prompts_dir.mkdir()
        (prompts_dir / "review_prose.md").write_text("哨兵旧文件内容", encoding="utf-8")
        skills_dir = tmp_path / "skills_builtin"
        skills_dir.mkdir()
        monkeypatch.setattr(pr, "PROMPTS_DIR", prompts_dir)
        monkeypatch.setattr(pr, "SKILLS_DIR", skills_dir)
        pr._cache.clear()
        try:
            assert get_prompt("review_prose", "D") == "哨兵旧文件内容"
        finally:
            pr._cache.clear()

    def test_skill_serves_when_legacy_absent(self, tmp_path, monkeypatch):
        from app.core import prompt_registry as pr
        prompts_dir = tmp_path / "prompts"
        prompts_dir.mkdir()
        skills_dir = tmp_path / "skills_builtin" / "some_skill"
        skills_dir.mkdir(parents=True)
        (skills_dir / "SKILL.md").write_text(
            "---\nname: some_skill\n---\n\n技能正文哨兵", encoding="utf-8"
        )
        monkeypatch.setattr(pr, "PROMPTS_DIR", prompts_dir)
        monkeypatch.setattr(pr, "SKILLS_DIR", tmp_path / "skills_builtin")
        pr._cache.clear()
        try:
            assert get_prompt("some_skill", "D") == "技能正文哨兵"
        finally:
            pr._cache.clear()


class TestSkillCuratorBuiltinSource:
    """skill_curator 内置技能源合并与加载兜底。"""

    def test_list_skills_includes_builtin_with_flags(self):
        res = SkillCurator().list_skills(include_builtin=True)
        assert res["success"]
        by_name = {s["name"]: s for s in res["skills"]}
        for pid in EXPECTED_SKILL_IDS:
            assert pid in by_name, f"内置技能未入索引: {pid}"
            assert by_name[pid]["builtin"] is True
            # 2026-10-23：全部技能可被 AI 选用，不再按基础设施名单屏蔽
            assert by_name[pid]["agent_visible"] is True

    def test_list_skills_default_excludes_builtin(self):
        """默认不带内置：SkillContextLoader 的 Level1 索引行为零变化。"""
        res = SkillCurator().list_skills()
        assert res["success"]
        assert all(not s.get("builtin") for s in res["skills"])

    def test_load_skill_builtin_fallback(self):
        res = SkillCurator().load_skill("review_prose")
        assert res.get("success") is True
        assert "SKILL" in (res.get("content") or "") or res.get("content")


class TestPromptVersioningPublishRouting:
    """发布路由：已迁移 id 落 SKILL.md（frontmatter 保留，仅换正文）。"""

    def test_resolve_routes_migrated_id_to_skill_md(self):
        target = pv._resolve_file_path("", "review_prose")
        assert target.name == "SKILL.md"
        assert target.parent.name == "review_prose"

    def test_resolve_keeps_legacy_for_unmigrated_id(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pv, "PROMPTS_DIR", tmp_path)
        target = pv._resolve_file_path("", "not_migrated_pid")
        assert target == tmp_path / "not_migrated_pid.md"

    def test_atomic_write_preserves_skill_frontmatter(self, tmp_path):
        skill_md = tmp_path / "some_skill" / "SKILL.md"
        skill_md.parent.mkdir(parents=True)
        skill_md.write_text(
            "---\nname: some_skill\nagent_visible: true\n---\n\n旧正文", encoding="utf-8"
        )
        pv._atomic_write(skill_md, "新正文内容")
        text = skill_md.read_text(encoding="utf-8")
        assert text.startswith("---\nname: some_skill\nagent_visible: true\n---")
        assert "新正文内容" in text
        assert "旧正文" not in text

    def test_atomic_write_plain_file_unchanged(self, tmp_path):
        f = tmp_path / "plain.md"
        pv._atomic_write(f, "全文写入")
        assert f.read_text(encoding="utf-8") == "全文写入"

    def test_iter_controlled_files_includes_builtin_skills(self):
        found = {}
        for path, prompt_id, owner, activation, reader in pv._iter_controlled_files():
            found[prompt_id] = (path, owner, activation, reader)
        for pid in ("review_prose", "incubate_stage_title"):
            path, owner, activation, reader = found[pid]
            assert path.name == "SKILL.md"
            assert owner == pv.OWNER_FUNCTION
            assert activation == pv.ACT_PROMPT_FILE
            assert reader is not None  # 内置技能读取器：剥 frontmatter

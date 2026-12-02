"""Tests for ProseForge integration modules."""
import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


class TestGuardSystem:
    """Test the ProseForge guard registry and individual guards."""

    def test_registry_registration(self):
        from app.services.guards.guard_registry import GUARD_REGISTRY
        pf_guards = [k for k in GUARD_REGISTRY if k in [
            'continuity_evidence', 'canon_evidence', 'hallucination',
            'scene_delta', 'scene_grounding', 'narrative_rhythm',
            'dialogue_quality', 'prose_authenticity', 'reader_engagement',
            'compliance_selfcheck',
        ] or k.startswith('texture_')]
        assert len(pf_guards) >= 10

    def test_pf_modes_registered(self):
        from app.services.guards.guard_registry import GUARD_MODES
        assert 'pf_draft' in GUARD_MODES
        assert 'pf_standard' in GUARD_MODES
        assert 'pf_submission' in GUARD_MODES
        assert 'pf_texture' in GUARD_MODES

    def test_continuity_guard_passes_chapter1(self):
        from app.services.proseforge.guards.continuity_evidence_guard import run_continuity_evidence_check
        result = run_continuity_evidence_check(1, "测试内容")
        assert result['status'] == 'PASS'

    def test_scene_delta_short_text(self):
        from app.services.proseforge.guards.scene_delta_guard import run_scene_delta_check
        result = run_scene_delta_check("短文本", chapter_type="normal")
        assert 'overall_passed' in result
        assert 'effective_scene_delta_count' in result

    def test_narrative_rhythm_returns_score(self):
        from app.services.proseforge.guards.narrative_rhythm_guard import run_narrative_rhythm_check
        text = '李墨白站在山巅。他深吸一口气。远处传来雷声。'
        result = run_narrative_rhythm_check(text, chapter_no=1)
        assert 'status' in result
        assert 'score' in result

    def test_compliance_guard(self):
        from app.services.proseforge.guards.compliance_selfcheck_guard import run_compliance_selfcheck
        result = run_compliance_selfcheck("正常的小说内容", chapter_no=1)
        assert result['status'] in ('PASS', 'WARNING', 'FAIL', 'BLOCK')

    def test_guard_runners_via_registry(self):
        from app.services.guards.guard_registry import run_guards
        text = '李墨白站在山巅，手中长剑泛起寒光。'
        result = run_guards(text, chapter_no=1, mode='pf_draft')
        assert result['guards_run'] >= 3
        assert 'status' in result
        assert 'score' in result


class TestRevisionPlanner:
    """Test the revision planner pipeline."""

    def test_schema_finding(self):
        from app.services.proseforge.revision.schema import Finding, Severity
        f = Finding(source="test", code="TEST_CODE", severity=Severity.WARNING, message="test msg")
        assert f.source == "test"
        assert f.severity == Severity.WARNING

    def test_schema_severity_normalize(self):
        from app.services.proseforge.revision.schema import Severity, normalize_severity
        assert normalize_severity("WARN") == Severity.WARNING
        assert normalize_severity("FAIL") == Severity.ERROR
        assert normalize_severity("INFO") == Severity.INFO

    def test_text_span(self):
        from app.services.proseforge.revision.schema import TextSpan
        span = TextSpan(char_start=0, char_end=5)
        assert span.has_offset() is True
        assert span.has_paragraph() is False

    def test_planner_generates_actions(self):
        from app.services.proseforge.revision.schema import Finding, Severity
        from app.services.proseforge.revision.planner import plan
        findings = [Finding(source="test", code="CHEN_MO_JI_MIAO", severity=Severity.WARNING, message="test", evidence="顿了顿")]
        text = "他顿了顿，继续说道。"
        actions = plan(findings, text)
        assert isinstance(actions, list)

    def test_planner_skips_non_actionable(self):
        from app.services.proseforge.revision.schema import Finding, Severity
        from app.services.proseforge.revision.planner import plan
        findings = [Finding(source="test", code="UNKNOWN", severity=Severity.WARNING, message="test")]
        actions = plan(findings, "测试文本")
        assert len(actions) == 0

    def test_executor_applies_replacement(self):
        from app.services.proseforge.revision.action import Action, OP_REPLACE
        from app.services.proseforge.revision.schema import TextSpan
        from app.services.proseforge.revision.executor import execute
        action = Action(op=OP_REPLACE, location=TextSpan(char_start=1, char_end=4), args={"original": "ABC", "replacement": "XYZ"})
        new_text, log = execute([action], "AABCDEF")
        assert "XYZ" in new_text

    def test_anti_ai_adapter(self):
        from app.services.proseforge.revision.adapters.anti_ai import adapt
        agent_output = {"findings": [{"level": "WARN", "message": "AI套话 [CHEN_MO_JI_MIAO]: '顿了顿'", "evidence": "顿了顿"}]}
        findings = adapt(agent_output, text="他顿了顿")
        assert isinstance(findings, list)


class TestStorySystem:
    """Test story health and arc checker."""

    def test_story_health_empty_db(self):
        import tempfile, os
        from app.services.proseforge.story.story_health import check_story_health
        import aiosqlite
        import asyncio

        async def _test():
            db_path = os.path.join(tempfile.gettempdir(), "test_story_health.db")
            db = await aiosqlite.connect(db_path)
            await db.execute("CREATE TABLE IF NOT EXISTS pf_story_contracts (id INTEGER PRIMARY KEY, novel_id INTEGER, chapter_no INTEGER, contract_type TEXT, contract_json TEXT)")
            await db.execute("CREATE TABLE IF NOT EXISTS pf_story_commits (id INTEGER PRIMARY KEY, novel_id INTEGER, chapter_no INTEGER, commit_json TEXT, event_ledger TEXT)")
            await db.commit()
            result = await check_story_health(db, novel_id=1)
            await db.close()
            os.unlink(db_path)
            return result

        result = asyncio.run(_test())
        assert result['status'] == 'OK'
        assert result['contract_count'] == 0
        assert len(result['empty_hints']) > 0


class TestVoicePack:
    """Test voice pack loading and validation."""

    def test_validator_valid_pack(self):
        from app.services.proseforge.voice.voice_pack_validator import validate_voice_pack
        pack = {
            "pack_id": "test_pack",
            "name": "测试声纹包",
            "role_type": "protagonist",
            "tone": {"base": "沉稳", "emotion_range": {"calm": 0.7, "angry": 0.3}},
            "narration_levels": {"dialect_level": 0, "meme_level": 1},
            "meme_policy": {"allowed_level": "light"},
        }
        result = validate_voice_pack(pack)
        assert result.is_valid

    def test_validator_missing_required(self):
        from app.services.proseforge.voice.voice_pack_validator import validate_voice_pack
        result = validate_voice_pack({"name": "no_id"})
        assert not result.is_valid
        assert any(e.field == "pack_id" for e in result.errors)

    def test_validator_invalid_emotion_warns(self):
        from app.services.proseforge.voice.voice_pack_validator import validate_voice_pack
        pack = {
            "pack_id": "test", "name": "test", "role_type": "protagonist",
            "tone": {"emotion_range": {"invalid_emotion": 0.5}},
        }
        result = validate_voice_pack(pack)
        assert result.has_warnings

    def test_loader_real_bundle_extracts_all_defined_roles(self):
        """磁盘上唯一的 bundle 有 4 个角色，抽出来必须正好 4 个，一个都不许丢。

        白名单收紧到 4 个键之后，这条就是"收紧没有切掉真实数据"的证据；
        以后谁给 bundle 加角色却忘了登记键，会撞下一条警告用例。
        """
        from app.services.proseforge.voice.voice_pack_loader import load_voice_packs
        subs = [p for p in load_voice_packs() if p.get("_bundle_id") == "xianxia_character"]
        assert len(subs) == 4, f"xianxia bundle 应抽出 4 个子包，实际 {len(subs)}"
        assert {s.get("role_type") for s in subs} == {"protagonist", "elder", "villain", "merchant"}

    def test_loader_warns_instead_of_silently_dropping_unknown_role(self, caplog):
        """白名单外的角色键不许静默丢，必须点名。

        2026-10-03 之前这里是 `for key in role_keys: if key in bundle` ——
        不认识的键直接跳过，作者的 YAML 里写了角色、界面上当它不存在，
        和扫榜那次「字段白名单丢掉 read_count」是同一个形状。
        """
        import logging
        from pathlib import Path
        from app.services.proseforge.voice.voice_pack_loader import _extract_sub_packs

        bundle = {
            "pack_id": "b1",
            "type": "character_voice_bundle",
            "protagonist": {"pack_id": "p1", "name": "主角"},
            "companion": {"pack_id": "c1", "name": "同伴"},
        }
        with caplog.at_level(logging.WARNING):
            subs = _extract_sub_packs(bundle, Path("b1.yaml"))

        assert [s["pack_id"] for s in subs] == ["p1"]
        msgs = " ".join(r.getMessage() for r in caplog.records)
        assert "companion" in msgs, f"未认角色键没有喊出来，只有：{msgs!r}"
        assert "voice_pack_loader" in msgs


class TestOutlineSimilarity:
    """Test outline similarity detection."""

    def test_same_content_high_similarity(self):
        from app.services.proseforge.outline.similarity import OutlineSimilarity
        engine = OutlineSimilarity()
        result = engine.compare("标题", "标题", "内容", "内容", "", "", "", "")
        assert result['similarity_score'] >= 70
        assert result['classification'] == 'high_similarity'

    def test_different_content_low_similarity(self):
        from app.services.proseforge.outline.similarity import OutlineSimilarity
        engine = OutlineSimilarity()
        result = engine.compare("仙侠小说", "都市小说", "修仙世界元婴境界", "现代都市职场", "仙侠", "都市", "", "")
        assert result['similarity_score'] < 70

    def test_empty_content_returns_score(self):
        from app.services.proseforge.outline.similarity import OutlineSimilarity
        engine = OutlineSimilarity()
        result = engine.compare("", "", "", "", "", "", "", "")
        assert 0 <= result['similarity_score'] <= 100


class TestL2Aggregators:
    """Test L2 aggregator guards."""

    def test_scene_grounding(self):
        from app.services.proseforge.guards.scene_grounding_guard import run_scene_grounding_check
        text = '月光洒在青石板路上，空气中弥漫着松木的清香。李墨白握紧手中的剑，感受着剑柄传来的冰凉触感。'
        result = run_scene_grounding_check(text, chapter_no=1)
        assert 'status' in result
        assert 'score' in result

    def test_prose_authenticity(self):
        from app.services.proseforge.guards.prose_authenticity_guard import run_prose_authenticity_check
        text = '他站在那里，看着远方。风轻轻吹过，带来一丝凉意。'
        result = run_prose_authenticity_check(text, chapter_no=1)
        assert 'status' in result
        assert 'score' in result

    def test_reader_engagement(self):
        from app.services.proseforge.guards.reader_engagement_guard import run_reader_engagement_check
        text = '黑暗中传来一声尖叫。李墨白猛地睁开眼睛，发现自己的手在颤抖。'
        result = run_reader_engagement_check(text, chapter_no=1)
        assert 'status' in result
        assert 'score' in result


class TestAgentReview:
    """Test multi-agent review system."""

    def test_agent_registry(self):
        from app.services.proseforge.agents import AGENT_REGISTRY, MODE_AGENTS
        assert 'continuity' in AGENT_REGISTRY
        assert 'character' in AGENT_REGISTRY
        assert 'prose' in AGENT_REGISTRY
        assert 'plot' in AGENT_REGISTRY
        assert 'reader' in AGENT_REGISTRY
        assert 'detail' in AGENT_REGISTRY
        assert 'light' in MODE_AGENTS
        assert 'full' in MODE_AGENTS

    def test_light_mode_agents(self):
        from app.services.proseforge.agents import MODE_AGENTS
        assert len(MODE_AGENTS['light']) == 3
        assert len(MODE_AGENTS['full']) == 6

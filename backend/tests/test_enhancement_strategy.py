# -*- coding: utf-8 -*-
"""
P0-4 AI 增强策略系统：核心模块单元测试。

覆盖：
- 策略模型：序列化往返 / 非法值拒绝
- 指令完备性：10 目标 × 4 强度 × 7 边界 × 7 上下文源
- StrategyResolver：专业模式动态定档 / 冲突高潮章提升 / locked_text 恒注入 / 改动率上限
- ContextBuilder：按 sources 按需装配 / locked_text 恒注入（mock DB）
- PromptComposer：边界禁令 / 锁定内容 / 段落画像 / 目标文本注入
- OutputValidator：锁定 exact/punct/violated / 校验顺序 / POV / 新实体 /
  段落 fail / 改动率仅 WARN 不 FAIL
"""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.core.enhancement_strategy import (
    BOUNDARY_RULES, ENHANCEMENT_BOUNDARIES, ENHANCEMENT_CONTEXT_SOURCES,
    ENHANCEMENT_GOALS, GOAL_DIRECTIVES, INTENSITY_CHANGE_LIMITS,
    INTENSITY_DIRECTIVES, ENHANCEMENT_INTENSITIES, EnhancementStrategy,
    StrategyResolver,
)
from app.core.enhancement_validator import (
    analyze_issues, check_locked_spans, check_new_entities, validate_output,
    check_prompt_leak, check_output_format, check_content_completeness,
)
from app.core.enhancement_prompts import compose_enhancement_messages


# ==================== 策略模型 ====================

class TestStrategyModel:
    def test_from_to_dict_roundtrip(self):
        s = EnhancementStrategy(
            goals=["polish", "emotion"],
            intensity="deep",
            boundaries=["plot_facts", "pov"],
            context_sources=["current_chapter", "characters"],
            locked_spans=[{"index": 0, "text": "他沉默了很久。"}],
        )
        assert EnhancementStrategy.from_dict(s.to_dict()).to_dict() == s.to_dict()

    def test_defaults(self):
        s = EnhancementStrategy()
        assert s.goals == ["polish", "emotion", "pacing"]  # V2：rhythm 归一化为 pacing
        assert s.intensity == "standard"
        assert s.boundaries == list(ENHANCEMENT_BOUNDARIES)
        assert s.paragraph_policy == "smart"  # V2 §8 P0 默认智能档
        assert s.custom_prompt == ""

    def test_validate_rejects_bad_values(self):
        assert EnhancementStrategy(goals=["unknown_goal"]).validate() is not None
        assert EnhancementStrategy(intensity="nuke").validate() is not None
        assert EnhancementStrategy(boundaries=["no_rule"]).validate() is not None
        assert EnhancementStrategy(context_sources=["no_source"]).validate() is not None
        assert EnhancementStrategy(paragraph_policy="nuke").validate() is not None
        # V2：custom 目标必须带 custom_prompt
        assert EnhancementStrategy(goals=["custom"]).validate() is not None
        assert EnhancementStrategy(goals=["custom"], custom_prompt="多写点心理描写").validate() is None

    def test_validate_accepts_all_valid(self):
        assert EnhancementStrategy().validate() is None


# ==================== V2 目标/强度枚举对齐 ====================

class TestV2EnumAlignment:
    def test_goal_aliases_normalized(self):
        """V2：旧名 rhythm/foreshadow/readable 归一化为 pacing/foreshadowing/web_novel_readability。"""
        s = EnhancementStrategy(goals=["rhythm", "foreshadow", "readable"])
        assert s.goals == ["pacing", "foreshadowing", "web_novel_readability"]
        s2 = EnhancementStrategy(goals=["pacing", "foreshadowing", "web_novel_readability"])
        assert s2.validate() is None  # 新名直接合法

    def test_intensity_aliases_normalized(self):
        """V2：professional → adaptive（兼容旧名）。"""
        assert EnhancementStrategy(intensity="professional").intensity == "adaptive"
        assert EnhancementStrategy(intensity="adaptive").validate() is None

    def test_adaptive_mapping_same_as_professional(self):
        """adaptive（原 professional）动态定档语义不变。"""
        r = StrategyResolver.resolve(EnhancementStrategy(intensity="adaptive"), issue_count=3)
        assert r.effective_intensity == "deep"
        r0 = StrategyResolver.resolve(EnhancementStrategy(intensity="adaptive"), issue_count=0)
        assert r0.effective_intensity == "light"

    def test_v2_boundaries_present(self):
        """V2 §5：新增作者意图/文风两条边界（key 与禁令文本齐全）。"""
        for b, semantic in (
            ("preserve_author_intent", "作者的表达意图"),
            ("preserve_narrative_voice", "叙事文风声线"),
        ):
            assert b in ENHANCEMENT_BOUNDARIES
            assert b in BOUNDARY_RULES
            resolved = StrategyResolver.resolve(EnhancementStrategy(boundaries=[b, "plot_facts"]))
            assert any(semantic in rule for rule in resolved.boundary_rules)

    def test_paragraph_policy_resolution(self):
        """V2 §8 P0：段落节奏四档进 ResolvedStrategy 与 notes。"""
        for p in ("smart", "conservative", "compact", "relaxed"):
            resolved = StrategyResolver.resolve(EnhancementStrategy(paragraph_policy=p))
            assert resolved.paragraph_policy == p
            assert resolved.paragraph_policy_directive
        # 非法档拒绝
        assert EnhancementStrategy(paragraph_policy="nuke").validate() is not None

    def test_goal_auto_context_expansion(self):
        """V2 §6：目标自动提升上下文源（与勾选取并集）。"""
        resolved = StrategyResolver.resolve(
            EnhancementStrategy(goals=["character"], context_sources=["world"]))
        for src in ("characters", "relationships", "current_character_state", "world", "locked_text"):
            assert src in resolved.context_sources
        resolved2 = StrategyResolver.resolve(
            EnhancementStrategy(goals=["immersion"], context_sources=[]))
        for src in ("world", "locations", "factions", "items", "rules", "locked_text"):
            assert src in resolved2.context_sources
        resolved3 = StrategyResolver.resolve(
            EnhancementStrategy(goals=["pacing"], context_sources=[]))
        assert "outline_goal" in resolved3.context_sources

    def test_custom_directive_injected(self):
        """V2：custom 指令进入 resolved.custom_directive，且 goal_directives 不含 custom 占位。"""
        resolved = StrategyResolver.resolve(
            EnhancementStrategy(goals=["polish", "custom"], custom_prompt="多写人物心理"))
        assert "多写人物心理" in resolved.custom_directive
        assert "自定义" not in "".join(resolved.goal_directives)


# ==================== 指令完备性 ====================

class TestDirectiveCompleteness:
    def test_goal_set_complete(self):
        """V2：12 个增强目标（含 de_ai 去除AI味）——除 custom（由 custom_prompt 提供指令）外全部有指令与标签。"""
        assert len(ENHANCEMENT_GOALS) == 12
        assert "de_ai" in ENHANCEMENT_GOALS
        for g in ENHANCEMENT_GOALS:
            assert g in __import__(
                "app.core.enhancement_strategy", fromlist=["GOAL_LABELS"]).GOAL_LABELS
        for g in ENHANCEMENT_GOALS:
            if g != "custom":
                assert g in GOAL_DIRECTIVES

    def test_intensity_set_complete(self):
        """4 档强度全部有指令与改动率上限（adaptive 为动态档）。"""
        assert len(ENHANCEMENT_INTENSITIES) == 4
        for i in ENHANCEMENT_INTENSITIES:
            assert i in INTENSITY_DIRECTIVES
            assert i in INTENSITY_CHANGE_LIMITS

    def test_boundary_set_complete(self):
        """V2：9 条创作边界全部有禁令文本。"""
        assert len(ENHANCEMENT_BOUNDARIES) == 9
        for b in ENHANCEMENT_BOUNDARIES:
            assert b in BOUNDARY_RULES

    def test_context_source_set_complete(self):
        """V2：15 个上下文源（locked_text 恒注入）。"""
        assert len(ENHANCEMENT_CONTEXT_SOURCES) == 15
        assert "locked_text" in ENHANCEMENT_CONTEXT_SOURCES


# ==================== StrategyResolver ====================

class TestResolver:
    def _strategy(self, **kw):
        base = dict(intensity="adaptive")
        base.update(kw)
        return EnhancementStrategy(**base)

    def test_adaptive_dynamic_mapping(self):
        """adaptive（V2 主名，原 professional）：问题 ≥3 → deep、1-2 → standard、0 → light。"""
        assert StrategyResolver.resolve(self._strategy(), issue_count=3).effective_intensity == "deep"
        assert StrategyResolver.resolve(self._strategy(), issue_count=2).effective_intensity == "standard"
        assert StrategyResolver.resolve(self._strategy(), issue_count=1).effective_intensity == "standard"
        assert StrategyResolver.resolve(self._strategy(), issue_count=0).effective_intensity == "light"

    def test_adaptive_default_without_issues(self):
        resolved = StrategyResolver.resolve(self._strategy())
        assert resolved.effective_intensity == "standard"
        assert any("默认取" in n for n in resolved.notes)

    def test_change_limit_follows_effective(self):
        assert StrategyResolver.resolve(self._strategy(), issue_count=3).change_limit == 0.70
        assert StrategyResolver.resolve(self._strategy(), issue_count=0).change_limit == 0.15
        assert StrategyResolver.resolve(
            EnhancementStrategy(intensity="light")).change_limit == 0.15

    def test_conflict_chapter_boosts_light(self):
        """冲突/高潮章提升一档：light → standard。"""
        resolved = StrategyResolver.resolve(self._strategy(), issue_count=0, chapter_type="climax")
        assert resolved.effective_intensity == "standard"
        assert any("提升一档" in n for n in resolved.notes)
        # 普通章节不提升
        resolved2 = StrategyResolver.resolve(self._strategy(), issue_count=1, chapter_type="normal")
        assert resolved2.effective_intensity == "standard"

    def test_locked_text_forced_into_sources(self):
        """locked_text 恒注入上下文源（P0 原文保护，不可关闭）。"""
        resolved = StrategyResolver.resolve(EnhancementStrategy(context_sources=["characters"]))
        assert "locked_text" in resolved.context_sources

    def test_goal_directives_follow_selection_order(self):
        resolved = StrategyResolver.resolve(EnhancementStrategy(goals=["polish", "dialogue"]))
        assert len(resolved.goal_directives) == 2
        assert "文笔润色" in resolved.goal_directives[0]

    def test_invalid_strategy_raises(self):
        with pytest.raises(ValueError):
            StrategyResolver.resolve(EnhancementStrategy(goals=["bogus"]))


# ==================== ContextBuilder（mock DB） ====================

def _fake_db_ctx(rows):
    """构造可 await 的假 DB：fetchone/fetchall 由 rows 队列提供。"""

    class FakeCursor:
        def __init__(self, kind):
            self._kind = kind

        async def fetchone(self):
            # novels 表 → None；其余一律 None（无历史数据）
            return None

        async def fetchall(self):
            return []

    class FakeDB:
        async def execute(self, sql, params=()):
            return FakeCursor(sql)

        async def close(self):
            return None

    return FakeDB()


class TestContextBuilder:
    @pytest.fixture
    def patched_db(self, monkeypatch):
        """替换 enhancement_context 的 DB 与取数函数（不触碰真实数据库）。"""
        import app.core.enhancement_context as mod

        async def _fake_get_db(*a, **kw):
            return _fake_db_ctx(None)

        monkeypatch.setattr("app.core.database.get_standalone_db", _fake_get_db)
        monkeypatch.setattr(mod, "_load_chapter_meta", AsyncMock(return_value={
            "novel_title": "测试小说", "selling_point": "爽文", "prev_tail": ""}))
        monkeypatch.setattr(mod, "_load_canonical_blocks", AsyncMock(return_value={
            "characters": "林小满｜冷静", "relationships": "林小满 → 他（师徒）",
            "world": "仙侠/青云门：入门弟子"}))
        monkeypatch.setattr(mod, "_load_outline", AsyncMock(return_value="第一章：入门"))
        return mod

    def test_sources_filtering(self, patched_db):
        """只勾选 characters → 人物注入，世界观/大纲留空。"""
        ctx = asyncio.run(patched_db.build_enhancement_context(
            "n1", 3, ["characters"], []))
        assert ctx["novel_title"] == "测试小说"
        assert "林小满" in ctx["chars_text"]
        assert ctx["world_text"] == ""
        assert ctx["outline_text"] == ""
        assert isinstance(ctx["para_profile"], dict) or ctx["para_profile"] is None

    def test_locked_text_always_injected(self, patched_db):
        """锁定内容恒注入（即使 sources 不含 locked_text）。"""
        ctx = asyncio.run(patched_db.build_enhancement_context(
            "n1", 3, ["characters"],
            [{"index": 0, "text": "他沉默了很久。"}]))
        assert "他沉默了很久。" in ctx["locked_text"]


# ==================== PromptComposer ====================

class TestComposer:
    def _resolved(self, **kw):
        base = dict(goals=["polish"], intensity="standard")
        base.update(kw)
        return StrategyResolver.resolve(EnhancementStrategy(**base))

    def test_boundaries_and_locked_in_system(self):
        resolved = self._resolved(
            boundaries=["plot_facts", "pov"],
            locked_spans=[{"index": 0, "text": "他沉默了很久。"}],
        )
        ctx = {"novel_title": "测试小说", "chars_text": "林小满｜冷静",
               "prev_tail": "上一章结尾", "para_profile": None}
        msgs = compose_enhancement_messages(resolved, ctx, "目标文本", mode="selection")
        sys_text = msgs[0]["content"]
        assert "严禁改变任何剧情事实" in sys_text          # 边界禁令注入
        assert "严禁改变叙事视角" in sys_text
        assert "作者锁定内容（P0 最高优先级）" in sys_text  # 锁定内容恒注入
        assert "[锁定1] 他沉默了很久。" in sys_text
        assert "段落结构（Paragraph Intelligence）" in sys_text  # 段落智能内置
        user_text = msgs[1]["content"]
        assert "【目标文本】" in user_text
        assert "测试小说" in user_text
        assert "林小满" in user_text
        assert "上一章结尾" in user_text

    def test_para_profile_injected_when_available(self):
        resolved = self._resolved()
        profile = {"available": True, "sample_paras": 36, "p50": 60,
                   "p90": 120, "long_threshold": 150,
                   "single_sent_ratio": 0.2, "dialogue_ratio": 0.4}
        msgs = compose_enhancement_messages(resolved, {"para_profile": profile}, "目标文本")
        assert "本书段落风格画像" in msgs[0]["content"]
        assert "中位段长 60 字" in msgs[0]["content"]

    def test_locked_absent_when_no_spans(self):
        resolved = self._resolved()
        msgs = compose_enhancement_messages(resolved, {"para_profile": None}, "目标文本")
        assert "作者锁定内容" not in msgs[0]["content"]


# ==================== OutputValidator ====================

class TestValidator:
    def test_locked_exact_preserved(self):
        res = check_locked_spans("他沉默了很久。", "他沉默了很久。", [{"index": 0, "text": "他沉默了很久。"}])
        assert res["ok"] and res["items"][0]["note"] == "exact"

    def test_locked_whitespace_diff_still_exact(self):
        res = check_locked_spans(
            "他沉默了很久。\n\n然后，转身离开。",
            "他沉默了很久。 然后，转身离开。",
            [{"index": 0, "text": "他沉默了很久。\n\n然后，转身离开。"}],
        )
        assert res["ok"] and res["items"][0]["note"] == "exact"

    def test_locked_punct_only_preserved(self):
        res = check_locked_spans(
            "他沉默了很久。", "他沉默了很久！", [{"index": 0, "text": "他沉默了很久。"}])
        assert res["ok"] and res["items"][0]["note"] == "punct"

    def test_locked_content_word_change_fails(self):
        res = check_locked_spans(
            "他沉默了很久。", "他沉默了一会儿。", [{"index": 0, "text": "他沉默了很久。"}])
        assert not res["ok"] and res["items"][0]["note"] == "violated"

    def test_verdict_fail_priority(self):
        """锁定破坏 → FAIL，即使段落/改动率都通过。"""
        res = validate_output(
            "他沉默了很久。", "他沉默了一会儿。",
            locked_spans=[{"index": 0, "text": "他沉默了很久。"}])
        assert res["verdict"] == "fail"

    def test_pov_flip_warns(self):
        original = "我推开门，走进院子。" * 4
        revised = "他推开门，走进院子。" * 4
        res = validate_output(original, revised, locked_spans=[])
        assert res["gates"]["pov"]["ok"] is False
        assert res["verdict"] == "warn"

    def test_new_entity_warns_real_name(self):
        """改动引入真实新人物名 → WARN。"""
        msg = check_new_entities("他走进院子。", "他走进院子，陈阿牛正蹲在墙角。", ["他"])
        assert msg and "陈阿牛" in msg

    def test_new_entity_no_false_positive_common_words(self):
        """常见词/版式词不误报（后缓缓/房间/平静/终于开口…）。"""
        assert check_new_entities(
            "他沉默了很久。然后缓缓转身离开。",
            "他沉默了很久。随后，他缓缓地转身离开了房间。", ["他"]) is None
        assert check_new_entities("她笑了。", "她推门进了房间。", ["她"]) is None
        assert check_new_entities("他皱眉。", "他终于开口，语气平静。", ["他"]) is None

    def test_change_ratio_warns_not_fails(self):
        """改动幅度超限 → 仅 WARN（P0-4 v2 修正#1：永不 FAIL）。"""
        original = "他沉默了很久。然后缓缓转身离开。" * 3
        revised = ("他站在原地，久久没有出声。随后，他慢慢转过身，走向了门外。" * 2 +
                   "他沉默了很久。然后缓缓转身离开。")
        res = validate_output(original, revised, locked_spans=[], change_limit=0.15,
                              intensity_label="轻度")
        assert any("改动幅度" in i for i in res["issues"])
        assert res["verdict"] != "fail"  # 绝不因改动率 FAIL

    def test_paragraph_fail_gates_verdict(self):
        """连续超长段 → 段落 fail → 整体 fail（触发二次定向修正轮）。"""
        long_para = "他" + "握紧了手中的剑" * 25
        original = "\n\n".join([long_para] * 5)
        res = validate_output(original, original, locked_spans=[])
        assert res["gates"]["paragraph"]["verdict"] == "fail"
        assert res["verdict"] == "fail"

    def test_analyze_issues_repeat_and_rhythm(self):
        """程序化「为什么这样改」：重复/节奏问题可复算。"""
        text = "他走向城门。他走向城门。他走向城门。他走向城门。他走向城门。他走向城门。"
        issues = analyze_issues(text, known_names=["他"])
        codes = {i["code"] for i in issues}
        assert "repetition" in codes


# ==================== V2 OutputValidator 新 FAIL 门 ====================

class TestV2ValidatorGates:
    def test_prompt_leak_prefix_detected(self):
        """V2 §10：寒暄式开头（「当然可以」）→ FAIL 门。"""
        res = validate_output(
            "他沉默了很久。然后缓缓转身离开。",
            "当然可以，我来为你优化这段文字。\n他沉默了很久。然后缓缓转身离开。",
            locked_spans=[],
        )
        assert not res["gates"]["prompt_leak"]["ok"]
        assert res["verdict"] == "fail"

    def test_prompt_leak_strong_marker_anywhere(self):
        """V2 §10：全文任意位置出现「以下是优化后的内容」→ FAIL 门。"""
        res = validate_output(
            "他沉默了很久。",
            "他沉默了很久。\n以下是优化后的内容：\n他沉默了很久。",
            locked_spans=[],
        )
        assert res["gates"]["prompt_leak"]["ok"] is False
        assert res["verdict"] == "fail"

    def test_prompt_leak_no_false_positive_dialogue(self):
        """正文内台词「好的。」「没问题。」不误杀（仅限长短语/窗口匹配）。"""
        res = check_prompt_leak("“好的。”他说完就转身走了。")
        assert res["ok"] is True

    def test_format_markdown_rejected(self):
        """V2 §10：Markdown 代码块包裹 → FAIL 门。"""
        assert not check_output_format("```markdown\n正文内容\n```")["ok"]
        assert not check_output_format("```\n正文\n```")["ok"]

    def test_format_json_wrap_rejected(self):
        assert not check_output_format('{"content": "正文内容"}')["ok"]

    def test_format_residual_title_rejected(self):
        assert not check_output_format("【优化后的正文】\n他沉默了很久。")["ok"]

    def test_format_clean_prose_passes(self):
        assert check_output_format("他沉默了很久。然后缓缓转身离开。")["ok"]

    def test_completeness_truncation_fails(self):
        """V2 §10：明显截断（长度大幅缩水且原文较长）→ FAIL 门。"""
        original = "他" + "沉默地站在城门前，望着远方。" * 40
        res = validate_output(original, "他沉默地站着。", locked_spans=[])
        assert not res["gates"]["completeness"]["ok"]
        assert res["verdict"] == "fail"

    def test_completeness_normal_compression_ok(self):
        """正常幅度的文本（短原文、比例合理）不误判截断。"""
        original = "他沉默了很久。然后缓缓转身离开。"
        res = validate_output(original, "他沉默了片刻，才缓缓转身。", locked_spans=[])
        assert res["gates"]["completeness"]["ok"] is True

    def test_validate_output_accepts_paragraph_policy(self):
        """V2：段落节奏档传入后随报告返回（≥4 段文本才参与段落判定）。"""
        res = validate_output(
            "他沉默了很久。\n\n她看着他。\n\n他转身离开。\n\n门外传来脚步声。",
            "他沉默了很久。\n\n她看着他。\n\n他转身离开。\n\n门外传来脚步声。",
            locked_spans=[], paragraph_policy="compact",
        )
        assert res["paragraph_policy"] == "compact"
        assert res["gates"]["paragraph"]["paragraph_policy"] == "compact"


# ==================== V2 PromptComposer：段落节奏档 + 泄漏禁令 + custom ====================

class TestV2Composer:
    def _resolved(self, **kw):
        base = dict(goals=["polish"], intensity="standard")
        base.update(kw)
        return StrategyResolver.resolve(EnhancementStrategy(**base))

    def test_paragraph_policy_directive_injected(self):
        """V2 §8 P0：四档指令真实进入 system prompt。"""
        for p, hint in (("compact", "紧凑档"), ("relaxed", "舒展档"), ("conservative", "保守档"), ("smart", "智能档")):
            resolved = self._resolved(paragraph_policy=p)
            msgs = compose_enhancement_messages(resolved, {"para_profile": None}, "目标文本")
            assert hint in msgs[0]["content"]

    def test_leak_prohibition_in_output_requirements(self):
        """V2 §10：泄漏禁令明文进入输出要求。"""
        resolved = self._resolved()
        msgs = compose_enhancement_messages(resolved, {"para_profile": None}, "目标文本")
        assert "当然可以" in msgs[0]["content"]
        assert "以下是优化后的内容" in msgs[0]["content"]

    def test_user_intent_section(self):
        """V2 §7：用户委托（USER INTENT）独立分区。"""
        resolved = self._resolved()
        msgs = compose_enhancement_messages(resolved, {"para_profile": None}, "目标文本", mode="chapter")
        assert "用户委托：优化整章" in msgs[0]["content"]

    def test_custom_directive_in_strategy_section(self):
        """V2：custom_prompt 拼入增强目标区。"""
        resolved = self._resolved(goals=["custom"], custom_prompt="多写心理")
        msgs = compose_enhancement_messages(resolved, {"para_profile": None}, "目标文本")
        assert "自定义指令：多写心理" in msgs[0]["content"]

    def test_v2_context_blocks_injected(self):
        """V2：新上下文块（关系/状态/地点/势力/物品/规则/文风样本）按 ctx 注入。"""
        resolved = self._resolved()
        ctx = {
            "para_profile": None,
            "rels_text": "林小满 → 苏旷（师徒）",
            "state_text": "林小满：情绪低落",
            "locations_text": "青云山",
            "factions_text": "剑宗",
            "items_text": "断水剑",
            "rules_text": "灵气规则：不可逾距",
            "style_sample": "他沉默了很久。",
        }
        msgs = compose_enhancement_messages(resolved, ctx, "目标文本")
        user_text = msgs[1]["content"]
        for marker in ("【人物关系】", "【人物当前状态】", "【地点】", "【势力】", "【物品】", "【规则/设定】", "【本书文风样本（保持与此一致的叙事声线）】"):
            assert marker in user_text


# ==================== V2 ParagraphEngine：段落节奏档调档 ====================

class TestV2ParagraphEnginePolicy:
    def test_compact_strict_threshold(self):
        """V2 §8 P0：compact 档超长阈值更严（≤ smart）。"""
        from app.core.paragraph_engine import ParagraphEngine, MIN_LONG_THRESHOLD
        profile = {"available": True, "long_threshold": 400, "long_ratio": 0.0}
        text = "\n\n".join(["他沉默地站着。" * 20] * 4)
        smart = ParagraphEngine.check(text, profile, "smart")
        compact = ParagraphEngine.check(text, profile, "compact")
        assert compact["long_threshold"] <= smart["long_threshold"]

    def test_relaxed_wider_threshold(self):
        """V2 §8 P0：relaxed 档超长阈值更宽（≥ smart）。"""
        from app.core.paragraph_engine import ParagraphEngine
        profile = {"available": True, "long_threshold": 400, "long_ratio": 0.0}
        text = "\n\n".join(["他沉默地站着。" * 20] * 4)
        smart = ParagraphEngine.check(text, profile, "smart")
        relaxed = ParagraphEngine.check(text, profile, "relaxed")
        assert relaxed["long_threshold"] >= smart["long_threshold"]

    def test_policy_default_backward_compat(self):
        """policy 缺省 → smart 基线（现有调用方不受影响）。"""
        from app.core.paragraph_engine import ParagraphEngine
        text = "他沉默了很久。\n\n她看着他。\n\n他转身离开。\n\n门外传来脚步声。"
        with_default = ParagraphEngine.check(text, None)
        with_smart = ParagraphEngine.check(text, None, "smart")
        assert with_default["verdict"] == with_smart["verdict"]


# ==================== AI 味体检与校验 ====================

class TestAISmellValidator:
    def test_check_ai_smell_sublimation(self):
        from app.core.enhancement_validator import check_ai_smell
        text = "他走向远方。这一刻，他终于明白了生命的真谛，命运的齿轮开始转动。"
        findings = check_ai_smell(text)
        assert any("升华" in f for f in findings)

    def test_check_ai_smell_dashes(self):
        from app.core.enhancement_validator import check_ai_smell
        text = "他——那个被称为神的人——此时正站在这里——一动不动。"
        findings = check_ai_smell(text)
        assert any("破折号" in f for f in findings)

    def test_check_ai_smell_transitions_and_fillers(self):
        from app.core.enhancement_validator import check_ai_smell
        text = "这不是怯懦，这分明是理智的抉择。与其说是愤怒，倒不如说是无奈。不知过了多久，时间仿佛在此刻停滞。"
        findings = check_ai_smell(text)
        assert any("转折" in f for f in findings)
        assert any("水文" in f for f in findings)

    def test_check_ai_smell_naming_and_sensory(self):
        from app.core.enhancement_validator import check_ai_smell
        text = "叶天踏入青云宗，空气中弥漫着清香，耳边隐隐传来轰鸣的声音。"
        findings = check_ai_smell(text)
        assert any("命名" in f for f in findings)
        assert any("气味" in f for f in findings)

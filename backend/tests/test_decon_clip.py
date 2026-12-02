"""
test_decon_clip.py — P1 输出卫生：截断必须切在句边界且可感知

审计实锤：事件卡 storyline 落库 `[:400]` 硬切 → 半截句直达用户（抽屉原样显示、
导出原样进文档）；前端 deconDimensions/SourceStagePanel `slice(0,120)` 无省略号
→ 摘要里的截断不可感知。修复：后端 _clip_text（句边界回退 + 「…」）为唯一落库
口径；前端 lib/textClip.clipWithEllipsis 同规则（其单测在 ui-frontend）。
"""
import json
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.deconstruct_engine import (  # noqa: E402
    DeconstructEngine,
    get_deconstruct_engine,
)


# ───────────────────────── _clip_text 单测 ─────────────────────────


def test_clip_short_text_returns_untouched():
    """未超限原样返回——不给不该有省略号的地方加噪点。"""
    assert DeconstructEngine._clip_text("苏烬推开门。", 400) == "苏烬推开门。"


def test_clip_exactly_at_limit_returns_untouched():
    s = "。" * 400
    assert DeconstructEngine._clip_text(s, 400) == s


def test_clip_cuts_at_sentence_boundary_not_mid_sentence():
    # 60 句 × ~9 字 ≈ 540 字，400 字内必有句号可回退
    long = "".join(f"第{i}句事件推进。" for i in range(60))
    out = DeconstructEngine._clip_text(long, 400)
    assert len(out) <= 401  # 至多 400 + 「…」
    assert out.endswith("…")
    assert out[:-1].endswith("。")  # 句边界：省略号前是完整句末标点，非半截句
    assert out != long[:400]  # 确实不是硬切


def test_clip_hard_cut_when_no_punctuation():
    out = DeconstructEngine._clip_text("无标点" * 300, 400)
    assert len(out) == 401 and out.endswith("…")


def test_clip_strips_trailing_newline_at_boundary():
    # 断在换行上时尾部换行必须清掉，落库字段不带裸 \n
    out = DeconstructEngine._clip_text("句子甲。\n后面还有一段", 4)  # head=「句子甲。」→ 句边界
    assert out == "句子甲。…"


def test_clip_empty_and_none():
    assert DeconstructEngine._clip_text("", 400) == ""
    assert DeconstructEngine._clip_text(None, 400) == ""


# ───────────────────────── 管线级：事件卡落库真的走句边界 ─────────────────────────


def _chapter_text(chapters: int) -> str:
    return "".join(
        f"第{i}章 情节{i}\n" + (f"林羽走进大厅{i}。" * 800) + "\n\n"
        for i in range(1, chapters + 1)
    )


LONG_STORY = "".join(f"第{i}句事件推进。" for i in range(60))  # ≈540 字 > 400


@pytest.mark.asyncio
async def test_event_card_storyline_clipped_at_sentence_boundary(monkeypatch):
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        if "剧情事件卡" in (system_prompt or ""):
            return {
                "cards": [{
                    "stage": "阶段一",
                    "title": "求生游戏开场",
                    "scale": "长线",
                    "storyline": LONG_STORY,
                    "highlights": ["高能"],
                    "hooks": [],
                    "tags": [],
                    "chunk_refs": [1],
                }],
            }
        return {
            "segment_summary": "s",
            "chapters": [{"chapter_no": 1, "title": "t", "summary": "x"}],
            "entities": [], "relations": [], "foreshadows": [],
            "character_appearances": [], "factions": [], "world_rules": [],
            "weird_plots": [],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    _, pipeline = await engine._deconstruct_chunked(
        book_name="P1卫生书",
        author="佚名",
        category="都市",
        full_text=_chapter_text(8),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    cards = pipeline["event_cards"]
    assert cards, "事件卡未产出，测试失去意义"
    st = cards[0]["storyline"]
    assert st != LONG_STORY  # 确实截断了（540 字 > 400）
    assert len(st) <= 401
    assert st.endswith("…") and st[:-1].endswith("。")  # 句边界 + 可感知


# ─────── 输出卫生扩面（2026-10-05 收口）：台账 / 基因卡字段同规则 ───────
# storyline 收口后按同一标准复扫，同缺陷类（落库硬切 → 半截句直达用户）还有
# 10 处：势力冲突 [:100]、世界观台账三字段+逐条描述 [:160]、基因卡 6 处
# [:200]/[:100] + interval_txt 裸回退。全部收口到 _clip_text。


def test_genes_fields_clipped_at_sentence_boundary():
    """基因卡展示字段超限必须句边界 + 「…」（含 interval_txt 裸回退路径）。"""
    engine = get_deconstruct_engine()
    report = {
        "one_line_story": LONG_STORY,                    # → persona.drive_and_fear ≤201
        "emotion_value": LONG_STORY,                     # → emotion.empathy_hook
        "golden_finger": {"mechanism": "机制描写" * 40},  # → dialogue.tone_token ≤101
        "cool_point_formula": {
            "trigger_pattern": LONG_STORY,               # → emotion.climax_trigger
            "interval": "间隔描写" * 40,                 # → action.physics_hardness + interval_txt
        },
        "reusable_techniques": [
            {"label": "首刷高能", "dimension": "结构", "description": LONG_STORY},
        ],
        "characters": [],
    }
    # avg_cool_interval 缺失 → interval_txt 走 cpf.interval 裸回退，必须同样被 clip
    g = engine._genes_from_report(report, {}, "卫生基因书")
    assert g.trope_tags, "手法卡未产出，测试失去意义"
    # 有句末标点的长字段：必须断在句边界上（省略号前是「。」，非半截句）
    for value, cap in [
        (g.persona.drive_and_fear, 201),
        (g.emotion.empathy_hook, 201),
        (g.emotion.climax_trigger, 201),
        (g.trope_tags[0].description, 201),
    ]:
        assert value.endswith("…"), value[:30]
        assert len(value) <= cap, len(value)
        assert value[:-1].endswith("。")  # 句边界，非半截句
    # 无标点字段（机制/间隔是短语体，模型可不带标点）：找不到句边界才硬切，
    # 但截断必带「…」且长度卡在 limit 内——可感知，不静默
    for value, cap in [
        (g.dialogue.tone_token, 101),
        (g.action.physics_hardness, 101),
        (g.action.action_density, 101),  # interval_txt 回退
    ]:
        assert value.endswith("…"), value[:30]
        assert len(value) <= cap, len(value)


def test_genes_short_fields_untouched():
    """未超限原样返回——不给不该有省略号的短字段加噪点。"""
    engine = get_deconstruct_engine()
    report = {
        "one_line_story": "一句话简介。",
        "emotion_value": "共情点。",
        "golden_finger": {"mechanism": "无限回档"},
        "cool_point_formula": {"trigger_pattern": "爆点公式。", "interval": "每3章"},
        "reusable_techniques": [],
        "characters": [],
    }
    g = engine._genes_from_report(report, {}, "卫生基因书")
    assert g.persona.drive_and_fear == "一句话简介。"
    assert g.emotion.empathy_hook == "共情点。"
    assert g.dialogue.tone_token == "无限回档"
    assert g.action.physics_hardness == "每3章"
    assert g.action.action_density == "每3章"
    assert not g.trope_tags  # 空手法列表


@pytest.mark.asyncio
async def test_faction_conflict_and_world_rule_clipped(monkeypatch):
    """势力冲突（≤100）与世界观台账（≤160）超限必须句边界 + 「…」。
    管线级：防「helper 写好了忘了在聚合处调用」。"""
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        if "剧情事件卡" in (system_prompt or ""):
            return {"cards": []}
        return {
            "segment_summary": "s",
            "chapters": [{"chapter_no": 1, "title": "t", "summary": "x"}],
            "entities": [], "relations": [], "foreshadows": [],
            "character_appearances": [],
            "factions": [{
                "name": "血衣楼", "chapter_no": 1, "stance": "敌对",
                "key_conflict": LONG_STORY,  # 540 字 > 100
            }],
            "world_rules": [{
                "rule_name": "灵压体系", "chapter_no": 1,
                "description": LONG_STORY,   # > 160（逐条描述）
                "conflict_seed": LONG_STORY,  # > 160（台账三字段）
                "bound_to_protagonist": "x",
                "lifestyle": "y",
            }],
            "weird_plots": [],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    _, pipeline = await engine._deconstruct_chunked(
        book_name="卫生台账书",
        author="佚名",
        category="玄幻",
        full_text=_chapter_text(8),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    fac = pipeline["factions_analysis"]
    assert fac and fac[0]["conflicts"], "势力台账未产出"
    c = fac[0]["conflicts"][0]["conflict"]
    assert c.endswith("…") and len(c) <= 101 and c[:-1].endswith("。")

    wr = pipeline["world_building"]
    assert wr and wr[0]["rule_name"] == "灵压体系"
    cs = wr[0]["conflict_seed"]
    assert cs.endswith("…") and len(cs) <= 161 and cs[:-1].endswith("。")
    desc = wr[0]["descriptions"][0]["description"]
    assert desc.endswith("…") and len(desc) <= 161
    # 未超限的台账字段不加噪点
    assert wr[0]["bound_to_protagonist"] == "x"
    assert wr[0]["lifestyle"] == "y"


@pytest.mark.asyncio
async def test_auto_select_reason_clipped(monkeypatch):
    """自动选材 reason 会拼进前端「✧ AI 自动选材：…（理由）」提示，
    后端 [:80] 硬切会把半截句直接露给用户——必须走 _clip_text。"""
    from app.api.v1 import inspiration as insp

    async def fake_llm(messages, **kwargs):
        return json.dumps({"ids": [{"id": "m1", "reason": LONG_STORY}]}, ensure_ascii=False)

    monkeypatch.setattr(insp, "call_llm", fake_llm)
    out = await insp.pool_source_auto_select({
        "candidates": [{"id": "m1", "self_desc": "素材一"}],
        "limit": 5,
        "anchors": {},
    })
    assert out["code"] == 0
    reason = out["data"]["ids"][0]["reason"]
    assert reason.endswith("…") and len(reason) <= 81
    assert reason[:-1].endswith("。")  # 句边界，非半截句

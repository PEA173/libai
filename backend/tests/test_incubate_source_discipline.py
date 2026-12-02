"""#44：生成提示词必须自带「来源使用纪律」——不许把仅标题参考的对标书当设定依据

起因（实测）：孵化项目《末日供应商：我卖方案给全小区》的全部素材是 5 张扫榜卡
（零拆书），模型拿到的只有榜单书名 + 简介，于是把「小区 × 方案 × 供应商」三个词
当作设定依据复述成世界观；成品 3128 字里抽象词 21.28/千字（语料 p99 的 5.4 倍）、
陈词滥调 25 处（p99 的 18 倍），书名与对标书《末日生存方案供应商》Dice 0.400。

提示词侧此前对「来源能用来做什么」零约束。这里锁住两件事：
① 每次单步生成都带上来源使用纪律（含「仅标题参考」这一前端注入用的同一标记词）；
② 把这次实测踩中的陈词滥调清单写成负例禁句，模型侧可见而不是只在守卫里事后判。
"""
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.api.incubate import (
    BANNED_CLICHE_LINES,
    SOURCE_RULES_FOR_MODEL,
    SOURCE_USAGE_RULES,
    _OUTPUT_FORMAT_REMINDER,
    GenerateStageRequest,
    IncubateContext,
    generate_stage,
)


def _ctx() -> IncubateContext:
    """满足全链前置门禁（category→title→intro→world→gold_finger→characters→outline）的最小上下文"""
    filled = ("书名已定", "简介已写", "世界观已写", "金手指已写", "人设已写")
    return IncubateContext(
        blueprint={"channel": "男频", "category": "科幻末世", "title": "末日供应商"},
        ai_content={
            s: {"accepted": t}
            for s, t in zip(("title", "intro", "world", "gold_finger", "characters"), filled)
        },
        sources_text="【仅标题参考·末日生存方案供应商】〔市场情报〕简介：小区团购系统",
    )


async def _captured_messages(stage: str) -> str:
    captured = {}

    async def fake(messages, **kwargs):
        captured["messages"] = messages
        # 正文必须够长：intro 阶段有"短得不可能是简介"的硬门禁（#60，
        # 实测模型交回过 14 字符的裸 JSON），桩给 4 个字会被那道门禁挡掉。
        return json.dumps({"text": "测试产出" * 20}, ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(stage=stage, context=_ctx()))
    return "\n".join(m["content"] for m in captured["messages"])


def test_rules_mark_the_title_only_books():
    assert "仅标题参考" in SOURCE_USAGE_RULES
    assert "设定依据" in SOURCE_USAGE_RULES


def test_rules_forbid_concept_level_copying():
    # 换皮照搬是这次真正的失败模式：三项同时命中即撞梗，而不是字面重复
    assert "撞梗" in SOURCE_USAGE_RULES
    assert "换皮" in SOURCE_USAGE_RULES


def test_rules_teach_mechanism_not_surface():
    # 学结构/机制，不学表层名词——只说「别抄」不说「该怎么做」的提示词没用
    assert "机制" in SOURCE_USAGE_RULES
    assert "具体" in SOURCE_USAGE_RULES


def test_banned_lines_cover_the_measured_failure():
    joined = "\n".join(BANNED_CLICHE_LINES)
    for phrase in ("蜕变", "掌控", "代价", "淡淡一笑", "跪求", "碾压", "极致", "自封"):
        assert phrase in joined, f"禁句清单缺「{phrase}」——这次实测踩中的"


def test_every_banned_line_has_a_replacement():
    # 光禁不替代会让模型换成另一批空话：每条禁句必须给出改写方向
    for item in BANNED_CLICHE_LINES:
        assert "→" in item, f"禁句条目缺改写方向：{item}"


def test_banned_lines_stay_in_sync_with_the_guard():
    # 禁句清单由守卫判据生成：提示词禁的与事后扣分的必须是同一批，
    # 否则会出现「提示词没禁、第三道门却判不合格」——用户看不到前因。
    from app.services.guards.human_texture_quality import CLICHE_FIX_HINTS, CLICHE_PATTERNS

    joined = "\n".join(BANNED_CLICHE_LINES)
    for _pattern, label in CLICHE_PATTERNS:
        assert label in joined, f"守卫在扣「{label}」，清单里却没有"
        # 光"出现"不够：每条判据必须配针对性的改写方向
        assert label in CLICHE_FIX_HINTS, f"「{label}」缺针对的改写方向"


@pytest.mark.parametrize("stage", ["intro", "world", "characters", "outline"])
async def test_only_the_compact_rules_reach_the_model(stage):
    """只把短句送进提示词；13 条禁句清单不进（2026-09-25 两轮 A/B 实测）

    同一 payload、同一模型、before/after 交替，唯一变量 = 那段素材使用约束：
      长段版（800 字压尾）：合规 JSON `before 9/10` → `after 3/11`，分数区间完全重叠
        （41~94 vs 55~93）→ 只赔上格式稳定性，**已撤回**；
      短句版（140 字放开头）：合规 JSON `before 2/4` vs `after 2/4`（无代价），
        有效样本 58.5 → 72.0、抽象词 23.9 → 17.2/千字——方向有利但每侧仅 2 个有效
        样本，**效果未证实**，要定论每侧至少 ~40 臂（单臂方差 ±17）。
    所以：短句留下（承载撞梗红线、无实测损害），完整清单只给人看（第三道门面板）。
    """
    content = await _captured_messages(stage)
    assert SOURCE_RULES_FOR_MODEL.strip() in content
    assert "来源使用纪律" not in content, "完整清单又回流到提示词了"
    # 注入侧的标记必须仍在模型眼前——它是数据的一部分，不是指令的一部分
    assert "仅标题参考" in content


async def test_compact_block_stays_short():
    """短句段一旦涨回几百字，就会重演格式崩掉那次——用长度把它钉住"""
    assert len(SOURCE_RULES_FOR_MODEL) <= 220, len(SOURCE_RULES_FOR_MODEL)


@pytest.mark.parametrize("stage", ["world", "outline"])
async def test_rules_sit_at_the_head_not_the_tail(stage):
    """位置也受测：规则在阶段提示词之前，格式约束在最后"""
    from app.api.incubate import STAGE_PROMPTS

    content = await _captured_messages(stage)
    assert content.index(SOURCE_RULES_FOR_MODEL.strip()) < content.index(
        STAGE_PROMPTS[stage][:12]
    ), "规则段挤到阶段提示词后面了"
    assert content.strip().splitlines()[-1] == _OUTPUT_FORMAT_REMINDER.strip()


async def test_rules_do_not_replace_stage_prompt():
    # 纪律是追加的约束，不能把阶段自身的结构要求挤掉
    content = await _captured_messages("intro")
    assert "番茄" in content or "简介" in content


async def test_rules_text_is_still_exported_for_the_ui():
    """清单本身留着给界面用：第三道门扣分时要把"为什么扣 + 怎么改写"讲给作者听"""
    from app.services.guards.human_texture_quality import CLICHE_PATTERNS

    assert "仅标题参考" in SOURCE_USAGE_RULES
    assert len(BANNED_CLICHE_LINES) == len(CLICHE_PATTERNS)


async def test_rules_do_not_replace_stage_prompt():
    # 纪律是追加的约束，不能把阶段自身的结构要求挤掉（world 仍要 9 键）
    content = await _captured_messages("intro")
    assert "番茄" in content or "简介" in content

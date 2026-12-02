"""单格 AI 生成：孵化实体搭建四阶段（世界观/金手指/核心人设/主线大纲）的每一个维度都能单独让 AI 补

为什么加这个（2026-09-25 小白走查实测）：
- 实体搭建四阶段共 38 个格子，但每阶段只有 1 个「整批生成」按钮；
- 提示词只要求 4/2/5 个键，所以 AI 一次只填 19 格，另 19 格只能手写；
- 用户想补 1 个空格子，唯一的路径是重跑整阶段（实测主线大纲重跑一次 3 分钟、
  上一次 6.5 分钟，结果还是同样那 4 个键）——等于没有路径。

约定：
- 只输出这一项的正文（不是 JSON），所以「键名/标题/序号回显」必须被剥掉；
- 模型没产出时宁可 502 说清原因，也不要把思考旁白塞进用户的输入框；
- 同模块已填的其它维度要一起进上下文，否则单格补写会和整模块自相矛盾。
"""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.incubate import (
    FieldTarget,
    GenerateStageRequest,
    IncubateContext,
    generate_stage,
)

TARGET = FieldTarget(
    key="limits",
    label="限制",
    hint="哪些事情金手指做不到？越界会怎样？",
    placeholder="边界与不可做的事情",
    siblings="外在构型：寄生器官「心魇」；核心机制：吸收嫉妒转化为修为",
)


def _ctx() -> IncubateContext:
    return IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武", "title": "都市高武：我靠吞噬嫉妒成神"},
        stage_contents={"gold_finger": {"fields": {
            "external_form": "寄生器官「心魇」",
            "mechanism": "吸收嫉妒值转修为，并继承对方一段阴暗记忆",
        }}},
        ai_content={"world": {"accepted": "情绪守恒：负面情绪是突破的燃脂"}},
        sources_text="（暂无）",
    )


async def _run(target=TARGET, stage="gold_finger", raw="每次吞噬后 72 小时内必须说出一个真名，否则反噬。", **ctx_kwargs):
    captured = {}

    async def fake(messages, **kwargs):
        # 只记首轮：形状不过时会有第二轮"只补缺项"的重写请求，那不能代表原始提示词
        captured.setdefault("messages", messages)
        return raw

    ctx = _ctx()
    for k, v in ctx_kwargs.items():
        setattr(ctx, k, v)
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        req = GenerateStageRequest(stage=stage, context=ctx, target_field=target)
        return await generate_stage(req), captured


@pytest.mark.asyncio
async def test_单格生成返回这一格的正文():
    res, _ = await _run()
    body = res if isinstance(res, dict) else res.dict()
    data = body["data"]
    assert data["field"] == "limits"
    assert data["text"].startswith("每次吞噬后")
    assert not data.get("degraded")


@pytest.mark.asyncio
async def test_提示词只要求这一项并带上表单自己的问法():
    _, cap = await _run()
    user = cap["messages"][-1]["content"]
    assert "限制" in user
    assert "哪些事情金手指做不到" in user
    # 不能沿用整批生成的「输出 JSON」口径：那会让模型交回一个对象
    assert "只输出这一项" in user or "直接输出这一项" in user
    assert "键必须严格为以下" not in user


@pytest.mark.asyncio
async def test_同模块已填维度进上下文以保持一致():
    _, cap = await _run()
    user = cap["messages"][-1]["content"]
    assert "外在构型" in user and "核心机制" in user
    # 其它阶段的内容也在（单格不能和世界观打架）
    assert "情绪守恒" in user


@pytest.mark.asyncio
async def test_剥掉键名与序号回显():
    """模型很爱写「限制：…」或「6. 限制」——那会被当成正文存进格子。"""
    res, _ = await _run(raw="限制：越界使用会被心魇反噬，72 小时内失去一段自己的记忆。")
    data = (res if isinstance(res, dict) else res.dict())["data"]
    assert not data["text"].startswith("限制")
    assert "越界使用" in data["text"]


@pytest.mark.asyncio
async def test_已有草稿时要求重写而不是复述():
    _, cap = await _run(target=TARGET.model_copy(update={"current": "暂时没想到"}))
    user = cap["messages"][-1]["content"]
    assert "暂时没想到" in user
    assert "推翻" in user or "不要照抄" in user


@pytest.mark.asyncio
async def test_思考旁白不得落进用户格子():
    with pytest.raises(HTTPException) as ei:
        await _run(raw="Here's a thinking process:\n1. **Analyze User Input:** the author wants limits...")
    assert ei.value.status_code == 502
    assert "限制" in ei.value.detail


@pytest.mark.asyncio
async def test_空产出报中文原因():
    with pytest.raises(HTTPException) as ei:
        await _run(raw="「」")
    assert ei.value.status_code == 502
    assert "限制" in ei.value.detail


@pytest.mark.asyncio
async def test_超长兜底截断():
    res, _ = await _run(raw="限" * 900)
    data = (res if isinstance(res, dict) else res.dict())["data"]
    assert len(data["text"]) <= 500


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["title", "intro", "category"])
async def test_非分区字段阶段拒绝单格生成(stage):
    with pytest.raises(HTTPException) as ei:
        await _run(stage=stage)
    assert ei.value.status_code == 400


@pytest.mark.asyncio
async def test_缺字段名时报错而不是生成整阶段():
    with pytest.raises(HTTPException) as ei:
        await _run(target=FieldTarget(key="", label="限制"))
    assert ei.value.status_code == 400
    assert "维度" in ei.value.detail


@pytest.mark.asyncio
async def test_不带target_field时整批生成路径不受影响():
    """回归保护：老请求（无 target_field）仍走原来的 JSON 分支。"""
    async def fake(messages, **kwargs):
        return json.dumps({"external_form": "器官", "mechanism": "吸收嫉妒",
                           "inner_core": "情绪守恒", "protagonist_fit": "情感解离"}, ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(GenerateStageRequest(stage="gold_finger", context=_ctx()))
    data = (res if isinstance(res, dict) else res.dict())["data"]
    assert data["fields"]["external_form"] == "器官"
    assert "field" not in data


# ================= 形状验收 + 自动重写闭环 =================

BAD_MECH = "这是一个系统，能让主角变强，很厉害。"          # 缺触发/收益/不可复制
GOOD_MECH = (
    "触发：对方对主角产生嫉妒且双方有视线接触；收益：把该情绪转化为修为，并继承对方一段被压抑的记忆；"
    "不可复制：心魇只认情感解离症宿主，常人植入三秒即被反噬吞掉意识。"
)


async def _run_mech(outputs):
    """按顺序喂多轮模型输出，返回最后一次响应体与全部请求消息"""
    calls = []

    async def fake(messages, **kwargs):
        calls.append(messages)
        return outputs[min(len(calls) - 1, len(outputs) - 1)]

    ctx = _ctx()
    ctx.stage_contents = {"gold_finger": {"fields": {"external_form": "寄生器官「心魇」"}}}
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        req = GenerateStageRequest(
            stage="gold_finger", context=ctx,
            target_field=FieldTarget(key="mechanism", label="核心机制", hint="怎么玩", placeholder="触发、收益"),
        )
        res = await generate_stage(req)
    body = res if isinstance(res, dict) else res.dict()
    return body["data"], calls


@pytest.mark.asyncio
async def test_一次通过就不该再花钱调第二次():
    data, calls = await _run_mech([GOOD_MECH])
    assert len(calls) == 1
    assert data["shape"]["passed"] is True
    assert data["shape"]["rounds"] == 1
    assert data["max_rounds"] >= 5, "轮次上限要随响应交给调用方，前端不另抄一份数字"
    assert data["directive"] == "", "过了就不该有下一轮的处方"


@pytest.mark.asyncio
async def test_形状不过也只调一次模型_轮次归调用方驱动():
    """以前这里在**一个请求里**最多打 5 次模型：实测 agnes 全天 429 后落到 nvidia 一档
    要 100s 上下，5 轮就是 500s，而前端 aiClient 300s 就断——点了等于必失败，
    而且界面上既没有"第几轮"也停不下来。改成一次请求一轮，处方随响应带回。"""
    data, calls = await _run_mech([BAD_MECH])
    assert len(calls) == 1, "一个请求打了好几次模型：用户点一次要等 N 倍时间且无法中断"
    assert data["shape"]["passed"] is False
    assert "写清怎么触发" in data["shape"]["missing"], data["shape"]
    assert "只补齐" in data["directive"] and "写清怎么触发" in data["directive"], data["directive"]


@pytest.mark.asyncio
async def test_回传上一版正文且声明只补缺项时才进修订模式():
    """下一轮是"补缺的那几件"，不是重来一遍——否则上一轮写对的部分会被改掉。"""
    calls = []

    async def fake(messages, **kwargs):
        calls.append(messages)
        return GOOD_MECH

    ctx = _ctx()
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(
            stage="gold_finger", context=ctx,
            target_field=FieldTarget(key="mechanism", label="核心机制", hint="怎么玩",
                                      placeholder="触发、收益", current=BAD_MECH, revise=True),
        ))
    prompt = calls[0][-1]["content"]
    assert "只补齐" in prompt, prompt[-300:]
    assert "写清怎么触发" in prompt, prompt[-300:]
    assert BAD_MECH in prompt, "没把上一版正文交给模型，它无从保留已满足的部分"


@pytest.mark.asyncio
async def test_用户点重写这格时不许偷偷降级成打补丁():
    """有草稿 ≠ 要保留草稿：界面上「AI 重写这格 / 确认覆盖」是推翻重来的意思，
    悄悄改成"只补几件"会让用户拿回一份还是那套句子的旧稿。"""
    calls = []

    async def fake(messages, **kwargs):
        calls.append(messages)
        return GOOD_MECH

    ctx = _ctx()
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(
            stage="gold_finger", context=ctx,
            target_field=FieldTarget(key="mechanism", label="核心机制", hint="怎么玩",
                                      placeholder="触发、收益", current=BAD_MECH),
        ))
    prompt = calls[0][-1]["content"]
    assert "推翻重写" in prompt, prompt[-300:]
    assert "只补齐" not in prompt, prompt[-300:]


@pytest.mark.asyncio
async def test_没有判据的格子要承认查不了而不是报通过():
    async def fake(messages, **kwargs):
        return "随便写一段够长的内容，先占住十五个字的空间免得被判太短。"

    ctx = _ctx()
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(GenerateStageRequest(
            stage="gold_finger", context=ctx,
            target_field=FieldTarget(key="no_such_field", label="某格"),
        ))
    data = (res if isinstance(res, dict) else res.dict())["data"]
    assert data["shape"]["criteria"] is False
    assert data["shape"]["passed"] is None

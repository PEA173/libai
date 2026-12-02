"""fields 型阶段的输出守卫：模型不按 JSON 出时，宁可不返回，也不把原文塞进用户字段

触发实测（2026-09-25 A/B）：给世界观阶段的提示词压尾追加规则段后，模型有一次
完全没出 JSON，开头是 `Here's a thinking process: 1. **Analyze User Input:** ...`。
旧代码走 `data["fields"] = {"self_check": raw[:500]}` 的兜底，等于把 500 字英文
思考过程塞进「世界观自检」输入框；前端一点「采纳写入」就落进用户内容，而界面上
只有一枚不起眼的 degraded 标记。title/intro 早就是有 502 的元话守卫的，fields 型漏了。
"""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.incubate import (
    GenerateStageRequest,
    IncubateContext,
    _is_meta_output,
    generate_stage,
)

FULL_CHAIN = ("书名已定", "简介已写", "世界观已写", "金手指已写", "人设已写")


def _ctx() -> IncubateContext:
    return IncubateContext(
        blueprint={"channel": "男频", "category": "科幻末世"},
        ai_content={
            s: {"accepted": t}
            for s, t in zip(("title", "intro", "world", "gold_finger", "characters"), FULL_CHAIN)
        },
        sources_text="（暂无）",
    )


async def _run(stage: str, raw: str):
    captured = {}

    async def fake(messages, **kwargs):
        captured["messages"] = messages
        return raw

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        return await generate_stage(GenerateStageRequest(stage=stage, context=_ctx())), captured


@pytest.mark.parametrize("raw", [
    "Here's a thinking process:\n1. **Analyze User Input:** the user wants a worldview...",
    "Let me think about this step by step before writing the JSON.",
])
async def test_english_meta_output_is_rejected_not_stored(raw):
    """fields 阶段拿到英文思考过程 → 502，且绝不落成 fields 内容"""
    with pytest.raises(HTTPException) as ei:
        await _run("world", raw)
    assert ei.value.status_code == 502
    assert "世界观" in ei.value.detail


async def test_valid_json_still_passes_through():
    res, _ = await _run("world", json.dumps(
        {"cognition": "海是账本", "iron_rules": "1. 退潮每天一次"}, ensure_ascii=False))
    body = res if isinstance(res, dict) else res.dict()
    assert body["data"]["fields"]["cognition"] == "海是账本"
    assert not body["data"].get("degraded")


def test_meta_detector_covers_both_languages():
    assert _is_meta_output("由于您未提供世界观设定，无法生成")
    assert _is_meta_output("Here's a thinking process: 1. Analyze User Input")
    assert not _is_meta_output("世界认知核心：海是账本，退潮是它开门收账的四小时")


async def test_format_instruction_is_the_last_thing_the_model_reads():
    """规则段压尾后，必须再重申一次输出格式——它决定模型会不会把提示词当'跟我聊聊'"""
    _, cap = await _run("world", json.dumps({"cognition": "海是账本"}, ensure_ascii=False))
    user = cap["messages"][-1]["content"]
    tail = user.strip().splitlines()[-1]
    assert "只输出" in tail and "JSON" in tail

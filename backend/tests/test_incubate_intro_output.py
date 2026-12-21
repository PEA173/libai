"""简介阶段的输出守卫：模型把正文放在别的键里时要抢救，键值全空时宁可报错也不给可点的「采纳写入」

触发实测（2026-09-25 小白走查第 3 步「AI 生成作品简介」）：等了约 6.5 分钟，弹窗预览区
里没有任何简介正文，唯一的文本是键名 `summary` 本身，同屏质感检测写「可检测内容不足
200 字（当前 14 字）」——14 个字符正是 `{"summary": ""}` 这个裸 JSON 的长度。旧代码：

    obj = _json_from_llm(raw)
    if obj and str(obj.get("text", "")).strip(): ...
    else: intro_text = raw.strip()   # ← 裸 JSON 当简介交给用户

结果那段 JSON 字符串被当成 result.text 铺进预览，「采纳写入」还能点，点下去就把
`{"summary": ""}` 写进 500 字简介栏。而模型其实可能已经把正文写在 summary 键里
（提示词要求的是 text），那种情况直接报错等于白烧一次 token。
"""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage


def _ctx() -> IncubateContext:
    return IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武", "title": "都市高武：我靠吞噬嫉妒成神"},
        ai_content={"title": {"accepted": "都市高武：我靠吞噬嫉妒成神"}},
        sources_text="（暂无）",
    )


async def _run(raw: str):
    async def fake(messages, **kwargs):
        return raw

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        return await generate_stage(GenerateStageRequest(stage="intro", context=_ctx(), reasoning_pilot=False))


GOOD = (
    "觉醒那天，全城的天赋碑都亮了，只有陈默面前那块碑照出他心里那点见不得人的嫉妒。"
    "别人吸天地灵气，他吸别人的情绪：越是被人看不起，他越强。"
)


async def test_正文放在summary键里必须抢救回来而不是报错():
    """模型换了键名不代表没产出——白烧一次 token 的代价由用户付"""
    res = await _run(json.dumps({"summary": GOOD, "self_check": {"字数": "达标"}}, ensure_ascii=False))
    data = res["data"]
    assert data["text"] == GOOD
    assert not data.get("degraded")


async def test_裸JSON空值不得当成简介交给用户采纳():
    """实测的那次：{"summary": ""} 14 个字符，旧代码原样塞进预览还允许采纳"""
    with pytest.raises(HTTPException) as ei:
        await _run(json.dumps({"summary": ""}))
    assert ei.value.status_code == 502
    assert "简介" in ei.value.detail


async def test_正文短到明显不是简介时报错并给出实际字数():
    with pytest.raises(HTTPException) as ei:
        await _run(json.dumps({"text": "一个少年觉醒了"}, ensure_ascii=False))
    assert "7 字" in ei.value.detail


async def test_散文式输出仍然兜底入库但如实标降级():
    """模型完全没出 JSON 时保持旧行为：给出原文 + degraded，由前端点名「装的是原文」"""
    res = await _run(GOOD)
    data = res["data"]
    assert data["text"] == GOOD
    assert data["degraded"] is True


async def test_正常结构不受影响():
    res = await _run(json.dumps({"text": GOOD, "self_check": {"字数": "80 字"}}, ensure_ascii=False))
    data = res["data"]
    assert data["text"] == GOOD
    assert not data.get("degraded")
    assert data["self_check"]["字数"] == "80 字"

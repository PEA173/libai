"""孵化 AI 助手「起草」路径的输出预算与截断兜底

为什么加这个（2026-09-26 小白走查第 1 格实测）：
- 灵感构思页点「AI 帮我先写几条」，等了 4 分 46 秒、烧掉 3.3k token，界面一条方案都没多；
- 后端日志显示这次调用 `2000 out` —— 正好撞上 call_llm 的默认 max_tokens=2000，
  三个候选方案的 JSON 被从中间切断；
- _json_from_llm 解析失败后接口仍然返回 200 + candidates: []，
  前端只弹一条 3 秒的「AI 未返回方案，请重试」，用户完全不知道是长度上限砍的。

约定：
- 起草路径必须显式给足输出预算，不能吃 call_llm 的 2000 默认值；
- 真被截断时，已经写完整的候选要抢救回来，不能整批扔掉；
- 一条都没抢救到时，界面拿到的原因必须点名「输出被截断」，不能是笼统的「请重试」。
"""
import pathlib
from unittest.mock import AsyncMock, patch

import pytest

from app.api.incubate import AssistantRequest, assistant
from app.core import dsh_bridge

SOURCE_ANCHORS = {"channel": "男频", "category": "都市高武"}


async def _call(raw, action="draft", stage="source", content=""):
    captured = {}

    async def fake(messages, **kwargs):
        captured.setdefault("messages", messages)
        captured.setdefault("kwargs", kwargs)
        return raw

    req = AssistantRequest(
        stage=stage,
        content=content,
        action=action,
        anchors=SOURCE_ANCHORS,
        context_text="作品定位：男频 · 都市高武",
    )
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        resp = await assistant(req)
    return resp["data"], captured


async def _call_chat(text, *, stage="outline", content="你好"):
    """action=chat 的唯一路径是内核：桩 run_assistant_task 返回给定正文。"""
    seen = {}

    async def fake_run(prompt, **kwargs):
        seen["prompt"] = prompt
        seen.update(kwargs)
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=text, exit_code=0, elapsed_s=0.01
        )

    req = AssistantRequest(
        stage=stage,
        content=content,
        action="chat",
        anchors=SOURCE_ANCHORS,
        context_text="作品定位：男频 · 都市高武",
    )
    with patch("app.core.dsh_bridge.run_assistant_task", new=fake_run):
        resp = await assistant(req)
    return resp, seen


async def test_draft_must_not_use_default_2000_output_budget():
    """起草要输出 3 个完整方案，2000 token 的默认上限实测正好卡死它"""
    raw = (
        '{"analysis":"三个方案都围绕废柴逆袭","advice":"选反差最大的",'
        '"candidates":["方案一：外卖员能看见订单倒计时","方案二：情绪借贷",'
        '"方案三：嫉妒吞噬"]}'
    )
    _data, captured = await _call(raw)
    assert captured["kwargs"].get("max_tokens", 2000) > 2000, (
        f"起草路径仍吃默认上限：{captured['kwargs'].get('max_tokens')}"
    )


async def test_truncated_candidates_are_salvaged_not_thrown_away():
    """JSON 被切断时，已写完整的候选必须救回来（4 分半的产出不能整批作废）"""
    raw = (
        '{"analysis":"三个方案围绕同一母题","advice":"优先方案一",'
        '"candidates":["方案一：外卖员能看见自己每一单的买家死期，今晚这一单写着他自己的名字。",'
        '"方案二：他能借走别人的情绪，利息是对方永久记得他。",'
        '"方案三：他每被嘲笑一次就涨一年修为，于是他主动去丢人。",'
        '"方案四：他把'
    )
    data, _captured = await _call(raw)
    assert len(data["candidates"]) == 3, f"抢救回来的候选数不对：{data['candidates']}"
    assert "外卖员" in data["candidates"][0]


async def test_fully_unparseable_output_names_truncation_as_reason():
    """一条都没解析出来时，原因必须写到脸上，而不是笼统一句「请重试」"""
    raw = "让我先想想这个废柴主角应该怎么设定，首先我们要理解爽点的本质……"
    data, _captured = await _call(raw)
    assert data["candidates"] == []
    assert data.get("degraded") is True
    assert "截断" in str(data.get("reason", "")) or "没写完" in str(data.get("reason", "")), (
        f"降级原因没有点名截断：{data.get('reason')}"
    )


async def test_normal_draft_returns_candidates_and_no_degraded_flag():
    """正常路径不能被兜底逻辑污染：拿到 3 条就是 3 条，不标 degraded"""
    raw = (
        '{"analysis":"ok","advice":"ok",'
        '"candidates":["甲方案","乙方案","丙方案"]}'
    )
    data, _captured = await _call(raw)
    assert data["candidates"] == ["甲方案", "乙方案", "丙方案"]
    assert not data.get("degraded")


async def test_chat_reply_is_passthrough_and_leak_sanitizer_is_gone():
    """chat 的正文由内核产出、原样返回；英文自检清洗**已整刀删除**（T-312）。

    用户拍板「思考过程必须完整」：摘要压缩那最后一个调用点也改成原样透传，
    清洗函数与三个辅助在零消费者后一并删除。谁把清洗接回来，这条会红。
    """
    from app.api import incubate as incubate_api

    src = pathlib.Path(incubate_api.__file__).read_text(encoding="utf-8")
    # T-312：清洗函数与它的辅助都不在了（AST + 引用计数见 test_incubate_passthrough.py）
    assert "def _strip_reasoning_leak(" not in src
    chat_block = src.split('if request.action == "chat":', 1)[1].split("# 结构化动作", 1)[0]
    assert "_strip_reasoning_leak" not in chat_block, (
        "清洗被接回 chat 回复路径了：请把本用例判据一并改成「清洗后」"
    )

    english_leak = (
        "Check System Instructions/Constraints:\n"
        "- I'm a novel incubation project AI assistant at the 'main editor level'...\n"
        "- Direct final reply; no thinking process, reasoning steps, or working notes.\n"
        "- Keep response within one screen (300 words), conclusions first, then reasons.\n"
        "- Actionable revisions.\n"
        "- Tone: Senior web novel chief editor.\n"
        "- Hardwired base axiom: Bind pleasure/certainty/competence to the novel project."
    )
    resp, seen = await _call_chat(english_leak)
    assert resp["data"]["reply"] == english_leak, "内核正文原样透传（本轮不做清洗）"
    assert resp["data"]["engine"] == "dsh" and resp["data"]["action"] == "chat"
    assert "你好" in seen["prompt"], "本轮用户消息必须进摊平后的 prompt"


async def test_chat_preserves_valid_chinese_editor_reply():
    """正常中文回复必须原样保留（内核正文不被二次加工）"""
    chinese_reply = "主角的金手指机制设定非常亮眼，但前三章需要补足代价感。建议在第一场冲突中让主角感受到技能反噬。"
    resp, _seen = await _call_chat(chinese_reply, content="金手指设定如何？")
    assert resp["data"]["reply"] == chinese_reply
    assert set(resp["data"]) == {"reply", "action", "engine"}

"""阶段整批生成（generate-stage）的输出预算与空结果归因

为什么加这个（2026-09-26 跑 7 项目矩阵实测）：
- 「AI 生成书名」等 158 秒后界面一个字没写、也不报错；
- 后端日志显示这次调用 `2000 out` —— 正好撞上 call_llm 默认 max_tokens，
  候选 JSON 被从中间切断，解析失败后接口仍然返回 200 + 空列表；
- 金手指/世界观等 10-13 格的整批生成更不可能塞进 2000 token，
  这正是「AI 结构上填不满表单」（#81）的真实机制。

约定：
- 整批生成必须显式给足输出预算，不能吃 2000 默认值；
- 解析不出任何可用内容时宁可 502 说清原因，也不许 200 + 空让界面演"生成完成"。
"""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage


def _ctx() -> IncubateContext:
    return IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武", "core_genres": ["极道流"], "key_tags": ["系统"]},
        stage_contents={},
        ai_content={},
        sources_text="主角很废柴，从小被人看不起，后来突然变强。",
    )


async def _run(stage: str, raw: str):
    captured = {}

    async def fake(messages, **kwargs):
        captured.setdefault("kwargs", kwargs)
        return raw

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        req = GenerateStageRequest(stage=stage, context=_ctx())
        try:
            resp = await generate_stage(req)
            return resp, captured, None
        except HTTPException as e:
            return None, captured, e


async def test_batch_stage_generation_must_not_use_default_2000_budget():
    """13 格的整批生成塞不进 2000 token：必须显式抬高上限"""
    raw = '[{"title":"吞噬嫉妒的我成了高武之神","formula":"金手指+反差","hook":"嫉妒即修为"}]'
    _resp, captured, err = await _run("title", raw)
    assert err is None
    assert captured["kwargs"].get("max_tokens", 2000) > 2000, (
        f"整批生成仍吃默认上限：{captured['kwargs'].get('max_tokens')}"
    )


async def test_unparseable_generation_reports_instead_of_200_empty():
    """模型输出被截断/没按结构来时，必须报错点名，不能 200 + 空列表让界面演成功"""
    resp, _captured, err = await _run("title", "我先来分析一下这个书名的取法，首先需要考虑爽点……")
    assert err is not None, "空结果仍返回 200：界面上用户看不到任何失败信号"
    assert err.status_code in (502, 500)
    assert str(err.detail).strip()


async def test_generation_with_valid_candidates_returns_200():
    """正常路径不受影响：有候选就照常返回，不误伤"""
    raw = '[{"title":"我靠吞噬嫉妒成神","formula":"金手指+逆袭","hook":"嫉妒即修为"}]'
    resp, _captured, err = await _run("title", raw)
    assert err is None, f"正常候选被误判为失败：{err}"
    data = resp["data"] if isinstance(resp, dict) and "data" in resp else resp
    text = str(data)
    assert "我靠吞噬嫉妒成神" in text


async def test_category_stage_uses_lightweight_budget_and_handles_string_fields():
    """category 阶段只需要简短 JSON：预算轻量，且模型返回字符串而非数组时不能被拆成单字"""
    raw = '{"channel": "男频", "category": "东方仙侠", "genres": "凡人流、苟道流", "tags": ["杀伐果断", "扮猪吃虎"]}'
    resp, captured, err = await _run("category", raw)
    assert err is None, f"category 生成失败：{err}"
    assert captured["kwargs"].get("max_tokens") == 2048
    data = resp["data"] if isinstance(resp, dict) and "data" in resp else resp
    fields = data["fields"]
    assert fields["genres"] == "凡人流、苟道流"
    assert fields["tags"] == "杀伐果断, 扮猪吃虎"

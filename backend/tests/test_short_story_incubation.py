# -*- coding: utf-8 -*-
"""短篇孵化 5 步闭环（v1.0.50）后端定向测试。"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.incubate import (
    FieldTarget,
    IncubateContext,
    ShortDraftWorkspaceRequest,
    _field_prompt,
    _module_prompt,
    _short_story_directive,
    router as incubate_router,
)


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(incubate_router, prefix="/api")
    return TestClient(app)


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    event_name = ""
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if line.startswith("event:"):
            event_name = line[len("event:"):].strip()
        elif line.startswith("data:"):
            payload = line[len("data:"):].strip()
            if payload:
                events.append((event_name, json.loads(payload)))
    return events



def _prose(seed: str, n: int = 28) -> str:
    """造一段过单节下限（700 字）且不重复的正文：质检门会把太短/重复的节打回重写，
    mock 太短会多耗调用、把 side_effect 列表吃空（旧 mock 541 字即因此红）。"""
    parts = []
    for i in range(n):
        parts.append(f"{seed}第{i + 1}幕，宾客席里有人低声议论，目光一层层压过来，我握紧录音笔没有退后。")
    return "".join(parts)

def test_short_story_directive_reflects_yanxuan_format():
    short_ctx = IncubateContext(
        blueprint={"story_length": "short", "word_count_tier": "under_1w", "genre": "现言虐恋"}
    )
    assert "25" in _short_story_directive(short_ctx, "title")
    assert "导语" in _short_story_directive(short_ctx, "intro")
    assert "纯数字" in _short_story_directive(short_ctx, "outline")

    long_ctx = IncubateContext(blueprint={"story_length": "long"})
    assert _short_story_directive(long_ctx, "title") == ""


def test_short_draft_stream_full_and_strip_chapter_header():
    client = _make_client()
    fake_llm = AsyncMock(side_effect=[
        "第1章 测试标题\n\n婚礼当天，我掀翻了主桌。" + _prose("掀桌"),
        "2\n\n他冲过来拽我的手腕，我反手把录音笔按响。" + _prose("对峙"),
    ])

    with patch("app.core.llm_helper.call_llm", fake_llm):
        resp = client.post(
            "/api/incubate/short-draft/stream",
            json=ShortDraftWorkspaceRequest(
                title="婚礼当天我让未婚夫和白月光当场社死",
                lead="我站在婚礼现场，交换戒指时未婚夫突然把钻戒戴在了伴娘手上，全场宾客都看着我。我没有哭，我把准备了三年的录音笔和婚前协议一起放上主桌。他以为我会忍气吞声，可我等这一天已经等了太久，今天我要当着所有人的面，把他转移财产、背叛婚姻的账一笔一笔算清楚，让他和白月光一起社死。",
                genre="现言虐恋",
                core_genres=["清醒反杀"],
                key_tags=["打脸爽文", "第一人称"],
                word_count_tier="under_1w",
                characters="我：清醒律师；陆沉：偏心未婚夫",
                outline="1. 婚礼掀桌 2. 放录音清算",
                start_section=7,
            ).model_dump(),
        )

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    names = [name for name, _ in events]
    assert names[0] == "progress"
    assert names[-1] == "done" or names[-1] == "complete"

    done_events = [data for name, data in events if name == "section"]
    assert len(done_events) == 2
    assert done_events[0]["section"] == 7
    assert not done_events[0]["content"].startswith("第1章")
    assert "婚礼当天" in done_events[0]["content"]
    assert done_events[1]["section"] == 8
    assert not done_events[1]["content"].startswith("2\n")
    assert done_events[1]["words"] > 0


def test_short_draft_stream_single_section_rewrite_with_instruction():
    client = _make_client()
    captured_prompts: list[str] = []

    async def _mock_call_llm(messages, **kwargs):
        captured_prompts.append(messages[-1]["content"])
        return "我冷笑一声，直接把婚前协议甩在他脸上。" + _prose("反击")

    with patch("app.core.llm_helper.call_llm", side_effect=_mock_call_llm):
        resp = client.post(
            "/api/incubate/short-draft/stream",
            json={
                "title": "重写测试短篇",
                "lead": "我站在婚礼现场，交换戒指时未婚夫突然把钻戒戴在了伴娘手上，全场宾客都看着我。我没有哭，我把准备了三年的录音笔和婚前协议一起放上主桌。他以为我会忍气吞声，可我等这一天已经等了太久，今天我要当着所有人的面，把他转移财产、背叛婚姻的账一笔一笔算清楚，让他和白月光一起社死。",
                "characters": "我：清醒律师；陆沉：偏心未婚夫",
                "outline": "1. 婚礼掀桌 2. 放录音清算",
                "word_count_tier": "under_1w",
                "only_section": 2,
                "existing_sections": [
                    {"index": 1, "content": "我站在门口看着他们。" + "宾客的目光一层层压过来，我握紧了手里的录音笔，没有退后一步。" * 18 + "第一节结尾钩子。"},
                    {"index": 2, "content": "旧的第二节。"},
                    {"index": 3, "content": "第三节开头承接。" + "他终于开口，声音发哑，我把协议一页页翻给他看，翻到最后一页停住。" * 18},
                ],
                "instruction": "把反击写得更狠更干脆",
            },
        )

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    done_events = [data for name, data in events if name == "section"]
    assert len(done_events) == 1
    assert done_events[0]["section"] == 2
    assert "婚前协议" in done_events[0]["content"]
    assert len(captured_prompts) == 1
    assert "把反击写得更狠更干脆" in captured_prompts[0]
    assert "第一节结尾钩子" in captured_prompts[0]
    assert "第三节开头承接" in captured_prompts[0]


def test_short_draft_stream_error_state_emits_graceful_sse_error():
    client = _make_client()
    fake_llm = AsyncMock(side_effect=RuntimeError("upstream timeout"))

    with patch("app.core.llm_helper.call_llm", fake_llm):
        resp = client.post(
            "/api/incubate/short-draft/stream",
            json={
                "title": "异常态测试",
                "lead": "我站在婚礼现场，交换戒指时未婚夫突然把钻戒戴在了伴娘手上，全场宾客都看着我。我没有哭，我把准备了三年的录音笔和婚前协议一起放上主桌。他以为我会忍气吞声，可我等这一天已经等了太久，今天我要当着所有人的面，把他转移财产、背叛婚姻的账一笔一笔算清楚，让他和白月光一起社死。",
                "characters": "我：清醒律师；陆沉：偏心未婚夫",
                "outline": "1. 婚礼掀桌 2. 放录音清算",
                "word_count_tier": "under_1w",
                "only_section": 1,
            },
        )

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    error_events = [data for name, data in events if name == "error"]
    assert len(error_events) == 1
    assert error_events[0]["section"] == 1
    assert "upstream timeout" not in error_events[0]["message"]


def test_short_mode_forbids_world_and_gold_finger_stages():
    client = _make_client()
    for forbidden_stage in ("world", "gold_finger"):
        resp = client.post(
            "/api/incubate/generate-stage",
            json={
                "stage": forbidden_stage,
                "context": {
                    "blueprint": {"story_length": "short", "channel": "female", "category": "现言虐恋"}
                },
            },
        )
        assert resp.status_code == 400
        assert "短篇" in resp.json()["detail"]


def test_short_mode_field_and_module_prompts_include_short_directive():
    short_ctx = IncubateContext(
        blueprint={"story_length": "short", "word_count_tier": "1w_3w", "genre": "现言虐恋"}
    )
    target = FieldTarget(key="growth_path", label="隐藏秘密与信息差", hint="反转抓手")
    fp = _field_prompt("characters", target, short_ctx)
    assert "短篇创作模式硬约束" in fp
    assert "禁止写长篇卷/章体系" in fp

    mp = _module_prompt("outline", [FieldTarget(key="main_goal", label="中段付费卡点与核心反转")], short_ctx)
    assert "短篇创作模式硬约束" in mp
    assert "禁止出现长篇卷/章结构" in mp


# --- D 短篇残留：大纲 JSON 清洗 / 标题 16~25 / 导语流水账 ---
from app.api.incubate import _salvage_fields_json, _short_lead_problems, _title_verdicts

_FLAT_LEAD = "我和丈夫结婚三年了，我一直觉得日子过得还算平静。我每天做饭打扫，他上班挣钱，我们偶尔也会吵架。我想了很久，觉得这样的生活可能不是我想要的。我决定和他好好谈一谈，把心里的话都说出来，看看我们还能不能继续走下去，或者换一种方式相处。"
_GOOD_LEAD = "离婚那天，我丈夫搂着怀孕的小三进门，把离婚协议摔在我脸上：“净身出户，今天就滚。”婆婆在旁边骂我是不下蛋的母鸡。我没哭，只把录音笔往桌上一放——我藏了三年的账本，记着他转移的每一分钱。婚礼那天，我要当着所有人的面，一笔一笔跟他算。"


def test_salvage_truncated_outline_json_no_pollution():
    raw = 'JSON 合法。直接输出结果：\n\n{"starting_point":"第1节直入冲突，录音笔放桌上。","core_conflict":"他要我净身出户，我握三本账。","main_goal":"信托确认单复印件'
    out = _salvage_fields_json(raw)
    assert out == {"starting_point": "第1节直入冲突，录音笔放桌上。", "core_conflict": "他要我净身出户，我握三本账。"}
    assert "starting_point" not in " ".join(out.values())


def test_short_lead_flat_blocked_good_passes():
    assert any("流水账" in p for p in _short_lead_problems(_FLAT_LEAD))
    assert _short_lead_problems(_GOOD_LEAD) == []


def test_short_title_verdicts_length_formula():
    v = _title_verdicts("婚姻家庭", [
        {"title": "我要他滚出这座城", "image": "城"},
        {"title": "离婚那天他带小三回家，逼我净身出户", "image": "小三"},
    ], is_short=True)
    assert v["candidates"][0]["recommended"] is True
    assert v["candidates"][1]["recommended"] is False
    assert any("16~25" in d for d in v["candidates"][1]["missing_detail"])
    assert v["benchmark"]["available"] is False  # 不借长篇榜给假评级


def test_short_draft_stream_rejects_flat_lead():
    client = _make_client()
    resp = client.post("/api/incubate/short-draft/stream", json={
        "title": "平庸导语测试", "lead": _FLAT_LEAD,
        "characters": "我与丈夫", "outline": "1. 谈一谈",
    })
    assert resp.status_code == 400
    assert "流水账" in resp.json()["detail"]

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
        "第1章 测试标题\n\n婚礼当天，我掀翻了主桌。\n\n全场的宾客都愣住了。",
        "2\n\n他冲过来拽我的手腕，我反手把录音笔按响。",
    ])

    with patch("app.core.llm_helper.call_llm", fake_llm):
        resp = client.post(
            "/api/incubate/short-draft/stream",
            json=ShortDraftWorkspaceRequest(
                title="婚礼当天我让未婚夫和白月光当场社死",
                lead="婚礼进行到交换戒指时，未婚夫突然把钻戒戴在了伴娘手上。",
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
        return "我冷笑一声，直接把婚前协议甩在他脸上。"

    with patch("app.core.llm_helper.call_llm", side_effect=_mock_call_llm):
        resp = client.post(
            "/api/incubate/short-draft/stream",
            json={
                "title": "重写测试短篇",
                "lead": "导语内容测试。",
                "word_count_tier": "under_1w",
                "only_section": 2,
                "existing_sections": [
                    {"index": 1, "content": "第一节结尾钩子。"},
                    {"index": 2, "content": "旧的第二节。"},
                    {"index": 3, "content": "第三节开头承接。"},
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

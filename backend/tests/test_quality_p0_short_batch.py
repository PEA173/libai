# -*- coding: utf-8 -*-
"""质量环 P0 线A：短篇思考泄漏/假完成/字数偏差/付费卡点 + 批量连写假成功。"""
import json
import sqlite3
from unittest.mock import AsyncMock, patch

import aiosqlite
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.incubate import router as incubate_router
from app.services.prose_quality_gate import (
    instruction_missing_clauses,
    net_words,
    select_short_beats,
    strip_thinking,
    validate_prose,
    word_deviation_issue,
)

LEAD = (
    "离婚那天，我丈夫搂着怀孕的小三进门，把离婚协议摔在我脸上，逼我净身出户。"
    "婆婆在旁边骂我是不下蛋的母鸡。我没哭，只把录音笔往桌上一放——"
    "我藏了三年的账本，记着他转移的每一分钱。婚礼那天，我要当着所有人的面，"
    "一笔一笔跟他算清楚。"
)

THINKING_ONLY = (
    "用户要求我撰写第1节（共8节），目标净字数约1500字。\n\n"
    "让我仔细分析要求：\n\n**节拍目标**：承接导语·现场冲突落地\n"
    "- 玄关对峙（约400-500字）\n- 段落7：收束钩子 = 17字\n\n"
    "**排版要求**：\n- 单段不超过3行\n- 强情绪单句独立成行\n\n"
    "让我开始写，注意：\n- 第一人称\n- 不输出章节头\n"
) * 6


def body_of(words: int) -> str:
    sentence = "我把录音笔放在桌上，他盯着那点红光，半天没说话，我把协议推回去。"
    reps = max(1, round(words / net_words(sentence)))
    return "\n\n".join([sentence] * reps)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(incubate_router, prefix="/api")
    return TestClient(app)


def _events(text: str):
    out, name = [], ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:") and line[5:].strip():
            out.append((name, json.loads(line[5:].strip())))
    return out


def _short_payload(**over):
    payload = {
        "title": "离婚那天他逼我净身出户",
        "lead": LEAD,
        "genre": "婚姻家庭",
        "word_count_tier": "1w_3w",
        "target_words": 12000,
        "section_count": 8,
        "characters": "我：清醒妻子；他：出轨丈夫",
        "outline": "付费卡点在第3节末，婚礼念账清算",
    }
    payload.update(over)
    return payload


# ── 质检门单元 ──────────────────────────────────────────────────

def test_thinking_only_is_blocking():
    check = validate_prose(THINKING_ONLY, 1500)
    assert check["blocking"] is True
    assert check["content"] == "" or check["words"] < 200


def test_interleaved_thinking_is_blocking_not_salvaged():
    raw = THINKING_ONLY + "\n---\n\n" + body_of(900) + "\n\n让我数一下字数，大约九百字。需要再扩充一些到1500字。"
    check = validate_prose(raw, 1500)
    assert check["blocking"] is True
    assert any(i["code"] == "thinking_leak" for i in check["issues"])


def test_brief_preamble_stripped_body_kept():
    check = validate_prose("好的，以下是本节正文。\n\n" + body_of(900), 900)
    assert check["blocking"] is False
    assert not check["content"].startswith("好的")


def test_truncated_and_word_deviation_flagged():
    short = validate_prose(body_of(1145)[:-1] + "他咽下喉", 2200, min_ratio=0.7, max_ratio=1.5)
    codes = {i["code"] for i in short["issues"]}
    assert "truncated" in codes and "word_count_low" in codes
    assert word_deviation_issue(28941, 12000) is not None
    assert word_deviation_issue(12500, 12000) is None


def test_instruction_missing_title_does_not_count():
    missing = instruction_missing_clauses(
        "接第1章：林烬回城卖刀被周彪压价，当众劈开检测石打脸，章末黑市来人出价三千。爽点前置，对话推进，章末钩子。",
        "林烬回城卖刀，周彪把价压到一块钱，他没有说话。",
    )
    assert "当众劈开检测石打脸" in missing
    assert "黑市来人出价三千" in missing


def test_paywall_beat_never_sampled_away():
    beats = ["承接导语·现场冲突落地", "对手施压", "隐藏细节", "初次交锋",
        "第一重核心反转（付费卡点）", "阵营裂痕", "反派联手反扑", "暗线伏笔回收",
        "第二重高能反转", "彻底撕破脸", "反派自食恶果", "余韵收束"]
    for total in range(3, 13):
        picked = select_short_beats(beats, total)
        assert len(picked) == total
        assert any("付费卡点" in b for b in picked), (total, picked)
    picked8 = select_short_beats(beats, 8)
    assert picked8.index("第一重核心反转（付费卡点）") == 2  # 第3节，约前35%


# ── 短篇流 ──────────────────────────────────────────────────────

def test_short_stream_thinking_intercepted_no_fake_done():
    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=THINKING_ONLY)):
        resp = _client().post("/api/incubate/short-draft/stream", json=_short_payload())
    events = _events(resp.text)
    assert [d for n, d in events if n == "section"] == []
    assert [d for n, d in events if n == "done"] == []
    errors = [d for n, d in events if n == "error"]
    assert errors and errors[0]["valid_sections"] == 0
    assert errors[0]["total_sections"] == 8
    assert "未进成稿" in errors[0]["message"]


def test_short_stream_retry_after_thinking_then_clean():
    calls = {"n": 0}
    
    async def fake(messages, **kwargs):
        calls["n"] += 1
        # 第1节先思考稿、重试后干净；其余节直接干净
        if calls["n"] == 1:
            return THINKING_ONLY
        return body_of(1500)
    
    with patch("app.core.llm_helper.call_llm", side_effect=fake):
        resp = _client().post("/api/incubate/short-draft/stream", json=_short_payload())
    events = _events(resp.text)
    sections = [d for n, d in events if n == "section"]
    done = [d for n, d in events if n == "done"]
    assert len(sections) == 8
    assert all("用户要求我撰写" not in s["content"] for s in sections)
    assert any("付费卡点" in s["beat"] for s in sections)
    assert done and done[0]["status"] == "completed"
    assert done[0]["valid_sections"] == 8


def test_short_stream_total_word_deviation_degraded_not_completed():
    # 每节 2100 字（单节在容忍带内），全篇 16800 vs 目标 12000 = 1.4 倍
    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=body_of(2100))):
        resp = _client().post("/api/incubate/short-draft/stream", json=_short_payload())
    done = [d for n, d in _events(resp.text) if n == "done"]
    assert done and done[0]["status"] == "degraded"
    assert done[0]["total_words"] > 16000
    assert "偏差" in done[0]["message"]


def test_short_stream_existing_thinking_sections_not_counted():
    payload = _short_payload(
        only_section=2,
        existing_sections=[
            {"index": 1, "content": THINKING_ONLY},
            {"index": 2, "content": body_of(1500)},
            {"index": 3, "content": body_of(1500)},
        ],
    )
    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=body_of(1500))):
        resp = _client().post("/api/incubate/short-draft/stream", json=payload)
    done = [d for n, d in _events(resp.text) if n == "done"]
    assert done and done[0]["status"] == "incomplete"
    assert done[0]["valid_sections"] == 2  # 第1节思考稿不计，第2/3节有效


# ── 批量连写 ────────────────────────────────────────────────────

def _batch_db(tmp_path):
    db_path = tmp_path / "bw.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
    CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, genre TEXT, description TEXT);
    CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT,
    chapter_number INTEGER, word_count INTEGER, status TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE characters (id INTEGER PRIMARY KEY, novel_id TEXT, name TEXT, description TEXT);
    CREATE TABLE outlines (id INTEGER PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT);
    INSERT INTO novels VALUES ('n1','测试书','废土','卖刀救妹');
    INSERT INTO chapters VALUES ('c1','n1','第1章','林烬捡到锈刀。',1,7,'draft','','');
    """)
    conn.commit()
    conn.close()
    
    async def connect(*args, **kwargs):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db
    
    return connect


async def _run_batch(tmp_path, chapter_text: str):
    from app.services import batch_summary_service as bss
    from app.services.batch_writer_service import BatchWriterService
    
    svc = BatchWriterService()
    with patch("app.core.database.get_standalone_db", _batch_db(tmp_path)), \
        patch("app.core.llm_helper.call_llm", AsyncMock(return_value=chapter_text)), \
        patch.object(bss, "summarize_chapter", AsyncMock(
            return_value={"summary": "摘要", "degraded": False})):
        view = await svc.start_batch_write_async(
            novel_id="n1", chapter_count=1, target_words=2200,
            instruction="接第1章：林烬回城卖刀被周彪压价，当众劈开检测石打脸，章末黑市来人出价三千。爽点前置，对话推进，章末钩子。")
        import asyncio
        for _ in range(200):
            await asyncio.sleep(0.02)
            state = svc._tasks[view["task_id"]]
            if state["status"] not in ("running", "pausing"):
                break
    return svc, view, state


@pytest.mark.asyncio
async def test_batch_short_truncated_unfulfilled_is_degraded_not_completed(tmp_path):
    chapter = "第2章 一刀劈开检测石\n\n" + ("林烬提着锈刀走进城门，周彪坐在装甲车上啃肉肠，压价到一块钱，他咽下喉" * 28)[:1150]
    svc, view, state = await _run_batch(tmp_path, chapter)
    assert state["status"] == "degraded"
    assert state["completed_chapters"] == 0
    assert state["written_chapters"] == 1
    codes = {i["code"] for d in state["degraded_chapters"] for i in d["issues"]}
    assert {"word_count_low", "truncated", "instruction_missing"} <= codes
    public = svc._public_view(state)
    assert public["degraded_count"] == 1 and public["degraded_reason"]
    assert public["can_resume"] is False


@pytest.mark.asyncio
async def test_batch_good_chapter_still_completed(tmp_path):
    sentence = "林烬回城卖刀被周彪压价，他当众劈开检测石打脸，黑市来人出价三千，全场安静下来。"
    body = "\n\n".join([sentence] * round(2200 / net_words(sentence)))
    chapter = "第2章 一刀劈开检测石\n\n" + body
    svc, view, state = await _run_batch(tmp_path, chapter)
    assert state["status"] == "completed", state.get("degraded_chapters")
    assert state["completed_chapters"] == 1

# -*- coding: utf-8 -*-
"""连写落库断点 + 重试退避 + 真 AI 摘要/追踪。"""
import aiosqlite
import pytest

from app.services import batch_summary_service as bss
from app.services.batch_writer_service import BatchWriterService


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "bw.db"

    async def _connect(*_args, **_kwargs):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr("app.core.database.get_standalone_db", _connect)
    return db_path


@pytest.mark.asyncio
async def test_task_persisted_and_reconciled_as_interrupted(temp_db, monkeypatch):
    svc = BatchWriterService()

    async def _noop(_state):
        return None

    monkeypatch.setattr(svc, "_run_loop", _noop)
    view = await svc.start_batch_write_async(novel_id="n1", chapter_count=2)
    task_id = view["task_id"]

    listed = await svc.list_tasks("n1")
    assert len(listed) == 1
    assert listed[0]["task_id"] == task_id
    assert listed[0]["total_chapters"] == 2
    assert listed[0]["memory_count"] == 0

    # 模拟进程重启：内存 runner 消失，库里的 running 应自动标记 interrupted
    svc._runners.clear()
    listed = await svc.list_tasks("n1")
    assert listed[0]["status"] == "interrupted"
    assert listed[0]["can_resume"] is True

    resumed = await svc.resume_task(task_id)
    assert resumed["status"] == "running"
    assert resumed["can_resume"] is False


@pytest.mark.asyncio
async def test_generate_with_retry_backoff_then_success(temp_db, monkeypatch):
    svc = BatchWriterService()
    calls = []

    async def _fake_call(**_kwargs):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("429 rate limit")
        return "第1章 测试\n正文内容"

    async def _no_sleep(_seconds):
        return None

    async def _no_persist(_state):
        return None

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_call)
    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    monkeypatch.setattr(svc, "_persist", _no_persist)

    state = {"target_words": 2200, "logs": []}
    out = await svc._generate_with_retry(
        state, [{"role": "user", "content": "写一章"}], 1, None
    )
    assert out.startswith("第1章")
    assert len(calls) == 3
    assert any("重试" in line for line in state["logs"])


def test_backoff_seconds_rate_limit_vs_network():
    assert BatchWriterService._backoff_seconds(RuntimeError("429 too many requests"), 1) == 12
    assert BatchWriterService._backoff_seconds(RuntimeError("429"), 3) == 45
    assert BatchWriterService._backoff_seconds(RuntimeError("connection reset"), 1) == 4
    assert BatchWriterService._backoff_seconds(RuntimeError("timeout"), 2) == 10


@pytest.mark.asyncio
async def test_insert_and_next_chapter_number_with_new_schema(temp_db):
    db = await aiosqlite.connect(str(temp_db))
    await db.execute(
        "CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, "
        "chapter_number INTEGER, content TEXT, word_count INTEGER, status TEXT, "
        "created_at TEXT, updated_at TEXT)"
    )
    await db.commit()
    await db.close()

    svc = BatchWriterService()
    assert await svc._next_chapter_no("n1") == 1
    ch_id = await svc._insert_chapter("n1", 1, "第1章", "正文")
    assert ch_id
    assert await svc._next_chapter_no("n1") == 2


@pytest.mark.asyncio
async def test_summarize_fallback_when_llm_fails(monkeypatch):
    async def _boom(**_kwargs):
        raise RuntimeError("upstream down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _boom)
    result = await bss.summarize_chapter("正文内容" * 200, chapter_no=3, genre="都市")
    assert result["degraded"] is True
    assert result["summary"]
    assert result["characters"] == []


@pytest.mark.asyncio
async def test_summarize_parses_think_and_fence(monkeypatch):
    async def _fake(**_kwargs):
        return (
            "```json\n<think>先想</think>"
            '{"summary":"主角拿到钥匙","characters":[{"name":"李明","change":"受伤"}],'
            '"settings":["城西仓库"],"foreshadows_new":["钥匙来源"],'
            '"foreshadows_paid":[],"facts":["欠款十七万"]}\n```'
        )

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake)
    result = await bss.summarize_chapter("正文", chapter_no=1, genre="悬疑")
    assert result["summary"] == "主角拿到钥匙"
    assert result["characters"][0]["name"] == "李明"
    assert result["settings"] == ["城西仓库"]
    assert result["degraded"] is False


def test_format_memory_block_dedupes_paid_foreshadow():
    memories = [
        {
            "chapter_no": 1,
            "summary": "第一章摘要",
            "characters": [{"name": "李明", "change": "受伤"}],
            "foreshadows_new": ["钥匙来源", "黑衣人身份"],
            "foreshadows_paid": [],
            "facts": ["欠款十七万"],
        },
        {
            "chapter_no": 2,
            "summary": "第二章摘要",
            "characters": [{"name": "李明", "change": "拿到钥匙"}],
            "foreshadows_new": ["仓库第三排"],
            "foreshadows_paid": ["钥匙来源"],
            "facts": [],
        },
    ]
    block = bss.format_memory_block(memories)
    assert "第一章摘要" in block and "第二章摘要" in block
    assert "李明：拿到钥匙" in block
    assert "黑衣人身份" in block
    assert "仓库第三排" in block
    assert "钥匙来源" not in block
    assert "欠款十七万" in block


def test_clean_chapter_output_keeps_real_title():
    raw = "第5章 雨夜\n\n他推开门，雨声灌了进来。" + "正文内容" * 80
    result = BatchWriterService._clean_chapter_output(raw, 5)
    assert result["ok"] is True
    assert result["title"] == "第5章 雨夜"
    assert result["content"].startswith("他推开门")


def test_clean_chapter_output_drops_reasoning_prefix():
    raw = (
        "让我仔细分析前情和衔接点，确保第3章与前文完全连贯。\n"
        "前情梳理：\n- 主角捡到钥匙\n- 监控里的手不是他的\n\n"
        "第3章需要：\n- 承接上章结尾\n- 都市悬疑风格\n\n"
        "让我设计一个更紧凑的结构：\n"
        "1. 他尝试拨打号码\n2. 发现号码不存在\n\n"
        "他推开门，雨声灌了进来。" + "正文内容" * 80
    )
    result = BatchWriterService._clean_chapter_output(raw, 3)
    assert result["ok"] is True
    assert result["title"] == "第3章"
    assert result["content"].startswith("他推开门")
    assert "前情梳理" not in result["content"]


def test_clean_chapter_output_rejects_meta_only():
    raw = "前情梳理：\n- 只有规划\n\n第3章需要：\n- 没有正文"
    result = BatchWriterService._clean_chapter_output(raw, 3)
    assert result["ok"] is False


@pytest.mark.asyncio
async def test_list_memory_orders_by_chapter(temp_db, monkeypatch):
    svc = BatchWriterService()
    state = {"task_id": "bw_t1", "novel_id": "n1"}
    await svc._persist(state)
    await svc._persist_memory(state, {"chapter_no": 2, "summary": "第二"})
    await svc._persist_memory(state, {"chapter_no": 1, "summary": "第一"})
    rows = await svc.list_memory("n1")
    assert [r["chapter_no"] for r in rows] == [1, 2]
    assert rows[0]["summary"] == "第一"

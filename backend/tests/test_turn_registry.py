"""批次 D：可恢复回合注册表。

验收口径：
- 同一 (session_id, turn_id) 只跑一份生产者，重复请求只回放不重跑；
- 客户端断连只注销订阅，回合在后台跑完（长任务不因网络抖动丢结果）；
- 显式 cancel（停止/看门狗/WS cancel）才真正取消；
- 进程重启：running → interrupted，附着只给中断提示，绝不自动重跑。
"""
import asyncio
import json

import pytest
from fastapi import HTTPException

from app.services import turn_registry as tr


@pytest.fixture(autouse=True)
async def isolated_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, "_TURN_FILE", tmp_path / "turn_records.json")
    tr._reset_for_test()
    yield
    tr._reset_for_test()
    await asyncio.sleep(0)


async def _collect(agen):
    return [frame async for frame in agen]


@pytest.mark.asyncio
async def test_same_turn_attaches_and_replays_without_rerun():
    started = []

    async def gen():
        started.append(1)
        yield (None, {"type": "content", "content": "甲"})
        await asyncio.sleep(0.01)
        yield (None, {"type": "content", "content": "乙"})
        yield (None, {"type": "done"})

    first = await _collect(tr.attach_or_start_turn("s1", "t1", gen))
    second = await _collect(tr.attach_or_start_turn("s1", "t1", gen))

    assert started == [1]  # 第二次只附着，不重复执行
    for frames in (first, second):
        contents = [f[1]["content"] for f in frames if f[1].get("type") == "content"]
        assert contents == ["甲", "乙"]
    assert tr.get_turn_status("s1", "t1")["status"] == "completed"


@pytest.mark.asyncio
async def test_disconnect_detaches_but_turn_finishes_in_background():
    gate = asyncio.Event()
    started = []

    async def gen():
        started.append(1)
        yield (None, {"type": "content", "content": "第一段"})
        await gate.wait()
        yield (None, {"type": "content", "content": "第二段"})
        yield (None, {"type": "done"})

    agen = tr.attach_or_start_turn("s2", "t2", gen)
    first_frame = await agen.__anext__()
    assert first_frame[1]["content"] == "第一段"
    await agen.aclose()  # 模拟客户端断连：只注销订阅

    gate.set()
    await asyncio.sleep(0.1)  # 生产者在后台跑完
    assert tr.get_turn_status("s2", "t2")["status"] == "completed"

    replay = await _collect(tr.attach_or_start_turn("s2", "t2", gen))
    contents = [f[1]["content"] for f in replay if f[1].get("type") == "content"]
    assert contents == ["第一段", "第二段"]
    assert started == [1]


@pytest.mark.asyncio
async def test_cancel_stops_producer_and_endpoint_reports_it():
    from app.api.ai import ai_chat_turn_cancel

    async def gen():
        yield (None, {"type": "content", "content": "开始"})
        await asyncio.sleep(10)
        yield (None, {"type": "done"})

    agen = tr.attach_or_start_turn("s3", "t3", gen)
    await agen.__anext__()

    resp = await ai_chat_turn_cancel({"session_id": "s3", "turn_id": "t3"})
    assert resp["data"]["cancelled"] is True

    remaining = await _collect(agen)  # 订阅随取消收尾，不悬挂
    assert remaining == []
    await asyncio.sleep(0.05)
    assert tr.get_turn_status("s3", "t3")["status"] == "cancelled"

    with pytest.raises(HTTPException):
        await ai_chat_turn_cancel({"session_id": "s3"})


@pytest.mark.asyncio
async def test_restart_marks_running_interrupted_and_never_reruns():
    tr._TURN_FILE.write_text(
        json.dumps([
            {
                "session_id": "s4",
                "turn_id": "t4",
                "status": "running",
                "tool_seen": True,
                "started_at": 1.0,
                "finished_at": None,
            }
        ]),
        encoding="utf-8",
    )
    tr._reset_for_test()  # 模拟进程重启

    started = []

    async def gen():
        started.append(1)
        yield (None, {"type": "content", "content": "不应出现"})
        yield (None, {"type": "done"})

    frames = await _collect(tr.attach_or_start_turn("s4", "t4", gen))
    assert started == []  # 绝不自动重跑（可能有工具副作用）
    assert frames[0][1]["type"] == "error"
    assert frames[0][1]["reason_kind"] == "turn_interrupted"
    assert "部分操作可能已经生效" in frames[0][1]["content"]
    assert frames[-1][1]["type"] == "done"
    assert tr.get_turn_status("s4", "t4")["status"] == "interrupted"


@pytest.mark.asyncio
async def test_stream_core_same_turn_replays_without_second_model_run(tmp_path, monkeypatch):
    """真实接线：同一 turn_id 的第二次流式请求只回放，不再调用内核/模型。"""
    from app.api.ai import _ai_chat_stream_core
    from app.core import dsh_bridge

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "dsh-sessions.json"))
    calls = []

    async def fake_stream(prompt, **kwargs):
        calls.append(1)
        yield {"type": "session", "session_id": "session-x", "cwd": "G:/repo"}
        yield {"type": "content", "content": "答案。"}
        yield {"type": "done", "engine": "dsh", "session_id": "session-x", "elapsed_s": 0.1, "attempts": ()}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)

    req = {
        # 不能用「你好」这类寒暄：寒暄快轨会跳过 DSH（那是另一条既有路径），
        # 本用例要验证的是 DSH 主链路上的回合附着。
        "messages": [{"role": "user", "content": "帮我分析第一章的冲突设计是否合理"}],
        "session_id": "chat-turn-int",
        "turn_id": "turn-int-1",
    }

    async def consume() -> str:
        response = await _ai_chat_stream_core(dict(req))
        body = ""
        async for chunk in response.body_iterator:
            body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        return body

    first = await consume()
    second = await consume()

    assert calls == [1]  # 第二次附着，不重复执行
    assert "答案。" in first and "答案。" in second
    assert '"type": "done"' in second
    assert tr.get_turn_status("chat-turn-int", "turn-int-1")["status"] == "completed"


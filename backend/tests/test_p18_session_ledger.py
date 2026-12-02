"""P1-8 第一片：会话账本数据层的证据链。

钉住的命题：
  a. kind 归类与内核词汇表同源（known-event-types.ts 的主要族全覆盖）；
  b. append → read 往返保真：payload 原样、entry_index 递增、dsh_session_id 随行；
  c. 超限 payload 截断并打 truncated 标记（64KB 上限）；
  d. read 正序、limit 取最近 N 条；空会话 / 空 chat_session_id 如实拒绝；
  e. 投影挂点真实存在于 run_assistant_stream（签名棘轮，防挂点被移除）；
  f. 落库失败不抛（append 兜底返回 None）。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.core import session_ledger as sl


@pytest.fixture()
def ledger_db(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(sl, "_inited", False)
    return tmp_path


def test_a_kind归类与内核词汇表同源():
    cases = {
        # 词汇表形态（known-event-types.ts，持久化 session log 路径）
        "user/message": "user",
        "developer/message": "user",
        "assistant/message": "message",
        "assistant/attempt": "message",
        "request/context": "context",
        "request/header": "context",
        "compaction/start": "compacted",
        "compaction/summary": "compacted",
        "tool/call": "tool",
        "tool/result": "tool",
        "tool/ptc-dispatch": "tool",
        "tool-workflow/run-start": "tool",
        "subagent/catalog": "subtool",
        "team/task": "subtool",
        "system/message": "system",
        "session/title": "system",
        "model/selection": "system",
        "permission/preset": "system",
        "turn/start": "system",
        "approval/asked": "system",
        "todo/write": "system",
        "unknown/future-event": "other",
        # 流形态（内核 stdout 直出，每轮真实经过的原始事件——P1-8 探针实测）
        "session": "system",
        "status": "system",
        "thinking": "message",
        "thinking_delta": "message",
        "text": "message",
        "text_delta": "message",
        "final": "message",
        "error": "system",
        "tool_call": "tool",
        "tool_result": "tool",
    }
    for et, want in cases.items():
        assert sl.classify(et) == want, et


def test_b_append_read往返保真(ledger_db):
    events = [
        {"type": "session", "session_id": "session-abc"},
        {"type": "user/message", "content": "帮我写一段"},
        {"type": "assistant/message", "content": "好的", "model": "nvidia/nemotron"},
        {"type": "tool/call", "tool": "read", "args": {"path": "ch1.txt"}},
        {"type": "tool/result", "status": "ok", "content": "第一章……"},
    ]
    for e in events:
        seq = sl.append("chat-1", "session-abc", e)
        assert seq is not None
    rows = sl.read("chat-1")
    assert len(rows) == 5
    assert [r["entry_index"] for r in rows] == [0, 1, 2, 3, 4], "entry_index 正序递增"
    assert [r["kind"] for r in rows] == ["system", "user", "message", "tool", "tool"]
    assert all(r["dsh_session_id"] == "session-abc" for r in rows)
    assert rows[1]["event"] == events[1], "payload 原样往返"
    assert rows[4]["event"] == events[4]
    assert sl.count("chat-1") == 5


def test_c_超限payload截断打标(ledger_db):
    big = {"type": "tool/result", "content": "x" * (sl.MAX_PAYLOAD_BYTES + 4096)}
    assert sl.append("chat-trunc", "session-abc", big) is not None
    rows = sl.read("chat-trunc")
    assert rows[0]["truncated"] is True
    # 存储层的 payload 字节量必须 ≤ 上限（直查库验证，read 的 event 已是解析结果）
    conn = sqlite3.connect(str(ledger_db / sl.DB_NAME))
    try:
        stored = conn.execute(
            "SELECT payload FROM session_ledger WHERE chat_session_id='chat-trunc'"
            " ORDER BY entry_index LIMIT 1").fetchone()[0]
    finally:
        conn.close()
    assert len(stored.encode("utf-8")) <= sl.MAX_PAYLOAD_BYTES
    # 正常大小不打标
    sl.append("chat-trunc", "session-abc", {"type": "user/message", "content": "短"})
    rows = sl.read("chat-trunc")
    assert rows[1]["truncated"] is False


def test_d_read正序取最近limit_空会话拒绝(ledger_db):
    for i in range(7):
        sl.append("chat-lim", "s1", {"type": "user/message", "content": f"第{i}条"})
    rows = sl.read("chat-lim", limit=3)
    assert [r["entry_index"] for r in rows] == [4, 5, 6], "limit 取最近 N 条后仍正序"
    assert sl.read("chat-lim", limit=100)[0]["entry_index"] == 0
    assert sl.read("") == []
    assert sl.count("") == 0
    assert sl.append("", "s1", {"type": "user/message"}) is None, "无主账本拒绝"
    assert sl.append("chat-x", "s1", "不是dict") is None, "非 dict 事件拒绝"


def test_e_投影挂点真实存在于流式入口():
    import inspect

    from app.core import dsh_bridge

    src = inspect.getsource(dsh_bridge.run_assistant_stream)
    assert "session_ledger" in src and "_ledger.append" in src, \
        "run_assistant_stream 的账本投影挂点被移除了（P1-8 判据依赖它）"
    assert "chat_session_id" in src


def test_f_落库失败不抛(ledger_db, monkeypatch):
    # 让 connect 直接坏掉：append 必须吞掉异常返回 None，不许反噬调用方
    def boom():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(sl, "_connect", boom)
    assert sl.append("chat-broken", "s1", {"type": "user/message"}) is None


# ---------------------------------------------------------------- g/h：聚合视图与 API
def test_g_aggregate把delta聚成段_其余原样():
    entries = [
        {"seq": 1, "kind": "system", "event_type": "session", "event": {"type": "session", "session_id": "s1"}},
        {"seq": 2, "kind": "message", "event_type": "thinking_delta", "event": {"type": "thinking_delta", "text": "想"}},
        {"seq": 3, "kind": "message", "event_type": "thinking_delta", "event": {"type": "thinking_delta", "text": "一下"}},
        {"seq": 4, "kind": "message", "event_type": "text_delta", "event": {"type": "text_delta", "text": "水的沸点是"}},
        {"seq": 5, "kind": "message", "event_type": "text", "event": {"type": "text", "text": "100°C。"}},
        {"seq": 6, "kind": "system", "event_type": "status", "event": {"type": "status", "phase": "turn_start"}},
    ]
    segs = sl.aggregate(entries)
    kinds = [(s.get("event_type")) for s in segs]
    assert kinds == ["session", "thinking", "assistant_text", "status"], kinds
    thinking = segs[1]
    assert thinking["text"] == "想一下" and thinking["chars"] == 3
    assert thinking["seq_start"] == 2 and thinking["seq_end"] == 3
    body = segs[2]
    assert body["text"] == "水的沸点是100°C。" and body["seq_start"] == 4 and body["seq_end"] == 5
    assert segs[0]["event"]["session_id"] == "s1"
    assert segs[3]["event"]["phase"] == "turn_start"


def test_h_两个API端点_空会话与有数据会话(ledger_db):
    import asyncio

    from app.api.agent import session_ledger_export, session_ledger_read

    empty = asyncio.run(session_ledger_read(chat_session_id=""))
    assert empty["found"] is False and empty["message"]
    for i in range(3):
        sl.append("chat-api", "session-x", {"type": "text_delta", "text": f"第{i}句"})
    sl.append("chat-api", "session-x", {"type": "status", "phase": "turn_start"})
    got = asyncio.run(session_ledger_read(chat_session_id="chat-api"))
    assert got["found"] is True and got["count"] == 4
    kinds = [s.get("event_type") for s in got["segments"]]
    assert kinds == ["assistant_text", "status"], kinds
    assert got["segments"][0]["text"] == "第0句第1句第2句"

    resp = asyncio.run(session_ledger_export(chat_session_id="chat-api"))
    assert resp.status_code == 200
    assert "attachment" in resp.headers.get("content-disposition", "")
    assert "session-ledger-chat-api.json" in resp.headers.get("content-disposition", "")
    assert "text_delta" in resp.body.decode("utf-8")

"""T-342：DSH --json 事件流 -> 归一化事件（真流式的解析层）。

样本取自真实运行（node <cli> --profile lzh-brain-full --json "<任务>"）的 stdout 原文，
只把长文本截短，字段名/类型一个没改：session / status / thinking / text / tool_call /
tool_result / final。
"""
import json

import pytest

from app.core import dsh_bridge


SAMPLE_NDJSON = "\n".join([
    json.dumps({
        "type": "session",
        "sessionId": "session-11111111-2222-3333-4444-555555555555",
        "cwd": "G:/repo",
    }, ensure_ascii=False),
    json.dumps({"type": "status", "phase": "turn_start", "turn": 1}),
    json.dumps({"type": "status", "phase": "step_start", "turn": 1, "step": 1}),
    json.dumps({"type": "thinking", "text": "先看看这个页面是什么。"}, ensure_ascii=False),
    json.dumps({
        "type": "tool_call",
        "callId": "call-1",
        "tool": "lzh_browser_open",
        "input": {"url": "http://127.0.0.1:5200"},
    }, ensure_ascii=False),
    json.dumps({
        "type": "tool_result",
        "callId": "call-1",
        "status": "completed",
        "result": "{\"title\": \"梨最好食 - 小说创作软件\"}",
    }, ensure_ascii=False),
    json.dumps({"type": "text", "text": "页面标题是《梨最好食 - 小说创作软件》。"}, ensure_ascii=False),
    json.dumps({"type": "status", "phase": "turn_end", "turn": 1}),
    json.dumps({"type": "final", "text": "页面标题是《梨最好食 - 小说创作软件》。"}, ensure_ascii=False),
])


def test_ndjson_maps_to_content_thinking_tool_done():
    """一条真实样本 NDJSON -> 四类归一化事件（content / thinking / tool / done）。"""
    events = dsh_bridge.map_dsh_ndjson(SAMPLE_NDJSON)
    kinds = [e["type"] for e in events]

    assert "thinking" in kinds
    assert kinds.count("content") == 1
    assert "tool_call" in kinds and "tool_result" in kinds
    assert kinds[-1] == "done"

    thinking = next(e for e in events if e["type"] == "thinking")
    assert thinking["content"] == "先看看这个页面是什么。"

    content = next(e for e in events if e["type"] == "content")
    assert "梨最好食" in content["content"]

    call = next(e for e in events if e["type"] == "tool_call")
    assert call["tool"] == "lzh_browser_open"
    assert call["tool_call_id"] == "call-1"
    assert call["kind"] == "tool"
    # 参数摘要取真实参数值（不编）
    assert call["summary"] == "http://127.0.0.1:5200"

    result = next(e for e in events if e["type"] == "tool_result")
    assert result["tool_call_id"] == "call-1"
    assert result["status"] == "done"
    assert "梨最好食" in result["result"]


def test_session_event_carries_session_id():
    events = dsh_bridge.map_dsh_ndjson(SAMPLE_NDJSON)
    session = next(e for e in events if e["type"] == "session")
    assert session["session_id"].startswith("session-")
    assert session["cwd"] == "G:/repo"


def test_code_tool_is_classified_as_code_kind():
    """内核没有「代码」事件类型：代码执行按工具名归类成 kind=code。"""
    line = json.dumps({
        "type": "tool_call",
        "callId": "call-9",
        "tool": "win_bash",
        "input": {"command": "cd G:/repo/backend && python -m pytest -q"},
    })
    call = dsh_bridge.map_dsh_ndjson(line)[0]
    assert call["kind"] == "code"
    assert call["summary"].startswith("cd G:/repo/backend")


@pytest.mark.parametrize("tool", ["win_bash", "bash", "run_code", "pwsh", "shell"])
def test_is_code_tool_known_names(tool):
    assert dsh_bridge.is_code_tool(tool) is True


def test_is_code_tool_false_for_domain_tools():
    assert dsh_bridge.is_code_tool("lzh_read_chapter") is False
    assert dsh_bridge.is_code_tool("") is False


def test_unknown_event_type_is_not_forced_into_known_kinds():
    """映射不到的类型不许硬塞：原样带类型名进 other（前端折叠成「其它」）。"""
    events = dsh_bridge.map_dsh_ndjson(json.dumps({"type": "some_future_event", "x": 1}))
    assert events == [
        {"type": "other", "dsh_type": "some_future_event", "event": {"type": "some_future_event", "x": 1}}
    ]


def test_unparsable_line_becomes_other_not_crash():
    events = dsh_bridge.map_dsh_ndjson("not-json{{")
    assert len(events) == 1
    assert events[0]["type"] == "other"
    assert events[0]["dsh_type"] == "unparsable"


def test_tool_result_error_status_maps_to_error():
    line = json.dumps({
        "type": "tool_result",
        "callId": "call-3",
        "status": "error",
        "result": "Error: 这一步没有通过检查，未执行",
    })
    result = dsh_bridge.map_dsh_ndjson(line)[0]
    assert result["type"] == "tool_result"
    assert result["status"] == "error"
    assert result["result"].startswith("Error:")


def test_tool_result_is_not_truncated_for_ui():
    """工具结果不许在事件映射层截断：完整结果必须到达前端（UI 自己折叠/滚动）。"""
    line = json.dumps({
        "type": "tool_result",
        "callId": "call-4",
        "status": "completed",
        "result": "x" * 5000,
    })
    result = dsh_bridge.map_dsh_ndjson(line)[0]
    assert len(result["result"]) == 5000
    assert result["result_chars"] == 5000


def test_cli_error_event_reason_is_internal_only():
    line = json.dumps({"type": "error", "message": 'session "session-x" does not exist; omit --session-id to start a new Session'})
    err = dsh_bridge.map_dsh_ndjson(line)[0]
    assert err["type"] == "error"
    assert err["status"] == "cli_error"
    assert "does not exist" in err["reason"]


def test_empty_thinking_or_text_emits_nothing():
    assert dsh_bridge.map_dsh_ndjson(json.dumps({"type": "thinking", "text": "   "})) == []
    assert dsh_bridge.map_dsh_ndjson(json.dumps({"type": "text", "text": ""})) == []


def test_session_store_roundtrip(tmp_path, monkeypatch):
    """会话 id 落盘：同一会话第二轮能取回内核 session id（续接的依据）。"""
    store = tmp_path / "dsh-sessions.json"
    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(store))
    assert dsh_bridge.load_dsh_session("chat-1") == ""
    assert dsh_bridge.remember_dsh_session("chat-1", "session-aaa") is True
    assert dsh_bridge.load_dsh_session("chat-1") == "session-aaa"
    # 覆盖同一会话：换成新的内核 session id
    assert dsh_bridge.remember_dsh_session("chat-1", "session-bbb") is True
    assert dsh_bridge.load_dsh_session("chat-1") == "session-bbb"
    # 空键/空值不写
    assert dsh_bridge.remember_dsh_session("", "session-ccc") is False
    assert dsh_bridge.remember_dsh_session("chat-2", "") is False


def test_stream_entry_is_async_generator():
    import inspect

    assert inspect.isasyncgenfunction(dsh_bridge.run_assistant_stream)


def test_one_line_preview_collapses_whitespace_and_truncates():
    assert dsh_bridge._one_line_preview("a\n\nb   c", 100) == "a b c"
    assert dsh_bridge._one_line_preview("y" * 300, 10).endswith("...")


# ============================================================
# T-342：流式入口的接线（不需要真模型/真 CLI）
# ============================================================
# 注：下面这些用例的 user 消息不能用「你好」——它会命中寒暄快轨
# （_is_minimal_context_request + _should_skip_tool_loop_for_chitchat），
# 根本不会进 DSH，测不到本文件要覆盖的 run_assistant_stream 链路。

@pytest.mark.asyncio
async def test_stream_entry_passes_stored_session_and_persists_new_one(tmp_path, monkeypatch):
    """同一会话第二轮必须带上一轮的内核 session id；session 事件的新 id 要落盘回写。"""
    from app.api.ai import _ai_chat_stream_core

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "dsh-sessions.json"))
    dsh_bridge.remember_dsh_session("chat-wire-1", "session-old")

    captured: dict = {}

    async def fake_stream(prompt, **kwargs):
        captured.update(kwargs)
        captured["prompt"] = prompt
        yield {"type": "session", "session_id": "session-new", "cwd": "G:/repo"}
        yield {"type": "thinking", "content": "先想一下。"}
        yield {
            "type": "tool_call",
            "tool": "win_bash",
            "tool_call_id": "call-1",
            "arguments": {"command": "echo hi"},
            "summary": "echo hi",
            "kind": "code",
        }
        yield {
            "type": "tool_result",
            "tool": "win_bash",
            "tool_call_id": "call-1",
            "status": "done",
            "result": "hi",
            "duration_ms": 5.0,
        }
        yield {"type": "content", "content": "答案。"}
        yield {
            "type": "done",
            "engine": "dsh",
            "session_id": "session-new",
            "elapsed_s": 1.0,
            "attempts": (),
        }

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)

    response = await _ai_chat_stream_core({
        "messages": [{"role": "user", "content": "帮我分析第一章的冲突设计是否合理"}],
        "session_id": "chat-wire-1",
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    # 1) 续接：这一轮 spawn 时带的是上一轮落盘的 session id
    assert captured.get("session_id") == "session-old"
    # 2) 事件原样透传（内核事件名不动，正文走既有 content 契约）
    for typ in ("thinking", "tool_call", "tool_result", "content", "done"):
        assert '"type": "' + typ + '"' in body, typ
    # 3) 代码执行归类透传（前端据此渲染「代码」卡）
    assert '"kind": "code"' in body
    assert '"tool": "win_bash"' in body
    # 4) 新 session id 回写落盘（下一轮继续用它）
    assert dsh_bridge.load_dsh_session("chat-wire-1") == "session-new"


@pytest.mark.asyncio
async def test_stream_entry_error_path_is_neutral(tmp_path, monkeypatch):
    """内核失败：只下发中性人话，不把异常名/地址漏到 content。"""
    from app.api.ai import _ai_chat_stream_core

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    async def fake_stream(prompt, **kwargs):
        yield {
            "type": "error",
            "status": "timeout",
            "reason": "超时 240.0s，已终止子进程（Traceback KeyError）",
            "capabilities": (),
        }
        yield {"type": "error", "status": "timeout", "reason": "第二次", "capabilities": ()}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)

    response = await _ai_chat_stream_core({
        "messages": [{"role": "user", "content": "帮我分析第一章的冲突设计是否合理"}],
        "session_id": "",
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    assert '"type": "error"' in body
    assert '"type": "done"' in body

    # 用户可见文案 = error 事件的 content 字段（界面只渲染它）：
    # 必须是中性人话，异常名 / 堆栈 / 地址一个字都不许出现。
    import json as _json

    visible: list[str] = []
    for line in body.splitlines():
        if not line.startswith("data: "):
            continue
        payload = _json.loads(line[6:])
        if payload.get("type") == "error":
            visible.append(str(payload.get("content") or ""))
        for key in ("content", "message"):
            if payload.get("type") != "error" and isinstance(payload.get(key), str):
                visible.append(payload[key])
    assert visible, "没有解析到任何用户可见文案"
    joined = " ".join(visible)
    # T-451：文案从「请稍后再试」升级成「哪一步不行 + 下一步做什么」——
    # 断言的是**可执行**（有下一步），不是某一句固定话术；中性红线照旧。
    assert "再试" in joined or "重试" in joined, joined
    assert "Traceback" not in joined
    assert "KeyError" not in joined
    assert "240" not in joined



@pytest.mark.asyncio
async def test_debug_events_channel_emits_raw_sse(tmp_path, monkeypatch):
    """排障通道：debug_events 打开时原始内核事件以 event: dsh_raw 逐条透传。"""
    from app.api.ai import _ai_chat_stream_core

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    async def fake_stream(prompt, **kwargs):
        assert kwargs.get("debug_events") is True
        yield {"type": "dsh_raw", "event": {"type": "thinking", "text": "原始一条"}}
        yield {"type": "thinking", "content": "归一化一条"}
        yield {"type": "done", "engine": "dsh", "session_id": "session-x", "elapsed_s": 1.0, "attempts": ()}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)

    response = await _ai_chat_stream_core({
        "messages": [{"role": "user", "content": "帮我分析第一章的冲突设计是否合理"}],
        "debug_events": True,
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    assert "event: dsh_raw" in body
    assert '"text": "原始一条"' in body
    assert '"type": "thinking"' in body

"""T-449：对话流改 WebSocket 并保留 SSE 自动回退 —— 后端侧的锁定测试。

本文件锁四件事（都是"改坏了会静默失效"的点）：

  ① 编码层：同一帧经 SSE 与 WS 两种编码后，**type 集合必须相等**（参数化）。
     这是「事件 shape 一致性」的机制证据：业务实现只有一份，编码只差一层。
  ② WS 传输层：帧按序到达、带事件名的帧不丢名字（__ws_event）、心跳不阻塞业务帧。
  ③ 断连取消：WS 客户端断开 ⇒ 生产者被关闭（finally 跑完）= 本轮取消，
     与 SSE 断连（StreamingResponse 被取消、生成器被 close）同一条路径。
  ④ 结构棘轮：生产者 _stream 里**不允许**再出现 SSE 字符串 yield，
     否则 WS 会拿到字符串帧（shape 悄悄分叉，本任务的整个前提就破了）。

不跑真模型：事件生产者在这几组用例里由脚本化帧替代，
真实端到端（真隧道）证据在 docs/T-449-对话流WebSocket.md 的三组数字里。
"""

from __future__ import annotations

import ast
import asyncio
import json
import pathlib
import time
from typing import List, Tuple

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.api.ai import _frame_from_sse_chunk, _frames_of, _sse_encode_frame, iter_chat_frames
from app.api.ai_ws import serve_chat_websocket, ws_encode_frame

AI_PY = pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "ai.py"

Frame = Tuple[str | None, dict]

#: 一轮对话真实会出现的事件（thinking/content/status/done 一个不少，外加带名的帧）
SCRIPT: List[Frame] = [
    ("assistant_trace", {"event_type": "REQUEST_RECEIVED", "summary": "请求已接收", "trace_id": "t1"}),
    (None, {"type": "session", "session_id": "chat-1"}),
    (None, {"type": "status", "status": "ready", "message": "已就绪"}),
    (None, {"type": "thinking", "content": "先看上下文"}),
    (None, {"type": "content", "content": "第一段"}),
    (None, {"type": "content", "content": "第二段"}),
    ("dsh_raw", {"raw": "ndjson-line"}),
    (None, {"type": "done", "elapsed_s": 1, "engine": "dsh"}),
]


def _agen(frames: List[Frame]):
    async def _gen(request=None):
        for frame in frames:
            yield frame
    return _gen


def _parse_sse_types(text: str) -> list[str]:
    """把 SSE 响应体里每个 data: 载荷的 type 收集出来（与前端解析口径一致）。"""
    types: list[str] = []
    current_event = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("event:"):
            current_event = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        data = json.loads(payload)
        if not isinstance(data, dict):
            continue
        # 与前端同一个口径：没有 type 的载荷由 event: 行补上类型名
        type_name = str(data.get("type") or current_event or "")
        current_event = ""
        if type_name:
            types.append(type_name)
    return types


class _AppFactory:
    """同一份脚本帧同时挂到 SSE 与 WS 两条路上（模拟生产代码的两个端点）。"""

    @staticmethod
    def build(frames: List[Frame], *, heartbeat_s: float = 60.0) -> FastAPI:
        app = FastAPI()

        @app.post("/sse")
        async def _sse():
            return StreamingResponse(_frames_of(frames, _sse_encode_frame), media_type="text/event-stream")

        @app.websocket("/ws")
        async def _ws(websocket: WebSocket):
            await serve_chat_websocket(websocket, _agen(frames), heartbeat_s=heartbeat_s)

        return app


# ---------------------------------------------------------------- ① 编码层


@pytest.mark.parametrize("frames", [SCRIPT, SCRIPT[:3], [SCRIPT[-1]]])
def test_ws_and_sse_type_sets_are_identical(frames: List[Frame]):
    """同一批帧 ⇒ SSE 与 WS 交付的 type 集合完全相等（参数化：完整轮/前缀/仅 done）。"""
    app = _AppFactory.build(frames)
    client = TestClient(app)

    sse_types = _parse_sse_types(client.post("/sse").text)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}))
        ws_types = []
        while len(ws_types) < len(frames):
            data = json.loads(ws.receive_text())
            if data.get("type") == "ping":
                continue
            # 带事件名的帧（assistant_trace / dsh_raw）payload 里本来就没有 type，
            # SSE 侧由 event: 行补齐、WS 侧由 __ws_event 补齐 —— 两者取同一口径。
            ws_types.append(str(data.get("type") or data.get("__ws_event")))

    assert ws_types == sse_types
    assert set(ws_types) == set(sse_types)


def test_named_frames_keep_their_name_in_ws_payload():
    """带 SSE 事件名的帧（assistant_trace/dsh_raw）在 WS 上靠 __ws_event 保住名字。"""
    text = ws_encode_frame(("assistant_trace", {"event_type": "X", "summary": "s"}))
    payload = json.loads(text)
    assert payload["__ws_event"] == "assistant_trace"
    assert payload["event_type"] == "X"

    unnamed = json.loads(ws_encode_frame((None, {"type": "content", "content": "a"})))
    assert "__ws_event" not in unnamed
    assert unnamed == {"type": "content", "content": "a"}


def test_sse_encode_is_byte_identical_to_legacy_frames():
    """SSE 编码逐字节等于改造前的字符串拼接（本机行为不变的机制保证）。"""
    payload = {"type": "content", "content": "中文片段"}
    assert _sse_encode_frame((None, payload)) == "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
    trace = {"event_type": "X"}
    assert (
        _sse_encode_frame(("assistant_trace", trace))
        == "event: assistant_trace\ndata: " + json.dumps(trace, ensure_ascii=False) + "\n\n"
    )


def test_provider_sse_chunk_is_turned_into_a_frame():
    """提供商直连流（已是 SSE 文本）必须被收成帧；解析不出的片段不许丢。"""
    assert _frame_from_sse_chunk('data: {"type": "content", "content": "x"}\n\n') == (
        None,
        {"type": "content", "content": "x"},
    )
    name, payload = _frame_from_sse_chunk('event: dsh_raw\ndata: {"a": 1}\n\n')
    assert name == "dsh_raw" and payload == {"a": 1}
    # [DONE] 与坏 JSON 都当作正文帧兜住（宁可多显示，不吞模型输出）
    assert _frame_from_sse_chunk("data: [DONE]\n\n")[1]["type"] == "content"
    assert _frame_from_sse_chunk("data: not-json\n\n")[1]["content"] == "not-json"


# ---------------------------------------------------------------- ② WS 传输层


def test_ws_heartbeat_pings_do_not_block_business_frames():
    """业务帧稀疏时，心跳按间隔插入，且不改变业务帧的顺序与内容。"""
    async def _slow(request=None):
        yield (None, {"type": "content", "content": "a"})
        await asyncio.sleep(0.35)
        yield (None, {"type": "done"})

    app = FastAPI()

    @app.websocket("/ws")
    async def _ws(websocket: WebSocket):
        await serve_chat_websocket(websocket, _slow, heartbeat_s=0.05)

    client = TestClient(app)
    seen: list[str] = []
    pings = 0
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"messages": []}))
        deadline = time.time() + 5
        while time.time() < deadline:
            data = json.loads(ws.receive_text())
            if data.get("type") == "ping":
                pings += 1
                continue
            seen.append(str(data.get("type")))
            if data.get("type") == "done":
                break

    assert seen == ["content", "done"]
    assert pings >= 1, "15s 心跳（此处 50ms）没有发出来"


# ---------------------------------------------------------------- ③ 断连取消


def test_client_disconnect_cancels_the_round():
    """WS 客户端关闭 ⇒ 生产者被关闭（finally 跑到）= 本轮取消，不是悄悄跑完。"""
    state = {"cancelled": False, "closed_at": None}

    async def _long(request=None):
        try:
            yield (None, {"type": "content", "content": "开头"})
            await asyncio.sleep(30)  # 模型还在生成
            yield (None, {"type": "done"})
        finally:
            state["cancelled"] = True
            state["closed_at"] = time.time()

    app = FastAPI()

    @app.websocket("/ws")
    async def _ws(websocket: WebSocket):
        await serve_chat_websocket(websocket, _long, heartbeat_s=60)

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"messages": []}))
        assert json.loads(ws.receive_text())["content"] == "开头"
    # 退出 with = 客户端 close

    deadline = time.time() + 5
    while time.time() < deadline and not state["cancelled"]:
        time.sleep(0.02)
    assert state["cancelled"], "客户端断开后本轮没有被取消"


def test_client_cancel_frame_cancels_the_round():
    """显式 cancel 帧与断开等价（前端「停止生成」用它）。"""
    state = {"cancelled": False}

    async def _long(request=None):
        try:
            yield (None, {"type": "content", "content": "开头"})
            await asyncio.sleep(30)
            yield (None, {"type": "done"})
        finally:
            state["cancelled"] = True

    app = FastAPI()

    @app.websocket("/ws")
    async def _ws(websocket: WebSocket):
        await serve_chat_websocket(websocket, _long, heartbeat_s=60)

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"messages": []}))
        assert json.loads(ws.receive_text())["content"] == "开头"
        ws.send_text(json.dumps({"type": "cancel"}))
        deadline = time.time() + 5
        while time.time() < deadline and not state["cancelled"]:
            time.sleep(0.02)
    assert state["cancelled"]


def test_bad_request_body_is_reported_then_closed():
    """请求体不是 JSON 对象 ⇒ error + done 两帧后关闭（不让客户端挂着等）。"""
    app = FastAPI()

    @app.websocket("/ws")
    async def _ws(websocket: WebSocket):
        await serve_chat_websocket(websocket, _agen(SCRIPT), heartbeat_s=60)

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_text("[]")
        first = json.loads(ws.receive_text())
        second = json.loads(ws.receive_text())
    assert first["type"] == "error" and "JSON" in first["content"]
    assert second["type"] == "done"


# ---------------------------------------------------------------- ④ 结构棘轮


def _stream_yields() -> list[tuple[int, str]]:
    src = AI_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    core = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "_ai_chat_stream_core"
    )
    inner = next(
        n for n in core.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "_stream"
    )
    off = []
    for node in ast.walk(inner):
        if not isinstance(node, (ast.Yield, ast.YieldFrom)):
            continue
        value = node.value
        if isinstance(value, ast.JoinedStr):
            off.append((node.lineno, "f-string"))
        elif isinstance(value, ast.Constant) and isinstance(value.value, str):
            off.append((node.lineno, "str literal"))
        elif isinstance(value, ast.BinOp):
            off.append((node.lineno, "binop"))
    return off


def test_producer_never_yields_sse_strings():
    """生产者里不许再出现 SSE 字符串 yield —— WS 拿到字符串帧就是 shape 分叉。"""
    assert _stream_yields() == []


def test_ws_endpoint_and_sse_endpoint_share_one_producer():
    """两个端点的接线锁：WS 端点必须消费 iter_chat_frames（同一个生产者）。"""
    src = AI_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}

    assert "ai_chat_ws" in funcs, "WS 端点不存在"
    ws_src = ast.get_source_segment(src, funcs["ai_chat_ws"]) or ""
    assert "serve_chat_websocket" in ws_src
    assert "iter_chat_frames" in ws_src
    sse_src = ast.get_source_segment(src, funcs["ai_chat_stream"]) or ""
    assert "_ai_chat_stream_core" in sse_src
    assert "iter_chat_frames" not in sse_src


def test_iter_chat_frames_is_the_stream_core():
    """iter_chat_frames 必须是 _ai_chat_stream_core(as_frames=True) 的薄包装（不是第二份实现）。"""
    src = AI_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "iter_chat_frames"
    )
    body_src = ast.get_source_segment(src, fn) or ""
    assert "_ai_chat_stream_core" in body_src
    assert "as_frames=True" in body_src
    assert callable(iter_chat_frames)


def test_ws_route_is_registered_on_ai_router():
    """路由注册锁：WS /api/ai/chat/ws（前端默认 ws 地址就是它）。"""
    from app.api import ai

    paths = {getattr(r, "path", "") for r in ai.router.routes}
    assert "/ai/chat/ws" in paths
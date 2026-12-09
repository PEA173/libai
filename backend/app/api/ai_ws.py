"""T-449：对话流 WebSocket 传输层（与 SSE 共用同一份业务实现）。

为什么需要它（T-445 实测证据）：
    同一份 /api/ai/chat/stream，本机首帧 16ms、心跳 15s 正常；
    经 Cloudflare 快速隧道只过首帧（0.89~2.66s），之后 50~70 秒零字节，
    quic 更差（11s → 502）。X-Accel-Buffering: no 与心跳都救不了 —— 缓冲在边缘。
    WS 文本帧走的是另一条升级通道，不会被 event-stream 的响应缓冲吃掉。

本模块的边界：**不碰对话逻辑**。它只做三件事 ——
    ① 收请求体（与 SSE 的 POST body 同构）、② 把事件生产者的帧编码成 WS 文本帧、
    ③ 心跳（15s 一帧 ping）/ 断连与取消。
业务实现由调用方注入（ai.py 的 iter_chat_frames），所以 SSE 与 WS 的事件 shape
天然一致：不存在两份解析、两份分支、两份补丁。

协议（客户端视角）：
    连上 → 发一帧 JSON 请求体（messages / sessionId / web_search / 模型参数…）
    ← 逐帧 {"type": "thinking"|"content"|"status"|..., ...}
    ← 空闲时每 15s 一帧 {"type": "ping"}（保活，不参与业务）
    发 {"type": "cancel"} ⇒ 显式取消本轮（on_cancel 回调真正终止服务端回合）
    直接 close ⇒ 仅断开订阅；带 turn_id 的可恢复回合会在服务端继续跑完并归档
"""

import asyncio
import json
import logging
import time

logger = logging.getLogger(__name__)

#: 空闲心跳间隔（保活用；WS 帧本来就即时，心跳只防中间层 idle 超时）
WS_PING_INTERVAL_S = 15.0


def ws_encode_frame(frame) -> str:
    """帧 → WS 文本。

    带 SSE 事件名的帧（assistant_trace / dsh_raw）把名字塞进 __ws_event，
    payload 本身一个字段都不动 —— 前端拿到的 shape 与 SSE 的 data: 载荷逐字段相同。
    """
    name, payload = frame
    if not isinstance(payload, dict):
        payload = {"type": "content", "content": payload}
    if name:
        return json.dumps({**payload, "__ws_event": name}, ensure_ascii=False)
    return json.dumps(payload, ensure_ascii=False)


async def _safe_send_text(websocket, text: str) -> bool:
    """发一帧；连接已断就返回 False（不抛给调用方，收尾还要继续做）。"""
    try:
        await websocket.send_text(text)
        return True
    except RuntimeError as _err:
        logger.debug("[AI WS] 发送失败（连接已断）: %s", _err)
        return False


async def _safe_send(websocket, payload: dict) -> bool:
    return await _safe_send_text(websocket, json.dumps(payload, ensure_ascii=False))


async def _safe_close(websocket) -> None:
    try:
        await websocket.close()
    except RuntimeError as _err:
        logger.debug("[AI WS] 关闭连接时已断开: %s", _err)


async def serve_chat_websocket(
    websocket,
    producer_factory,
    *,
    heartbeat_s: float = WS_PING_INTERVAL_S,
    on_cancel=None,
) -> None:
    """一条 WS 连接 = 一轮对话。

    producer_factory(request) 返回异步帧迭代器（(event_name, payload) 序列），
    与 SSE 端点是同一个生产者 —— 取消/清理路径也走同一处 finally。

    on_cancel(request)：显式取消回调（批次 D 的可恢复回合）。
    只有客户端发 {"type":"cancel"} 才调用；普通断连只注销订阅，不终止服务端回合。
    """
    from starlette.websockets import WebSocketDisconnect

    await websocket.accept()
    _t0 = time.monotonic()

    try:
        raw = await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        logger.info("[AI WS] 握手未收到请求体即断开，本轮未开始")
        return

    try:
        request = json.loads(raw or "{}")
        if not isinstance(request, dict):
            raise ValueError("请求体必须是 JSON 对象")
    except (ValueError, TypeError) as _err:
        await _safe_send(websocket, {"type": "error", "content": f"请求格式错误: {str(_err)[:120]}"})
        await _safe_send(websocket, {"type": "done"})
        await _safe_close(websocket)
        logger.info("[AI WS] 请求体解析失败，已回错误帧: %s", str(_err)[:120])
        return

    _stats = {"frames": 0, "business": 0, "first_business_ms": None}
    _send_lock = asyncio.Lock()

    async def _send(frame) -> None:
        text = ws_encode_frame(frame)
        async with _send_lock:
            await websocket.send_text(text)
        _stats["frames"] += 1

    producer = producer_factory(request)

    async def _pump() -> None:
        async for frame in producer:
            payload = frame[1] if isinstance(frame, tuple) and len(frame) > 1 else None
            ftype = str((payload or {}).get("type") or "") if isinstance(payload, dict) else ""
            if ftype:
                _stats["business"] += 1
                if _stats["first_business_ms"] is None:
                    _stats["first_business_ms"] = round((time.monotonic() - _t0) * 1000, 1)
            await _send(frame)

    async def _heartbeat() -> None:
        while True:
            await asyncio.sleep(heartbeat_s)
            await _send((None, {"type": "ping"}))

    async def _watch() -> str:
        """读客户端来帧：close = disconnect，{"type":"cancel"} = 主动取消。"""
        try:
            while True:
                msg = await websocket.receive_text()
                try:
                    data = json.loads(msg or "{}")
                except (ValueError, TypeError):
                    continue
                if isinstance(data, dict) and str(data.get("type") or "") == "cancel":
                    return "cancel"
        except WebSocketDisconnect:
            return "disconnect"
        except RuntimeError:
            return "disconnect"

    _pump_task = asyncio.create_task(_pump())
    _watch_task = asyncio.create_task(_watch())
    _hb_task = asyncio.create_task(_heartbeat())
    _reason = "finished"
    try:
        _finished, _ = await asyncio.wait(
            {_pump_task, _watch_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if _watch_task in _finished and not _watch_task.cancelled():
            _reason = _watch_task.result() or "disconnect"
    finally:
        for _t in (_pump_task, _watch_task, _hb_task):
            _t.cancel()
        await asyncio.gather(_pump_task, _watch_task, _hb_task, return_exceptions=True)
        _cancelled = _reason != "finished"
        if _cancelled:
            # 显式 cancel：先真正终止服务端回合（可恢复回合的生产者不在本连接里）。
            if _reason == "cancel" and on_cancel is not None:
                try:
                    on_cancel(request)
                except Exception as _cancel_err:
                    logger.warning("[AI WS] on_cancel 回调失败: %s", _cancel_err)
            # 关掉生产者：可恢复回合这里是「注销订阅」，普通回合与旧行为一致（取消本轮）。
            _aclose = getattr(producer, "aclose", None)
            if _aclose is not None:
                try:
                    await _aclose()
                except (RuntimeError, GeneratorExit) as _err:
                    logger.debug("[AI WS] producer aclose: %s", _err)
        logger.info(
            "[AI WS] 本轮结束 reason=%s 帧数=%d 业务帧=%d 首业务帧=%sms 用时=%sms%s",
            _reason, _stats["frames"], _stats["business"], _stats["first_business_ms"],
            round((time.monotonic() - _t0) * 1000, 1),
            " ⇒ 已取消本轮（客户端断开/主动取消）" if _cancelled else "",
        )
        await _safe_close(websocket)

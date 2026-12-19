"""本地流式语音识别接口（WebSocket + 状态查询）。

协议（前后端唯一契约）：
1. 客户端 `GET /api/asr/status` 探测能力；按钮**常驻**，`available=false` 时
   按 `reason/missing/can_repair` 明示缺什么并提供一键补齐，绝不静默消失。
2. 客户端连 `ws://127.0.0.1:<port>/api/asr/stream`。
   - 服务端先回 `{"type":"ready"}`；能力缺失回 `{"type":"error","message":...}` 后关闭。
   - 客户端推**二进制帧** = 16kHz / 单声道 / float32 小端 PCM。
   - 客户端说 `{"type":"stop"}` → 服务端补静音收尾并回 `{"type":"final","text":...}`。
   - 过程中服务端按增量回 `{"type":"partial","text":...}`（只在文本变化时推，防刷屏）。

为什么走 WebSocket 而不是 HTTP：边说边出字必须有双工——音频持续上行、文字持续下行，
一次 HTTP 请求做不到。

解码是 CPU 同步计算，一律丢线程池，不阻塞事件循环（否则整个后端 API 会被一次说话卡住）。
"""
from __future__ import annotations

import array
import json
import logging
import sys

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from app.services import asr_engine as asr

logger = logging.getLogger(__name__)

router = APIRouter(tags=["语音输入"])


@router.get("/asr/status")
async def asr_status() -> dict:
    """语音输入能力探测。available 只反映「依赖装了 + 模型齐」，不代表引擎已加载。"""
    detail = asr.status_detail()
    # 面板挂载即探测 status：顺手后台预热模型加载（1~3 秒），
    # 用户真正点击语音时通常已常驻就绪，不再串行等加载。
    if detail["available"]:
        asr.prewarm_async()
    return {
        "available": detail["available"],
        "engine_loaded": detail.get("engine_loaded", False),
        "engine_warming": detail.get("engine_warming", False),
        "sample_rate": asr.SAMPLE_RATE,
        "model": asr.MODEL_DIR_NAME,
        "reason": detail["reason"],
        "missing": detail["missing"],
        "can_repair": detail["can_repair"],
        "repair_engine_id": detail["repair_engine_id"],
        "decoder_int8_fallback": detail["decoder_int8_fallback"],
    }


@router.websocket("/asr/stream")
async def asr_stream(websocket: WebSocket) -> None:
    await websocket.accept()

    if not asr.is_available():
        await websocket.send_json({"type": "error", "message": "语音识别暂不可用"})
        await websocket.close()
        return

    try:
        stream = await run_in_threadpool(asr.create_stream)
    except Exception as exc:  # noqa: BLE001 - 模型加载失败要转成人话发回前端
        logger.error("[ASR] 创建识别流失败: %s", exc, exc_info=True)
        await websocket.send_json({"type": "error", "message": "语音引擎启动失败，请稍后再试"})
        await websocket.close()
        return

    await websocket.send_json({"type": "ready"})
    last_text = ""

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            chunk = message.get("bytes")
            if chunk:
                samples = array.array("f")
                samples.frombytes(chunk)
                if sys.byteorder != "little":
                    samples.byteswap()
                if samples:
                    text = await run_in_threadpool(asr.accept_and_decode, stream, samples.tolist())
                    if text and text != last_text:
                        last_text = text
                        await websocket.send_json({"type": "partial", "text": text})
                continue

            raw = message.get("text")
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                logger.debug("[ASR] 收到非法控制帧，已忽略")
                continue

            if payload.get("type") == "stop":
                final_text = await run_in_threadpool(asr.flush, stream)
                await websocket.send_json({"type": "final", "text": final_text or last_text})
                break
    except WebSocketDisconnect:
        logger.debug("[ASR] 客户端提前断开")
    except Exception as exc:  # noqa: BLE001 - 已建立的流中途出错要如实告知
        logger.error("[ASR] 识别过程中断: %s", exc, exc_info=True)
        try:
            await websocket.send_json({"type": "error", "message": "语音识别中断，请重试"})
        except Exception:  # noqa: BLE001 - 连接已断时提示发不出去，属正常竞态
            logger.debug("[ASR] 错误提示发送失败（连接已断）")
    finally:
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001 - 重复关闭/已关闭都无需处理
            logger.debug("[ASR] 关闭连接时已是关闭状态")

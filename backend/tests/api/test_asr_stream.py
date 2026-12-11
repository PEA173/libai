"""语音输入接口测试：能力探测 + WebSocket 流式协议。

只挂 asr 路由（不加载完整 app，避免建库与预热拖慢用例）。

这里**不断言识别精度**：输出取决于音频内容与模型本身，精度靠人工实测（模型自带
test_wavs 已验证中英混说）。用例只锁定两件会退化的事：
  1. 能力契约（available / sample_rate / model），前端据此决定是否渲染按钮；
  2. WS 协议流转（ready → partial → final；模型缺失 → error 后关闭）。
"""
import array
import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.asr import router as asr_router
from app.services import asr_engine

_test_app = FastAPI()
_test_app.include_router(asr_router, prefix="/api")
client = TestClient(_test_app)


def _pcm_tone(seconds: float = 0.5, freq: float = 440.0) -> bytes:
    """一段低幅正弦，只为把协议跑通（不追求可识别内容）。"""
    n = int(16000 * seconds)
    buf = array.array("f")
    for i in range(n):
        buf.append(0.01 * math.sin(2 * math.pi * freq * i / 16000))
    return buf.tobytes()


def test_status_contract():
    r = client.get("/api/asr/status")
    assert r.status_code == 200
    data = r.json()
    assert set(data) >= {"available", "sample_rate", "model"}
    assert data["sample_rate"] == 16000
    assert isinstance(data["available"], bool)


def test_status_unavailable_when_model_missing(tmp_path, monkeypatch):
    """模型不在就如实报不可用 —— 前端据此整块不渲染，不能出现死按钮。"""
    monkeypatch.setenv("LIZUI_ASR_DIR", str(tmp_path))
    monkeypatch.setattr(asr_engine, "MODEL_DIR_NAME", "definitely-not-installed")
    assert asr_engine.is_available() is False
    assert client.get("/api/asr/status").json()["available"] is False


def test_stream_reports_unavailable_then_stops(tmp_path, monkeypatch):
    monkeypatch.setenv("LIZUI_ASR_DIR", str(tmp_path))
    monkeypatch.setattr(asr_engine, "MODEL_DIR_NAME", "definitely-not-installed")
    with client.websocket_connect("/api/asr/stream") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert "语音识别暂不可用" in msg["message"]


@pytest.mark.skipif(not asr_engine.is_available(), reason="本机未安装语音模型")
def test_stream_ready_partial_final():
    """完整协议：连上先 ready，音频上行，stop 后必须给出 final（即使为空串）。"""
    with client.websocket_connect("/api/asr/stream") as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_bytes(_pcm_tone(0.5))
        ws.send_json({"type": "stop"})

        saw_final = False
        for _ in range(20):
            msg = ws.receive_json()
            assert msg["type"] in {"partial", "final"}
            if msg["type"] == "partial":
                assert isinstance(msg["text"], str)
            if msg["type"] == "final":
                assert isinstance(msg["text"], str)
                saw_final = True
                break
        assert saw_final, "stop 之后必须收到 final"

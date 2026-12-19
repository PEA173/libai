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


def _write_model(base, decoder_name):
    model = base / asr_engine.MODEL_DIR_NAME
    model.mkdir(parents=True)
    for name in (
        "encoder-epoch-99-avg-1.int8.onnx",
        decoder_name,
        "joiner-epoch-99-avg-1.int8.onnx",
        "tokens.txt",
    ):
        (model / name).write_bytes(b"x" * 16)
    return model


def test_status_detail_missing_decoder_is_repairable(tmp_path, monkeypatch):
    """残缺模型（漏 decoder）必须明示缺什么+可补齐，不许只给 available=false。"""
    model = _write_model(tmp_path, "decoder-epoch-99-avg-1.onnx")
    (model / "decoder-epoch-99-avg-1.onnx").unlink()
    monkeypatch.setenv("LIZUI_ASR_DIR", str(tmp_path))
    monkeypatch.setattr(asr_engine, "_dependency_ok", lambda: True)
    # 候选目录里其它位置可能有真模型；钉死候选只剩 tmp
    monkeypatch.setattr(asr_engine, "model_dir_candidates", lambda: [model])
    detail = asr_engine.status_detail()
    assert detail["available"] is False
    assert detail["reason"] == "model_missing"
    assert detail["missing"] == ["decoder-epoch-99-avg-1.onnx"]
    assert detail["can_repair"] is True
    body = client.get("/api/asr/status").json()
    assert body["missing"] == ["decoder-epoch-99-avg-1.onnx"]
    assert body["can_repair"] is True


def test_int8_decoder_fallback_available_and_flagged(tmp_path, monkeypatch):
    """只有 int8 decoder 时兜底可用（2026-12-19 本机实况），且明示兜底。"""
    model = _write_model(tmp_path, "decoder-epoch-99-avg-1.int8.onnx")
    monkeypatch.setattr(asr_engine, "_dependency_ok", lambda: True)
    monkeypatch.setattr(asr_engine, "model_dir_candidates", lambda: [model])
    detail = asr_engine.status_detail()
    assert detail["available"] is True
    assert detail["decoder_int8_fallback"] is True
    assert asr_engine.resolve_model_files()["decoder"].name.endswith(".int8.onnx")


def test_complete_dir_not_shadowed_by_broken_bundled(tmp_path, monkeypatch):
    """残缺随包目录在前、补齐完整目录在后时，必须选完整的。"""
    broken = _write_model(tmp_path / "bundled", "decoder-epoch-99-avg-1.onnx")
    (broken / "decoder-epoch-99-avg-1.onnx").unlink()
    complete = _write_model(tmp_path / "downloaded", "decoder-epoch-99-avg-1.onnx")
    monkeypatch.setattr(asr_engine, "model_dir_candidates", lambda: [broken, complete])
    assert asr_engine.model_dir() == complete


def test_prewarm_loads_in_background_and_status_flags(monkeypatch):
    """status 探测触发后台预热：点击前模型常驻，打开不用串行等加载。"""
    import time as _time

    monkeypatch.setattr(asr_engine, "is_available", lambda: True)
    monkeypatch.setattr(asr_engine, "_recognizer", None)
    monkeypatch.setattr(asr_engine, "_warming", False)
    monkeypatch.setattr(asr_engine, "_prewarm_failed", False)
    monkeypatch.setattr(asr_engine, "_load_error", "")

    def fake_load():
        asr_engine._recognizer = object()
        return asr_engine._recognizer

    monkeypatch.setattr(asr_engine, "get_recognizer", fake_load)
    assert asr_engine.prewarm_async() is True
    for _ in range(50):
        if asr_engine._recognizer is not None and not asr_engine._warming:
            break
        _time.sleep(0.02)
    assert asr_engine._recognizer is not None
    assert asr_engine.prewarm_async() is False  # 已加载不重复预热
    detail = asr_engine.status_detail()
    assert detail["engine_loaded"] is True


def test_prewarm_failure_does_not_pin_load_error(monkeypatch):
    """预热失败不钉死失败缓存：点击路径仍可重试；同进程不反复预热。"""
    import time as _time

    monkeypatch.setattr(asr_engine, "is_available", lambda: True)
    monkeypatch.setattr(asr_engine, "_recognizer", None)
    monkeypatch.setattr(asr_engine, "_warming", False)
    monkeypatch.setattr(asr_engine, "_prewarm_failed", False)
    monkeypatch.setattr(asr_engine, "_load_error", "")

    def fake_fail():
        asr_engine._load_error = "语音引擎加载失败：x"
        raise RuntimeError(asr_engine._load_error)

    monkeypatch.setattr(asr_engine, "get_recognizer", fake_fail)
    assert asr_engine.prewarm_async() is True
    for _ in range(50):
        if asr_engine._prewarm_failed and not asr_engine._warming:
            break
        _time.sleep(0.02)
    assert asr_engine._prewarm_failed is True
    assert asr_engine._load_error == ""
    assert asr_engine.prewarm_async() is False

"""
T-026 回归测试：GPU 层卸载估算 + 真实 tok/s 实测 + 引擎遥测字段

覆盖：
- estimate_gpu_layers 纯函数四态（无 GPU / 显存充足 / 显存不足 / 模型信息缺失）
- GGUF 头解析（block_count / file_type），解析失败不炸
- LlamaServerRuntime 的 -ngl 决策：显式配置优先、999 旧哨兵走估算、信息缺失回退
- 启动命令行里真的带上了估算后的 --gpu-layers
- POST /api/ollama/benchmark：引擎未运行 → 明确错误且**不启动引擎**
- benchmark 的 usage.completion_tokens / 无 usage 时粗估 / 超时取消
- /api/ollama/engines 新字段的取值逻辑（gpu_layers / flash_attn / last_benchmark）
"""
import asyncio
import io
import json
import struct

import pytest

from app.api import ollama as ollama_api
from app.core import runtime_manager as rm
from app.core import vram_detector as vd


def _run(coro):
    return asyncio.run(coro)


def _s(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _gguf_bytes(block_count: int = 28, file_type: int = 15) -> bytes:
    """合成 GGUF v3 头：architecture + file_type + 一个 tokenizer 字符串数组 + block_count。"""
    buf = b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 1) + struct.pack("<Q", 4)
    buf += _s("general.architecture") + struct.pack("<I", 8) + _s("qwen2")
    buf += _s("general.file_type") + struct.pack("<I", 4) + struct.pack("<I", file_type)
    buf += _s("tokenizer.ggml.tokens") + struct.pack("<I", 9)
    buf += struct.pack("<I", 8) + struct.pack("<Q", 3) + _s("a") + _s("bb") + _s("ccc")
    buf += _s("qwen2.block_count") + struct.pack("<I", 4) + struct.pack("<I", block_count)
    return buf


GB = vd.GB


# ---------- T-026-01 估算：无 GPU → 0 层（纯 CPU 也能跑）----------
def test_estimate_no_gpu_is_zero_layers():
    out = vd.estimate_gpu_layers(0.0, int(4.4 * GB), 28)
    assert out["offloaded"] == 0
    assert out["total"] == 28
    assert out["estimated"] is True
    assert out["source"] == "no_gpu"


# ---------- T-026-02 估算：显存充足 → 全层 ----------
def test_estimate_ample_vram_offloads_all():
    out = vd.estimate_gpu_layers(24.0, int(1.0 * GB), 28)
    assert out["offloaded"] == out["total"] == 28
    assert out["estimated"] is True


# ---------- T-026-03 估算：显存不足 → 部分层 ----------
def test_estimate_tight_vram_offloads_partial():
    out = vd.estimate_gpu_layers(1.5, int(4.4 * GB), 28)
    assert 0 < out["offloaded"] < 28
    # 单层 ≈ 4.4GB × 0.9 / 28 = 0.141GB；预留与真源对齐 = KV(4K)+固定开销 = 1.25GB
    # 预算 = 1.5 - 1.25 = 0.25GB → 1 层
    assert out["per_layer_gb"] == pytest.approx(0.141, abs=0.002)
    assert out["budget_gb"] == pytest.approx(0.25, abs=0.01)
    assert out["offloaded"] == 1


# ---------- T-026-04 估算：模型信息缺失 → 回退 999 且 estimated=True ----------
def test_estimate_missing_model_meta_falls_back():
    out = vd.estimate_gpu_layers(4.3, 0, 0)
    assert out["offloaded"] == vd.GPU_LAYERS_FALLBACK == 999
    assert out["estimated"] is True
    assert out["source"] == "fallback"


# ---------- T-026-04b 模型文件在但 GGUF 头读不到 → 按大小粗估层数（不甩 999）----------
def test_guess_block_count_from_size():
    assert vd.guess_block_count_from_size(0) == 0
    assert vd.guess_block_count_from_size(int(4.4 * GB)) == 28   # 7B Q4_K_M
    assert vd.guess_block_count_from_size(int(1.0 * GB)) == 6    # 小模型估值偏小，clamp 后仍全层


def test_runtime_header_unreadable_uses_size_heuristic(monkeypatch, caplog):
    monkeypatch.setattr(rm, "_available_vram_gb", lambda: 4.2)
    monkeypatch.setattr(rm, "_gguf_meta", lambda p: {"file_size_bytes": int(4.4 * GB)})
    rt = _runtime({"gpuLayers": "auto"})
    with caplog.at_level("WARNING"):
        info = rt.resolved_gpu_layers()
    assert info["source"] == "estimate"
    assert info["estimated"] is True
    assert info["total"] == 28
    assert info["offloaded"] < info["total"]
    assert any("粗估" in r.message for r in caplog.records)


# ---------- T-026-05 GGUF 头解析 ----------
def test_parse_gguf_header_reads_block_count_and_file_type():
    meta = vd.parse_gguf_header(io.BytesIO(_gguf_bytes(block_count=33, file_type=15)))
    assert meta["architecture"] == "qwen2"
    assert meta["block_count"] == 33
    assert meta["file_type"] == 15
    assert meta["bits_per_weight"] == 4.8


def test_parse_gguf_header_rejects_non_gguf():
    with pytest.raises(ValueError):
        vd.parse_gguf_header(io.BytesIO(b"NOPE" + b"\x00" * 32))


def test_read_gguf_layer_meta_missing_file_is_empty():
    assert vd.read_gguf_layer_meta("") == {}
    assert vd.read_gguf_layer_meta("C:/definitely/not/here.gguf") == {}


# ---------- T-026-06 显式值 vs 旧哨兵 ----------
def test_explicit_gpu_layers_resolution():
    assert rm._explicit_gpu_layers(0) == 0
    assert rm._explicit_gpu_layers(12) == 12
    assert rm._explicit_gpu_layers("8") == 8
    assert rm._explicit_gpu_layers("auto") is None
    assert rm._explicit_gpu_layers(None) is None
    # 旧哨兵 999 视为未指定，绝不能原样下发全层卸载
    assert rm._explicit_gpu_layers(999) is None


def _runtime(startup_args: dict) -> rm.LlamaServerRuntime:
    cfg = {
        "provider": "llama_server",
        "baseUrl": "http://127.0.0.1:8080",
        "host": "127.0.0.1",
        "port": 8080,
        "binaryPath": "backend/bin/llama-server.exe",
        "modelsDir": "backend/data/models",
        "startupArgs": startup_args,
    }
    return rm.LlamaServerRuntime(config=cfg)


# ---------- T-026-07 显式配置优先，estimated=False ----------
def test_runtime_explicit_layers_not_estimated(monkeypatch):
    monkeypatch.setattr(rm, "_available_vram_gb", lambda: 4.3)
    monkeypatch.setattr(rm, "_gguf_meta", lambda p: {"block_count": 28, "file_size_bytes": int(4.4 * GB)})
    rt = _runtime({"gpuLayers": 8})
    info = rt.resolved_gpu_layers()
    assert info["offloaded"] == 8
    assert info["estimated"] is False
    assert info["source"] == "config"


# ---------- T-026-08 999 旧哨兵 → 按显存估算 ----------
def test_runtime_sentinel_999_estimates_instead(monkeypatch):
    monkeypatch.setattr(rm, "_available_vram_gb", lambda: 4.3)
    monkeypatch.setattr(rm, "_gguf_meta", lambda p: {"block_count": 28, "file_size_bytes": int(4.4 * GB)})
    rt = _runtime({"gpuLayers": 999})
    info = rt.resolved_gpu_layers()
    assert info["estimated"] is True
    assert info["total"] == 28
    assert info["offloaded"] == 21  # (4.3 - 1.25 真源预留) / 0.141 = 21
    assert info["offloaded"] < info["total"]


# ---------- T-026-09 模型信息缺失 → 回退 + 告警 ----------
def test_runtime_missing_meta_falls_back(monkeypatch, caplog):
    monkeypatch.setattr(rm, "_available_vram_gb", lambda: 4.3)
    monkeypatch.setattr(rm, "_gguf_meta", lambda p: {})
    rt = _runtime({"gpuLayers": "auto"})
    with caplog.at_level("WARNING"):
        info = rt.resolved_gpu_layers()
    assert info["offloaded"] == 999
    assert info["estimated"] is True
    assert any("回退" in r.message for r in caplog.records)


# ---------- T-026-10 启动命令真的带上了估算值 ----------
def test_start_passes_estimated_gpu_layers(monkeypatch):
    monkeypatch.setattr(rm, "_available_vram_gb", lambda: 4.3)
    monkeypatch.setattr(rm, "_gguf_meta", lambda p: {"block_count": 28, "file_size_bytes": int(4.4 * GB)})
    monkeypatch.setattr(rm, "_is_port_open", lambda h, p: False)

    captured = {}

    class _FakeProc:
        pid = 4242

        def poll(self):
            return None

    def _fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return _FakeProc()

    monkeypatch.setattr(rm.subprocess, "Popen", _fake_popen)
    rt = _runtime({"gpuLayers": "auto", "ctxSize": 4096, "flashAttn": "auto"})
    monkeypatch.setattr(rt, "_resolve_model_path", lambda: "C:/fake/model.gguf")

    async def _ready(timeout=120.0):
        return True

    monkeypatch.setattr(rt, "_wait_until_ready", _ready)
    assert _run(rt.start()) is True

    cmd = captured["cmd"]
    assert "--gpu-layers" in cmd
    layers = int(cmd[cmd.index("--gpu-layers") + 1])
    assert layers == 21  # 估算值（真源预留口径），不再是硬编码 999
    assert rt.gpu_layers["total"] == 28
    assert rt.gpu_layers["estimated"] is True


# ---------- T-026-11 引擎遥测字段取值逻辑 ----------
def test_engine_telemetry_fields():
    monkeypatch_ok = ollama_api._engine_flash_attn("llama_server", {"startupArgs": {"flashAttn": False}})
    assert monkeypatch_ok == "off"
    assert ollama_api._engine_flash_attn("ollama", {}) in ("on", "off", "unsupported")
    assert ollama_api._engine_gpu_layers("ollama", 4.3) is None
    layers = ollama_api._engine_gpu_layers("llama_server", 4.3)
    assert layers is not None
    assert set(layers) == {"offloaded", "total", "estimated"}
    assert isinstance(layers["offloaded"], int) and isinstance(layers["estimated"], bool)


# ---------- T-026-12 benchmark：引擎未运行 → 明确错误且绝不启动 ----------
def test_benchmark_refuses_to_start_engine(monkeypatch):
    started = {"llama": 0, "ollama": 0}

    async def _no_start(self):
        started["llama"] += 1
        raise AssertionError("benchmark 不允许为了测速启动 llama-server")

    async def _no_start_service(self):
        started["ollama"] += 1
        raise AssertionError("benchmark 不允许为了测速启动 ollama")

    monkeypatch.setattr(rm.LlamaServerRuntime, "start", _no_start)
    monkeypatch.setattr(rm.RuntimeManager, "start_runtime", _no_start)
    from app.core import ollama_manager

    monkeypatch.setattr(ollama_manager.EmbeddedOllamaManager, "start_service", _no_start_service)

    async def _not_running(engine):
        return False, "http://127.0.0.1:1", ""

    monkeypatch.setattr(ollama_api, "_benchmark_probe_engine", _not_running)
    out = _run(ollama_api.benchmark_engine(ollama_api.BenchmarkRequest(engine="llama_server")))
    assert out["success"] is False
    assert "未在运行" in out["message"]
    assert out["data"] is None
    assert started == {"llama": 0, "ollama": 0}


# ---------- T-026-13 benchmark：真实 usage 路径 ----------
class _FakeResponse:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)[:200]

    def json(self):
        return self._payload


def _patch_client(monkeypatch, response=None, delay=0.0):
    calls = {}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None, **kwargs):
            calls["url"] = url
            calls["json"] = json
            if delay:
                await asyncio.sleep(delay)
            return response

    monkeypatch.setattr(ollama_api.httpx, "AsyncClient", _FakeClient)
    return calls


def test_benchmark_reports_usage_tokens(monkeypatch):
    async def _running(engine):
        return True, "http://127.0.0.1:11434", "qwen2.5:1.5b"

    monkeypatch.setattr(ollama_api, "_benchmark_probe_engine", _running)
    payload = {
        "choices": [{"message": {"content": "我是一个语言模型。"}}],
        "usage": {"completion_tokens": 24},
    }
    calls = _patch_client(monkeypatch, _FakeResponse(payload), delay=0.02)
    ollama_api._last_benchmarks.clear()

    out = _run(ollama_api.benchmark_engine(ollama_api.BenchmarkRequest(engine="ollama")))
    assert out["success"] is True
    data = out["data"]
    assert data["engine"] == "ollama"
    assert data["model"] == "qwen2.5:1.5b"
    assert data["tokens"] == 24
    assert data["tokens_estimated"] is False
    assert data["seconds"] > 0
    # seconds 已按 3 位小数落库，吞吐与它只差舍入误差
    assert data["tokens_per_second"] == pytest.approx(24 / data["seconds"], rel=0.05)
    assert calls["url"].endswith("/v1/chat/completions")
    assert calls["json"]["stream"] is False
    assert ollama_api._last_benchmarks["ollama"]["model"] == "qwen2.5:1.5b"


def test_benchmark_estimates_tokens_without_usage(monkeypatch):
    async def _running(engine):
        return True, "http://127.0.0.1:8080", "llama-server-model"

    monkeypatch.setattr(ollama_api, "_benchmark_probe_engine", _running)
    payload = {"choices": [{"message": {"content": "hello world 你好"}}]}
    _patch_client(monkeypatch, _FakeResponse(payload))

    out = _run(ollama_api.benchmark_engine(ollama_api.BenchmarkRequest(engine="llama_server")))
    assert out["success"] is True
    assert out["data"]["tokens_estimated"] is True
    assert out["data"]["tokens"] == 4  # 2 个拉丁词 + 2 个 CJK 字


def test_benchmark_timeout_is_cancelled(monkeypatch):
    async def _running(engine):
        return True, "http://127.0.0.1:11434", "qwen2.5:7b"

    monkeypatch.setattr(ollama_api, "_benchmark_probe_engine", _running)
    monkeypatch.setattr(ollama_api, "BENCHMARK_TIMEOUT_S", 0.05)
    _patch_client(monkeypatch, _FakeResponse({"choices": []}), delay=5.0)

    out = _run(ollama_api.benchmark_engine(ollama_api.BenchmarkRequest(engine="ollama")))
    assert out["success"] is False
    assert "超时" in out["message"]


def test_benchmark_rejects_unknown_engine():
    out = _run(ollama_api.benchmark_engine(ollama_api.BenchmarkRequest(engine="nope")))
    assert out["success"] is False
    assert "未知引擎" in out["message"]


# ---------- T-026-14 路由就位 ----------
def test_benchmark_and_engines_routes_registered():
    paths = {getattr(r, "path", "") for r in ollama_api.router.routes}
    assert "/ollama/benchmark" in paths
    assert "/ollama/engines" in paths

"""T-188「内置本地推理引擎补 GPU 支持」验收（离线：不启动真进程、不联网、不动 bin/**）。

钉死五件事：
1. 加速结论来自探测，不来自配置口号：GTX 1060 有卡但缺 CUDA 运行时，就只能 Vulkan 或 CPU，
   并且 reason 必须点名「缺哪个库 / 什么显卡 / 什么驱动」——写成硬编码字符串立刻红；
2. 无 GPU ⇒ CPU，理由说人话（不是「不支持」四个字）；
3. 库缺失 / 探测抛异常 ⇒ 不崩，回退 CPU，并把缺的库写进 reason；
4. verified_by 只有「引擎真的起来 + 真跑过一次推理」之后才是 runtime，纯探测永远是 probe；
5. GPU 后端起来就死 ⇒ 自动回退 CPU 并只重试一次，引擎仍然可用（状态写明回退原因）。
另有反造假棘轮：四个文件里出现「speedup / 加速 N 倍 / Nx faster」即红。
"""

import asyncio
import re
from pathlib import Path

import pytest

import app.api.ollama as ollama_api
import app.core.ollama_manager as om

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# 真实机器事实的固定副本（GTX 1060 / 582.53 / SM6.1 / 6GB），测试不碰真实 nvidia-smi
GTX1060 = {
    "gpu_name": "NVIDIA GeForce GTX 1060",
    "driver_version": "582.53",
    "vram_total_gb": 6.0,
    "vram_free_gb": 5.6,
    "compute_cap": (6, 1),
    "vulkan_loader": True,
    "error": "",
}
NO_GPU = {
    "gpu_name": "",
    "driver_version": "",
    "vram_total_gb": 0.0,
    "vram_free_gb": 0.0,
    "compute_cap": None,
    "vulkan_loader": False,
    "error": "",
}


def _libs(cuda=False, vulkan=False, runtime=(), major=None, lib_dir="C:/fake/bin"):
    return {
        "lib_dir": lib_dir,
        "libraries": {om.ACCEL_LIB_CUDA: cuda, om.ACCEL_LIB_VULKAN: vulkan},
        "cuda_runtime": list(runtime),
        "cuda_major": major,
    }


def _decide(hardware, libraries):
    return om.decide_accel(om.build_accel_probe("ollama", hardware=hardware, libraries=libraries))


def _stub_probe(monkeypatch, hardware, libraries):
    monkeypatch.setattr(om, "probe_hardware", lambda use_cache=True: dict(hardware))
    monkeypatch.setattr(om, "probe_engine_libraries", lambda engine, binary_path="": dict(libraries))
    om.reset_accel_state()


# ============================================================================
# a. GTX 1060 + 无 CUDA 运行时 ⇒ vulkan 或 cpu，reason 说人话
# ============================================================================

def test_a_gtx1060_without_cuda_runtime_prefers_vulkan_with_reason():
    plan = _decide(GTX1060, _libs(cuda=False, vulkan=True))
    assert plan["kind"] == om.ACCEL_VULKAN
    assert plan["verified_by"] == om.ACCEL_VERIFIED_PROBE
    # 理由必须带真事实：显卡型号 / 缺的 CUDA 库；硬编码成一句「已加速」会立刻红
    assert "GTX 1060" in plan["reason"]
    assert om.ACCEL_LIB_CUDA in plan["reason"]
    assert "582.53" in plan["reason"]


def test_a2_gtx1060_without_any_gpu_backend_falls_back_to_cpu_naming_missing_libs():
    plan = _decide(GTX1060, _libs(cuda=False, vulkan=False))
    assert plan["kind"] == om.ACCEL_CPU
    assert plan["gpu_layers"] == 0
    assert "GTX 1060" in plan["reason"]
    assert om.ACCEL_LIB_CUDA in plan["reason"]
    assert om.ACCEL_LIB_VULKAN in plan["reason"]


def test_a3_pascal_cannot_use_cuda13_runtime_and_says_why():
    # CUDA 13 不再支持 Pascal（SM6.x）：有库也不能用，理由要写清架构门槛
    plan = _decide(GTX1060, _libs(cuda=True, runtime=["cudart64_13.dll"], major=13))
    assert plan["kind"] != om.ACCEL_CUDA
    assert "SM6.1" in plan["reason"]
    assert "SM7.5" in plan["reason"]


def test_a4_pascal_with_cuda12_runtime_is_really_cuda():
    plan = _decide(
        GTX1060,
        _libs(cuda=True, runtime=["cudart64_12.dll", "cublas64_12.dll"], major=12),
    )
    assert plan["kind"] == om.ACCEL_CUDA
    assert plan["gpu_layers"] == om.ACCEL_GPU_LAYERS_DISPATCHED  # 层数由引擎分派，不编 0
    assert "CUDA 12" in plan["reason"]


def test_a5_old_driver_blocks_cuda():
    old = dict(GTX1060, driver_version="470.14")
    plan = _decide(old, _libs(cuda=True, runtime=["cudart64_12.dll"], major=12))
    assert plan["kind"] != om.ACCEL_CUDA
    assert "470.14" in plan["reason"]


# ============================================================================
# b. 无 GPU ⇒ cpu + 明确理由
# ============================================================================

def test_b_no_gpu_means_cpu_with_plain_reason():
    plan = _decide(NO_GPU, _libs(cuda=True, vulkan=True, runtime=["cudart64_12.dll"], major=12))
    assert plan["kind"] == om.ACCEL_CPU
    assert plan["gpu_layers"] == 0
    assert "没有可用的 NVIDIA 显卡" in plan["reason"]
    assert plan["verified_by"] == om.ACCEL_VERIFIED_PROBE


# ============================================================================
# c. 库缺失（桩）⇒ 不崩、回退 cpu、状态里写明缺哪个库
# ============================================================================

def test_c_missing_library_stub_does_not_crash_and_names_it(monkeypatch):
    _stub_probe(monkeypatch, GTX1060, _libs(cuda=False, vulkan=False))
    plan = om.accel_state("ollama")
    assert plan["kind"] == om.ACCEL_CPU
    assert om.ACCEL_LIB_CUDA in plan["reason"]
    assert om.ACCEL_LIB_VULKAN in plan["reason"]


def test_c2_api_accel_survives_probe_exception(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(om, "accel_state", boom)
    plan = ollama_api._engine_accel("ollama", "", None, True)
    assert set(plan.keys()) == {"kind", "gpu_layers", "reason", "verified_by"}
    assert plan["kind"] == om.ACCEL_CPU
    assert "探测失败" in plan["reason"]


# ============================================================================
# d. verified_by：仅探测=probe；引擎起来并真跑一次后=runtime
# ============================================================================

def test_d_verified_by_is_probe_until_a_real_inference_ran(monkeypatch):
    _stub_probe(
        monkeypatch,
        GTX1060,
        _libs(cuda=True, runtime=["cudart64_12.dll", "cublas64_12.dll"], major=12),
    )
    assert om.accel_state("ollama")["verified_by"] == om.ACCEL_VERIFIED_PROBE
    # 引擎没在跑 → 即使以后有证据，本次快照也只能是 probe
    assert ollama_api._engine_accel("ollama", "", None, False)["verified_by"] == om.ACCEL_VERIFIED_PROBE

    verified = om.record_inference_verified("ollama", "测速 12.34 tok/s（qwen2.5:7b）")
    assert verified["verified_by"] == om.ACCEL_VERIFIED_RUNTIME
    assert "运行时实测已确认" in verified["reason"]
    assert "12.34" in verified["reason"]
    om.reset_accel_state()


def test_d2_runtime_evidence_does_not_upgrade_a_different_backend(monkeypatch):
    _stub_probe(monkeypatch, GTX1060, _libs(cuda=True, runtime=["cudart64_12.dll"], major=12))
    om.record_inference_verified("ollama", "在 CUDA 上跑过")
    assert om.accel_state("ollama")["verified_by"] == om.ACCEL_VERIFIED_RUNTIME
    # 回退 CPU 后，之前的 CUDA 证据不能继续冒充「已验证」
    om.record_gpu_init_failed("ollama", "cuda 后端退出")
    state = om.accel_state("ollama")
    assert state["kind"] == om.ACCEL_CPU
    assert state["verified_by"] == om.ACCEL_VERIFIED_PROBE
    om.reset_accel_state()


def test_d3_gpu_layers_overlay_for_llama_server(monkeypatch):
    _stub_probe(monkeypatch, GTX1060, _libs(cuda=True, runtime=["cudart64_12.dll"], major=12))
    plan = ollama_api._engine_accel(
        "llama_server", "C:/bin/llama-server.exe", {"offloaded": 21, "total": 33, "estimated": True}, True
    )
    assert plan["kind"] == om.ACCEL_CUDA
    assert plan["gpu_layers"] == 21  # llama-server 的 -ngl 由本项目决定，给真数字


def test_d4_telemetry_triplet_carries_accel(monkeypatch):
    _stub_probe(monkeypatch, GTX1060, _libs(cuda=False, vulkan=False))
    gpu_layers, flash_attn, accel = ollama_api._engine_telemetry("llama_server", "", 5.6, {}, True)
    assert gpu_layers is None or isinstance(gpu_layers, dict)
    assert isinstance(flash_attn, str)
    assert set(accel.keys()) == {"kind", "gpu_layers", "reason", "verified_by"}


# ============================================================================
# e. 反造假棘轮：出现加速倍数说法即红
# ============================================================================

FORBIDDEN_CLAIM = re.compile(
    r"speedup|加速\s*\d+(?:\.\d+)?\s*倍|\d+(?:\.\d+)?\s*x\s*faster",
    re.IGNORECASE,
)
RATCHET_FILES = (
    "ui-frontend/src/views/settings/LocalEngine.tsx",
    "ui-frontend/src/views/settings/EngineTelemetry.tsx",
    "backend/app/api/ollama.py",
    "backend/app/core/ollama_manager.py",
)


@pytest.mark.parametrize("rel_path", RATCHET_FILES)
def test_e_no_acceleration_multiplier_claims(rel_path):
    path = REPO_ROOT / rel_path
    assert path.is_file(), f"棘轮要扫的文件不存在: {rel_path}"
    hits = [m.group(0) for m in FORBIDDEN_CLAIM.finditer(path.read_text(encoding="utf-8"))]
    assert not hits, f"{rel_path} 出现加速倍数说法：{hits}（本项目没有跨后端实测对比，不许暗示）"


@pytest.mark.parametrize("sample", ["加速 3 倍", "3x faster", "SPEEDUP 2.1x", "加速1.5倍"])
def test_e2_ratchet_pattern_actually_bites(sample):
    assert FORBIDDEN_CLAIM.search(sample), f"棘轮正则太松，抓不住明显违规写法：{sample}"


# ============================================================================
# g. GPU 初始化失败 ⇒ 自动回落 CPU 并重试一次，引擎仍可用
# ============================================================================

@pytest.mark.parametrize("engine_name", ["ollama"])
def test_g_gpu_init_failure_falls_back_to_cpu_and_retries_once(monkeypatch, tmp_path, engine_name):
    spawned = []

    class FakeProc:
        def __init__(self, pid, rc):
            self.pid = pid
            self._rc = rc

        def poll(self):
            return self._rc

        def terminate(self):
            self._rc = -15

        def kill(self):
            self._rc = -9

        def wait(self):
            return self._rc

    real_popen = om.subprocess.Popen

    def fake_popen(argv, **kwargs):
        # 只截引擎那一条（nvidia-smi 等其它子进程走真 Popen，不然会污染计数）
        if list(argv) != [str(binary), "serve"]:
            return real_popen(argv, **kwargs)
        spawned.append({"argv": list(argv), "env": dict(kwargs.get("env") or {})})
        if len(spawned) == 1:
            return FakeProc(pid=111, rc=1)  # GPU 后端起来就死
        return FakeProc(pid=222, rc=None)  # CPU 回退后活着

    async def not_responding(self, use_cache=True):
        return False

    binary = tmp_path / "ollama.exe"
    binary.write_bytes(b"stub")
    mgr = om.EmbeddedOllamaManager()
    mgr.binary_path = str(binary)
    mgr.embedded_binary_path = str(binary)
    mgr.models_dir = str(tmp_path / "models")
    mgr.pid_file_path = str(tmp_path / "ollama.pid")

    monkeypatch.setattr(om.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(om, "is_port_open", lambda host, port: False)
    monkeypatch.setattr(om, "is_pid_running_as_ollama", lambda pid: False)
    monkeypatch.setattr(om.EmbeddedOllamaManager, "is_ollama_responding", not_responding)
    monkeypatch.setattr(om, "_ACCEL_STARTUP_GRACE_S", 0.05)
    # 探测说 CUDA 可用（把重点放在「失败回退」这条路径上）；回退标记仍走真实 accel_state
    monkeypatch.setattr(
        om,
        "decide_accel",
        lambda probe: om._accel_plan(
            om.ACCEL_CUDA, om.ACCEL_GPU_LAYERS_DISPATCHED, "测试桩：探测说 CUDA 可用"
        ),
    )
    monkeypatch.setattr(om, "probe_hardware", lambda use_cache=True: dict(GTX1060))
    monkeypatch.setattr(om, "probe_engine_libraries", lambda engine, binary_path="": _libs())
    om.reset_accel_state()

    ok = asyncio.new_event_loop().run_until_complete(mgr.start_service())

    assert ok is True  # 引擎仍然可用
    assert len(spawned) == 2, "GPU 初始化失败必须回退重启，且只能重试一次"
    assert spawned[0]["env"].get("OLLAMA_LLM_LIBRARY") != "cpu"
    assert spawned[1]["env"].get("OLLAMA_LLM_LIBRARY") == "cpu"
    assert spawned[1]["env"].get("CUDA_VISIBLE_DEVICES") == ""
    assert mgr.process is not None and mgr.process.pid == 222

    state = om.accel_state(engine_name)
    assert state["kind"] == om.ACCEL_CPU
    assert "GPU 后端初始化失败" in state["reason"]
    assert "回退" in state["reason"]
    assert state["verified_by"] == om.ACCEL_VERIFIED_PROBE  # 还没跑过推理，不许说已验证
    om.reset_accel_state()


def test_g2_cpu_plan_never_triggers_the_fallback(monkeypatch, tmp_path):
    spawned = []

    class AliveProc:
        pid = 333
        _rc = None

        def poll(self):
            return None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self):
            return None

    real_popen = om.subprocess.Popen

    def fake_popen(argv, **kwargs):
        if list(argv) != [str(binary), "serve"]:
            return real_popen(argv, **kwargs)
        spawned.append(kwargs)
        return AliveProc()

    async def not_responding(self, use_cache=True):
        return False

    binary = tmp_path / "ollama.exe"
    binary.write_bytes(b"stub")
    mgr = om.EmbeddedOllamaManager()
    mgr.binary_path = str(binary)
    mgr.embedded_binary_path = str(binary)
    mgr.models_dir = str(tmp_path / "models")
    mgr.pid_file_path = str(tmp_path / "ollama.pid")

    monkeypatch.setattr(om.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(om, "is_port_open", lambda host, port: False)
    monkeypatch.setattr(om, "is_pid_running_as_ollama", lambda pid: False)
    monkeypatch.setattr(om.EmbeddedOllamaManager, "is_ollama_responding", not_responding)
    _stub_probe(monkeypatch, GTX1060, _libs(cuda=False, vulkan=False))

    assert asyncio.new_event_loop().run_until_complete(mgr.start_service()) is True
    assert len(spawned) == 1
    assert "OLLAMA_LLM_LIBRARY" not in (spawned[0].get("env") or {})
    om.reset_accel_state()

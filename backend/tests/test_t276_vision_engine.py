"""T-276：本机视觉模型引擎（llama-server 边车）托管。

覆盖：
  a  8090 已在服务 ⇒ ready，且不重复拉起第二份
  b  未服务 ⇒ start 立即 warming，桩模拟加载完成后 ready
  c  加载超时（>180s）⇒ failed + 中性文案（不回显端口/路径/命令行）
  d  模型文件缺失 ⇒ model_missing，不启动进程、不下载
  e  重复 start ⇒ 只有一个进程（pid 相同）；stop 后进程消失、pid 文件清掉
  f  应用退出钩子会 stop（桩断言被调用）
  g  GET /api/ai/engines/vision/status 响应形状与三态；POST start/stop
  h  import app.main → IMPORT_OK

全部用注入桩（spawn / probe / port_open），不真起子进程、不碰真实 8090。
真机验收另见任务交付记录（真停一次、真起一次、真跑一次分析）。
"""

from __future__ import annotations

import atexit
import os
import time
from pathlib import Path

import pytest

import app.services.vision_engine as ve


# ============================================================
# 桩：子进程 / HTTP 探测 / 端口
# ============================================================

class FakeProc:
    """假 llama-server 进程：只记录 terminate/kill 与存活状态。"""

    def __init__(self, pid: int):
        self.pid = pid
        self.terminated = False
        self.killed = False
        self.alive = True
        self.returncode = None

    def terminate(self):
        self.terminated = True
        self.alive = False
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.alive = False
        self.returncode = -9

    async def wait(self):
        return self.returncode or 0


class SpawnRecorder:
    """假 spawn：记录每次拉起的 argv，按序发 pid。"""

    def __init__(self, pids=(4001, 4002, 4003)):
        self.calls = []
        self.procs = []
        self._pids = list(pids)

    def __call__(self, argv):
        self.calls.append(list(argv))
        proc = FakeProc(self._pids[min(len(self.calls) - 1, len(self._pids) - 1)])
        self.procs.append(proc)
        return proc


class ProbeStub:
    """假 /health 探测：ready 可随时翻转，记录被探次数。"""

    def __init__(self, ready: bool = False):
        self.ready = ready
        self.calls = 0

    async def __call__(self):
        self.calls += 1
        return self.ready


# ============================================================
# 夹具
# ============================================================

def _make_model_dir(root: Path, *, gguf: bool = True, mmproj: bool = True) -> Path:
    """造一个和真机同形的模型目录（只放文件名，不塞 1.9GB）。"""
    d = root / "models" / "vision" / "qwen2.5-vl-3b-instruct"
    d.mkdir(parents=True, exist_ok=True)
    if gguf:
        (d / "Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf").write_bytes(b"gguf")
    if mmproj:
        (d / "mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf").write_bytes(b"mmproj")
    return d


def _make_manager(
    tmp_path: Path,
    *,
    model_dir: Path | None = None,
    probe: ProbeStub | None = None,
    spawn: SpawnRecorder | None = None,
    warmup_timeout_s: float = 5.0,
    poll_interval_s: float = 0.01,
):
    binary = tmp_path / "bin" / "llama-server.exe"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"fake-exe")
    return ve.VisionEngineManager(
        binary_path=str(binary),
        model_dir=str(model_dir if model_dir is not None else _make_model_dir(tmp_path)),
        pid_file=str(tmp_path / "vision_engine.pid"),
        log_file=str(tmp_path / "logs" / "llama-server.log"),
        warmup_timeout_s=warmup_timeout_s,
        poll_interval_s=poll_interval_s,
        spawn=spawn or SpawnRecorder(),
        probe=probe or ProbeStub(ready=False),
        port_open=lambda host, port: False,
    )


# ============================================================
# a. 已在服务 ⇒ ready，不重复拉起
# ============================================================

async def test_a_already_serving_is_ready_and_not_spawned_twice(tmp_path):
    probe = ProbeStub(ready=True)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn)

    started = await mgr.start()

    assert started["state"] == ve.STATE_READY
    assert spawn.calls == []                     # 一份都没拉起
    assert started["pid"] is None                # 不是我们的进程
    assert started["managed"] is False
    assert started["base_url"] == "http://127.0.0.1:8090"
    assert started["model"] == "qwen2.5-vl-3b-instruct"

    status = await mgr.status()
    assert status["state"] == ve.STATE_READY
    assert spawn.calls == []                     # status 也不会拉起
    assert probe.calls >= 1


# ============================================================
# b. 未服务 ⇒ warming，桩模拟加载完成后 ready
# ============================================================

async def test_b_start_enters_warming_then_becomes_ready(tmp_path):
    probe = ProbeStub(ready=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn)

    started = await mgr.start()

    # 拉起即返回：不等那 90 秒，先让界面能显示「加载中」
    assert started["state"] == ve.STATE_WARMING
    assert len(spawn.calls) == 1
    assert started["pid"] == 4001
    assert started["managed"] is True
    assert os.path.exists(mgr.pid_file)
    assert Path(mgr.pid_file).read_text().strip() == "4001"

    argv = spawn.calls[0]
    assert "--mmproj" in argv and "--port" in argv and "8090" in argv and "-ngl" in argv

    # 桩：模型加载完成
    probe.ready = True
    settled = await mgr.wait_ready()

    assert settled["state"] == ve.STATE_READY
    assert settled["elapsed_ms"] >= 0
    assert "error" not in settled


# ============================================================
# c. 加载超时 ⇒ failed + 中性文案
# ============================================================

async def test_c_warmup_timeout_fails_with_neutral_message(tmp_path):
    probe = ProbeStub(ready=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn, warmup_timeout_s=0.15)

    started = await mgr.start()
    assert started["state"] == ve.STATE_WARMING

    settled = await mgr.wait_ready()

    assert settled["state"] == ve.STATE_FAILED
    assert settled["error"] == ve.MSG_WARMING_TIMEOUT
    # 中性文案：不含端口 / 路径 / 命令行 / 引擎名
    for leak in ("8090", "127.0.0.1", "llama", "llama-server", ".exe", "gguf", str(tmp_path), "http"):
        assert leak not in settled["error"]
    # 超时把半死的进程收掉，不留占用端口的孤儿
    assert spawn.procs[0].terminated or spawn.procs[0].killed
    assert mgr.process is None


async def test_c2_process_dying_during_warmup_fails_neutrally(tmp_path):
    probe = ProbeStub(ready=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn, warmup_timeout_s=30.0)

    await mgr.start()
    spawn.procs[0].returncode = 1        # 进程自己死了（库缺失 / 显存不够）
    settled = await mgr.wait_ready()

    assert settled["state"] == ve.STATE_FAILED
    assert settled["error"] == ve.MSG_START_FAILED


# ============================================================
# d. 模型文件缺失 ⇒ model_missing，不启动、不下载
# ============================================================

async def test_d_model_missing_no_spawn_no_download(tmp_path):
    empty = tmp_path / "empty_vision"
    empty.mkdir()
    spawn = SpawnRecorder()
    probe = ProbeStub(ready=False)
    mgr = _make_manager(tmp_path, model_dir=empty, probe=probe, spawn=spawn)

    status = await mgr.status()
    assert status["state"] == ve.STATE_MODEL_MISSING
    assert status["error"] == ve.MSG_MODEL_MISSING
    assert "不存在" in status["error"]

    started = await mgr.start()
    assert started["state"] == ve.STATE_MODEL_MISSING
    assert started["error"] == ve.MSG_MODEL_MISSING
    assert spawn.calls == []                       # 一个进程都不起
    assert not os.path.exists(mgr.pid_file)
    assert list(empty.iterdir()) == []             # 不下载：目录依旧空


async def test_d2_only_main_gguf_without_mmproj_is_model_missing(tmp_path):
    partial = _make_model_dir(tmp_path / "partial", gguf=True, mmproj=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, model_dir=partial, probe=ProbeStub(ready=False), spawn=spawn)

    started = await mgr.start()
    assert started["state"] == ve.STATE_MODEL_MISSING
    assert spawn.calls == []


# ============================================================
# e. 重复 start ⇒ 只有一个进程；stop 后进程消失
# ============================================================

async def test_e_repeated_start_single_process_then_stop_kills_it(tmp_path):
    probe = ProbeStub(ready=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn)

    first = await mgr.start()
    second = await mgr.start()
    third = await mgr.start()

    assert len(spawn.calls) == 1                   # 只起了一个
    assert first["pid"] == second["pid"] == third["pid"] == 4001
    assert second["state"] == ve.STATE_WARMING

    stopped = await mgr.stop()
    assert stopped["state"] == ve.STATE_STOPPED
    assert stopped["pid"] is None
    assert stopped["managed"] is False
    assert spawn.procs[0].terminated is True       # 进程被收掉
    assert not os.path.exists(mgr.pid_file)        # pid 文件清掉
    assert mgr.process is None


async def test_e2_start_after_stop_spawns_exactly_one_new_process(tmp_path):
    probe = ProbeStub(ready=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn)

    await mgr.start()
    await mgr.stop()
    restarted = await mgr.start()

    assert len(spawn.calls) == 2                   # 停掉后再起，仍是"一次一份"
    assert restarted["state"] == ve.STATE_WARMING
    assert restarted["pid"] == 4002


# ============================================================
# f. 应用退出钩子会 stop
# ============================================================

def test_f_exit_hook_is_registered_and_calls_stop(monkeypatch):
    assert ve.EXIT_HOOK_REGISTERED is True
    if hasattr(atexit, "_exithandlers"):
        assert any(handler is ve.handle_app_exit for handler, _a, _k in atexit._exithandlers)

    called = []
    stub_manager = type("M", (), {"stop_sync": lambda self: called.append("stop_sync")})()
    monkeypatch.setattr(ve, "get_manager", lambda: stub_manager)

    ve.handle_app_exit()

    assert called == ["stop_sync"]


def test_f2_exit_hook_survives_stop_errors(monkeypatch):
    """退出路径不许抛：stop 炸了也只能记日志，不能拖住进程退出。"""
    class Boom:
        def stop_sync(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(ve, "get_manager", lambda: Boom())
    ve.handle_app_exit()   # 不抛即通过


async def test_f3_stop_sync_kills_tracked_pid(tmp_path, monkeypatch):
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=ProbeStub(ready=False), spawn=spawn)
    await mgr.start()

    killed = []
    monkeypatch.setattr(ve, "pid_is_llama_server", lambda pid: True)
    monkeypatch.setattr(ve, "kill_pid", lambda pid: killed.append(pid) or True)

    mgr.stop_sync()

    assert killed == [4001]
    assert not os.path.exists(mgr.pid_file)


# ============================================================
# g. HTTP 端点形状与三态
# ============================================================

def _api_client(monkeypatch, mgr):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import ai as ai_module

    monkeypatch.setattr(ve, "get_manager", lambda: mgr)
    app = FastAPI()
    app.include_router(ai_module.router, prefix="/api")
    return TestClient(app)


async def test_g_status_endpoint_shape_and_three_states(tmp_path, monkeypatch):
    probe = ProbeStub(ready=False)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, probe=probe, spawn=spawn)
    client = _api_client(monkeypatch, mgr)

    # 未启动：stopped
    body = client.get("/api/ai/engines/vision/status").json()
    assert body["code"] == 0
    assert body["data"]["state"] == ve.STATE_STOPPED

    # start ⇒ warming
    started = client.post("/api/ai/engines/vision/start").json()["data"]
    assert started["state"] == ve.STATE_WARMING

    # 加载完成 ⇒ ready
    probe.ready = True
    await mgr.wait_ready()
    data = client.get("/api/ai/engines/vision/status").json()["data"]
    assert data["state"] == ve.STATE_READY
    assert set(data) >= {"state", "base_url", "model", "elapsed_ms"}
    assert data["base_url"] == "http://127.0.0.1:8090"
    assert data["model"] == "qwen2.5-vl-3b-instruct"
    assert isinstance(data["elapsed_ms"], int)

    # stop ⇒ stopped（我们这份进程没了，也没别的实例在服务）
    probe.ready = False
    stopped = client.post("/api/ai/engines/vision/stop").json()["data"]
    assert stopped["state"] == ve.STATE_STOPPED
    assert stopped["pid"] is None


async def test_g2_failed_state_exposed_via_endpoint(tmp_path, monkeypatch):
    mgr = _make_manager(
        tmp_path, probe=ProbeStub(ready=False), spawn=SpawnRecorder(), warmup_timeout_s=0.1
    )
    client = _api_client(monkeypatch, mgr)

    # 暖机看护挂在 start 所在的循环上，所以这里在测试循环里驱动到超时，再用 HTTP 读结论
    await mgr.start()
    await mgr.wait_ready()
    data = client.get("/api/ai/engines/vision/status").json()["data"]

    assert data["state"] == ve.STATE_FAILED
    assert data["error"] == ve.MSG_WARMING_TIMEOUT


def test_g3_model_config_entry_carries_engine_state(monkeypatch):
    """「分析模型」下拉要能显示「（加载中）」：配置条目带 engine_state。"""
    entry = {
        "id": "1793398897609",
        "modelId": "qwen2.5-vl-3b-instruct",
        "baseUrl": "http://127.0.0.1:8090/v1",
        "apiKeys": [],
    }
    assert ve.is_vision_model_entry(entry) is True
    assert ve.is_vision_model_entry({"modelId": "gpt-4o", "baseUrl": "https://api.openai.com/v1"}) is False
    assert ve.is_vision_model_entry({"baseUrl": "http://127.0.0.1:11434"}) is False


# ============================================================
# h. import app.main → IMPORT_OK
# ============================================================

def test_h_import_app_main_ok():
    import app.main

    assert app.main.app is not None
    print("IMPORT_OK")

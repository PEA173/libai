"""
T-259：可选本地引擎 strata 的连接层验收（全部真跑：真 HTTP 桩服务、真配置文件、真 call_llm）。

覆盖（对应任务书 a–h）：
a. 引擎类型 strata 被 runtimeConfig 持久化，重新从磁盘读仍是它；
b. 三态探测：桩返回 /v1/models ⇒ 已连接 + 模型数正确；桩 503 ⇒ 连接失败（中性）；
   端口不可达 ⇒ 未检测到；三种文案互不相同；
b2. 没有可用显卡是**独立状态**，不许显示成「连接失败」（新口径）；
c. 探测超时 ≤2s（桩延迟 5s，断言 2s 内返回、不挂住）；
d. 走 OpenAI 兼容路径时不带 ollama 专属字段（num_ctx / num_keep / num_predict）；
e. 聊天调用成功返回文本；失败给中性错误（不回显上游 URL / 状态码）；
f. 默认引擎不受影响：不配置 strata 时 runtimeConfig 与接入前逐字节一致；
h. import app.main 可用 + 两个端点真的挂在 ai router 上。
"""

import asyncio
import importlib
import json
import shutil
import socket
import sys
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core import llm_helper, paths
from app.services import strata_engine


@pytest.fixture(autouse=True)
def _reset_engine_runtime(monkeypatch):
    """每个用例前后都把引擎进程状态归零：进程是全局资源，用例之间不许互相污染。"""
    strata_engine._terminate(strata_engine._proc)
    strata_engine._proc = None
    strata_engine._proc_variant = ""
    strata_engine._last_exit = {}
    strata_engine._clear_pid()
    yield
    strata_engine._terminate(strata_engine._proc)
    strata_engine._proc = None
    strata_engine._proc_variant = ""
    strata_engine._last_exit = {}
    strata_engine._clear_pid()


# ===================== 真 HTTP 桩服务（127.0.0.1 上真监听） =====================

class _StubState:
    def __init__(self) -> None:
        self.mode = "ok"  # ok | error | slow
        self.models = ["strata-7b-q4", "strata-13b-q4"]
        self.reply = "本机引擎回复：测试通过"
        self.requests: list = []
        self.base_url = ""


def _make_handler(state: _StubState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # 测试里不要日志噪音
            return

        def _read_body(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if not raw:
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return {"_raw": raw.decode("utf-8", "replace")}

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 - http.server 约定
            state.requests.append({"method": "GET", "path": self.path, "body": {}})
            if state.mode == "slow":
                time.sleep(5)  # 端口有应答但接口迟迟不回
            if state.mode == "error":
                self._send(503, {"error": "upstream says no"})
                return
            if self.path.rstrip("/").endswith("/v1/models"):
                self._send(200, {"object": "list", "data": [{"id": m} for m in state.models]})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            body = self._read_body()
            state.requests.append({"method": "POST", "path": self.path, "body": body})
            if state.mode == "slow":
                time.sleep(5)
            if state.mode == "error":
                self._send(503, {"error": "upstream says no"})
                return
            if self.path.rstrip("/").endswith("/chat/completions"):
                self._send(
                    200,
                    {
                        "id": "stub-1",
                        "object": "chat.completion",
                        "model": body.get("model", "stub"),
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": state.reply},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 5, "completion_tokens": 7},
                    },
                )
                return
            self._send(404, {"error": "not found"})

    return Handler


@pytest.fixture()
def stub():
    state = _StubState()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()


# ===================== 配置/GPU 隔离夹具 =====================

@pytest.fixture()
def model_config(tmp_path, monkeypatch):
    """真配置文件（临时目录），读写都走 llm_helper 的正常路径。"""
    path = tmp_path / "model_config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", path)
    monkeypatch.setattr(strata_engine, "BUNDLED_BASE_URLS", ())
    return path


def _gpu_stub(available=True, driver_ok=None, present=True, name="NVIDIA GeForce RTX 4060"):
    """显卡桩：测试里不让真机显卡状况影响断言。"""

    async def _snapshot(timeout_s: float = 1.0):
        return {
            "available": available,
            "present": present,
            "name": name if present else "",
            "backend": "cuda",
            "total_vram_gb": 8.0 if present else 0.0,
            "compute_cap": [8, 9] if present and driver_ok is not False else None,
            "driver_ok": driver_ok,
            "source": "stub",
        }

    return _snapshot


@pytest.fixture()
def gpu_yes(monkeypatch):
    monkeypatch.setattr(strata_engine, "_gpu_snapshot", _gpu_stub())


def _free_port() -> int:
    """取一个「没人监听」的端口：绑定后立刻关闭，TCP 连上去会被拒绝。"""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# ===================== a：持久化 =====================

def test_a_runtimeconfig_persists_strata(model_config):
    strata_engine.save_config(base_url="127.0.0.1:9123", model="strata-13b-q4")

    # 落盘：重启后读到的就是这一份（配置文件是唯一真源）
    on_disk = json.loads(model_config.read_text(encoding="utf-8"))
    assert on_disk["runtimeConfig"]["strata"]["baseUrl"] == "http://127.0.0.1:9123/v1"
    assert on_disk["runtimeConfig"]["strata"]["model"] == "strata-13b-q4"
    assert on_disk["runtimeConfig"]["strata"]["host"] == "127.0.0.1"
    assert on_disk["runtimeConfig"]["strata"]["port"] == 9123

    # 「重启」= 丢掉进程内状态后重新按名字从磁盘读
    fresh = llm_helper.get_runtime_config("strata")
    assert fresh["baseUrl"] == "http://127.0.0.1:9123/v1"
    assert fresh["model"] == "strata-13b-q4"
    assert fresh["provider"] == "strata"

    # 只多出 strata 一个键（用户主动配置过才出现）；另两套运行时的取值逐字节没变
    merged = llm_helper.get_runtime_config()
    assert set(merged.keys()) == {"llama_server", "ollama", "strata"}
    assert merged["ollama"] == llm_helper._RUNTIME_DEFAULTS["ollama"]
    assert merged["llama_server"] == llm_helper._RUNTIME_DEFAULTS["llama_server"]


def test_a2_candidates_are_configurable(model_config):
    config = json.loads(model_config.read_text(encoding="utf-8"))
    config["runtimeConfig"] = {
        "strata": {
            "provider": "strata",
            "baseUrl": "http://127.0.0.1:9000/v1",
            "candidateBaseUrls": ["http://127.0.0.1:9100"],
        }
    }
    model_config.write_text(json.dumps(config), encoding="utf-8")

    urls = strata_engine.candidate_base_urls()
    assert urls[0] == "http://127.0.0.1:9000/v1"
    assert urls[1] == "http://127.0.0.1:9100/v1"
    # 随包默认落点排在最后（夹具里已清空，这里说明顺序来源）
    assert all(url.endswith("/v1") for url in urls)


# ===================== b：三态探测 =====================

def test_b_probe_three_states(stub, model_config, gpu_yes):
    connected = asyncio.run(strata_engine.probe(stub.base_url))
    assert connected["state"] == "connected"
    assert connected["model_count"] == 2
    assert connected["models"] == ["strata-7b-q4", "strata-13b-q4"]

    stub.mode = "error"
    failed = asyncio.run(strata_engine.probe(stub.base_url))
    assert failed["state"] == "failed"
    assert failed["model_count"] == 0

    dead = asyncio.run(strata_engine.probe(f"http://127.0.0.1:{_free_port()}/v1"))
    assert dead["state"] == "not_detected"

    messages = {connected["message"], failed["message"], dead["message"]}
    assert len(messages) == 3, f"三种文案必须互不相同: {messages}"

    # 失败/未检测到的文案是中性人话：不带地址、端口、状态码、异常名
    for text in (failed["message"], dead["message"]):
        lowered = text.lower()
        assert "http" not in lowered
        assert "503" not in text
        assert "8080" not in text
        assert "connect" not in lowered


def test_b2_no_gpu_is_its_own_state(model_config, monkeypatch):
    monkeypatch.setattr(
        strata_engine, "_gpu_snapshot", _gpu_stub(available=False, present=False)
    )

    result = asyncio.run(strata_engine.probe(f"http://127.0.0.1:{_free_port()}/v1"))
    assert result["state"] == "unavailable_no_gpu"
    assert result["message"] == strata_engine.MESSAGE_NO_GPU
    assert result["message"] != strata_engine.MESSAGE_FAILED
    assert result["message"] != strata_engine.MESSAGE_NOT_DETECTED
    assert result["gpu_available"] is False


def test_b3_connected_wins_over_gpu_guess(stub, model_config, monkeypatch):
    """引擎真的答了就是已连接：不拿显卡推断去否定事实。"""
    monkeypatch.setattr(
        strata_engine, "_gpu_snapshot", _gpu_stub(available=False, present=False)
    )
    result = asyncio.run(strata_engine.probe(stub.base_url))
    assert result["state"] == "connected"
    assert result["model_count"] == 2


# ===================== c：探测超时 ≤2s =====================

def test_c_probe_timeout_within_two_seconds(stub, model_config, gpu_yes):
    stub.mode = "slow"  # 桩延迟 5s 才回
    started = time.monotonic()
    result = asyncio.run(
        asyncio.wait_for(strata_engine.probe(stub.base_url), timeout=5.0)
    )
    elapsed = time.monotonic() - started

    assert result["state"] == "failed"
    assert elapsed <= 3.0, f"探测必须在预算内超时返回（实测 {elapsed:.2f}s）"
    assert result["elapsed_ms"] <= 2000
    assert result["timeout_s"] <= 2.0


# ===================== d：OpenAI 兼容路径不带 ollama 专属字段 =====================

def test_d_openai_path_has_no_ollama_fields(stub, model_config, gpu_yes):
    strata_engine.save_config(base_url=stub.base_url, model="strata-7b-q4")

    text = asyncio.run(
        strata_engine.chat([{"role": "user", "content": "你好"}], model="strata-7b-q4")
    )
    assert text == stub.reply

    posts = [r for r in stub.requests if r["method"] == "POST"]
    assert posts, "桩没收到任何 POST"
    last = posts[-1]
    assert last["path"].rstrip("/").endswith("/v1/chat/completions")

    body = last["body"]
    for field in ("num_ctx", "num_keep", "num_predict"):
        assert field not in body, f"OpenAI 兼容路径不该带 ollama 专属字段: {field}"
    # llama.cpp 系的模板开关也不该塞给第三方服务
    assert "chat_template_kwargs" not in body
    assert body["model"] == "strata-7b-q4"
    assert body["messages"]


# ===================== e：聊天失败给中性错误 =====================

def test_e_chat_failure_is_neutral(stub, model_config, gpu_yes):
    strata_engine.save_config(base_url=stub.base_url, model="strata-7b-q4")
    stub.mode = "error"

    with pytest.raises(strata_engine.StrataCallError) as excinfo:
        asyncio.run(
            strata_engine.chat([{"role": "user", "content": "你好"}], model="strata-7b-q4")
        )

    message = str(excinfo.value)
    assert message == strata_engine.MESSAGE_FAILED
    lowered = message.lower()
    for leak in ("http", "503", "127.0.0.1", "upstream", "chat/completions"):
        assert leak not in lowered, f"失败文案泄漏了内部细节: {leak}"


# ===================== f：默认引擎不受影响 =====================

def _default_runtime_dump() -> str:
    return json.dumps(llm_helper.get_runtime_config(), ensure_ascii=False, sort_keys=True)


# 接入 strata 之前的默认 runtimeConfig（逐字节基线）：
# 只有 llama_server 与 ollama 两套，顺序/字段/取值全部一致。
EXPECTED_DEFAULT_RUNTIME = (
    '{"llama_server": {"baseUrl": "http://127.0.0.1:8080", '
    '"binaryPath": "backend/bin/llama-server.exe", "host": "127.0.0.1", '
    '"modelsDir": "backend/data/models", "port": 8080, "provider": "llama_server", '
    '"startupArgs": {"ctxSize": 8192, "draftModelPath": "", "flashAttn": "auto", '
    '"gpuLayers": "auto", "kvCacheType": "q8_0", "noWebui": true, "offline": true, '
    '"parallel": 1, "threads": 0}}, "ollama": {"baseUrl": "http://127.0.0.1:11434", '
    '"binaryPath": "backend/bin/ollama.exe", "host": "127.0.0.1", '
    '"modelsDir": "backend/data/models", "port": 11434, "provider": "ollama"}}'
)


def test_f_default_engine_untouched(model_config):
    # 未配置 strata ⇒ 默认 runtimeConfig 与接入前逐字节一致
    assert _default_runtime_dump() == EXPECTED_DEFAULT_RUNTIME
    assert "strata" not in llm_helper.get_runtime_config()
    assert set(llm_helper._RUNTIME_DEFAULTS.keys()) == {"llama_server", "ollama"}

    # 按名取用时才有默认值（可按需接入，但不进默认映射）
    strata_default = llm_helper.get_runtime_config("strata")
    assert strata_default["baseUrl"] == "http://127.0.0.1:8080/v1"
    assert strata_default["provider"] == "strata"

    # 默认模型/默认引擎的既有取值没变
    config = llm_helper.load_model_config()
    assert config.get("defaultModelId", "") == ""
    assert config.get("activeModelId", "") == ""
    assert config.get("models", []) == []


def test_f2_status_shape_for_settings_page(stub, model_config, gpu_yes):
    strata_engine.save_config(base_url=stub.base_url, model="strata-13b-q4")
    data = asyncio.run(strata_engine.status())

    assert data["engine"] == "strata"
    assert data["state"] == "connected"
    assert data["model_count"] == 2
    assert data["selected_model"] == "strata-13b-q4"
    assert data["configured_base_url"] == stub.base_url
    assert data["timeout_s"] <= 2.0


# ===================== h：接线 =====================

def test_h_endpoints_registered():
    from app.api.ai import router as ai_router

    paths = {getattr(route, "path", "") for route in ai_router.routes}
    assert "/ai/engines/strata/status" in paths
    assert "/ai/engines/strata/config" in paths


def test_h_import_app_main_ok():
    module = importlib.import_module("app.main")
    assert module.app is not None

# ===================== i：固定路径的唯一真源 =====================

def test_i_fixed_paths_live_only_in_paths_module():
    """两个落点只允许写在 paths.py：别处出现字面量就是硬编码（源码断言）。"""
    app_dir = Path(paths.__file__).resolve().parent
    markers = (
        "data/models/strata",
        "data\\models\\strata",
        "data/engines/strata",
        "data\\engines\\strata",
    )
    offenders = []
    for source in app_dir.rglob("*.py"):
        if source.name == "paths.py":
            continue
        text = source.read_text(encoding="utf-8", errors="ignore")
        for marker in markers:
            if marker in text:
                offenders.append(f"{source.relative_to(app_dir)}: {marker}")
    assert offenders == [], f"固定路径被硬编码到 paths.py 之外: {offenders}"

    # 两个落点都必须在软件数据目录内（数据就地，不写系统目录）
    assert paths.is_inside_app_dir(paths.strata_models_dir())
    assert paths.is_inside_app_dir(paths.strata_engine_dir("cuda12"))
    assert paths.strata_paths_report()["inside_app_dir"] is True


# ===================== j：只认固定目录 =====================

def test_j_only_models_in_fixed_dir(tmp_path):
    # 放到系统临时目录的模型：一律不认
    outside = tmp_path / "elsewhere" / "model-outside"
    outside.mkdir(parents=True)
    (outside / "weights.gguf").write_bytes(b"x" * 16)
    assert "model-outside" not in [m["name"] for m in strata_engine.list_local_models()]

    # 放进固定目录的模型：立刻出现在列表里
    inside = paths.strata_models_dir() / "unit-test-model"
    try:
        inside.mkdir(parents=True, exist_ok=True)
        (inside / "model.gguf").write_bytes(b"y" * 32)
        listed = {m["name"]: m for m in strata_engine.list_local_models()}
        assert "unit-test-model" in listed
        assert listed["unit-test-model"]["file_count"] == 1
        assert listed["unit-test-model"]["size_gb"] >= 0
    finally:
        shutil.rmtree(inside, ignore_errors=True)

    # 删掉就不该再出现（列表是磁盘实况，不是缓存口号）
    assert "unit-test-model" not in [m["name"] for m in strata_engine.list_local_models()]


# ===================== k：没有 GPU 就不展示，检测有预算 =====================

def test_k_no_gpu_hides_entry_and_never_spawns(model_config, monkeypatch):
    monkeypatch.setattr(
        strata_engine, "_gpu_snapshot", _gpu_stub(available=False, present=False)
    )
    monkeypatch.setattr(strata_engine, "installed_variants", lambda: ["cuda12"])
    monkeypatch.setattr(
        strata_engine, "resolve_engine_binary", lambda variant="": "C:/fake/strata.exe"
    )

    data = asyncio.run(strata_engine.status())
    assert data["gpu_available"] is False
    assert data["available"] is False, "没有可用显卡时引擎与模型入口都不该出现"

    started = time.monotonic()
    result = asyncio.run(strata_engine.start_engine())
    assert time.monotonic() - started < 1.0, "没有显卡时启动必须立刻返回，不许卡住界面"
    assert result["engine_state"] == "no_gpu"
    assert result["message"] == strata_engine.MESSAGE_NO_GPU
    assert result["pid"] is None


def test_k2_gpu_detection_has_a_budget(model_config, monkeypatch):
    import app.core.vram_detector as vram_detector

    def _hang():
        time.sleep(5)  # 模拟显卡探测卡死（真机上是驱动/子进程挂住）
        return {}

    monkeypatch.setattr(vram_detector, "get_vram_status_bar_cached", _hang)
    monkeypatch.setattr(strata_engine, "_dxgi_adapters", lambda: [])  # 逼到后备判据上

    async def _measure():
        began = time.monotonic()
        payload = await asyncio.wait_for(strata_engine.status(), timeout=6.0)
        return payload, time.monotonic() - began

    data, elapsed = asyncio.run(_measure())

    assert strata_engine._GPU_CHECK_TIMEOUT_S <= 2.0, "显卡检测自身的时限必须 ≤2s"
    assert elapsed < 2.5, f"显卡探测卡死时状态接口也必须快速返回，实测 {elapsed:.2f}s"
    assert data["gpu_available"] is None, "测不出来就说测不出来，不许假称有卡"


# ===================== l：启动 / 复用 / 回收 / 崩溃 =====================

_FAKE_ENGINE = '''
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        return

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "fake-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''.strip()

_CRASH_ENGINE = """
import sys
sys.stderr.write("boom\\n")
sys.exit(3)
""".strip()


def _prepare_fake_engine(tmp_path, monkeypatch, script_body: str):
    script = tmp_path / "fake_engine.py"
    script.write_text(script_body, encoding="utf-8")
    monkeypatch.setattr(strata_engine, "installed_variants", lambda: ["cuda12"])
    monkeypatch.setattr(
        strata_engine, "resolve_engine_binary", lambda variant="": str(tmp_path / "strata.exe")
    )
    monkeypatch.setattr(
        strata_engine,
        "_launch_command",
        lambda binary, port: [sys.executable, str(script), "--port", str(port)],
    )

    monkeypatch.setattr(strata_engine, "_gpu_snapshot", _gpu_stub())


def test_l_start_is_single_then_reused_then_recycled(tmp_path, monkeypatch, model_config):
    _prepare_fake_engine(tmp_path, monkeypatch, _FAKE_ENGINE)
    port = _free_port()

    first = asyncio.run(strata_engine.start_engine(port=port, wait_s=8.0))
    assert first["engine_state"] == "running"
    pid = first["pid"]
    assert pid and strata_engine._process_alive(pid)

    second = asyncio.run(strata_engine.start_engine(port=port, wait_s=1.0))
    assert second["reused"] is True, "已经在跑就必须复用，不许起第二个进程"
    assert second["pid"] == pid

    stopped = strata_engine.stop_engine()
    assert stopped["engine_state"] == "stopped"
    time.sleep(0.5)
    assert strata_engine._process_alive(pid) is False, "停止后进程必须真的没了"
    assert strata_engine.engine_state()["engine_state"] == "stopped"


def test_l2_crash_is_reported_not_pretended(tmp_path, monkeypatch, model_config):
    _prepare_fake_engine(tmp_path, monkeypatch, _CRASH_ENGINE)

    result = asyncio.run(strata_engine.start_engine(port=_free_port(), wait_s=0.6))
    assert result["engine_state"] == "crashed"
    assert result["message"] == strata_engine.MESSAGE_ENGINE_STOPPED
    assert result["pid"] is None
    # 崩溃后状态必须如实是「已停止」，不能假装还在跑
    state = strata_engine.engine_state()
    assert state["engine_state"] == "crashed"
    assert state["message"] == strata_engine.MESSAGE_ENGINE_STOPPED
    assert state["last_exit"]["exit_code"] == 3


def test_l3_missing_engine_files_is_neutral(tmp_path, monkeypatch, model_config):
    monkeypatch.setattr(strata_engine, "installed_variants", lambda: [])
    monkeypatch.setattr(strata_engine, "resolve_engine_binary", lambda variant="": "")
    monkeypatch.setattr(strata_engine, "_gpu_snapshot", _gpu_stub())

    result = asyncio.run(strata_engine.start_engine())
    assert result["engine_state"] == "not_installed"
    assert result["message"] == strata_engine.MESSAGE_ENGINE_MISSING
    assert "http" not in result["message"].lower()


# ===================== 追加（T-260 口径）：DXGI / 驱动档 / 数据就地 =====================

def test_m_dxgi_filters_software_adapters(monkeypatch):
    """软件适配器（Microsoft Basic Render Driver）绝不能被当成真显卡。"""
    adapters = [
        {"name": "NVIDIA GeForce RTX 4060", "vendor_id": 4318, "dedicated_vram_gb": 8.0, "software": False},
        {"name": "Microsoft Basic Render Driver", "vendor_id": 5140, "dedicated_vram_gb": 0.0, "software": True},
    ]
    monkeypatch.setattr(strata_engine, "_dxgi_adapters", lambda: adapters)
    monkeypatch.setattr(strata_engine, "_compute_capability", lambda: (8, 9))

    snapshot = strata_engine._gpu_snapshot_sync()
    assert snapshot["present"] is True
    assert snapshot["name"] == "NVIDIA GeForce RTX 4060"
    assert snapshot["available"] is True
    assert snapshot["driver_ok"] is True
    assert snapshot["source"] == "dxgi"


def test_m2_software_only_means_no_gpu(monkeypatch):
    monkeypatch.setattr(
        strata_engine,
        "_dxgi_adapters",
        lambda: [
            {"name": "Microsoft Basic Render Driver", "vendor_id": 5140, "dedicated_vram_gb": 0.0, "software": True}
        ],
    )
    import app.core.vram_detector as vram_detector

    monkeypatch.setattr(vram_detector, "get_vram_status_bar_cached", lambda: {"has_gpu": False})
    monkeypatch.setattr(strata_engine, "_compute_capability", lambda: None)

    snapshot = strata_engine._gpu_snapshot_sync()
    assert snapshot["present"] is False
    assert snapshot["available"] is False


def test_m3_old_driver_is_its_own_state(model_config, monkeypatch):
    """驱动太老（sm<6.0）⇒ available False，状态是「更新显卡驱动后再试」，不是连接失败。"""
    monkeypatch.setattr(
        strata_engine,
        "_dxgi_adapters",
        lambda: [
            {"name": "NVIDIA GeForce GT 520M", "vendor_id": 4318, "dedicated_vram_gb": 1.0, "software": False}
        ],
    )
    monkeypatch.setattr(strata_engine, "_compute_capability", lambda: (5, 2))
    monkeypatch.setattr(strata_engine, "installed_variants", lambda: ["cuda12"])

    data = asyncio.run(strata_engine.status())
    assert data["driver_ok"] is False
    assert data["state"] == strata_engine.STATE_DRIVER_OUTDATED
    assert data["message"] == strata_engine.MESSAGE_DRIVER_OUTDATED
    assert data["available"] is False, "驱动太老 ⇒ 整块不出现"
    assert data["message"] != strata_engine.MESSAGE_FAILED

    started = asyncio.run(strata_engine.start_engine())
    assert started["engine_state"] == "driver_outdated"
    assert started["pid"] is None


def test_n_child_env_is_data_local(monkeypatch):
    """数据就地：子进程拿到的 STRATA_* 目录必须在软件目录内，不落用户本地应用数据目录。"""
    env = strata_engine.engine_env()
    assert "STRATA_COMPONENTS_DIR" in env and "STRATA_DATA_DIR" in env
    for key in ("STRATA_COMPONENTS_DIR", "STRATA_DATA_DIR"):
        assert paths.is_inside_app_dir(env[key]), f"{key} 没落在软件目录内: {env[key]}"
    assert paths.is_inside_app_dir(paths.strata_ready_file())


def test_n2_launch_command_has_ready_file_and_timeout(model_config, monkeypatch):
    command = strata_engine._launch_command("C:/fake/strata.exe", 8123)
    assert command[0] == "C:/fake/strata.exe"
    assert "--port" in command and "8123" in command
    assert "--ready-file" in command
    assert "--shutdown-timeout" in command
    assert "127.0.0.1" in command

    # 上游命令行变了：改配置即可，不改代码
    config = json.loads(model_config.read_text(encoding="utf-8"))
    config["runtimeConfig"] = {
        "strata": {
            "provider": "strata",
            "baseUrl": "http://127.0.0.1:8080/v1",
            "launchArgs": ["{binary}", "serve", "--port", "{port}", "--ready-file", "{ready_file}"],
        }
    }
    model_config.write_text(json.dumps(config), encoding="utf-8")
    override = strata_engine._launch_command("C:/fake/strata.exe", 9099)
    assert override[1] == "serve"
    assert "9099" in override


def test_n3_only_cuda12_variant_is_bundled():
    assert strata_engine.GPU_VARIANTS == ("cuda12",)
    assert strata_engine.pick_variant("hip", []) == "cuda12"
    assert strata_engine.pick_variant("cuda", ["cuda12"]) == "cuda12"


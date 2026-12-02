"""T-396 ①：门禁地址必须落在后端**真实监听**的端口上（8000），且该地址探针可达。

病史（T-392 顺手发现）：
  · `backend/app/core/config.py` 里 API_PORT 默认 8001，而 start-all.ps1 / 各处 uvicorn
    命令都跑 8000；
  · `dsh_bridge.resolve_gate_url` 的来源链里，非 uvicorn 进程（自检脚本 / 单测 / 桌面壳）
    没有 `--port` 可读，于是掉到 `settings.API_PORT` ⇒ 门禁地址被算成没人监听的 8001
    ⇒ spawn 前自检必失败（gate_unreachable）⇒ 内核从不启动，用户看到的是「AI 不会用工具」。

本文件钉住的口径：
  a. 非 uvicorn 进程里 `resolve_gate_url()` 解析出的端口 == start-all.ps1 真的在用的端口；
  b. 配置三层（config.API_PORT / pipeline_config.PORT / backend/.env）互相不许漂移；
  c. 解析出来的地址 `/api/health` 探针真的可达（真后端在跑时；没跑则跳过并留痕）；
  d. 解析 → 探测这条链本身在线（用临时起的 HTTP 服务，不依赖本机后端）。
"""

import asyncio
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import pytest

from app.core import dsh_bridge
from app.core.config import settings as app_settings
from app.core.pipeline_config import settings as pipeline_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
START_ALL = REPO_ROOT / "start-all.ps1"
ENV_FILE = BACKEND_DIR / ".env"


def _start_all_port() -> int:
    """start-all.ps1 里 uvicorn 真正用的端口 —— 这是"真实监听端口"的机器可读真源。"""
    text = START_ALL.read_text(encoding="utf-8", errors="replace")
    ports = {int(m) for m in re.findall(r"--port\s+(\d+)", text)}
    assert len(ports) == 1, f"start-all.ps1 里的 --port 不唯一或读不到：{sorted(ports)}"
    return ports.pop()


def _env_port(name: str) -> int:
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith(name + "="):
            return int(stripped.split("=", 1)[1].strip())
    return 0


def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def test_a_非uvicorn进程解析出的门禁端口就是真实监听端口():
    """a：没有 --port 可读时（脚本 / 自检 / 单测），解析结果必须落在真端口上。"""
    real_port = _start_all_port()
    url, source = dsh_bridge.resolve_gate_url(env={}, argv=[])
    assert url == f"http://127.0.0.1:{real_port}{dsh_bridge.GATE_PATH}", (
        f"非 uvicorn 进程解析出门禁地址 {url!r}（来源 {source}），"
        f"但后端真实监听 {real_port} —— 内核会去打一个没人听的端口"
    )
    assert source != "unresolved"


def test_a2_配置三层与启动脚本不许漂移():
    """b：端口只有 8000 一个真源：config / .env / pipeline_config 与 start-all.ps1 一致。"""
    real_port = _start_all_port()
    assert app_settings.API_PORT == real_port, "app.core.config.API_PORT 与 start-all.ps1 漂了"
    assert pipeline_settings.PORT == real_port, (
        "pipeline_config.PORT 与 start-all.ps1 漂了（python -m app.main 会绑到这个值）"
    )
    assert _env_port("API_PORT") == real_port, "backend/.env 的 API_PORT 与 start-all.ps1 漂了"
    assert _env_port("PORT") == real_port, "backend/.env 的 PORT 与 start-all.ps1 漂了"


def test_a3_门禁路径探针可达_真后端():
    """c：解析出来的地址真的能打通（/api/health 200，/api/agent/authorize 有 HTTP 应答）。"""
    real_port = _start_all_port()
    if not _port_open("127.0.0.1", real_port):
        pytest.skip(f"后端没起在 {real_port}（本用例要真后端；启动后请重跑）")
    probe = asyncio.run(dsh_bridge.probe_gate_url(env={}))
    assert probe.reached, f"门禁自检没打通：{probe.detail}（来源 {probe.source}）"
    assert str(real_port) in probe.base_url, probe.base_url
    # /authorize 是 POST 端点，GET 会被后端回 405 —— 有 HTTP 应答就说明服务在这条路径上活着
    try:
        with urlopen(probe.url, timeout=5.0) as resp:  # noqa: S310 - 只探本机后端
            status = getattr(resp, "status", 200)
    except HTTPError as exc:
        status = exc.code
    except URLError as exc:  # pragma: no cover - 有后端时不该走到这里
        pytest.fail(f"门禁地址打不通：{probe.url} → {exc}")
    assert 200 <= status < 500, f"{probe.url} 回了 {status}（服务在但路径/方法被拒也算可达）"


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server 的约定
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args) -> None:  # 静音
        pass


def test_a4_解析到探测这条链在线_自带后端():
    """d：来源链与探针是同一条地址（临时后端，不依赖本机 8000）。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url, source = dsh_bridge.resolve_gate_url(env={"LZH_BACKEND_PORT": str(port)}, argv=[])
        assert url == f"http://127.0.0.1:{port}{dsh_bridge.GATE_PATH}"
        assert source == dsh_bridge.GATE_PORT_ENV
        probe = asyncio.run(
            dsh_bridge.probe_gate_url(env={"LZH_BACKEND_PORT": str(port)})
        )
        assert probe.reached, probe.detail
        assert str(port) in probe.base_url
    finally:
        server.shutdown()
        server.server_close()

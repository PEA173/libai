"""T-130：门禁地址必须由后端实际监听地址注入，不可达时必须"明确失败"而不是"静默残废"。

本文件先钉插件侧（不依赖进程内 spawn）与配置侧；进程内注入/探测那几条在
dsh_bridge 里，随同一族用例一起留在下面，改动那块时这里必须一起跑。

病史（T-130 实测）：
  · 插件把门禁地址写死 http://127.0.0.1:8000/api/agent/authorize；
  · 后端不在 8000 时，内核工具面照样注册、模型照样调工具，但每条调用都被判
    「门禁不可达 ⇒ 拒绝」，模型于是回「抱歉，我现在无法直接拉取您作品列表」——
    用户看到的是一个残废的 AI，而不是「读取服务连不上」。
"""

import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_INDEX = REPO_ROOT / "dsh" / "lzh-plugin" / "lib" / "index.js"
# 模型/用户都不该看到的内部术语（插件回给工具的文案里一个都不许有）
INTERNAL_TERMS = ("fetch failed", "127.0.0.1", "authorize", "8000", "ECONNREFUSED")

FACE_FILE = REPO_ROOT / "dsh" / "lzh-plugin" / "tool-face.json"


def _face_items() -> list[dict]:
    """工具面契约条目 —— 判据从契约读，别在这里再写死一份数字（那必然和契约漂移）。"""
    face = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    return [item for item in (face.get("tools") or []) if isinstance(item, dict)]


def _declared_face_names() -> list[str]:
    """插件**实际注册**的完整工具面（契约里的 self_gated_tools）。

    为什么不能用 tools[] 数总数：tools[] 只声明梨侧**领域工具**（带 mode=read/write，
    写面在册核对要用它），T-338 起的浏览器 4 个动作（lzh_browser_*）不在其中，却在
    self_gated_tools 里逐条列着 —— 那 11 条才是工具面的全集。T-407 之前本文件按
    tools[] 数出 7 条并与真实工具面比对，工具面一有浏览器动作就整条用例变红。
    """
    face = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    gate = (face.get("gate") or {}).get("kernel_native_gate") or {}
    return [str(name) for name in (gate.get("self_gated_tools") or [])]

def _gateway_face_names() -> list[str]:
    """P0-1 的两枚网关元工具：它们注册在工具面里，但**不在** self_gated_tools
    （内核 P-05 会先按 READ 放行外壳，真正的权限裁决在 execute 端点内层）。"""
    face = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    return [str(item.get("kernel") or "")
            for item in ((face.get("gateway_tools") or {}).get("items") or [])
            if isinstance(item, dict)]

_HARNESS = """
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
const regs = []
const tools = { register: (t) => { regs.push(t) } }
mod.apply({ inject: (_names, cb) => cb({ reflect: { get: () => tools } }) })
const target = regs.find((r) => r.name === 'lzh_query_novels')
const out = await target.execute({})
process.stdout.write(JSON.stringify({ toolCount: regs.length, toolNames: regs.map((r) => r.name), allowed: out.allowed, result: out.result }) + '\\n')
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过插件侧用例（内核侧本来也跑不起来）")
    return node


@pytest.fixture
def run_plugin(tmp_path, monkeypatch):
    """在**干净环境**里跑一次插件：起服务、注册工具面、执行一次只读工具调用。

    环境必须干净：父进程（或 verify 脚本）残留的 LZH_GATE_URL 会让
    「缺地址时的行为」这条用例测不到东西。
    """
    import os
    import subprocess

    harness = tmp_path / "harness.mjs"
    harness.write_text(_HARNESS, encoding="utf-8")

    def _run(**env_overrides):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("LZH_GATE_URL", "LZH_BACKEND_URL", "LZH_BACKEND_PORT", "LZH_TOOLS_URL")
        }
        env.update({k: str(v) for k, v in env_overrides.items()})
        proc = subprocess.run(
            [_node(), str(harness), str(PLUGIN_INDEX)],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",  # 插件日志是 UTF-8；默认按 GBK 解会炸在中文上
            errors="replace",
            timeout=120,
        )
        payload = {}
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line.startswith("{"):
                payload = json.loads(line)
        return payload, proc.stderr, proc.returncode

    return _run


class _GateStub(BaseHTTPRequestHandler):
    """极简门禁/领域端点桩：记下每一次命中，按路径回 allowed。"""

    hits: list = []

    def do_POST(self):  # noqa: N802 - http.server 的固定接口名
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode("utf-8") if length else ""
        type(self).hits.append((self.path, body))
        payload = (
            {"allowed": True, "data": {"count": 4, "items": [{"id": "n1"}]}}
            if self.path.endswith("/novels.list")
            else {"allowed": True}
        )
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_args):  # 让桩静音（默认会往 stderr 打访问日志）
        return


class _HealthStub(BaseHTTPRequestHandler):
    """只回 200 的健康探针桩：证明「自检可达 ⇒ 放行 spawn」用的是真 HTTP。"""

    def do_GET(self):  # noqa: N802 - http.server 的固定接口名
        raw = b'{"status": "ok"}'
        self.send_response(200 if self.path.startswith("/api/health") else 404)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_args):
        return


@pytest.fixture
def health_stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HealthStub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield str(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def gate_stub():
    _GateStub.hits = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _GateStub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ============================================================
# ① 配置侧：门禁地址是配置项，且默认留空（不表态 = 交给实际监听地址）
# ============================================================

def test_门禁地址是配置项且默认留空():
    from app.core.config import Settings, settings

    assert hasattr(settings, "GATE_BASE_URL") and hasattr(settings, "GATE_PORT")
    fresh = Settings(_env_file=None)
    assert fresh.GATE_BASE_URL == ""
    assert fresh.GATE_PORT == 0


def test_门禁地址可被环境变量覆盖(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("GATE_BASE_URL", "http://127.0.0.1:8011")
    monkeypatch.setenv("GATE_PORT", "8011")
    fresh = Settings(_env_file=None)
    assert fresh.GATE_BASE_URL == "http://127.0.0.1:8011"
    assert fresh.GATE_PORT == 8011


# ============================================================
# ② 插件侧（d）：缺注入值不许静默打 8000；给了部署端口就必须用它
# ============================================================

def test_插件源码里不再有硬编码门禁端口():
    """反向验证的静态那一半：把 8000 写回去，这条立刻红。"""
    source = PLUGIN_INDEX.read_text(encoding="utf-8")
    assert "127.0.0.1:8000" not in source
    assert "127.0.0.1:8001" not in source


def test_门禁地址全缺失时插件明确失败而不猜端口(run_plugin):
    payload, stderr, code = run_plugin()
    assert code == 0, stderr
    # 依据 T-142：写面已打开（tool-face.json 的 write_tools 在册写工具）。
    # 判据一个条数都不写死，全部从契约推出来（写死就没法跟着契约走 —— 本用例原先
    # 断言「工具面 = tools[] 的 7 条」，T-338 给插件加了浏览器 4 个动作后真实是 11 条，
    # 口径没跟着改就一直红；T-407 改成对着 self_gated_tools 比）：
    #   · 完整工具面 = 契约 self_gated_tools（领域工具 + 浏览器动作，一条不多一条不少）
    #   · 领域写工具逐条落在梨侧在册写表 DOMAIN_WRITE_TOOLS 里（放开面 ≠ 放开闸）
    #   · 浏览器动作条数 = 梨侧 browser-tools 端点在册动作数（T-338 那 4 个，这里不写 4）
    declared = _declared_face_names()
    domain_kernels = {i["kernel"] for i in _face_items()}
    read_tools = [i for i in _face_items() if i.get("mode") != "write"]
    write_tools = [i for i in _face_items() if i.get("mode") == "write"]
    assert declared, "契约里没有 self_gated_tools：判据无从读起"
    assert domain_kernels <= set(declared), (
        "契约两半对不上：tools[] 里的领域工具必须都在 self_gated_tools 里"
    )
    expected = sorted(set(declared) | set(_gateway_face_names()))
    assert sorted(payload.get("toolNames") or []) == expected, (
        "工具面不许因为缺地址而消失（消失=模型连工具都看不到），也不许多出契约外的工具"
    )
    assert payload["toolCount"] == len(expected), payload["toolCount"]
    # stderr 的自报条数必须和注册表里数出来的一致（日志被改坏也能抓到）
    assert f"tool face = {len(expected)} tools" in stderr, stderr
    from app.api.agent import BROWSER_EXEC_TOOLS, DOMAIN_READ_TOOLS, DOMAIN_WRITE_TOOLS

    missing = [i["domain"] for i in write_tools if i["domain"] not in DOMAIN_WRITE_TOOLS]
    assert not missing, f"写面里的工具不在梨侧在册写表里：{missing}"
    missing_read = [i["domain"] for i in read_tools if i["domain"] not in DOMAIN_READ_TOOLS]
    assert not missing_read, f"只读面里的工具不在梨侧在册读表里：{missing_read}"
    browser_only = [name for name in declared if name not in domain_kernels]
    assert len(browser_only) == len(BROWSER_EXEC_TOOLS), (
        f"浏览器动作面 {sorted(browser_only)} 与梨侧在册动作 {sorted(BROWSER_EXEC_TOOLS)} 对不上"
    )
    assert payload["allowed"] is False
    assert payload["result"] == "未执行：读取服务暂时不可用，请稍后再试"
    for term in INTERNAL_TERMS:
        assert term not in payload["result"], f"回给模型的文案里出现了内部术语 {term!r}"
    # 内部细节必须留在 stderr（诊断靠它）
    assert "门禁地址未配置" in stderr
    assert "unset" in stderr


def test_插件按部署端口推导而不是回落8000(run_plugin, gate_stub):
    payload, stderr, code = run_plugin(LZH_BACKEND_PORT=gate_stub)
    assert code == 0, stderr
    assert payload["allowed"] is True, stderr
    paths = [p for p, _ in _GateStub.hits]
    assert paths == ["/api/agent/authorize", "/api/agent/tools/novels.list"], paths
    assert "count" in payload["result"]


# ============================================================
# ③ 插件侧（e）：门禁不可达时，回给模型的文案必须中性且可复述不出内部术语
# ============================================================

def test_门禁不可达时插件回给模型的文案中性(run_plugin):
    # 端口 1 在本机必然连不上（不给 go 起服务的机会）
    payload, stderr, code = run_plugin(LZH_GATE_URL="http://127.0.0.1:1/api/agent/authorize")
    assert code == 0, stderr
    assert payload["allowed"] is False
    assert payload["result"] == "未执行：读取服务暂时不可用，请稍后再试"
    for term in INTERNAL_TERMS:
        assert term not in payload["result"], f"回给模型的文案里出现了内部术语 {term!r}"
    # 地址与失败原因只进 stderr
    assert "http://127.0.0.1:1/api/agent/authorize" in stderr
    assert "门禁不可达" in stderr

# ============================================================
# ④ 注入链路（a）：后端在**非 8000** 端口 ⇒ spawn 的子进程 env 指向那个端口
# ============================================================

def _can_build_env(dsh_bridge) -> bool:
    """本机是否具备构建 spawn env 的条件（缺密钥/model_config 时跳过而非假绿）。"""
    env, _why = dsh_bridge._build_env(None, "lzh-assistant")
    return env is not None


def test_门禁地址按部署端口进入子进程env(monkeypatch):
    from app.core import dsh_bridge

    for name in ("LZH_GATE_URL", "LZH_BACKEND_URL", "LZH_BACKEND_PORT", "LZH_BACKEND_HOST"):
        monkeypatch.delenv(name, raising=False)
    if not _can_build_env(dsh_bridge):
        pytest.skip("本机缺密钥/模型配置，构建不出 spawn env（与门的地址无关）")
    monkeypatch.setenv("LZH_BACKEND_PORT", "8011")
    env, why = dsh_bridge._build_env(None, "lzh-assistant")
    assert env is not None, why
    assert env["LZH_GATE_URL"] == "http://127.0.0.1:8011/api/agent/authorize", env["LZH_GATE_URL"]
    # 门禁身份与地址是同一次 env 构建的两半，不许互相覆盖
    assert env["LZH_PROFILE"] == "lzh-assistant"


def test_门禁地址从uvicorn实际监听端口推导(monkeypatch):
    from app.core import dsh_bridge

    url, source = dsh_bridge.resolve_gate_url(env={}, argv=["uvicorn", "app.main:app", "--port", "8013"])
    assert url == "http://127.0.0.1:8013/api/agent/authorize"
    assert source == "uvicorn --port"
    url, source = dsh_bridge.resolve_gate_url(env={}, argv=["-m", "uvicorn", "app.main:app", "--port=8014"])
    assert url == "http://127.0.0.1:8014/api/agent/authorize"
    # 显式地址优先于一切：verify 脚本就是这么用的
    url, source = dsh_bridge.resolve_gate_url(
        env={"LZH_GATE_URL": "http://127.0.0.1:8015/api/agent/authorize"},
        argv=["uvicorn", "--port", "8000"],
    )
    assert url == "http://127.0.0.1:8015/api/agent/authorize"
    assert source == "LZH_GATE_URL"


@pytest.mark.asyncio
async def test_门禁地址真的进了spawn的系统调用(monkeypatch):
    """桩 spawn：断言 create_subprocess_exec 收到的 env 是 8011，不是 8000。"""
    from app.core import dsh_bridge

    for name in ("LZH_GATE_URL", "LZH_BACKEND_URL", "LZH_BACKEND_PORT", "LZH_BACKEND_HOST"):
        monkeypatch.delenv(name, raising=False)
    if not _can_build_env(dsh_bridge):
        pytest.skip("本机缺密钥/模型配置，构建不出 spawn env（与门的地址无关）")
    monkeypatch.setenv("LZH_BACKEND_PORT", "8011")
    monkeypatch.setattr(dsh_bridge, "dsh_available", lambda profile=None: (True, "测试桩：可启动"))

    captured = {}

    class _FakeProc:
        returncode = 0
        pid = 424242

        async def communicate(self):
            return b"ok", b"[lzh-plugin] tool face = 5 tools"

    async def _fake_spawn(*cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        return _FakeProc()

    monkeypatch.setattr(dsh_bridge.asyncio, "create_subprocess_exec", _fake_spawn)
    result = await dsh_bridge.run_dsh_task(
        "你好", profile="lzh-brain", gate_profile="lzh-assistant", timeout_s=5.0
    )
    assert captured, f"没有发生 spawn（{result.status}：{result.reason}）"
    assert captured["env"]["LZH_GATE_URL"] == "http://127.0.0.1:8011/api/agent/authorize"
    assert captured["env"]["LZH_PROFILE"] == "lzh-assistant"


# ============================================================
# ⑤ spawn 前自检（b / c）：探不通就不 spawn；探通了才 spawn
# ============================================================

def _open_caps(dsh_bridge):
    return tuple(
        dsh_bridge.DshCapability(key, label, True, "测试桩：已接通")
        for key, label in (
            ("tool_whitelist", "① 工具面白名单"),
            ("permission_gate", "② 权限档位与确认门"),
            ("domain_endpoints", "③ 领域工具端点"),
            ("credentials_routes", "④ 凭据注入与路由生成"),
        )
    )


@pytest.fixture
def _no_ambient_gate(monkeypatch):
    for name in ("LZH_GATE_URL", "LZH_BACKEND_URL", "LZH_BACKEND_PORT", "LZH_BACKEND_HOST"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.asyncio
async def test_门禁不可达时不spawn并返回结构化错误(monkeypatch, _no_ambient_gate):
    """反向验证：把 spawn 前自检去掉，这条必须红（spawn 会被调用）。"""
    from app.core import dsh_bridge

    # 端口 1 在本机必然连不上
    monkeypatch.setenv("LZH_BACKEND_PORT", "1")
    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kw: _open_caps(dsh_bridge))
    spawned = []

    async def _no_spawn(prompt, **kwargs):
        spawned.append(prompt)
        raise AssertionError("门禁不可达时不许启动内核")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _no_spawn)
    result = await dsh_bridge.run_assistant_task("列出我的作品", tier="global", timeout_s=5.0)

    assert spawned == [], "门禁不可达却发生了 spawn"
    assert result.ok is False
    assert result.status == dsh_bridge.STATUS_GATE_UNREACHABLE == "gate_unreachable"
    assert result.gate_url == "http://127.0.0.1:1/api/agent/authorize"
    assert result.gate_reached is False
    # 内部原因（地址/异常名）只放在结构化字段与 reason 里，供日志与 engine 字段读
    assert "门禁不可达" in result.reason
    assert "127.0.0.1:1" in result.reason
    assert result.text == ""


@pytest.mark.asyncio
async def test_门禁可达时正常spawn且结果带探测明细(monkeypatch, _no_ambient_gate, health_stub):
    """既有路径不回归：门禁活着 ⇒ 一次 spawn、gate_reached=True。"""
    from app.core import dsh_bridge

    monkeypatch.setenv("LZH_BACKEND_PORT", health_stub)
    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kw: _open_caps(dsh_bridge))
    spawned = []

    async def _fake_run(prompt, **kwargs):
        spawned.append(kwargs)
        return dsh_bridge.DshResult(ok=True, status="ok", text="好的", exit_code=0)

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _fake_run)
    result = await dsh_bridge.run_assistant_task("列出我的作品", tier="global", timeout_s=5.0)

    assert len(spawned) == 1
    assert result.ok is True
    assert result.gate_reached is True
    assert result.gate_url == f"http://127.0.0.1:{health_stub}/api/agent/authorize"
    assert "/api/health" in result.gate_detail


# ============================================================
# ⑥ 用户可见那句（从接口返回里取）：门禁不通 ≠ AI 坏了
# ============================================================

def test_门禁不通时用户看到的是读取服务不可用():
    from app.api import ai as ai_api
    from app.core import dsh_bridge

    gate = {
        "url": "http://127.0.0.1:1/api/agent/authorize",
        "reached": False,
        "detail": "http://127.0.0.1:1/api/health → URLError: [Errno 111] Connection refused",
    }
    body = ai_api._engine_error_response(
        dsh_bridge.STATUS_GATE_UNREACHABLE,
        "门禁不可达（http://127.0.0.1:1/api/agent/authorize）：URLError",
        (),
        (),
        gate=gate,
    )
    assert body["success"] is False
    assert body["msg"] == "读取服务暂时不可用，请稍后再试"
    for term in ("fetch failed", "127.0.0.1", "authorize", "gate_unreachable", "URLError"):
        assert term not in body["msg"]
    # 明细进 engine 字段，不进 msg
    assert body["engine"]["status"] == "gate_unreachable"
    assert body["engine"]["gate"]["reached"] is False
    assert "127.0.0.1:1" in body["engine"]["gate"]["url"]
    # 其它状态的用户文案不受影响
    other = ai_api._engine_error_response("timeout", "超时 110s")
    assert other["msg"] == "AI 服务暂时不可用，请稍后再试"

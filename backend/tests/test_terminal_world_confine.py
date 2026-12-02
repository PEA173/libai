"""P1-8：terminal 统一到可插拔执行世界（confine 接缝）。

覆盖：
1. local provider：正常命令 + cwd（provider 级）+ 经注册表路由（结果形状/世界标记）；
2. 权限矩阵：read-only / workspace-write / danger-full-access 的允许与拒绝
   （local 用真实安全命令；sandbox 用注入 runner 断言 ACL mode 映射，不依赖 node）；
3. 超时：provider 级与被注册表路由后都不挂死，且返回 terminal 既有 timeout 形状；
4. provider 缺失/未 boot：回退旧实现且回退原因可观测；
5. 流式：stdout/stderr 分块回调的顺序与真实时间间隔；
6. 能力级门禁：allow_terminal=False 与危险命令在起进程前拦下。

不启动真实服务器、不占用 8000 端口。
"""

import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from app.core.agent_tool_registry import (
    AgentToolRegistry,
    _select_confine_provider,
    _terminal_policy,
)
from app.core.capability_seams import (
    ConfineRequest,
    Consumer,
    LocalConfine,
    SandboxConfine,
    SeamRegistry,
    ServiceDefinition,
    ServiceProvider,
    build_default_registry,
)


def _patch_seams(monkeypatch, seams) -> None:
    """把 confine 解析点钉在这份注册表上。

    Step 5（T-290）删掉了内核接缝那一层：生产路径恒为「没有接缝宿主」，所以契约测试
    只能把接缝装在本地的解析点上（LocalConfine / SandboxConfine 仍是活代码）。
    """
    from app.core import agent_tool_registry as tool_registry

    def _resolve():
        world = str(getattr(seams, "world", "") or "")
        if not seams.has_provider("confine"):
            return world, seams, None, "no-confine-provider"
        return world, seams, seams.get("confine"), ""

    monkeypatch.setattr(tool_registry, "_resolve_confine_seam", _resolve)


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------


def _init_policy_db(db_path: Path, allow_terminal: bool) -> None:
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps({"allow_terminal": allow_terminal}),),
        )


@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    """隔离的 agent_security_policy 库；默认 allow_terminal=True。"""
    db_path = tmp_path / "app.db"
    _init_policy_db(db_path, True)
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)
    return db_path


@pytest.fixture
def fake_kernel(monkeypatch):
    """把接缝注册表钉到本地解析点上（不 boot 任何插件树）。"""
    seams = build_default_registry()
    _patch_seams(monkeypatch, seams)
    return seams


@pytest.fixture
def terminal_entry(monkeypatch):
    """terminal 工具元数据 + 可替换的旧实现探针。"""

    async def legacy_probe(command: str = "", **kwargs):
        return {"success": True, "legacy_probe": command, "stdout": "", "stderr": "", "returncode": 0}

    entry = {
        "name": "terminal",
        "description": "test terminal",
        "func": legacy_probe,
        "schema": {"type": "object", "properties": {"command": {"type": "string"}}},
        "category": "terminal",
        "is_async": True,
        "permission_level": "SYSTEM",
        "server_name": None,
        "capability": None,
        "timeout": None,
        "thread_safe": False,
    }
    monkeypatch.setitem(AgentToolRegistry._registry, "terminal", entry)
    return entry


class _FakeSandboxConfine(SandboxConfine):
    """确定性 sandbox provider：不碰 node，只记录 ACL payload。"""

    def __init__(self, calls: list, returncode: int = 0):
        super().__init__(runner=self._runner)
        self.calls = calls
        self._returncode = returncode

    def available(self) -> bool:  # noqa: D102 - 测试替身
        return True

    def _runner(self, payload):
        self.calls.append(payload)
        return {
            "returncode": self._returncode,
            "stdout": f"acl-mode={payload['mode']}",
            "stderr": "" if self._returncode == 0 else "denied",
        }


def _replace_confine_provider(seams: SeamRegistry, world: str, impl) -> None:
    seams.provide(
        ServiceProvider(
            name=f"test-confine-{world}",
            definition="confine",
            world=world,
            impl=impl,
            description="test provider",
        )
    )


# ---------------------------------------------------------------------------
# 1. local provider：命令 + cwd
# ---------------------------------------------------------------------------


def test_local_confine_runs_command_with_cwd(tmp_path):
    result = LocalConfine().confine(
        ConfineRequest(
            argv=(sys.executable, "-c", "import os, sys; sys.stdout.write(os.getcwd())"),
            cwd=str(tmp_path),
            timeout=30,
            policy="danger-full-access",
        )
    )
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()).resolve() == tmp_path.resolve()
    assert result.denied == ""
    assert result.confined is False
    assert result.world == "local"
    assert result.policy == "danger-full-access"


async def test_terminal_tool_routed_through_local_confine(policy_db, fake_kernel, terminal_entry):
    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo terminal-world-ok"})
    assert result["success"] is True, result
    assert "terminal-world-ok" in result["stdout"]
    assert result["returncode"] == 0
    assert result["execution_world"] == "local"
    assert result["confine_provider"] == "local-confine"
    assert result["confined"] is False
    # 旧实现不应被执行（探针字段不存在）
    assert "legacy_probe" not in result


async def test_terminal_routed_respects_trusted_workdir(tmp_path, policy_db, fake_kernel, terminal_entry):
    from app.core.paths import DATA_DIR

    workdir = DATA_DIR / "confine-cwd-probe"
    workdir.mkdir(parents=True, exist_ok=True)
    result = await AgentToolRegistry.execute_tool(
        "terminal",
        {
            "command": f'"{sys.executable}" -c "import os, sys; sys.stdout.write(os.getcwd())"',
            "workdir": str(workdir),
        },
    )
    assert result["success"] is True, result
    assert Path(result["stdout"].strip()).resolve() == workdir.resolve()
    assert Path(result["workdir"]).resolve() == workdir.resolve()


# ---------------------------------------------------------------------------
# 2. 权限矩阵：read-only / workspace-write / danger-full-access
# ---------------------------------------------------------------------------


def test_local_read_only_allows_read_and_denies_mutation(tmp_path):
    provider = LocalConfine()
    ok = provider.confine(
        ConfineRequest(argv=("echo read-only-ok",), shell=True, timeout=15, policy="read-only")
    )
    assert ok.returncode == 0 and "read-only-ok" in ok.stdout

    target = tmp_path / "readonly-must-not-exist.txt"
    target_posix = str(target).replace("\\", "/")
    denied = provider.confine(
        ConfineRequest(
            argv=(sys.executable, "-c", f"open(r'{target_posix}', 'w').write('x')"),
            timeout=15,
            policy="read-only",
        )
    )
    assert denied.returncode == 126
    assert "read-only" in denied.denied
    assert not target.exists(), "read-only 策略下不得产生写副作用"


@pytest.mark.parametrize("policy", ["workspace-write", "danger-full-access"])
def test_local_mutating_policy_allows_workspace_write(tmp_path, policy):
    target = tmp_path / f"written-{policy}.txt"
    target_posix = str(target).replace("\\", "/")
    result = LocalConfine().confine(
        ConfineRequest(
            argv=(sys.executable, "-c", f"open(r'{target_posix}', 'w').write('ok')"),
            timeout=15,
            policy=policy,
        )
    )
    assert result.returncode == 0, result.stderr
    assert target.read_text(encoding="utf-8") == "ok"


def test_sandbox_policy_matrix_maps_acl_modes_and_denies_full_access():
    calls: list = []
    provider = _FakeSandboxConfine(calls)

    read_only = provider.confine(
        ConfineRequest(argv=("echo hi",), shell=True, timeout=15, policy="read-only")
    )
    workspace = provider.confine(
        ConfineRequest(argv=("echo hi",), shell=True, timeout=15, policy="workspace-write")
    )
    full = provider.confine(
        ConfineRequest(argv=("echo hi",), shell=True, timeout=15, policy="danger-full-access")
    )

    assert [payload["mode"] for payload in calls] == ["read-only", "workspace-write"]
    assert read_only.confined is True and read_only.returncode == 0
    assert workspace.confined is True and workspace.returncode == 0
    assert full.returncode == 126 and "danger-full-access" in full.denied
    assert len(calls) == 2, "danger-full-access 必须在起进程前拒绝"


async def test_restricted_policy_routes_terminal_to_sandbox_world(
    policy_db, fake_kernel, terminal_entry, monkeypatch
):
    calls: list = []
    _replace_confine_provider(fake_kernel, "sandbox", _FakeSandboxConfine(calls))
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", "read-only")

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo acl-route"})
    assert result["success"] is True, result
    assert result["execution_world"] == "sandbox"
    assert result["confine_provider"] == "sandbox-confine"
    assert result["confined"] is True
    assert calls and calls[0]["mode"] == "read-only"


async def test_sandbox_world_danger_policy_fails_closed(
    policy_db, fake_kernel, terminal_entry, monkeypatch
):
    calls: list = []
    _replace_confine_provider(fake_kernel, "sandbox", _FakeSandboxConfine(calls))
    fake_kernel.set_world("sandbox")
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", "danger-full-access")

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo nope"})
    assert result["success"] is False
    assert result["blocked"] is True
    assert "danger-full-access" in result["error"]
    assert calls == [], "sandbox 世界不支持 full-access，不得偷偷起进程"


async def test_sandbox_world_without_acl_provider_does_not_fall_back_to_host(
    policy_db, fake_kernel, terminal_entry
):
    class _Unavailable(SandboxConfine):
        def available(self) -> bool:
            return False

    _replace_confine_provider(fake_kernel, "sandbox", _Unavailable())
    fake_kernel.set_world("sandbox")

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo escape"})
    assert result["success"] is False
    assert result["blocked"] is True
    assert result["confine_fallback"] == "acl-unavailable"
    assert "拒绝回退本机" in result["error"]


# ---------------------------------------------------------------------------
# 3. 超时 / 不挂死
# ---------------------------------------------------------------------------


def test_local_confine_timeout_kills_without_hanging():
    started = time.monotonic()
    result = LocalConfine().confine(
        ConfineRequest(
            argv=(sys.executable, "-c", "import time; time.sleep(20)"),
            timeout=1,
            policy="danger-full-access",
        )
    )
    elapsed = time.monotonic() - started
    assert result.timed_out is True
    assert result.returncode == 124
    assert elapsed < 10, f"超时回收过慢: {elapsed:.1f}s"


async def test_terminal_tool_timeout_returns_terminal_shape(policy_db, fake_kernel, terminal_entry):
    started = time.monotonic()
    result = await AgentToolRegistry.execute_tool(
        "terminal",
        {"command": f'"{sys.executable}" -c "import time; time.sleep(20)"', "timeout": 5},
    )
    elapsed = time.monotonic() - started
    assert result["success"] is False
    assert result.get("timeout") is True
    assert result.get("side_effect_uncertain") is True
    assert result["returncode"] == -1
    assert elapsed < 15, f"路由后的超时未及时返回: {elapsed:.1f}s"


# ---------------------------------------------------------------------------
# 4. provider 缺失 / 未 boot：回退旧实现且可观测
# ---------------------------------------------------------------------------


async def test_missing_seams_falls_back_to_legacy(monkeypatch, terminal_entry):
    from app.core import agent_tool_registry as tool_registry

    monkeypatch.setattr(tool_registry, "_resolve_confine_seam", lambda: ("", None, None, "no-kernel-context"))

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo legacy"})
    assert result["success"] is True
    assert result["legacy_probe"] == "echo legacy"
    assert result["execution_world"] == "legacy"
    assert result["confine_fallback"] == "no-kernel-context"


async def test_registry_without_confine_provider_falls_back(monkeypatch, terminal_entry):
    seams = SeamRegistry()
    seams.define(ServiceDefinition("fs", ("read_text",), "文件系统"))
    seams.provide(ServiceProvider("local-fs", "fs", "local", object()))
    seams.consume(Consumer("fs_read", "fs", "测试消费者"))

    _patch_seams(monkeypatch, seams)

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo legacy2"})
    assert result["legacy_probe"] == "echo legacy2"
    assert result["confine_fallback"] == "no-confine-provider"


# ---------------------------------------------------------------------------
# 5. 流式：分块顺序 + 真实增量间隔
# ---------------------------------------------------------------------------


def test_local_confine_streams_stdout_and_stderr_chunks_in_order():
    chunks: list = []
    arrivals: list = []

    def _on_chunk(stream_name: str, text: str) -> None:
        chunks.append((stream_name, text))
        arrivals.append(time.monotonic())

    script = (
        "import sys, time;"
        "sys.stdout.write('CHUNK_1\\n'); sys.stdout.flush();"
        "time.sleep(0.3);"
        "sys.stdout.write('CHUNK_2\\n'); sys.stdout.flush();"
        "sys.stderr.write('ERR_1\\n'); sys.stderr.flush()"
    )
    result = LocalConfine().confine(
        ConfineRequest(
            argv=(sys.executable, "-c", script),
            timeout=20,
            policy="danger-full-access",
            on_chunk=_on_chunk,
        )
    )

    assert result.returncode == 0, result.stderr
    stdout_texts = [text.strip() for stream, text in chunks if stream == "stdout"]
    assert stdout_texts == ["CHUNK_1", "CHUNK_2"], f"stdout 分块顺序错误: {stdout_texts}"
    assert any(stream == "stderr" and "ERR_1" in text for stream, text in chunks)
    assert arrivals[-1] - arrivals[0] >= 0.2, "分块必须是增量到达，而不是结束时一次性吐出"
    assert result.streaming is True
    assert result.stdout.index("CHUNK_1") < result.stdout.index("CHUNK_2")
    assert "CHUNK_1" in result.stdout and "CHUNK_2" in result.stdout


# ---------------------------------------------------------------------------
# 6. 能力门禁：allow_terminal / 危险命令在起进程前拦下
# ---------------------------------------------------------------------------


async def test_allow_terminal_false_blocks_before_provider(
    tmp_path, monkeypatch, fake_kernel, terminal_entry
):
    db_path = tmp_path / "disabled.db"
    _init_policy_db(db_path, False)
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    calls: list = []
    _replace_confine_provider(fake_kernel, "sandbox", _FakeSandboxConfine(calls))
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", "read-only")

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo blocked"})
    assert result["success"] is False
    assert result["blocked"] is True
    assert "allow_terminal=False" in result["error"]
    assert calls == [], "权限门必须先于执行世界"


async def test_destructive_command_blocked_before_provider(
    policy_db, fake_kernel, terminal_entry, monkeypatch
):
    calls: list = []
    _replace_confine_provider(fake_kernel, "sandbox", _FakeSandboxConfine(calls))
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", "read-only")

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "format c:"})
    assert result["success"] is False
    assert result["blocked"] is True
    assert "危险命令" in result["error"] or "安全拦截" in result["error"]
    assert calls == [], "危险命令不得进入执行世界"


# ---------------------------------------------------------------------------
# 7. 接缝三角与默认策略
# ---------------------------------------------------------------------------


def test_confine_seam_is_complete_and_exposes_local_provider():
    seams = build_default_registry()
    assert "confine" in seams.complete_seams()
    provider = seams.provider_of("confine")
    assert provider.name == "local-confine"
    assert provider.world == "local"
    caps = provider.impl.capabilities()
    assert caps["supports_streaming"] is True
    assert "danger-full-access" in caps["policies"]
    assert seams.provider_for_world("confine", "sandbox").capabilities()["confined"] is True


def test_default_policy_keeps_local_full_access_and_sandbox_read_only(monkeypatch):
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)
    assert _terminal_policy("local") == "danger-full-access"
    assert _terminal_policy("sandbox") == "read-only"


# ---------------------------------------------------------------------------
# 8. fail-closed（T-074）：受限策略 + ACL 不可用 ⇒ 拒绝执行，绝不降级本机
#    三种组合：受限策略+ACL不可用（拒绝）/ 受限策略+ACL可用（走 sandbox）/
#    danger-full-access（仍走 local，且不触发 ACL 探针）
# ---------------------------------------------------------------------------


class _UnavailableSandbox(SandboxConfine):
    """ACL 受限执行世界不可用的 provider（与生产同一条判定：available() False）。"""

    def available(self) -> bool:  # noqa: D102 - 测试替身
        return False


def test_select_confine_provider_matrix_fails_closed_without_acl(fake_kernel):
    """矩阵口径：local+受限策略无 ACL ⇒ provider=None（拒绝）；local+全权 ⇒ 仍是本机。"""
    _replace_confine_provider(fake_kernel, "sandbox", _UnavailableSandbox())

    provider, provider_world, fallback, limitations = _select_confine_provider(
        "local", fake_kernel, "read-only"
    )
    assert provider is None, "ACL 不可用时受限策略不许拿到任何本机 provider"
    assert fallback == "acl-unavailable"
    assert limitations == [], "不再用 limitation 给降级打标签：降级本身被删掉了"

    provider, provider_world, fallback, limitations = _select_confine_provider(
        "local", fake_kernel, "danger-full-access"
    )
    assert provider is fake_kernel.get("confine")
    assert provider_world == "local"
    assert fallback == ""


def test_select_confine_provider_without_sandbox_world_fails_closed():
    """连 sandbox 执行世界都没有 ⇒ 同样拒绝（fallback 标 no-sandbox-provider）。"""
    seams = SeamRegistry()
    seams.define(ServiceDefinition("confine", ("confine",), "执行世界"))
    seams.provide(ServiceProvider("local-confine", "confine", "local", LocalConfine()))
    seams.consume(Consumer("terminal", "confine", "终端"))

    provider, provider_world, fallback, limitations = _select_confine_provider(
        "local", seams, "workspace-write"
    )
    assert provider is None
    assert fallback == "no-sandbox-provider"
    assert limitations == []


@pytest.mark.parametrize("policy", ["read-only", "workspace-write"])
async def test_restricted_policy_without_acl_is_denied_not_downgraded(
    policy, tmp_path, policy_db, fake_kernel, terminal_entry, monkeypatch
):
    """受限策略 + ACL 不可用 ⇒ blocked 结果；命令不得以未隔离方式在本机真跑。"""
    _replace_confine_provider(fake_kernel, "sandbox", _UnavailableSandbox())
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", policy)

    marker = tmp_path / f"must-not-exist-{policy}.txt"
    marker_posix = str(marker).replace("\\", "/")
    command = '"{py}" -c "open(r\'{marker}\',\'w\').write(\'ok\')"'.format(
        py=sys.executable, marker=marker_posix
    )
    result = await AgentToolRegistry.execute_tool("terminal", {"command": command})

    assert result["success"] is False
    assert result["blocked"] is True
    assert result["returncode"] == -1
    assert result["confine_fallback"] == "acl-unavailable"
    assert result["confine_policy"] == policy
    assert result["confined"] is False
    assert "受限策略" in result["error"], result["error"]
    assert "不会降级为本机执行" in result["error"], result["error"]
    assert "legacy_probe" not in result, "拒绝就是拒绝：不许转投旧本机实现"
    assert not marker.exists(), "受限策略在 ACL 不可用时不得产生本机执行副作用"


@pytest.mark.parametrize(
    "policy,acl_mode", [("read-only", "read-only"), ("workspace-write", "workspace-write")]
)
async def test_restricted_policy_with_acl_uses_sandbox_provider(
    policy, acl_mode, policy_db, fake_kernel, terminal_entry, monkeypatch
):
    """受限策略 + ACL 可用 ⇒ 真走 sandbox provider，且 ACL mode 与策略一致。"""
    calls: list = []
    _replace_confine_provider(fake_kernel, "sandbox", _FakeSandboxConfine(calls))
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", policy)

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo acl-ok"})

    assert result["success"] is True, result
    assert result["execution_world"] == "sandbox"
    assert result["confine_provider"] == "sandbox-confine"
    assert result["confined"] is True
    assert result["confine_policy"] == policy
    assert len(calls) == 1 and calls[0]["mode"] == acl_mode
    notes = " ".join(result.get("limitations") or [])
    assert "未真正隔离" not in notes and "回退本机" not in notes, (
        f"真走 ACL 就不该留'降级本机'的尾巴: {notes}"
    )


async def test_danger_full_access_stays_local_and_never_probes_acl(
    policy_db, fake_kernel, terminal_entry, monkeypatch
):
    """danger-full-access（local 默认）行为不变：仍走 local，且不触发 ACL 可用性探针。"""
    probes: list = []

    def _probe(*args, **kwargs):
        probes.append(args)
        return False, "stub：danger-full-access 不该调用 ACL 探针"

    monkeypatch.setattr("app.core.capability_seams.probe_acl_import", _probe)
    monkeypatch.setattr(
        "app.core.capability_seams.resolve_acl_module_path",
        lambda: (Path(__file__).resolve(), ""),
    )
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)

    result = await AgentToolRegistry.execute_tool("terminal", {"command": "echo local-ok"})

    assert result["success"] is True, result
    assert "local-ok" in result["stdout"]
    assert result["execution_world"] == "local"
    assert result["confine_provider"] == "local-confine"
    assert result["confined"] is False
    assert probes == [], "danger-full-access 不该触发 ACL 可用性探针（默认路径不许变慢/变脆）"

# ---------------------------------------------------------------------------
# 9. fail-closed（T-075）：另外两处"受限策略静默降级"入口的封堵
#    A. 注册表：未 boot / 无 confine provider 时，受限策略必须拒绝（不许回退本机）
#    B. HTTP 层：/api/terminal/* 也必须受 confine 策略约束（面板走的就是这里）
#    证据口径：命令是"在本机写 marker 文件"，断言 marker 不存在 = 命令真的没跑。
# ---------------------------------------------------------------------------


@pytest.fixture
def real_terminal_entry(monkeypatch):
    """terminal 工具的旧实现换成真的 terminal_execute：一旦回退就真起本机进程（副作用可测）。"""
    from app.core.creative_crud_tools import terminal_execute

    entry = {
        "name": "terminal",
        "description": "test terminal (real legacy impl)",
        "func": terminal_execute,
        "schema": {"type": "object", "properties": {"command": {"type": "string"}}},
        "category": "terminal",
        "is_async": True,
        "permission_level": "SYSTEM",
        "server_name": None,
        "capability": None,
        "timeout": None,
        "thread_safe": False,
    }
    monkeypatch.setitem(AgentToolRegistry._registry, "terminal", entry)
    return entry


def _marker_command(marker: Path) -> str:
    """一条"真的会写本机文件"的命令：跑到了就留证据。"""
    script = "open(r'{m}','w').write('ok')".format(m=marker.as_posix())
    return '"{py}" -c "{script}"'.format(py=sys.executable, script=script)


async def _execute_http(command: str, actor: str = "user") -> dict:
    from app.api import terminal as terminal_api

    return await terminal_api.execute_command(
        terminal_api.TerminalExecuteRequest(command=command, actor=actor, timeout=60)
    )


async def _stream_http_events(command: str, actor: str = "user") -> list:
    import json as _json

    from app.api import terminal as terminal_api

    resp = await terminal_api.stream_execute_command(
        terminal_api.TerminalExecuteRequest(command=command, actor=actor, timeout=60)
    )
    events: list = []
    async for chunk in resp.body_iterator:
        text = chunk.decode("utf-8") if isinstance(chunk, (bytes, bytearray)) else str(chunk)
        for line in text.splitlines():
            if line.startswith("data: "):
                events.append(_json.loads(line[len("data: "):]))
    return events


def _no_seams(monkeypatch) -> None:
    from app.core import agent_tool_registry as tool_registry

    monkeypatch.setattr(tool_registry, "_resolve_confine_seam", lambda: ("", None, None, "no-kernel-context"))


def _seams_without_confine(monkeypatch) -> None:
    seams = SeamRegistry()
    seams.define(ServiceDefinition("fs", ("read_text",), "文件系统"))
    seams.provide(ServiceProvider("local-fs", "fs", "local", object()))
    seams.consume(Consumer("fs_read", "fs", "测试消费者"))
    _patch_seams(monkeypatch, seams)


@pytest.mark.parametrize(
    "fallback,policy",
    [
        ("no-kernel-context", "read-only"),
        ("no-kernel-context", "workspace-write"),
        ("no-confine-provider", "read-only"),
    ],
)
async def test_missing_confine_provider_with_restricted_policy_is_blocked(
    fallback, policy, tmp_path, policy_db, real_terminal_entry, monkeypatch
):
    """缺口 A：没有 confine provider 时，受限策略 != danger-full-access ⇒ 拒绝，且命令真没跑。"""
    if fallback == "no-kernel-context":
        _no_seams(monkeypatch)
    else:
        _seams_without_confine(monkeypatch)
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", policy)

    marker = tmp_path / f"must-not-exist-gapA-{fallback}-{policy}.txt"
    result = await AgentToolRegistry.execute_tool(
        "terminal", {"command": _marker_command(marker)}
    )

    assert result["success"] is False, result
    assert result["blocked"] is True
    assert result["returncode"] == -1
    assert result["confine_fallback"] == fallback
    assert result["confine_policy"] == policy
    assert result["confined"] is False
    assert "受限策略" in result["error"], result["error"]
    assert "不会降级为本机执行" in result["error"], result["error"]
    assert not marker.exists(), "受限策略在无 confine world 时不得产生本机执行副作用"


async def test_missing_confine_provider_with_default_policy_still_runs_legacy(
    tmp_path, policy_db, real_terminal_entry, monkeypatch
):
    """对照组：默认 danger-full-access ⇒ 旧本机实现照旧真跑（证明上面的 marker 断言不是空转）。"""
    _no_seams(monkeypatch)
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)

    marker = tmp_path / "control-danger-full-access.txt"
    result = await AgentToolRegistry.execute_tool(
        "terminal", {"command": _marker_command(marker)}
    )

    assert result["success"] is True, result
    assert result["execution_world"] == "legacy"
    assert result["confine_fallback"] == "no-kernel-context"
    assert marker.exists(), "对照组必须真的在本机跑出副作用"


@pytest.mark.parametrize("policy", ["read-only", "workspace-write"])
async def test_http_execute_restricted_policy_without_acl_is_blocked(
    policy, tmp_path, policy_db, fake_kernel, monkeypatch
):
    """缺口 B：面板走的 HTTP /execute 在受限策略 + ACL 不可用 ⇒ 拒绝，且命令真没跑。"""
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", policy)

    marker = tmp_path / f"must-not-exist-gapB-http-{policy}.txt"
    result = await _execute_http(_marker_command(marker))

    assert result["success"] is False, result
    assert result["blocked"] is True
    assert result["execution_world"] == "local"
    assert result["confine_policy"] == policy
    assert result["confine_fallback"] == "acl-unavailable"
    assert result["confined"] is False
    assert "不会降级为本机执行" in result["error"], result["error"]
    assert not marker.exists(), "HTTP 受限策略在 ACL 不可用时不得产生本机执行副作用"


async def test_http_stream_execute_restricted_policy_without_acl_is_blocked(
    tmp_path, policy_db, fake_kernel, monkeypatch
):
    """缺口 B：SSE /stream-execute 同样拒绝，且 end 事件里能看出真实执行世界。"""
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", "read-only")

    marker = tmp_path / "must-not-exist-gapB-stream.txt"
    events = await _stream_http_events(_marker_command(marker))

    ends = [e for e in events if e.get("type") == "end"]
    assert ends, events
    result = ends[-1]["result"]
    assert result["success"] is False, result
    assert result["blocked"] is True
    assert result["confine_policy"] == "read-only"
    assert result["confined"] is False
    assert result["execution_world"] == "local"
    assert not marker.exists(), "SSE 受限策略在 ACL 不可用时不得产生本机执行副作用"


async def test_http_execute_restricted_policy_uses_acl_world(
    policy_db, fake_kernel, monkeypatch
):
    """缺口 B 方案 1 的正面证据：ACL 可用时 HTTP 真的按策略在 sandbox 世界执行。"""
    calls: list = []
    _replace_confine_provider(fake_kernel, "sandbox", _FakeSandboxConfine(calls))
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", "read-only")

    result = await _execute_http("echo http-acl-ok")

    assert result["success"] is True, result
    assert result["execution_world"] == "sandbox"
    assert result["confine_provider"] == "sandbox-confine"
    assert result["confined"] is True
    assert result["confine_policy"] == "read-only"
    assert calls and calls[0]["mode"] == "read-only"


async def test_http_execute_danger_full_access_keeps_legacy_world(
    tmp_path, policy_db, fake_kernel, monkeypatch
):
    """缺口 B 行为不变：默认 danger-full-access 仍走旧本机实现（进程注册表/终止按钮不受影响）。"""
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)

    marker = tmp_path / "control-http-danger-full-access.txt"
    result = await _execute_http(_marker_command(marker))

    assert result["success"] is True, result
    assert result["execution_world"] == "legacy"
    assert result["confine_policy"] == "danger-full-access"
    assert result["confined"] is False
    assert marker.exists(), "全权策略下 HTTP 终端必须照旧真跑"



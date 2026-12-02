"""
T-076 — MCP 服务端（stdio）起进程必须受 confine 策略约束。

覆盖点：
  1. 受限策略（TERMINAL_CONFINE_POLICY=read-only）下 StdioTransport 直接拒绝，
     且 asyncio.create_subprocess_exec 从未被调用（测试替身断言）。
  2. 同一策略下用一个无害命令写 marker 文件，断言 marker 不存在（真实无进程启动）。
  3. 插件 manifest 激活 / AI 热部署 / 启动自动加载 这三条绕开 HTTP 的入口
     共用 MCPClientManager.connect 汇聚点，同样不起进程。
  4. HTTP 入口：POST /api/mcp/servers 与 /test-connection 在受限策略下拒绝，
     配置不落盘、进程不起。
  5. 默认（未设置策略）行为不变：策略为 danger-full-access，起进程被放行。
"""

import asyncio
import sys

import pytest
from httpx import AsyncClient, ASGITransport

from app.core.mcp_manager import (
    MCPClientManager,
    MCPServerConfig,
    MCPSpawnDenied,
    StdioTransport,
    TransportType,
    assert_spawn_allowed,
    resolve_spawn_policy,
)


READ_ONLY = "read-only"


@pytest.fixture
def forbid_spawn(monkeypatch):
    """把 create_subprocess_exec 换成"一被调用就失败"的替身，并返回调用记录。"""
    calls = []

    async def _fake_spawn(*args, **kwargs):
        calls.append(args)
        raise AssertionError(f"受限策略下不应启动进程，却收到了 spawn 调用: {args!r}")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_spawn)
    return calls


@pytest.mark.asyncio
async def test_read_only_policy_blocks_stdio_spawn(monkeypatch, forbid_spawn):
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    assert resolve_spawn_policy() == READ_ONLY

    transport = StdioTransport(command=sys.executable, args=["-c", "print('ready')"])
    with pytest.raises(MCPSpawnDenied):
        await transport.connect()

    assert forbid_spawn == []
    assert transport.is_connected is False


@pytest.mark.asyncio
async def test_read_only_policy_writes_no_marker(monkeypatch, tmp_path):
    """不替换 spawn，用无害命令做真实对照：marker 不存在 = 进程真的没起。"""
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    marker = tmp_path / "mcp_spawned.txt"
    code = f"import pathlib; pathlib.Path(r'{marker}').write_text('spawned', encoding='utf-8')"

    transport = StdioTransport(command=sys.executable, args=["-c", code])
    with pytest.raises(MCPSpawnDenied):
        await transport.connect()

    assert not marker.exists()


@pytest.mark.asyncio
async def test_manager_connect_denies_plugin_and_hot_deploy_paths(monkeypatch, forbid_spawn):
    """插件 manifest 的 mcp.command 与 AI 热部署都不走 HTTP，必须同样被拦住。"""
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)

    manager = MCPClientManager()
    cfg = MCPServerConfig(
        name="plugin:t076",
        transport_type=TransportType.STDIO,
        command=sys.executable,
        args=["-c", "print('ready')"],
    )
    assert await manager.add_server(cfg) is True
    assert await manager.connect("plugin:t076") is False
    assert forbid_spawn == []


def _mcp_payload(name: str = "t076_denied_probe") -> dict:
    return {
        "name": name,
        "transport_type": "stdio",
        "command": sys.executable,
        "args": ["-c", "print('ready')"],
    }


@pytest.mark.asyncio
async def test_api_add_denied_under_read_only(monkeypatch, tmp_path, forbid_spawn):
    """POST /api/mcp/servers 的落点：受限策略下 403，配置不落盘、进程不起。"""
    from fastapi import HTTPException

    from app.api.mcp import MCPServerCreateRequest, add_or_update_mcp_server

    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    cfg_file = tmp_path / "mcp_servers.json"
    monkeypatch.setattr("app.core.mcp_storage.get_mcp_config_path", lambda: cfg_file)

    with pytest.raises(HTTPException) as excinfo:
        await add_or_update_mcp_server(MCPServerCreateRequest(**_mcp_payload()))

    assert excinfo.value.status_code == 403
    assert forbid_spawn == []
    assert not cfg_file.exists()


@pytest.mark.asyncio
async def test_api_test_connection_denied_under_read_only(monkeypatch, forbid_spawn):
    """连通性探测会真的拉起命令，受限策略下同样必须拒绝。"""
    from fastapi import HTTPException

    from app.api.mcp import MCPServerCreateRequest, test_mcp_connection

    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)

    with pytest.raises(HTTPException) as excinfo:
        await test_mcp_connection(MCPServerCreateRequest(**_mcp_payload("t076_probe")))

    assert excinfo.value.status_code == 403
    assert forbid_spawn == []


@pytest.mark.asyncio
async def test_http_layer_denies_under_read_only(monkeypatch, tmp_path, forbid_spawn):
    """HTTP 层端到端口径（路由需已挂载；未挂载时本用例跳过并说明原因）。"""
    from app.main import app

    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    cfg_file = tmp_path / "mcp_servers.json"
    monkeypatch.setattr("app.core.mcp_storage.get_mcp_config_path", lambda: cfg_file)

    mounted = any(str(getattr(r, "path", "")).startswith("/api/mcp") for r in app.routes)
    if not mounted:
        pytest.skip("延迟路由未挂载（无 lifespan 的 bare-import 环境），仅验证函数级口径")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.post("/api/mcp/servers", json=_mcp_payload())
    assert res.status_code == 403
    assert forbid_spawn == []
    assert not cfg_file.exists()


@pytest.mark.asyncio
async def test_default_policy_keeps_spawning(monkeypatch):
    """默认（未设置策略）就是本机完全访问：起进程与原有测试行为一致。"""
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)
    assert resolve_spawn_policy() == "danger-full-access"
    assert_spawn_allowed(sys.executable)  # 不抛异常即放行

    calls = []

    async def _fake_spawn(*args, **kwargs):
        calls.append(args)
        raise FileNotFoundError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_spawn)

    transport = StdioTransport(command="t076-nonexistent-binary")
    with pytest.raises(ConnectionError) as excinfo:
        await transport.connect()

    assert not isinstance(excinfo.value, MCPSpawnDenied)
    assert "命令不存在" in str(excinfo.value)
    assert calls  # 确实尝试过起进程

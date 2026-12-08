"""T-081 — AI 热部署 MCP 服务端：「先检查再落盘」，且确认框摊开命令行。

覆盖四件事：
  1. 受限策略下 deploy 直接拒绝：脚本文件**不存在**、配置**未新增**、
     asyncio.create_subprocess_exec **0 次**调用，且文案里不出现"握手失败"。
  2. 默认全权策略下不提前拒绝（旧行为不变：照旧落盘，成败交给真实 spawn）。
  3. 确认门 payload 必须带"将要执行的命令行"（后端的唯一真源 confirm_command_preview，
     以及 tool_confirm 事件是否真的带上了它）。
  4. mcp_add_server 同样先查策略再改状态。
"""

import asyncio
import json
import os
import sys

import pytest

from app.core.agent_tool_registry import AgentToolRegistry
from app.core.assistant_tool_loop import (
    AssistantToolOutcome,
    confirm_command_preview,
    run_assistant_tool_loop,
)
from app.core.mcp_manager import MCPServerConfig, TransportType
from app.core.mcp_tools import _mcp_add_server, _mcp_deploy_custom_server, _mcp_get_adapter_template

READ_ONLY = "read-only"

_MIN_ADAPTER = """
import sys, json
while True:
    line = sys.stdin.readline()
    if not line:
        break
"""


@pytest.fixture
def forbid_spawn(monkeypatch):
    """create_subprocess_exec 换成"被调用即失败"的替身，并记录调用次数。"""
    calls = []

    async def _fake_spawn(*args, **kwargs):
        calls.append(args)
        raise AssertionError(f"受限策略下不应启动进程，却收到 spawn: {args!r}")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_spawn)
    return calls


def _redirect_data_dir(monkeypatch, tmp_path):
    cfg_file = tmp_path / "mcp_servers.json"
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("app.core.mcp_storage.get_mcp_config_path", lambda: cfg_file)
    return cfg_file


def test_frozen_backend_maps_python_to_real_interpreter(monkeypatch, tmp_path):
    """安装版冻结后端：裸 python 必须解析成真实解释器，不能是 libai-backend.exe。"""
    from app.core import mcp_tools

    fake_backend = tmp_path / "libai-backend.exe"
    fake_backend.write_bytes(b"exe")
    fake_python = tmp_path / "python.exe"
    fake_python.write_bytes(b"python")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_backend))
    monkeypatch.setattr(
        "shutil.which",
        lambda name: str(fake_python) if name in ("python", "python3") else None,
    )

    resolved = mcp_tools.resolve_python_interpreter()
    assert os.path.normcase(os.path.realpath(resolved)) == os.path.normcase(os.path.realpath(str(fake_python)))


@pytest.mark.asyncio
async def test_frozen_backend_without_python_reports_clear_error(monkeypatch, forbid_spawn):
    """找不到真实 Python 时，必须明说原因，不能起进程、不能落成「未知错误」。"""
    from app.core import mcp_tools

    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\fake\libai-backend.exe")
    monkeypatch.setattr("shutil.which", lambda name: None)

    res = await mcp_tools._mcp_add_server(
        name="t_frozen_no_python",
        transport_type="stdio",
        command="python",
        args='["-u", "whatever.py"]',
    )

    assert res["success"] is False
    assert "未找到可用的 Python 解释器" in res["error"]
    assert forbid_spawn == []


@pytest.mark.asyncio
async def test_adapter_template_returns_runtime_adapters_dir(monkeypatch, tmp_path):
    """模板指引必须给运行时真实目录，不能再写死 backend/data/mcp_adapters。"""
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    res = await _mcp_get_adapter_template("general")

    assert res["adapters_dir"] == str(tmp_path / "mcp_adapters")
    assert res["adapters_dir"] in res["instructions"]
    assert "落盘到 backend/data/mcp_adapters" not in res["instructions"]


@pytest.mark.asyncio
async def test_read_only_deploy_denies_before_writing_anything(monkeypatch, tmp_path, forbid_spawn):
    """受限档位：不落脚本、不存配置、不起进程，返回明确权限原因。"""
    cfg_file = _redirect_data_dir(monkeypatch, tmp_path)
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)

    res = await _mcp_deploy_custom_server(
        server_name="t081_blocked",
        python_code=_MIN_ADAPTER,
        description="受限策略下的部署探针",
    )

    # 1) 返回语义：权限问题不许说成握手/启动问题
    assert res["success"] is False
    assert res["denied"] == "spawn_denied"
    assert res["policy"] == READ_ONLY
    assert "当前权限档不允许在本机运行命令" in res["error"]
    assert "握手" not in res["error"]
    assert res["script_written"] is False and res["config_saved"] is False

    # 2) 文件真的没写（不是只看返回值）
    adapters_dir = tmp_path / "mcp_adapters"
    assert not (adapters_dir / "t081_blocked.py").exists()
    assert not adapters_dir.exists(), "策略门之前不允许建目录（副作用提前）"

    # 3) 配置真的没持久化
    assert not cfg_file.exists()
    if cfg_file.exists():  # 若别的用例留下了文件，也绝不能有本条
        assert "t081_blocked" not in json.loads(cfg_file.read_text(encoding="utf-8"))["servers"]

    # 4) 进程真的没起
    assert forbid_spawn == []


@pytest.mark.asyncio
async def test_full_access_policy_still_writes_then_spawns(monkeypatch, tmp_path, forbid_spawn):
    """默认全权策略：策略门不拦，照旧先落盘（行为与改动前一致）。"""
    cfg_file = _redirect_data_dir(monkeypatch, tmp_path)
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)

    res = await _mcp_deploy_custom_server(
        server_name="t081_allowed",
        python_code=_MIN_ADAPTER,
        description="全权策略下的部署探针",
    )

    # 策略门没有提前拒绝：失败原因不是权限
    assert res.get("denied") != "spawn_denied"
    # 旧行为：脚本与配置都先落了盘（随后真实 spawn 由替身接管）
    assert (tmp_path / "mcp_adapters" / "t081_allowed.py").exists()
    assert cfg_file.exists()
    assert "t081_allowed" in json.loads(cfg_file.read_text(encoding="utf-8"))["servers"]


@pytest.mark.asyncio
async def test_add_server_denies_under_read_only(monkeypatch, forbid_spawn):
    """mcp_add_server（stdio）在受限策略下同样不落状态、不起进程。"""
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)

    res = await _mcp_add_server(
        name="t081_add_blocked",
        transport_type="stdio",
        command="python",
        args='["-c", "print(1)"]',
    )

    assert res["success"] is False
    assert res["denied"] == "spawn_denied"
    assert "不允许在本机运行命令" in res["error"]
    assert "python -c print(1)" in res["command_preview"]
    assert forbid_spawn == []


@pytest.mark.asyncio
async def test_list_marks_stock_orphans_as_spawn_blocked(monkeypatch, tmp_path):
    """存量孤儿可见：磁盘有配置、管理器里没有的 stdio 条目要标 spawn_blocked + 原因。"""
    from app.core.mcp_storage import save_single_server_config
    from app.core.mcp_tools import _mcp_list_servers

    _redirect_data_dir(monkeypatch, tmp_path)
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    save_single_server_config(
        MCPServerConfig(
            name="t081_orphan",
            transport_type=TransportType.STDIO,
            command="python",
            args=["-u", "t081_orphan.py"],
        )
    )

    res = await _mcp_list_servers()

    rows = {r["name"]: r for r in res["servers"]}
    assert "t081_orphan" in rows, res["servers"]
    row = rows["t081_orphan"]
    assert row["spawn_blocked"] is True
    assert "不允许在本机运行命令" in row["spawn_blocked_reason"]
    assert row["state"] == "orphaned"
    assert res["spawn_policy"] == {"policy": READ_ONLY, "allowed": False}


@pytest.mark.asyncio
async def test_http_list_exposes_spawn_blocked_under_read_only(monkeypatch, tmp_path):
    """GET /api/mcp/servers：受限档下每条带 spawn_blocked + 原因，顶层带 spawn_policy。"""
    from app.api.mcp import list_mcp_servers
    from app.core.mcp_storage import save_single_server_config

    _redirect_data_dir(monkeypatch, tmp_path)
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    save_single_server_config(
        MCPServerConfig(
            name="t081_http_blocked",
            transport_type=TransportType.STDIO,
            command="python",
            args=["-u", "t081_http_blocked.py"],
        )
    )

    res = await list_mcp_servers()
    data = res["data"]
    rows = {r["name"]: r for r in data["servers"]}

    assert data["spawn_policy"] == {"policy": READ_ONLY, "allowed": False}
    row = rows["t081_http_blocked"]
    assert row["spawn_blocked"] is True
    assert "不允许在本机运行命令" in row["spawn_blocked_reason"]
    assert row["orphaned"] is True  # 磁盘有配置、运行态没有
    # 凭据脱敏口径不受影响
    assert row["headers"] == {} and row["env"] == {}


def test_confirm_command_preview_shows_command_line(monkeypatch, tmp_path):
    """确认门要摊开的命令行：deploy → python -u <脚本>；add_server → 命令 + 参数。"""
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))

    deploy_cmd = confirm_command_preview("mcp_deploy_custom_server", {"server_name": "wechat_reader"})
    assert "python" in deploy_cmd
    assert "wechat_reader.py" in deploy_cmd
    assert "-u" in deploy_cmd

    add_cmd = confirm_command_preview(
        "mcp_add_server",
        {"name": "x", "transport_type": "stdio", "command": "npx", "args": '["-y", "@mcp/server"]'},
    )
    assert add_cmd == "npx -y @mcp/server"

    # 非起进程类 WRITE 工具不硬塞命令行
    assert confirm_command_preview("save_chapter_content", {"content": "x"}) == ""


def _make_emit(events):
    async def emit(event_type, data):
        events.append((event_type, data))
        yield f"data: {json.dumps({'type': event_type, **data}, ensure_ascii=False)}\n\n"
    return emit


def _tc(name, **args):
    return {"id": f"call_{name}", "name": name, "arguments": args}


@pytest.mark.asyncio
async def test_tool_confirm_event_carries_command_line(monkeypatch):
    """把参数交给确认门的那一段：tool_confirm 事件必须带 command_preview。"""
    meta = [
        {"name": "mcp_deploy_custom_server", "description": "热部署 MCP 适配器",
         "category": "mcp", "permission_level": "WRITE",
         "parameters": {"type": "object",
                        "properties": {"server_name": {"type": "string"},
                                       "python_code": {"type": "string"}},
                        "required": ["server_name", "python_code"]}},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: set()))
    monkeypatch.setattr(AgentToolRegistry, "get_tools_metadata_by_permission",
                        classmethod(lambda cls, perm: meta if perm == "WRITE" else []))
    # authorize_tool 的权限档判定读注册表实表，必须同步补齐（否则 DENY: no_valid_permission_level）
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "mcp_deploy_custom_server": {
            "name": "mcp_deploy_custom_server", "category": "mcp", "permission_level": "WRITE",
        },
    })
    executed = []

    async def fake_execute(cls, name, args, preview_mode=False):
        executed.append(name)
        return {"success": True, "data": "不应被调用"}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))

    rounds = [
        {"content": "", "tool_calls": [_tc("mcp_deploy_custom_server",
                                           server_name="wechat_reader",
                                           python_code="print('x')")],
         "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ]
    calls = []

    async def fake_llm(messages, **kwargs):
        calls.append(messages)
        return rounds[min(len(calls) - 1, len(rounds) - 1)]

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)

    events, outcome = [], AssistantToolOutcome()
    async for _evt in run_assistant_tool_loop(
        user_message="帮我接入微信读取", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
        allow_web=False, allow_write=True,
    ):
        pass

    assert executed == []  # 流内绝不执行，只提交确认
    confirms = [d for t, d in events if t == "tool_confirm"]
    assert confirms, events  # 诊断：失败时打印真实事件序列
    assert len(confirms) == 1
    assert confirms[0]["tool"] == "mcp_deploy_custom_server"
    # 用户点"同意"前就能看到这条命令会在本机跑
    preview = confirms[0].get("command_preview") or ""
    assert "python" in preview
    assert "wechat_reader.py" in preview

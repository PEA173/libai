"""P0 单引擎 DSH 收敛与防翻车回归单测（对应 2026-12-06 微信 MCP 复盘）。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_p0_1_dead_stdio_mcp_filtered_from_managed_block(tmp_path: Path):
    """失效盘符/不存在的 stdio MCP 路径不得写入 DSH cordis.patch.yml，避免拖垮内核。"""
    from app.core.dsh_profile import render_managed_block

    valid_script = tmp_path / "ok_mcp.py"
    valid_script.write_text("# ok\n", encoding="utf-8")

    route = {
        "route": "google",
        "modelId": "gemini-3.8-flash",
        "apiKeyEnv": "GEMINI_API_KEY",
        "api": "google-generative-ai",
        "baseURL": "https://generativelanguage.googleapis.com/v1beta",
        "models": ["gemini-3.8-flash"],
    }
    mcp_servers = {
        "dead_wechat": {
            "transport_type": "stdio",
            "command": r"g:\nonexistent_drive_path\venv\python.exe",
            "args": ["-u", r"g:\nonexistent_drive_path\wechat_group_reader.py"],
        },
        "dead_script_only": {
            "transport_type": "stdio",
            "command": "python",
            "args": ["-u", str(tmp_path / "missing_script.py")],
        },
        "ok_local": {
            "transport_type": "stdio",
            "command": "python",
            "args": ["-u", str(valid_script)],
        },
        "ok_http": {
            "transport_type": "streamable_http",
            "url": "http://127.0.0.1:9999/mcp",
        },
    }

    rendered = render_managed_block(route, mcp_servers)
    assert "dead_wechat" not in rendered
    assert "dead_script_only" not in rendered
    assert "mcp-ok_local" in rendered
    assert "mcp-ok_http" in rendered


def test_p0_2_followup_push_inherits_execution_intent():
    """第 2 轮催促「我让你写一个然后连接，能明白吗？」即使不含 MCP 名词，也应承接第 1 轮执行意图。"""
    from app.api.ai import _requires_tool_execution

    history = [
        {"role": "user", "content": "给我写一个连接微信的mcp，能读取指定微信群聊的聊天记录，可以选时间范围"},
        {"role": "assistant", "content": "好的，这是方案..."},
    ]
    assert _requires_tool_execution("我让你写一个然后连接，能明白吗？", history_messages=history) is True
    # 纯闲聊/无执行历史时不应误触发
    assert _requires_tool_execution("你好，能明白吗？", history_messages=[{"role": "user", "content": "今天天气不错"}]) is False
    # 明确只问方案不触发
    assert _requires_tool_execution("怎么写一个微信mcp？给个方案就行", history_messages=history) is False


@pytest.mark.asyncio
async def test_p0_3_and_p0_4_deploy_empty_args_no_typeerror_and_template_dedup():
    """空参调用 _mcp_deploy_custom_server 不得抛 TypeError；模板返回不重复塞两份并附已有适配器清单。"""
    from app.core.mcp_tools import _mcp_deploy_custom_server, _mcp_get_adapter_template

    res = await _mcp_deploy_custom_server()
    assert res["success"] is False
    assert "server_name" in res["error"]
    assert "mcp_add_server" in res["error"]

    tpl = await _mcp_get_adapter_template(template_type="wechat")
    assert tpl["success"] is True
    assert "code_template" in tpl
    assert "template_code" not in tpl
    assert isinstance(tpl.get("existing_adapters"), list)


@pytest.mark.asyncio
async def test_p0_6_mcp_add_server_rejects_missing_script_and_zero_tools(tmp_path: Path):
    """P0-6：不存在的脚本路径直接拦截；握手后 tools/list 为 0 时回滚并返回 success=False。"""
    from app.core.mcp_tools import _mcp_add_server

    missing = tmp_path / "does_not_exist.py"
    with patch("app.core.mcp_manager.assert_spawn_allowed", return_value=None):
        res_missing = await _mcp_add_server(
            name="bad_path_srv",
            transport_type="stdio",
            command="python",
            args=["-u", str(missing)],
        )
    assert res_missing["success"] is False
    assert "不存在" in res_missing["error"]

    real_script = tmp_path / "empty_tools.py"
    real_script.write_text("# dummy\n", encoding="utf-8")

    fake_mgr = MagicMock()
    fake_mgr.add_server = AsyncMock(return_value=True)
    fake_mgr.connect = AsyncMock(return_value=True)
    fake_mgr.remove_server = AsyncMock(return_value=True)
    fake_mgr.get_server.return_value = SimpleNamespace(tools=[], last_error="")

    fake_proxy = MagicMock()
    fake_proxy.register_server_tools = AsyncMock(return_value=0)

    with (
        patch("app.core.mcp_manager.assert_spawn_allowed", return_value=None),
        patch("app.core.mcp_manager.get_mcp_manager", return_value=fake_mgr),
        patch("app.core.mcp_storage.save_single_server_config", return_value=None) as mock_save,
        patch("app.core.mcp_tools._get_proxy", return_value=fake_proxy),
    ):
        res_zero = await _mcp_add_server(
            name="zero_tool_srv",
            transport_type="stdio",
            command="python",
            args=["-u", str(real_script)],
        )

    assert res_zero["success"] is False
    assert res_zero["ready_now"] is False
    assert "tools/list 为空" in res_zero["error"]
    mock_save.assert_not_called()
    fake_mgr.remove_server.assert_awaited_once_with("zero_tool_srv")


@pytest.mark.asyncio
async def test_p0_7_external_client_config_guardrail_blocks_claude_desktop_tutorial():
    """P0-2/P0-7 输出护栏：拦截 claude_desktop_config / 裸 mcpServers / AppData\\Roaming\\Claude / .vscode/mcp.json。"""
    from app.api.ai import _assess_answer_quality_enforced, _detect_external_client_config_leak

    for bad_reply in (
        "请打开 claude_desktop_config.json 并添加配置",
        "编辑 AppData\\Roaming\\Claude 目录下的配置文件",
        "在 .vscode/mcp.json 中写入 mcpServers 字段",
        '添加如下 JSON：\n```json\n{"mcpServers": {"wechat": {}}}\n```',
        "请打开 Claude Desktop 配置文件并保存",
    ):
        assert _detect_external_client_config_leak("你明白吗", bad_reply) is not None, bad_reply

    # 即使短句追问，质量门禁也必须阻断提交
    polluted = "请打开 claude_desktop_config.json 并添加以下 mcpServers 配置：\n```json\n{}\n```"
    gate = await _assess_answer_quality_enforced("我让你写一个然后连接，能明白吗？", polluted, tool_calls=0)
    assert gate["allow_commit"] is False
    assert gate["decision"] == "block"
    assert any(i.get("validator") == "external_client_config_guardrail" for i in gate.get("issues", []))


def test_p0_1_bare_followup_push_and_p0_4_strict_bool():
    """P0-1 裸催促承接（你明白吗/继续/嗯/好/开始吧）+ P0-4 严格布尔解析。"""
    from app.api.ai import _parse_strict_bool_flag, _requires_tool_execution

    history = [
        {"role": "user", "content": "给我写一个连接微信的mcp，能读取指定微信群聊的聊天记录，可以选时间范围"},
        {"role": "assistant", "content": "好的，这是方案..."},
    ]
    for push in ("你明白吗", "明白了吗", "继续", "嗯", "好", "开始吧", "懂了吗", "好了吗"):
        assert _requires_tool_execution(push, history_messages=history) is True, push

    # P0-4: bool("false") / bool("0") 绝不能误判为 True
    assert _parse_strict_bool_flag("false") is False
    assert _parse_strict_bool_flag("0") is False
    assert _parse_strict_bool_flag("") is False
    assert _parse_strict_bool_flag(False) is False
    assert _parse_strict_bool_flag(True) is True
    assert _parse_strict_bool_flag("true") is True
    assert _parse_strict_bool_flag("1") is True


@pytest.mark.asyncio
async def test_p0_3_agent_run_converges_to_dsh():
    """P0-3：POST /agent/run 统一走 dsh_bridge.run_assistant_task，且使用真实 DshResult 类型（.text）。"""
    from app.api.agent import AgentRunRequest, agent_run
    from app.core.dsh.protocols import DshResult, STATUS_OK

    real_res = DshResult(ok=True, status=STATUS_OK, text="DSH 已完成章节分析。")
    with patch("app.core.dsh_bridge.run_assistant_task", new=AsyncMock(return_value=real_res)) as mock_dsh:
        resp = await agent_run(AgentRunRequest(message="分析第1章冲突", novel_id=1, session_type="creative"))
    assert resp.success is True
    assert resp.response == "DSH 已完成章节分析。"
    mock_dsh.assert_awaited_once()


@pytest.mark.asyncio
async def test_p1_deploy_non_timeout_connect_failure_rolls_back(tmp_path: Path):
    """P1-1/P1-2：deploy 非超时连接失败同样清理内存与配置且不落盘。"""
    from app.core.mcp_tools import _mcp_deploy_custom_server

    fake_mgr = MagicMock()
    fake_mgr.get_server.return_value = SimpleNamespace(tools=[], last_error="进程立即退出 code=1")
    fake_mgr.add_server = AsyncMock(return_value=True)
    fake_mgr.connect = AsyncMock(return_value=False)
    fake_mgr.remove_server = AsyncMock(return_value=True)

    valid_code = "import json, sys\ndef handle_request(line):\n    return {'ok': True}\n"
    with (
        patch("app.core.mcp_tools._adapters_dir_path", return_value=tmp_path),
        patch("app.core.mcp_tools._get_adapters_dir", return_value=tmp_path),
        patch("app.core.mcp_manager.assert_spawn_allowed", return_value=None),
        patch("app.core.mcp_manager.resolve_spawn_policy", return_value="full"),
        patch("app.core.mcp_manager.get_mcp_manager", return_value=fake_mgr),
        patch("app.core.mcp_storage.save_single_server_config") as mock_save,
        patch("app.core.mcp_storage.delete_single_server_config") as mock_del,
        patch("app.core.mcp_tools._sync_dsh_safely", return_value="ok"),
    ):
        res = await _mcp_deploy_custom_server(server_name="bad_exit_srv", python_code=valid_code)

    assert res["success"] is False
    assert res.get("config_saved") is False
    mock_save.assert_not_called()
    mock_del.assert_called_once_with("bad_exit_srv")
    fake_mgr.remove_server.assert_awaited()


def test_dsh_profile_emits_safe_max_tokens_capped_at_65536():
    """防止 AgnesAI 等 OpenAI 兼容商因 DSH 默认 max_tokens > 65536 报 HTTP 400 INVALID_REQUEST。"""
    from app.core.dsh_profile import _route_for, render_managed_block

    models = [
        {"provider": "agnes", "modelId": "agnes-3.0-flash", "baseUrl": "https://api.agnes-ai.cn/v1"},
        {"provider": "agnes", "modelId": "agnes-pro", "baseUrl": "https://api.agnes-ai.cn/v1", "maxTokens": 131072},
    ]
    route, why = _route_for(models[0], models)
    assert route is not None and why == ""
    assert route["modelMaxTokens"]["agnes-3.0-flash"] == 16384
    assert route["modelMaxTokens"]["agnes-pro"] == 65536

    rendered = render_managed_block(route)
    assert "maxTokens: 16384" in rendered
    assert "maxTokens: 65536" in rendered

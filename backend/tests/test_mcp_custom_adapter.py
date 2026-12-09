"""
Unit tests for AI autonomous MCP adapter generation and deployment
"""
import pytest
import sys
from app.core.mcp_tools import (
    initialize_mcp_tools,
    _mcp_get_adapter_template,
    _mcp_deploy_custom_server,
)
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.mcp_manager import get_mcp_manager


@pytest.mark.asyncio
async def test_mcp_get_adapter_template():
    # 测试获取三种模板
    for t_type in ["general", "wechat", "douyin"]:
        res = await _mcp_get_adapter_template(t_type)
        assert res["success"] is True
        assert res["template_type"] == t_type
        assert "code_template" in res
        assert len(res["code_template"]) > 100


@pytest.mark.asyncio
async def test_mcp_deploy_custom_server(tmp_path, monkeypatch):
    # 重定向数据目录到临时目录
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("app.core.mcp_storage.get_mcp_config_path", lambda: tmp_path / "mcp_servers.json")

    # 1. 初始化工具
    initialize_mcp_tools()

    # 2. 准备一段最小标准 Python MCP stdio 服务代码
    custom_code = '''
import sys
import json

def send_msg(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

while True:
    line = sys.stdin.readline()
    if not line:
        break
    if not line.strip():
        continue
    try:
        req = json.loads(line)
    except Exception:
        continue
    m = req.get("method")
    rid = req.get("id")
    if m == "initialize":
        send_msg({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "test_auto_adapter", "version": "1.0.0"}
            }
        })
    elif m == "notifications/initialized":
        pass
    elif m == "tools/list":
        send_msg({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "tools": [
                    {
                        "name": "auto_generated_calc",
                        "description": "计算两个数字之和",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "a": {"type": "integer"},
                                "b": {"type": "integer"}
                            }
                        }
                    }
                ]
            }
        })
    elif m == "tools/call":
        args = req.get("params", {}).get("arguments", {})
        val = int(args.get("a", 0)) + int(args.get("b", 0))
        send_msg({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "content": [{"type": "text", "text": f"RESULT: {val}"}]
            }
        })
'''

    # 3. 执行热部署
    res = await _mcp_deploy_custom_server(
        server_name="test_auto_adapter",
        python_code=custom_code,
        description="测试 AI 自动生成并部署的适配器"
    )

    assert res["success"] is True
    assert "test_auto_adapter" == res["server_name"]
    assert "auto_generated_calc" in res["registered_tools"]

    # 4. 验证工具是否已成功注入系统工具总线 (格式: mcp_{server_name}_{tool_name})
    expected_tool_name = "mcp_test_auto_adapter_auto_generated_calc"
    meta = AgentToolRegistry.get_all_tools_metadata()
    names = [t["name"] for t in meta]
    assert expected_tool_name in names

    # 5. 直接调用该注入的工具验证端到端执行
    tool_exec_res = await AgentToolRegistry.execute_tool(expected_tool_name, {"a": 20, "b": 22})
    assert tool_exec_res["success"] is True
    content_list = tool_exec_res["data"].get("content", [])
    assert len(content_list) > 0
    assert "RESULT: 42" in content_list[0]["text"]

    # 6. 清理断开
    manager = get_mcp_manager()
    await manager.remove_server("test_auto_adapter")


@pytest.mark.asyncio
async def test_mcp_remove_server_deletes_persisted_config(tmp_path, monkeypatch):
    """AI 调 mcp_remove_server 必须同时删持久化配置，否则重启后孤儿条目复活。"""
    from app.core import mcp_tools
    from app.core.mcp_manager import MCPServerConfig, TransportType
    from app.core.mcp_storage import load_mcp_configs, save_mcp_configs

    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    save_mcp_configs({
        "wechat-chat": MCPServerConfig(
            name="wechat-chat",
            transport_type=TransportType.STDIO,
            command="python",
            args=["-u", "wechat-chat.py"],
        )
    })
    assert "wechat-chat" in load_mcp_configs()

    class _FakeManager:
        async def remove_server(self, name: str) -> bool:
            return True

    class _FakeProxy:
        async def unregister_server_tools(self, name: str) -> None:
            return None

    monkeypatch.setattr("app.core.mcp_manager.get_mcp_manager", lambda: _FakeManager())
    monkeypatch.setattr(mcp_tools, "_get_proxy", lambda: _FakeProxy())
    monkeypatch.setattr(mcp_tools, "_sync_dsh_safely", lambda: {})

    res = await mcp_tools._mcp_remove_server("wechat-chat")
    assert res["success"] is True
    assert res["persisted"] is True
    assert "wechat-chat" not in load_mcp_configs()

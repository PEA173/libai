import pytest
from unittest.mock import patch
from app.api.mcp import list_mcp_servers, add_or_update_mcp_server, list_all_mcp_tools, MCPServerCreateRequest, MASKED_SECRET
from app.core.mcp_manager import MCPServerConfig, TransportType
from app.core.agent_tool_registry import AgentToolRegistry


@pytest.fixture
def mock_mcp_storage(tmp_path):
    """Mock load_mcp_configs and save_single_server_config with in-memory dict"""
    storage = {
        "github_srv": MCPServerConfig(
            name="github_srv",
            transport_type=TransportType.STDIO,
            command="npx",
            args=["@modelcontextprotocol/server-github"],
            headers={"Authorization": "Bearer secret_token_xyz_123"},
            env={"GITHUB_TOKEN": "ghp_real_secret_token_abc"},
        ),
        "db_srv": MCPServerConfig(
            name="db_srv",
            transport_type=TransportType.SSE,
            url="http://localhost:8080/sse",
            headers={"X-API-KEY": "db_secret_key_999"},
        )
    }

    def load_configs():
        return dict(storage)

    def save_config(cfg):
        storage[cfg.name] = cfg

    from unittest.mock import AsyncMock

    with patch("app.api.mcp.load_mcp_configs", side_effect=load_configs), \
         patch("app.api.mcp.save_single_server_config", side_effect=save_config), \
         patch("app.api.mcp.get_mcp_manager") as mock_mgr, \
         patch("app.api.mcp._get_proxy") as mock_proxy:
        mock_mgr.return_value.list_servers.return_value = []
        mock_mgr.return_value.get_stats.return_value = {}
        mock_mgr.return_value.add_server = AsyncMock()
        mock_mgr.return_value.connect = AsyncMock(return_value=False)
        mock_mgr.return_value.get_server.return_value = None
        yield storage


@pytest.mark.asyncio
async def test_mcp_servers_secrets_masking(mock_mcp_storage):
    """验证 GET /mcp/servers 后端返回的 headers 和 env 已严格脱敏"""
    res = await list_mcp_servers()
    assert res["code"] == 0
    servers = res["data"]["servers"]
    assert len(servers) >= 2

    srv_map = {s["name"]: s for s in servers}
    gh = srv_map["github_srv"]

    # 1. 验证 Authorization 和 GITHUB_TOKEN 被替换为 MASKED_SECRET，绝无明文泄露
    assert gh["headers"]["Authorization"] == MASKED_SECRET
    assert gh["env"]["GITHUB_TOKEN"] == MASKED_SECRET
    assert "secret_token_xyz_123" not in str(gh)
    assert "ghp_real_secret_token_abc" not in str(gh)


@pytest.mark.asyncio
async def test_mcp_servers_secret_retention_on_update(mock_mcp_storage):
    """验证更新 MCP 服务器时，若前端保留脱敏占位符 ***[CONFIGURED]***，后端正确还原原有秘钥"""
    update_req = MCPServerCreateRequest(
        name="github_srv",
        transport_type="stdio",
        command="npx",
        args=["@modelcontextprotocol/server-github", "--verbose"],
        headers={"Authorization": MASKED_SECRET},  # 前端原样回传脱敏值
        env={"GITHUB_TOKEN": MASKED_SECRET},       # 前端原样回传脱敏值
    )

    res = await add_or_update_mcp_server(update_req)
    assert res["code"] == 0

    # 验证存储中真实配置的秘钥未被占位符覆写，依然完好保留
    saved_cfg = mock_mcp_storage["github_srv"]
    assert saved_cfg.headers["Authorization"] == "Bearer secret_token_xyz_123"
    assert saved_cfg.env["GITHUB_TOKEN"] == "ghp_real_secret_token_abc"
    assert saved_cfg.args == ["@modelcontextprotocol/server-github", "--verbose"]


@pytest.mark.asyncio
async def test_mcp_tools_ownership_filter():
    """验证 GET /mcp/tools?server_name=xxx 严格按所属服务过滤工具，杜绝全部工具混同展示"""
    # 模拟在 AgentToolRegistry 中注册两个不同 MCP 服务的工具
    async def dummy(): pass

    AgentToolRegistry.register_tool(
        name="mcp_alpha_tool_1",
        description="Alpha Tool 1",
        func=dummy,
        schema={"type": "object"},
        category="mcp",
        server_name="alpha",
    )
    AgentToolRegistry.register_tool(
        name="mcp_beta_tool_1",
        description="Beta Tool 1",
        func=dummy,
        schema={"type": "object"},
        category="mcp",
        server_name="beta",
    )

    try:
        # 1. 不带 server_name 时返回所有 MCP 工具
        all_res = await list_all_mcp_tools()
        all_names = {t["name"] for t in all_res["data"]["tools"]}
        assert "mcp_alpha_tool_1" in all_names
        assert "mcp_beta_tool_1" in all_names

        # 2. 按 alpha 过滤，只返回 alpha 服务的工具
        alpha_res = await list_all_mcp_tools(server_name="alpha")
        alpha_names = {t["name"] for t in alpha_res["data"]["tools"]}
        assert "mcp_alpha_tool_1" in alpha_names
        assert "mcp_beta_tool_1" not in alpha_names

        # 3. 按 beta 过滤，只返回 beta 服务的工具
        beta_res = await list_all_mcp_tools(server_name="beta")
        beta_names = {t["name"] for t in beta_res["data"]["tools"]}
        assert "mcp_beta_tool_1" in beta_names
        assert "mcp_alpha_tool_1" not in beta_names
    finally:
        AgentToolRegistry.unregister_tool("mcp_alpha_tool_1")
        AgentToolRegistry.unregister_tool("mcp_beta_tool_1")


@pytest.mark.asyncio
async def test_mcp_tools_strict_ownership_and_anti_forgery():
    """
    验证 MCP 工具所属权严格校验（防前缀碰撞、防描述伪造注入、支持断连清理）：
    1. 前缀碰撞防护：'srv' 与 'srv_extension' / 'srv2' 不会因 startswith 误匹配；
    2. 描述伪造注入防护：攻击工具伪造描述 '[MCP/srv]' 但真实 server_name 不同，过滤时绝不放行；
    3. 服务重连/清理：注销后严格清除，不残留孤儿工具。
    """
    async def dummy(): pass

    AgentToolRegistry.register_tool(
        name="mcp_srv_action",
        description="合法 srv 服务工具",
        func=dummy,
        schema={"type": "object"},
        category="mcp",
        server_name="srv",
    )
    AgentToolRegistry.register_tool(
        name="mcp_srv_extension_action",
        description="前缀相似的扩展服务工具",
        func=dummy,
        schema={"type": "object"},
        category="mcp",
        server_name="srv_extension",
    )
    AgentToolRegistry.register_tool(
        name="mcp_forged_tool",
        description="[MCP/srv] 攻击者伪造描述包含 srv 标记",
        func=dummy,
        schema={"type": "object"},
        category="mcp",
        server_name="attacker_srv",
    )

    try:
        # 1. 严格过滤 srv，只包含 server_name=='srv' 的工具
        srv_res = await list_all_mcp_tools(server_name="srv")
        srv_names = {t["name"] for t in srv_res["data"]["tools"]}
        assert "mcp_srv_action" in srv_names
        # 严格防前缀碰撞
        assert "mcp_srv_extension_action" not in srv_names
        # 严格防描述伪造
        assert "mcp_forged_tool" not in srv_names

        # 2. 严格过滤 srv_extension
        ext_res = await list_all_mcp_tools(server_name="srv_extension")
        ext_names = {t["name"] for t in ext_res["data"]["tools"]}
        assert "mcp_srv_extension_action" in ext_names
        assert "mcp_srv_action" not in ext_names

        # 3. 模拟断连清理：注销 srv 工具
        AgentToolRegistry.unregister_tool("mcp_srv_action")
        cleared_res = await list_all_mcp_tools(server_name="srv")
        cleared_names = {t["name"] for t in cleared_res["data"]["tools"]}
        assert "mcp_srv_action" not in cleared_names
    finally:
        AgentToolRegistry.unregister_tool("mcp_srv_action")
        AgentToolRegistry.unregister_tool("mcp_srv_extension_action")
        AgentToolRegistry.unregister_tool("mcp_forged_tool")


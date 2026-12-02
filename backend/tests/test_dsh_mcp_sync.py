"""D1-6：MCP 双轨同步 —— 验证用户配置的外部 MCP 服务器能正确渲染进按档 profile 的受管段。"""

import json
from pathlib import Path
import pytest

from app.core import dsh_profile
from app.core.mcp_manager import MCPServerConfig, TransportType


def test_render_mcp_entry_stdio():
    cfg = MCPServerConfig(
        name="github",
        transport_type=TransportType.STDIO,
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={"GITHUB_TOKEN": "ghp_mock_token"},
    )
    lines = dsh_profile._render_mcp_entry("github", cfg)
    text = "\n".join(lines)
    assert "- id: mcp-github" in text
    assert "name: '@deepseek-ai/dsh-mcp-client'" in text
    assert "serverName: github" in text
    assert "transport: stdio" in text
    assert "command: npx" in text
    assert '- "-y"' in text
    assert "GITHUB_TOKEN: ghp_mock_token" in text


def test_render_mcp_entry_http():
    cfg = MCPServerConfig(
        name="weather",
        transport_type=TransportType.STREAMABLE_HTTP,
        url="http://127.0.0.1:3000/mcp",
        headers={"Authorization": "Bearer token123"},
    )
    lines = dsh_profile._render_mcp_entry("weather", cfg)
    text = "\n".join(lines)
    assert "- id: mcp-weather" in text
    assert "transport: streamable-http" in text
    assert 'url: "http://127.0.0.1:3000/mcp"' in text
    assert 'Authorization: "Bearer token123"' in text


def test_render_managed_block_with_and_without_mcp():
    route = {
        "route": "deepseek",
        "apiKeyEnv": "DEEPSEEK_API_KEY",
        "api": "openai-completions",
        "baseURL": "https://api.deepseek.com/v1",
        "modelId": "deepseek-chat",
        "models": ["deepseek-chat"],
    }
    # 无 MCP 配置
    clean_block = dsh_profile.render_managed_block(route, mcp_servers=None)
    assert "mcp-" not in clean_block
    assert dsh_profile.MARK_BEGIN in clean_block
    assert dsh_profile.MARK_END in clean_block

    # 有 MCP 配置
    mcp_cfg = {
        "fs": MCPServerConfig(
            name="fs",
            transport_type=TransportType.STDIO,
            command="node",
            args=["fs_server.js"],
        )
    }
    mcp_block = dsh_profile.render_managed_block(route, mcp_servers=mcp_cfg)
    assert "- id: mcp-fs" in mcp_block
    assert "serverName: fs" in mcp_block

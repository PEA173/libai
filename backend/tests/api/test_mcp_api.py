"""
Unit tests for MCP REST API endpoints (/api/mcp/*)
"""

import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.core.mcp_storage import get_mcp_config_path
from app.core.pipeline_config import settings as _auth_settings

# 删除类操作必须携带设备密钥（即使全局 AUTH_ENABLED=False）。
_DELETE_HEADERS = {"Authorization": f"Bearer {_auth_settings.AUTH_SECRET_KEY}"}


@pytest.mark.asyncio
async def test_mcp_servers_lifecycle(tmp_path, monkeypatch):
    test_config_file = tmp_path / "mcp_servers.json"
    monkeypatch.setattr("app.core.mcp_storage.get_mcp_config_path", lambda: test_config_file)

    # MCP 路由属于延迟挂载组（main.py 的 lifespan 启动阶段），而 ASGITransport 不跑
    # lifespan，未挂载时 /api/* 会被 warming_up 中间件改写成 503。这里显式补挂一次，
    # 让用例真的打到 MCP 路由，而不是落在 503 上。
    if not any(str(getattr(r, "path", "")).startswith("/api/mcp") for r in app.routes):
        from app.main import _mount_deferred_routers

        await _mount_deferred_routers()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. 初始应为空列表
        res = await ac.get("/api/mcp/servers")
        assert res.status_code == 200
        data = res.json()["data"]
        assert "servers" in data
        initial_count = len(data["servers"])

        # 2. 添加一个测试 stdio 服务器（模拟命令）
        payload = {
            "name": "test_echo_server",
            "transport_type": "stdio",
            "command": "python",
            "args": ["-c", "import sys; print('ready'); sys.stdout.flush()"],
            "auto_reconnect": False,
        }
        res_post = await ac.post("/api/mcp/servers", json=payload)
        assert res_post.status_code == 200
        post_data = res_post.json()["data"]
        assert post_data["name"] == "test_echo_server"

        # 3. 查列表应能看到该服务器
        res_list = await ac.get("/api/mcp/servers")
        assert res_list.status_code == 200
        servers = res_list.json()["data"]["servers"]
        names = [s["name"] for s in servers]
        assert "test_echo_server" in names

        # 4. 查工具列表
        res_tools = await ac.get("/api/mcp/tools")
        assert res_tools.status_code == 200
        assert "tools" in res_tools.json()["data"]

        # 5. 删除服务器
        res_del = await ac.delete("/api/mcp/servers/test_echo_server", headers=_DELETE_HEADERS)
        assert res_del.status_code == 200

        # 6. 验证已被移除
        res_final = await ac.get("/api/mcp/servers")
        assert res_final.status_code == 200
        final_names = [s["name"] for s in res_final.json()["data"]["servers"]]
        assert "test_echo_server" not in final_names

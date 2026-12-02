"""
backend/app/core/mcp_storage.py — MCP 服务器配置持久化与启动自动加载

保存用户配置的 MCP 服务器（stdio / sse / streamable_http / websocket），
并在后端启动时自动初始化连接、发现工具并注册到 AgentToolRegistry。
"""

import json
import logging
import os
from pathlib import Path
from typing import Dict, Optional

from app.core.mcp_manager import (
    MCPServerConfig,
    TransportType,
    get_mcp_manager,
)
from app.core.mcp_tools import _get_proxy

logger = logging.getLogger(__name__)


def get_mcp_config_path() -> Path:
    """获取 MCP 配置文件绝对路径"""
    override = os.environ.get("LIZUI_DATA_DIR")
    if override:
        base_dir = Path(override)
    else:
        base_dir = Path(__file__).resolve().parent.parent.parent / "data"
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir / "mcp_servers.json"


def load_mcp_configs() -> Dict[str, MCPServerConfig]:
    """从磁盘加载所有已配置的 MCP 服务器"""
    path = get_mcp_config_path()
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        servers_raw = data.get("servers", {})
        result: Dict[str, MCPServerConfig] = {}
        for name, item in servers_raw.items():
            try:
                tt = TransportType(item.get("transport_type", "stdio"))
            except ValueError:
                tt = TransportType.STDIO
            result[name] = MCPServerConfig(
                name=name,
                transport_type=tt,
                command=item.get("command", ""),
                args=item.get("args", []),
                url=item.get("url", ""),
                headers=item.get("headers", {}),
                env=item.get("env", {}),
                auto_reconnect=item.get("auto_reconnect", True),
                timeout=float(item.get("timeout", 30.0)),
            )
        return result
    except Exception as e:
        logger.error(f"[MCPStorage] 加载 MCP 配置失败: {e}")
        return {}


def save_mcp_configs(configs: Dict[str, MCPServerConfig]) -> bool:
    """保存 MCP 服务器配置到磁盘"""
    path = get_mcp_config_path()
    try:
        serialized = {}
        for name, cfg in configs.items():
            serialized[name] = {
                "name": cfg.name,
                "transport_type": cfg.transport_type.value,
                "command": cfg.command,
                "args": cfg.args,
                "url": cfg.url,
                "headers": cfg.headers,
                "env": cfg.env,
                "auto_reconnect": cfg.auto_reconnect,
                "timeout": cfg.timeout,
            }
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"servers": serialized}, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logger.error(f"[MCPStorage] 保存 MCP 配置失败: {e}")
        return False


def save_single_server_config(config: MCPServerConfig) -> bool:
    """保存或更新单个服务器配置"""
    configs = load_mcp_configs()
    configs[config.name] = config
    return save_mcp_configs(configs)


def delete_single_server_config(name: str) -> bool:
    """删除单个服务器配置"""
    configs = load_mcp_configs()
    if name in configs:
        del configs[name]
        return save_mcp_configs(configs)
    return True


async def init_mcp_from_storage() -> int:
    """
    后端启动时调用：加载持久化的 MCP 服务器配置并异步建连、注册工具。
    返回成功连接并注册工具的服务器数量。
    """
    configs = load_mcp_configs()
    if not configs:
        logger.info("[MCPStorage] 无持久化 MCP 服务器配置")
        return 0

    manager = get_mcp_manager()
    proxy = _get_proxy()
    connected_count = 0

    for name, config in configs.items():
        try:
            await manager.add_server(config)
            # 异步连接（带容错，单个失败不影响其他）
            connected = await manager.connect(name)
            if connected:
                tool_count = await proxy.register_server_tools(name)
                logger.info(f"[MCPStorage] 服务器 {name} 已就绪，注册 {tool_count} 个工具")
                connected_count += 1
            else:
                logger.warning(f"[MCPStorage] 服务器 {name} 初始连接未就绪")
        except Exception as e:
            logger.error(f"[MCPStorage] 服务器 {name} 启动初始化异常: {e}")

    return connected_count

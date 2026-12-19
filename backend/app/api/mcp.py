"""
backend/app/api/mcp.py — MCP (Model Context Protocol) 管理 API 路由

提供对标 Claude Code / Trae / Antigravity 的外部 MCP 服务器管理能力：
  - GET    /api/mcp/servers          — 获取所有已配置/已连接的 MCP 服务器及其状态
  - POST   /api/mcp/servers          — 添加或更新 MCP 服务器（持久化并立即连接/发现工具）
  - DELETE /api/mcp/servers/{name}   — 移除 MCP 服务器（断开连接并注销对应 Agent 工具）
  - POST   /api/mcp/servers/{name}/connect    — 手动建立连接
  - POST   /api/mcp/servers/{name}/disconnect — 手动断开连接
  - POST   /api/mcp/servers/{name}/refresh    — 重新发现并注册服务器工具
  - GET    /api/mcp/tools            — 查询当前 Agent 工具总线中所有就绪的 MCP 工具
"""

import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.mcp_manager import (
    MCPServerConfig,
    MCPSpawnDenied,
    TransportType,
    assert_spawn_allowed,
    get_mcp_manager,
)
from app.core.mcp_storage import (
    load_mcp_configs,
    save_single_server_config,
    delete_single_server_config,
)
from app.core.mcp_tools import (
    _get_proxy,
    _mcp_discover_catalog,
    _spawn_policy_view,
    _spawn_row,
)
from app.core.agent_tool_registry import AgentToolRegistry

logger = logging.getLogger(__name__)

mcp_router = APIRouter(prefix="/mcp", tags=["MCP协议管理"])

RESOURCE_READ_MAX_CHARS = 160000


def _sync_dsh() -> Dict[str, Any]:
    """P1-2：MCP 配置变更后把受管 profile 重渲染，并让常驻内核下一轮重建。"""
    try:
        from app.core.mcp_dsh_sync import sync_mcp_to_dsh

        return sync_mcp_to_dsh()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MCP] 同步 DSH 内核 profile 失败: %s", exc)
        return {"changed": False, "reload": "none", "message": f"内核 profile 未同步：{exc}"}


def _resource_read_view(result: Dict[str, Any], uri: str) -> Dict[str, Any]:
    """把 MCP resources/read 的原始结果转成前端「文档卡」视图。

    MCP 的返回里 contents 可以是 text 或 base64 blob；这里只负责结构化与截断，
    不做任何“猜内容”的渲染。二进制资源如实标注，不把 base64 当正文显示。
    """
    if not isinstance(result, dict) or result.get("error"):
        return {
            "ok": False,
            "uri": uri,
            "message": str((result or {}).get("error") or "读取资源失败"),
            "documents": [],
        }
    documents: List[Dict[str, Any]] = []
    for item in result.get("contents") or []:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        blob = item.get("blob")
        text_value = text if isinstance(text, str) else ""
        truncated = len(text_value) > RESOURCE_READ_MAX_CHARS
        documents.append({
            "uri": str(item.get("uri") or uri),
            "mime_type": str(item.get("mimeType") or ""),
            "text": text_value[:RESOURCE_READ_MAX_CHARS],
            "truncated": truncated,
            "chars": len(text_value),
            "is_binary": bool(blob),
            "bytes": len(blob) if isinstance(blob, str) else 0,
        })
    return {
        "ok": bool(documents),
        "uri": uri,
        "message": "" if documents else "该资源没有返回任何内容",
        "documents": documents,
    }


class MCPServerCreateRequest(BaseModel):
    name: str = Field(..., description="服务器唯一标识名称", min_length=1)
    transport_type: str = Field("stdio", description="传输类型: stdio / sse / streamable_http / websocket")
    command: str = Field("", description="stdio 模式可执行命令 (如 node, python, npx)")
    args: List[str] = Field(default_factory=list, description="命令参数列表")
    url: str = Field("", description="网络传输模式 (sse/http/ws) 的服务器地址")
    headers: Dict[str, str] = Field(default_factory=dict, description="HTTP 请求头")
    env: Dict[str, str] = Field(default_factory=dict, description="环境变量字典")
    auto_reconnect: bool = Field(True, description="网络断开时是否自动重连")
    timeout: float = Field(30.0, description="请求超时时间(秒)")


MASKED_SECRET = "***[CONFIGURED]***"

DENIED_MESSAGE = "当前权限级别不允许启动本地命令，该 MCP 服务未保存也未启动"


def _require_spawn_allowed(command: str) -> None:
    """命令类服务在受限策略下直接拒绝，且必须在落盘/起进程之前调用。

    真正的起进程兜底门在 StdioTransport.connect()，这里只是把拒绝提前到
    用户可见的入口，避免"配置存了但进程起不来"的静默半成功。
    """
    try:
        assert_spawn_allowed(command)
    except MCPSpawnDenied:
        raise HTTPException(status_code=403, detail=DENIED_MESSAGE)


def _mask_secrets(d: Optional[Dict[str, str]]) -> Dict[str, str]:
    if not d:
        return {}
    return {k: MASKED_SECRET if (v and str(v).strip()) else "" for k, v in d.items()}


@mcp_router.get("/servers")
async def list_mcp_servers():
    """获取所有已保存及活跃的 MCP 服务器列表与连接状态（敏感凭据自动脱敏）

    T-081：授权可见性——复用 mcp_tools 的 _spawn_policy_view / _spawn_row（与
    mcp_list_servers 同一真源，不二次实现），每条带上「这个服务会不会在本机起进程」，
    受限权限档下界面据此如实说「需要本地命令，当前不允许」，而不是显示成未连接让人反复重试。
    """
    manager = get_mcp_manager()
    statuses = manager.list_servers()
    configs = load_mcp_configs()
    policy = _spawn_policy_view()

    status_map = {s.name: s for s in statuses}
    result = []

    # 合并持久化配置与运行态状态（敏感数据脱敏返回）
    for name, cfg in configs.items():
        st = status_map.get(name)
        result.append({
            "name": name,
            "transport_type": cfg.transport_type.value,
            "command": cfg.command,
            "args": cfg.args,
            "url": cfg.url,
            "headers": _mask_secrets(cfg.headers),
            "env": _mask_secrets(cfg.env),
            "auto_reconnect": cfg.auto_reconnect,
            "timeout": cfg.timeout,
            "state": st.state if st else "disconnected",
            # 配置在磁盘、运行态里没有 → 历史遗留的「存了但起不来」条目，界面要标出来并允许删
            "orphaned": st is None,
            "tools_count": st.tools_count if st else 0,
            "resources_count": st.resources_count if st else 0,
            "resource_templates_count": st.resource_templates_count if st else 0,
            "prompts_count": st.prompts_count if st else 0,
            "last_error": st.last_error if st else "",
            "connected_at": st.connected_at if st else 0.0,
            **_spawn_row(cfg.transport_type.value, policy),
        })

    return {
        "code": 0,
        "message": "success",
        "data": {
            "servers": result,
            "stats": manager.get_stats(),
            "spawn_policy": policy,
        },
    }


@mcp_router.post("/test-connection")
async def test_mcp_connection(request: MCPServerCreateRequest):
    """
    轻量测试 MCP 服务器连通性并探测可用工具（不写入持久化配置）。
    对标 Claude Code / Antigravity MCP 连接测试门禁。
    """
    try:
        tt = TransportType(request.transport_type)
    except ValueError:
        return {"code": 1, "success": False, "message": f"不支持的传输协议类型: {request.transport_type}"}

    # 如果针对已有配置进行测试且前端传入脱敏占位符，恢复已存储的真实秘钥
    headers = dict(request.headers)
    env = dict(request.env)
    existing_configs = load_mcp_configs()
    existing_cfg = existing_configs.get(request.name.strip())
    if existing_cfg:
        if existing_cfg.headers:
            for k, v in list(headers.items()):
                if v == MASKED_SECRET:
                    headers[k] = existing_cfg.headers.get(k, "")
        if existing_cfg.env:
            for k, v in list(env.items()):
                if v == MASKED_SECRET:
                    env[k] = existing_cfg.env.get(k, "")

    if tt == TransportType.STDIO and request.command.strip():
        # 连通性探测会真的拉起命令：受限策略下同样不许起进程
        _require_spawn_allowed(request.command.strip())

    test_name = f"_test_{request.name.strip() or 'probe'}"
    cfg = MCPServerConfig(
        name=test_name,
        transport_type=tt,
        command=request.command.strip(),
        args=request.args,
        url=request.url.strip(),
        headers=headers,
        env=env,
        auto_reconnect=False,
        timeout=min(request.timeout or 10.0, 15.0),
    )

    manager = get_mcp_manager()
    try:
        await manager.add_server(cfg)
        connected = await manager.connect(test_name)
        tools = []
        if connected:
            sess = manager.get_server(test_name)
            if sess:
                raw_tools = await sess.discover_tools()
                tools = [{"name": t.name, "description": t.description} for t in raw_tools]
        await manager.disconnect(test_name)
        await manager.remove_server(test_name)

        if connected:
            return {
                "code": 0,
                "success": True,
                "message": f"连接测试成功！探测到 {len(tools)} 个 MCP 工具",
                "data": {"connected": True, "tools_count": len(tools), "tools": tools},
            }
        else:
            return {
                "code": 1,
                "success": False,
                "message": "未能建立连接，请检查命令、URL 或本地进程状态",
                "data": {"connected": False, "tools_count": 0},
            }
    except Exception as e:
        try:
            await manager.remove_server(test_name)
        except Exception as re_err:
            logger.debug(f"[MCP] 清理测试服务器实例失败: {re_err}")
        return {
            "code": 1,
            "success": False,
            "message": f"连接测试失败: {str(e)}",
            "data": {"connected": False, "error": str(e)},
        }


@mcp_router.post("/servers")
async def add_or_update_mcp_server(request: MCPServerCreateRequest):
    """添加或更新 MCP 服务器配置，并自动建立连接与注册工具"""
    try:
        tt = TransportType(request.transport_type)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"不支持的传输协议类型: {request.transport_type}")

    if tt == TransportType.STDIO and not request.command.strip():
        raise HTTPException(status_code=400, detail="stdio 模式必须提供 command 命令")
    if tt == TransportType.STDIO:
        # 拒绝发生在 save_single_server_config / manager.connect 之前：不落盘、不起进程
        _require_spawn_allowed(request.command.strip())
    if tt in (TransportType.SSE, TransportType.STREAMABLE_HTTP, TransportType.WEBSOCKET) and not request.url.strip():
        raise HTTPException(status_code=400, detail="网络传输模式必须提供 url")

    server_name = request.name.strip()
    existing_configs = load_mcp_configs()
    existing_cfg = existing_configs.get(server_name)

    # 密码与敏感配置保留机制：若前端传入脱敏占位符 "***[CONFIGURED]***"，保留原有配置的真实值
    headers = dict(request.headers)
    if existing_cfg and existing_cfg.headers:
        for k, v in list(headers.items()):
            if v == MASKED_SECRET:
                headers[k] = existing_cfg.headers.get(k, "")

    env = dict(request.env)
    if existing_cfg and existing_cfg.env:
        for k, v in list(env.items()):
            if v == MASKED_SECRET:
                env[k] = existing_cfg.env.get(k, "")

    cfg = MCPServerConfig(
        name=server_name,
        transport_type=tt,
        command=request.command.strip(),
        args=request.args,
        url=request.url.strip(),
        headers=headers,
        env=env,
        auto_reconnect=request.auto_reconnect,
        timeout=request.timeout,
    )

    # 1. 持久化存储
    save_single_server_config(cfg)

    # 2. 注册到管理器
    manager = get_mcp_manager()
    await manager.add_server(cfg)

    # 3. 异步尝试连接与发现工具
    connected = await manager.connect(cfg.name)
    tools_registered = 0
    if connected:
        proxy = _get_proxy()
        tools_registered = await proxy.register_server_tools(cfg.name)

    sess = manager.get_server(cfg.name)
    state = sess.state.value if sess else ("connected" if connected else "error")

    dsh_sync = _sync_dsh()
    if not connected:
        return {
            "code": 1,
            "success": False,
            "message": f"配置已保存，但服务器 {cfg.name} 未能连接（状态 {state}），请检查命令/地址后重试连接",
            "data": {
                "name": cfg.name, "connected": False, "state": state,
                "tools_registered": 0, "dsh_sync": dsh_sync,
            },
        }
    return {
        "code": 0,
        "success": True,
        "message": "success",
        "data": {
            "name": cfg.name,
            "connected": connected,
            "state": state,
            "tools_registered": tools_registered,
            "dsh_sync": dsh_sync,
        },
    }


@mcp_router.delete("/servers/{name}")
async def remove_mcp_server(name: str):
    """移除 MCP 服务器，注销对应 Agent 工具并断开连接"""
    proxy = _get_proxy()
    await proxy.unregister_server_tools(name)

    manager = get_mcp_manager()
    await manager.remove_server(name)

    delete_single_server_config(name)
    dsh_sync = _sync_dsh()
    return {
        "code": 0,
        "message": f"服务器 {name} 已成功移除",
        "data": {"name": name, "dsh_sync": dsh_sync},
    }


@mcp_router.post("/servers/{name}/connect")
async def connect_mcp_server(name: str):
    """手动连接指定的 MCP 服务器并注册其工具"""
    manager = get_mcp_manager()
    configs = load_mcp_configs()
    if name not in configs and not manager.get_server(name):
        raise HTTPException(status_code=404, detail=f"未找到服务器配置: {name}")

    if name in configs and configs[name].transport_type == TransportType.STDIO:
        _require_spawn_allowed(configs[name].command)

    if name in configs:
        await manager.add_server(configs[name])

    connected = await manager.connect(name)
    tools_count = 0
    if connected:
        proxy = _get_proxy()
        tools_count = await proxy.register_server_tools(name)

    if not connected:
        return {
            "code": 1,
            "success": False,
            "message": f"服务器 {name} 未能连接，请检查命令/地址后重试",
            "data": {"name": name, "connected": False,
                     "tools_registered": 0, "dsh_sync": _sync_dsh()},
        }
    return {
        "code": 0,
        "success": True,
        "message": "success",
        "data": {
            "name": name,
            "connected": connected,
            "tools_registered": tools_count,
            "dsh_sync": _sync_dsh(),
        },
    }


@mcp_router.post("/servers/{name}/disconnect")
async def disconnect_mcp_server(name: str):
    """手动断开指定的 MCP 服务器连接并注销其工具"""
    proxy = _get_proxy()
    await proxy.unregister_server_tools(name)

    manager = get_mcp_manager()
    disconnected = await manager.disconnect(name)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "name": name,
            "disconnected": disconnected,
            "dsh_sync": _sync_dsh(),
        },
    }


@mcp_router.post("/servers/{name}/refresh")
async def refresh_mcp_server_tools(name: str):
    """刷新指定 MCP 服务器的工具列表并同步至 Agent 工具总线"""
    manager = get_mcp_manager()
    sess = manager.get_server(name)
    if not sess:
        raise HTTPException(status_code=404, detail=f"服务器 {name} 未连接")

    proxy = _get_proxy()
    tools_count = await proxy.register_server_tools(name)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "name": name,
            "tools_registered": tools_count,
            "dsh_sync": _sync_dsh(),
        },
    }


@mcp_router.get("/tools")
async def list_all_mcp_tools(server_name: Optional[str] = None):
    """获取当前已注册到系统总线中的 MCP 工具（支持按 server_name 过滤特定服务器拥有的工具）"""
    all_tools = AgentToolRegistry.get_all_tools_metadata()
    mcp_tools = [t for t in all_tools if t.get("category") == "mcp"]
    if server_name:
        s_clean = server_name.strip()
        proxy = _get_proxy()
        owned_names = set(proxy._server_tools_map.get(s_clean, []))
        # 严禁使用可被伪造的 description 文本匹配或不安全的前缀匹配。
        # 工具归属判定必须以明确的服务器注册映射 (owned_names) 与工具元数据 (server_name) 为唯一真源；
        # 未能确定归属时必须 Fail-Closed，绝不把工具暴露给错误服务器。
        mcp_tools = [
            t for t in mcp_tools
            if (t.get("server_name") == s_clean) or (t.get("name") in owned_names and not t.get("server_name"))
        ]
    return {
        "code": 0,
        "message": "success",
        "data": {
            "total": len(mcp_tools),
            "tools": mcp_tools,
        },
    }


# ============================================================
# P1-2：MCP 预设目录 + 资源浏览器（resources / resource templates）
# ============================================================


class MCPResourceReadRequest(BaseModel):
    uri: str = Field(..., description="要读取的资源 URI", min_length=1)


@mcp_router.get("/presets")
async def list_mcp_presets(category: Optional[str] = None, query: Optional[str] = None):
    """官方预设目录（含 available / unavailable_reason，界面据此如实展示可挂载性）。"""
    from app.core.mcp_tools import resolve_python_interpreter

    result = await _mcp_discover_catalog(category=category, query=query)
    # 可用预设若写的是 "python"，回给界面的应是**真实解释器**：
    # 安装版 sys.executable 是 libai-backend.exe，不能拿去跑 Python 脚本。
    presets = []
    for preset in result.get("presets", []):
        item = dict(preset)
        if item.get("available") and str(item.get("command") or "").strip().lower() in ("python", "python3"):
            item["command"] = resolve_python_interpreter() or item["command"]
        presets.append(item)
    result["presets"] = presets
    return {"code": 0, "message": "success", "data": result}


def _require_session(name: str):
    """取已连接的会话；没连接就给中性、可处置的说明（不是 500，也不是空列表）。"""
    manager = get_mcp_manager()
    session = manager.get_server(name)
    if session is None:
        known = name in load_mcp_configs() or any(
            s.name == name for s in manager.list_servers()
        )
        if not known:
            raise HTTPException(status_code=404, detail=f"未找到服务器配置: {name}")
    return session


@mcp_router.get("/servers/{name}/resources")
async def list_server_resources(name: str):
    """列出一台 MCP 服务器声明的资源。"""
    session = _require_session(name)
    if session is None:
        return {
            "code": 1,
            "message": "该服务当前未连接，先建立连接后再浏览资源",
            "data": {"server_name": name, "resources": []},
        }
    resources = await session.list_resources()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "server_name": name,
            "resources": [
                {
                    "uri": r.uri,
                    "name": r.name,
                    "description": r.description,
                    "mime_type": r.mime_type,
                }
                for r in resources
            ],
        },
    }


@mcp_router.get("/servers/{name}/resource-templates")
async def list_server_resource_templates(name: str):
    """列出一台 MCP 服务器声明的资源模板（按参数展开的 URI）。"""
    session = _require_session(name)
    if session is None:
        return {
            "code": 1,
            "message": "该服务当前未连接，先建立连接后再浏览资源模板",
            "data": {"server_name": name, "templates": []},
        }
    templates = await session.list_resource_templates()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "server_name": name,
            "templates": [
                {
                    "uri_template": t.uri_template,
                    "name": t.name,
                    "description": t.description,
                    "mime_type": t.mime_type,
                }
                for t in templates
            ],
        },
    }


@mcp_router.post("/servers/{name}/resources/read")
async def read_server_resource(name: str, request: MCPResourceReadRequest):
    """读取一条资源，返回可直接排版成文档卡的结构化视图（不是原始 JSON）。"""
    session = _require_session(name)
    if session is None:
        return {
            "code": 1,
            "message": "该服务当前未连接，先建立连接后再读取资源",
            "data": {"server_name": name, "uri": request.uri, "documents": []},
        }
    result = await session.read_resource(request.uri.strip())
    view = _resource_read_view(result, request.uri.strip())
    return {
        "code": 0 if view["ok"] else 1,
        "message": "success" if view["ok"] else (view["message"] or "读取资源失败"),
        "data": {"server_name": name, **view},
    }

"""
MCP 工具代理与注册 (MCP Tool Proxy & Registration)
对标: Claude Code MCPTool (src/services/mcp/MCPTool.ts)

将 MCP 服务器提供的工具、资源、Prompt 代理注册到 AgentToolRegistry，
使 Agent 智能体可以透明地调用外部 MCP 服务器的全部能力。

核心组件:
  - MCPToolProxy: 工具代理器，发现并注册 MCP 服务器工具到本地注册表
  - MCP 资源工具: 列出/读取 MCP 服务器资源
  - MCP Prompt 工具: 列出/获取 MCP 服务器 Prompt
  - MCP 管理工具: 服务器生命周期管理 (添加/移除/刷新)
  - initialize_mcp_tools(): 注册所有 MCP 管理工具

设计原则:
  - 幂等注册: 重复调用不会创建重复工具
  - 优雅降级: MCP 故障不影响核心创作功能
  - 动态发现: 服务器工具变更时自动刷新注册
"""

import logging
from typing import Any, Dict, List, Optional
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


_PYTHON_MISSING_ERROR = (
    "未找到可用的 Python 解释器：安装版不内置 Python，无法启动 stdio 类型的 Python MCP 服务。"
    "请安装 Python 3.10+ 并勾选「Add python.exe to PATH」，或改用 HTTP/SSE 传输。"
)


def resolve_python_interpreter() -> str:
    """返回能运行 Python MCP 适配器的真实解释器绝对路径（找不到返回空串）。

    为什么不能直接用 sys.executable：安装版是 PyInstaller 冻结包，sys.executable 指向
    libai-backend.exe，并不是 Python。旧实现把裸 ``python`` 直接映射成 sys.executable，
    于是 stdio MCP 子进程实际在启动后端本体，握手必然失败，而错误只剩一句「未知错误」
    （2026-12-08 用户实测：手动 ``python -u script`` 握手成功，mcp_add_server 却失败）。
    """
    import os
    import shutil
    import sys

    if not getattr(sys, "frozen", False):
        return sys.executable

    override = (os.getenv("LIZUI_PYTHON_EXE") or "").strip().strip('"')
    if override and os.path.isfile(override):
        return os.path.realpath(override)

    def _usable(path: str) -> bool:
        try:
            if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
                return False
            # Windows 应用商店的 python.exe 是 0 字节应用执行别名，启动只会弹商店
            return "\\windowsapps\\" not in path.lower()
        except OSError:
            return False

    for name in ("python", "python3", "python.exe", "python3.exe"):
        found = shutil.which(name)
        if found and _usable(found):
            return os.path.realpath(found)
    launcher = shutil.which("py")
    if launcher and _usable(launcher):
        return os.path.realpath(launcher)
    return ""


# ============================================================
# MCP 工具代理器
# ============================================================

class MCPToolProxy:
    """
    MCP 服务器工具代理器。
    将远程 MCP 服务器提供的工具发现并注册到本地 AgentToolRegistry，
    使智能体可以像调用本地工具一样调用 MCP 服务器工具。
    对标 Claude Code 的 MCPTool。
    """

    def __init__(self):
        # 记录每个服务器注册了哪些工具名，便于注销
        self._server_tools_map: Dict[str, List[str]] = {}

    async def discover_tools(self, server_name: str) -> List[Dict[str, Any]]:
        """
        发现指定 MCP 服务器提供的所有工具。
        
        参数:
            server_name: MCP 服务器名称
        
        返回:
            工具描述列表 [{"name": ..., "description": ..., "input_schema": ...}, ...]
        """
        try:
            from app.core.mcp_manager import get_mcp_manager
            manager = get_mcp_manager()
            session = manager.get_server(server_name)

            if session is None:
                logger.warning(f"[MCPProxy] 服务器 {server_name} 未连接")
                return []

            tools = await session.list_tools()
            result = []
            for tool in tools:
                result.append({
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.input_schema,
                })
            logger.info(f"[MCPProxy] 服务器 {server_name} 发现 {len(result)} 个工具")
            return result
        except Exception as e:
            logger.error(f"[MCPProxy] 发现服务器 {server_name} 工具失败: {e}")
            return []

    async def register_server_tools(self, server_name: str) -> int:
        """
        将指定 MCP 服务器的所有工具注册到本地 AgentToolRegistry。
        每个工具会被包装为异步函数，调用时转发到 MCP 服务器执行。
        
        参数:
            server_name: MCP 服务器名称
        
        返回:
            成功注册的工具数量
        """
        try:
            from app.core.agent_tool_registry import AgentToolRegistry
            from app.core.mcp_manager import get_mcp_manager

            manager = get_mcp_manager()
            session = manager.get_server(server_name)

            if session is None:
                logger.warning(f"[MCPProxy] 服务器 {server_name} 未连接，无法注册工具")
                return 0

            # 先注销旧工具 (幂等)
            await self.unregister_server_tools(server_name)

            tools = await session.list_tools()
            registered_names = []

            for tool in tools:
                # 生成本地注册名: mcp_{server_name}_{tool_name}
                local_name = f"mcp_{server_name}_{tool.name}"

                # 创建闭包包装函数 (注意捕获变量)
                tool_name = tool.name
                tool_desc = tool.description or f"MCP 工具: {tool.name} (来自 {server_name})"
                tool_schema = tool.input_schema or {"type": "object", "properties": {}}

                async def _mcp_tool_caller(
                    _server=server_name,
                    _tool=tool_name,
                    **kwargs,
                ):
                    """MCP 工具调用包装器"""
                    return await self._call_mcp_tool(_server, _tool, kwargs)

                AgentToolRegistry.register_tool(
                    name=local_name,
                    description=f"[MCP/{server_name}] {tool_desc}",
                    func=_mcp_tool_caller,
                    schema=tool_schema,
                    category="mcp",
                    server_name=server_name,
                )
                registered_names.append(local_name)

            self._server_tools_map[server_name] = registered_names
            logger.info(
                f"[MCPProxy] 服务器 {server_name} 注册了 {len(registered_names)} 个工具"
            )
            return len(registered_names)

        except Exception as e:
            logger.error(f"[MCPProxy] 注册服务器 {server_name} 工具失败: {e}")
            return 0

    async def unregister_server_tools(self, server_name: str) -> int:
        """
        注销指定 MCP 服务器注册的所有工具。
        
        参数:
            server_name: MCP 服务器名称
        
        返回:
            注销的工具数量
        """
        try:
            from app.core.agent_tool_registry import AgentToolRegistry

            tool_names = self._server_tools_map.get(server_name, [])
            for name in tool_names:
                AgentToolRegistry.unregister_tool(name)

            count = len(tool_names)
            self._server_tools_map.pop(server_name, None)

            if count > 0:
                logger.info(f"[MCPProxy] 已注销服务器 {server_name} 的 {count} 个工具")
            return count

        except Exception as e:
            logger.error(f"[MCPProxy] 注销服务器 {server_name} 工具失败: {e}")
            return 0

    async def _call_mcp_tool(
        self, server_name: str, tool_name: str, args: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        调用 MCP 服务器上的指定工具。
        
        参数:
            server_name: 服务器名称
            tool_name: 工具名称
            args: 工具参数
        
        返回:
            工具执行结果
        """
        try:
            from app.core.mcp_manager import get_mcp_manager

            manager = get_mcp_manager()
            session = manager.get_server(server_name)

            if session is None:
                raise ConnectionError(f"MCP 服务器 {server_name} 未连接")

            return await session.call_tool(tool_name, args)

        except Exception as e:
            logger.error(
                f"[MCPProxy] 调用 {server_name}/{tool_name} 失败: {e}"
            )
            raise

    def get_registered_tools(self) -> Dict[str, List[str]]:
        """获取所有已注册的 MCP 工具映射 {server_name: [tool_names]}"""
        return dict(self._server_tools_map)


# ============================================================
# MCP 工具函数 (注册到 AgentToolRegistry 的管理工具)
# ============================================================

# 全局代理器实例
_proxy: Optional[MCPToolProxy] = None


def _get_proxy() -> MCPToolProxy:
    """获取全局 MCPToolProxy 单例"""
    global _proxy
    if _proxy is None:
        _proxy = MCPToolProxy()
    return _proxy


def _sync_dsh_safely() -> Dict[str, Any]:
    """MCP 配置变更后同步到 DSH 内核 profile；同步失败不影响本次 MCP 操作本身。"""
    try:
        from app.core.mcp_dsh_sync import sync_mcp_to_dsh

        return sync_mcp_to_dsh()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MCP] 同步 DSH 内核 profile 失败: %s", exc)
        return {"changed": False, "reload": "none", "message": f"内核 profile 未同步：{exc}"}


# ---- MCP 管理工具 ----

# 起进程策略的真源是 mcp_manager.assert_spawn_allowed；这里只做「可见性」分类用。
_SPAWN_FULL_ACCESS = "danger-full-access"


def _spawn_policy_view() -> Dict[str, Any]:
    """起进程策略的只读快照（与插件侧 spawn_policy 同形）。"""
    from app.core.mcp_manager import resolve_spawn_policy

    policy = resolve_spawn_policy()
    return {"policy": policy, "allowed": policy == _SPAWN_FULL_ACCESS}


def _spawn_row(transport_type: str, policy: Dict[str, Any]) -> Dict[str, Any]:
    """单条服务的「会不会在本机起进程」标记（stdio 才会起进程）。"""
    is_stdio = str(transport_type or "") == "stdio"
    blocked = bool(is_stdio and not policy["allowed"])
    return {
        "spawn_blocked": blocked,
        "spawn_blocked_reason": (
            f"当前权限档（{policy['policy']}）不允许在本机运行命令，该服务起不来" if blocked else ""
        ),
    }


async def _mcp_list_servers() -> Dict[str, Any]:
    """列出已配置/已连接的 MCP 服务器及其状态，并标出「配置在、但当前起不来」的存量条目。"""
    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        policy = _spawn_policy_view()
        servers = manager.list_servers()
        result = []
        for s in servers:
            result.append({
                "name": s.name,
                "state": s.state,
                "transport_type": s.transport_type,
                "tools_count": s.tools_count,
                "resources_count": s.resources_count,
                "prompts_count": s.prompts_count,
                "last_error": s.last_error,
                "connected_at": s.connected_at,
                **_spawn_row(s.transport_type, policy),
            })
        # 存量孤儿：磁盘上有配置、管理器里却没有（启动时没加载/加载失败）的条目。
        # 这些正是「配置存在但起不来」的历史遗留，必须能被看见并用 mcp_remove_server 删掉。
        seen = {row["name"] for row in result}
        try:
            from app.core.mcp_storage import load_mcp_configs

            for name, cfg in load_mcp_configs().items():
                if name in seen:
                    continue
                tt = cfg.transport_type.value if hasattr(cfg.transport_type, "value") else str(cfg.transport_type)
                row = _spawn_row(tt, policy)
                result.append({
                    "name": name,
                    "state": "orphaned",
                    "transport_type": tt,
                    "tools_count": 0,
                    "resources_count": 0,
                    "prompts_count": 0,
                    "last_error": row["spawn_blocked_reason"] or "配置存在但当前未运行",
                    "connected_at": 0.0,
                    **row,
                })
        except Exception as cfg_err:
            logger.warning(f"[MCP] 读取持久化配置失败（孤儿条目不可见）: {cfg_err}")
        import sys as _sys

        return {
            "success": True,
            "servers": result,
            "stats": manager.get_stats(),
            "spawn_policy": policy,
            # 连接状态的唯一真源与传输语义：防止模型把“stdio 没有 HTTP 端点”的 404
            # 误判成连接失败，或无视 state=connected 反复重装。
            "connection_semantics": {
                "truth_source": "本工具的 state / tools_count / last_error 与 mcp_call_tool 的返回值",
                "stdio": "stdio 通过标准输入输出通信，没有 HTTP 端点；HTTP 404 不代表连接失败",
                "http_like": "sse / streamable_http / websocket 才使用 URL",
                "failure_rule": "只有 state=error/disconnected/orphaned 或 mcp_call_tool 返回 success=false 才算失败",
            },
            # 让模型一次拿到环境事实，不必靠猜测/反复扫盘：
            # 是否冻结包、真实 Python、真实 adapters 目录、平台。
            "environment": {
                "frozen": bool(getattr(_sys, "frozen", False)),
                "platform": _sys.platform,
                "python_interpreter": resolve_python_interpreter(),
                "adapters_dir": str(_adapters_dir_path()),
            },
        }
    except Exception as e:
        logger.error(f"[MCP] 列出服务器失败: {e}")
        return {"success": False, "servers": [], "error": str(e)}


async def _mcp_add_server(
    name: str = "",
    transport_type: str = "",
    command: str = "",
    args: str = "",
    url: str = "",
    headers: str = "",
    env: str = "",
) -> Dict[str, Any]:
    """
    添加一个 MCP 服务器。

    参数:
        name: 服务器唯一名称
        transport_type: 传输类型 (stdio/sse/streamable_http/websocket)
        command: stdio 模式的启动命令
        args: 命令参数 (JSON 数组字符串)
        url: sse/http/ws 的 URL
        headers: HTTP 请求头 (JSON 对象字符串)
        env: 子进程环境变量 (JSON 对象字符串)
    """
    import json

    name = str(name or "").strip()
    transport_type = str(transport_type or "").strip()
    if not name or not transport_type:
        return {
            "success": False,
            "ready_now": False,
            "error": "缺少必填参数 name 或 transport_type（stdio / sse / streamable_http / websocket）",
            "persisted": False,
        }

    try:
        from app.core.mcp_manager import (
            MCPSpawnDenied,
            assert_spawn_allowed,
            get_mcp_manager,
            resolve_spawn_policy,
        )
        manager = get_mcp_manager()

        # 解析参数（兼容 list 或 JSON 字符串）
        parsed_args = []
        if args:
            if isinstance(args, list):
                parsed_args = [str(a) for a in args]
            elif isinstance(args, str):
                try:
                    loaded = json.loads(args)
                    parsed_args = [str(a) for a in loaded] if isinstance(loaded, list) else [str(loaded)]
                except json.JSONDecodeError:
                    parsed_args = [a.strip() for a in args.split(",") if a.strip()]

        parsed_headers = {}
        if headers:
            if isinstance(headers, dict):
                parsed_headers = headers
            elif isinstance(headers, str):
                try:
                    parsed_headers = json.loads(headers)
                except json.JSONDecodeError as exc:
                    logger.debug("[MCPTools] Suppressed: %s", exc)

        parsed_env = {}
        if env:
            if isinstance(env, dict):
                parsed_env = env
            elif isinstance(env, str):
                try:
                    parsed_env = json.loads(env)
                except json.JSONDecodeError as exc:
                    logger.debug("[MCPTools] Suppressed: %s", exc)

        # stdio 命令归一化：兼容模型把 "python foo.py" 整串塞进 command
        if str(transport_type or "").strip().lower() == "stdio":
            import shlex
            from pathlib import Path as _Path

            cmd_str = str(command or "").strip()
            if cmd_str and not parsed_args and (" " in cmd_str or "\t" in cmd_str) and not _Path(cmd_str).exists():
                try:
                    parts = [p.strip('"\'') for p in shlex.split(cmd_str, posix=False) if p.strip()]
                    if len(parts) >= 2:
                        command = parts[0]
                        parsed_args = parts[1:]
                except ValueError as _sh_err:
                    logger.debug("[MCP] shlex 拆分 command 跳过: %s", _sh_err)

        # T-081：stdio 会在本机真起进程——先查策略，再改管理器状态、再连
        command_preview = " ".join(
            [str(command or "")] + [str(a) for a in parsed_args]
        ).strip()
        if str(transport_type or "").strip().lower() == "stdio":
            try:
                assert_spawn_allowed(command_preview or str(command or ""))
            except MCPSpawnDenied:
                policy = resolve_spawn_policy()
                logger.warning(f"[MCP] 受限策略（{policy}）下拒绝添加 stdio 服务: {name}")
                return {
                    "success": False,
                    "error": (
                        f"当前权限档不允许在本机运行命令，未添加 [{name}]（{policy}）："
                        f"未保存配置、未启动进程"
                    ),
                    "denied": "spawn_denied",
                    "policy": policy,
                    "command_preview": command_preview,
                }

            # 放行后再把裸 python 映射为**真实解释器**（安装版必须走系统 Python，
            # 不能是冻结的 libai-backend.exe），并把相对 .py 路径解析为绝对路径
            from pathlib import Path as _Path2

            if str(command or "").strip().lower() in ("python", "python3", "python.exe", "python3.exe", "py", "py.exe"):
                resolved_python = resolve_python_interpreter()
                if not resolved_python:
                    return {
                        "success": False,
                        "ready_now": False,
                        "error": _PYTHON_MISSING_ERROR,
                        "name": name,
                        "persisted": False,
                    }
                command = resolved_python
            _repo_root = _Path2(__file__).resolve().parents[3]
            _resolved_args: list[str] = []
            for a in parsed_args:
                if isinstance(a, str) and a.lower().endswith(".py") and not _Path2(a).is_absolute():
                    cand_root = _repo_root / a
                    if cand_root.exists():
                        _resolved_args.append(str(cand_root.resolve()))
                        continue
                _resolved_args.append(a)
            parsed_args = _resolved_args
            # P0-5/P0-6：stdio 启动前校验脚本路径是否真实存在，避免写入死路径污染 MCP 配置
            for a in parsed_args:
                if isinstance(a, str) and a.lower().endswith((".py", ".js", ".mjs")) and not a.startswith("-"):
                    ap = _Path2(a)
                    if ap.is_absolute() and not ap.exists():
                        return {
                            "success": False,
                            "ready_now": False,
                            "error": f"指定的 MCP 脚本文件不存在：{a}。请先用文件写入工具落盘并验证后再挂载。",
                            "name": name,
                            "persisted": False,
                        }

        config = {
            "command": command,
            "args": parsed_args,
            "url": url,
            "headers": parsed_headers,
            "env": parsed_env,
        }

        success = await manager.add_server(name, transport_type, config)
        if success:
            # P1-1：先连接并通过 tools/list 验证后再落盘，消除崩溃/异常窗口下的坏配置残留
            connected = await manager.connect(name)
            if connected:
                # 自动发现并注册工具
                proxy = _get_proxy()
                tool_count = await proxy.register_server_tools(name)
                session = manager.get_server(name)
                registered_tools = [t.name for t in session.tools] if session else []
                # P0-6 连接验证门：tools/list 为空不得宣称已连接成功，立即回滚并明说原因
                if tool_count <= 0 or not registered_tools:
                    try:
                        await manager.remove_server(name)
                    except Exception as _zero_rb_err:
                        logger.warning(f"[MCP] 清理零工具服务器 {name} 异常: {_zero_rb_err}")
                    return {
                        "success": False,
                        "ready_now": False,
                        "error": f"服务器 {name} 虽已启动但未发现任何可用工具（tools/list 为空），已回滚配置。请检查脚本协议实现后重试。",
                        "name": name,
                        "registered_tools": [],
                        "persisted": False,
                    }
                persisted = True
                try:
                    from app.core.mcp_manager import MCPServerConfig, TransportType
                    from app.core.mcp_storage import save_single_server_config

                    save_single_server_config(MCPServerConfig(
                        name=name,
                        transport_type=TransportType(transport_type),
                        command=command,
                        args=parsed_args,
                        url=url,
                        headers=parsed_headers,
                        env=parsed_env,
                    ))
                except Exception as persist_exc:  # noqa: BLE001
                    persisted = False
                    logger.warning(f"[MCP] 服务器 {name} 配置落盘失败（本次仍可用）: {persist_exc}")
                _persist_note = "" if persisted else "（注意：本次内存连接可用，但配置持久化落盘失败，重启后可能丢失）"
                return {
                    "success": True,
                    "ready_now": True,
                    "connection_state": "connected",
                    "transport_type": transport_type,
                    "message": (
                        f"服务器 {name} 已添加并实时连接成功，已注册 {tool_count} 个工具"
                        f"（{', '.join(registered_tools)}）。当前轮次已立即可通过 mcp_call_tool 调用验证，无需等下一轮。{_persist_note}"
                    ),
                    "name": name,
                    "registered_tools": registered_tools,
                    "persisted": persisted,
                    "dsh_sync": _sync_dsh_safely(),
                }
            else:
                session = manager.get_server(name)
                last_err = (
                    manager.get_last_connect_error(name)
                    or (session.last_error if session else "")
                    or "未知错误"
                )
                # 连接失败时清理内存状态（未落盘），避免把坏配置报成 success=True 误导模型
                try:
                    from app.core.mcp_storage import delete_single_server_config
                    delete_single_server_config(name)
                    await manager.remove_server(name)
                except Exception as _rb_err:
                    logger.warning(f"[MCP] 清理连接失败的服务器 {name} 异常: {_rb_err}")
                return {
                    "success": False,
                    "ready_now": False,
                    "error": f"服务器 {name} 启动或握手失败: {last_err}",
                    "message": (
                        f"服务器 {name} 启动或握手失败: {last_err}（已回滚配置）。"
                        f"下一步：① 手动执行 `{command_preview}` 并在 stdin 输入 initialize 看是否能响应；"
                        f"② Python 适配器确认解释器 `{resolve_python_interpreter() or '未找到'}` 已安装脚本所需依赖；"
                        "③ 仍是环境问题就改用 HTTP/SSE 传输。"
                    ),
                    "name": name,
                    "persisted": False,
                    "command_preview": command_preview,
                    "python_interpreter": resolve_python_interpreter(),
                }
        else:
            return {"success": False, "message": f"添加服务器 {name} 失败"}

    except Exception as e:
        logger.error(f"[MCP] 添加服务器失败: {e}")
        try:
            from app.core.mcp_manager import get_mcp_manager
            from app.core.mcp_storage import delete_single_server_config
            delete_single_server_config(name)
            await get_mcp_manager().remove_server(name)
        except Exception as _exc_rb:
            logger.debug(f"[MCP] 异常清理 {name} 跳过: {_exc_rb}")
        return {"success": False, "ready_now": False, "error": str(e), "persisted": False}


async def _mcp_remove_server(name: str) -> Dict[str, Any]:
    """移除一个 MCP 服务器 (先注销工具再断开连接)"""
    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()

        # 先注销该服务器的工具
        proxy = _get_proxy()
        await proxy.unregister_server_tools(name)

        # 移除服务器（内存 + 持久化配置都要删；否则重启后孤儿条目会再次出现）
        success = await manager.remove_server(name)
        if not success:
            return {"success": False, "message": f"移除服务器 {name} 失败"}
        persisted = True
        try:
            from app.core.mcp_storage import delete_single_server_config

            persisted = delete_single_server_config(name)
        except Exception as persist_exc:  # noqa: BLE001
            persisted = False
            logger.warning(f"[MCP] 删除服务器 {name} 持久化配置失败: {persist_exc}")
        return {
            "success": True,
            "persisted": persisted,
            "message": f"服务器 {name} 已移除",
            "dsh_sync": _sync_dsh_safely(),
        }

    except Exception as e:
        logger.error(f"[MCP] 移除服务器失败: {e}")
        return {"success": False, "error": str(e)}


async def _mcp_refresh_tools(server_name: str) -> Dict[str, Any]:
    """刷新指定 MCP 服务器的工具列表 (重新发现并注册)"""
    try:
        proxy = _get_proxy()
        # 先注销旧工具
        await proxy.unregister_server_tools(server_name)
        # 重新发现并注册
        count = await proxy.register_server_tools(server_name)
        return {
            "success": True,
            "message": f"已刷新服务器 {server_name} 的工具列表，注册了 {count} 个工具",
            "tools_count": count,
            "dsh_sync": _sync_dsh_safely(),
        }
    except Exception as e:
        logger.error(f"[MCP] 刷新工具失败: {e}")
        return {"success": False, "error": str(e)}


# ---- MCP 资源工具 ----

async def _mcp_list_resources(server_name: str) -> Dict[str, Any]:
    """列出指定 MCP 服务器提供的资源"""
    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        session = manager.get_server(server_name)

        if session is None:
            return {"success": False, "error": f"服务器 {server_name} 未连接"}

        resources = await session.list_resources()
        result = []
        for r in resources:
            result.append({
                "uri": r.uri,
                "name": r.name,
                "description": r.description,
                "mime_type": r.mime_type,
            })
        return {"success": True, "resources": result}

    except Exception as e:
        logger.error(f"[MCP] 列出资源失败: {e}")
        return {"success": False, "error": str(e)}


async def _mcp_read_resource(server_name: str, uri: str) -> Dict[str, Any]:
    """读取指定 MCP 服务器的资源内容"""
    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        session = manager.get_server(server_name)

        if session is None:
            return {"success": False, "error": f"服务器 {server_name} 未连接"}

        result = await session.read_resource(uri)
        return {"success": True, "data": result}

    except Exception as e:
        logger.error(f"[MCP] 读取资源失败: {e}")
        return {"success": False, "error": str(e)}


async def _mcp_list_resource_templates(server_name: str) -> Dict[str, Any]:
    """列出指定 MCP 服务器声明的资源模板（resources/templates/list）。"""
    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        session = manager.get_server(server_name)

        if session is None:
            return {"success": False, "error": f"服务器 {server_name} 未连接"}

        templates = await session.list_resource_templates()
        result = []
        for t in templates:
            result.append({
                "uri_template": t.uri_template,
                "name": t.name,
                "description": t.description,
                "mime_type": t.mime_type,
            })
        return {"success": True, "templates": result}

    except Exception as e:
        logger.error(f"[MCP] 列出资源模板失败: {e}")
        return {"success": False, "error": str(e)}


# ---- MCP Prompt 工具 ----

async def _mcp_list_prompts(server_name: str) -> Dict[str, Any]:
    """列出指定 MCP 服务器提供的 Prompt"""
    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        session = manager.get_server(server_name)

        if session is None:
            return {"success": False, "error": f"服务器 {server_name} 未连接"}

        prompts = await session.list_prompts()
        result = []
        for p in prompts:
            result.append({
                "name": p.name,
                "description": p.description,
                "arguments": p.arguments,
            })
        return {"success": True, "prompts": result}

    except Exception as e:
        logger.error(f"[MCP] 列出 Prompt 失败: {e}")
        return {"success": False, "error": str(e)}


async def _mcp_get_prompt(
    server_name: str, name: str, arguments: str = ""
) -> Dict[str, Any]:
    """
    获取指定 MCP 服务器的 Prompt 内容。

    参数:
        server_name: 服务器名称
        name: Prompt 名称
        arguments: Prompt 参数 (JSON 对象字符串)
    """
    import json

    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        session = manager.get_server(server_name)

        if session is None:
            return {"success": False, "error": f"服务器 {server_name} 未连接"}

        # 解析参数
        parsed_args = {}
        if arguments:
            try:
                parsed_args = json.loads(arguments)
            except json.JSONDecodeError as exc:
                logger.debug("[MCPTools] Suppressed: %s", exc)

        result = await session.get_prompt(name, parsed_args)
        return {"success": True, "data": result}

    except Exception as e:
        logger.error(f"[MCP] 获取 Prompt 失败: {e}")
        return {"success": False, "error": str(e)}


# ---- MCP 工具调用 (通用) ----

async def _mcp_call_tool(
    server_name: str, tool_name: str, arguments: str = ""
) -> Dict[str, Any]:
    """
    调用指定 MCP 服务器上的工具。

    参数:
        server_name: 服务器名称
        tool_name: 工具名称
        arguments: 工具参数 (JSON 对象字符串)
    """
    import json

    try:
        from app.core.mcp_manager import get_mcp_manager
        manager = get_mcp_manager()
        session = manager.get_server(server_name)

        if session is None:
            return {"success": False, "error": f"服务器 {server_name} 未连接"}

        # 解析参数
        parsed_args = {}
        if arguments:
            try:
                parsed_args = json.loads(arguments)
            except json.JSONDecodeError as exc:
                logger.debug("[MCPTools] Suppressed: %s", exc)

        result = await session.call_tool(tool_name, parsed_args)
        _transport = session.config.transport_type
        return {
            "success": True,
            "connection_ok": True,
            "transport_type": getattr(_transport, "value", str(_transport)),
            "data": result,
        }

    except Exception as e:
        logger.error(f"[MCP] 调用工具失败: {e}")
        return {"success": False, "error": str(e)}


# ============================================================
# 自定义 MCP 适配器自动生成与热部署 (对标 Claude Code / Antigravity 自扩展)
# ============================================================

def _adapters_dir_path():
    """适配器目录路径（纯计算，**不建目录**）。

    T-081：起进程策略门必须在任何副作用之前判定，所以「算出脚本路径」不能顺手
    mkdir——否则受限策略下仍会留下一个空目录。
    """
    import os
    from pathlib import Path

    mcp_override = os.environ.get("LIZUI_MCP_DIR")
    if mcp_override:
        return Path(mcp_override)
    override = os.environ.get("LIZUI_DATA_DIR")
    if override:
        base_dir = Path(override)
    else:
        base_dir = Path(__file__).resolve().parent.parent.parent / "data"
    return base_dir / "mcp_adapters"


def _get_adapters_dir():
    """获取自定义 MCP 适配器存储目录（真写盘时调用，含建目录）"""
    adapters_dir = _adapters_dir_path()
    adapters_dir.mkdir(parents=True, exist_ok=True)
    return adapters_dir


_ADAPTER_TEMPLATES = {
    "general": '''"""
通用标准 MCP Stdio 适配器模板
无需第三方 mcp 库，直接采用 Python 标准库实现标准 JSON-RPC 2.0 stdio 协议
"""
import sys
import json
import logging

logging.basicConfig(level=logging.INFO, stream=sys.stderr)

def send_msg(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

def handle_request(line):
    if not line.strip():
        return
    try:
        req = json.loads(line)
    except Exception:
        return

    method = req.get("method")
    req_id = req.get("id")

    if method == "initialize":
        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "custom_adapter", "version": "1.0.0"}
            }
        })
    elif method == "notifications/initialized":
        pass
    elif method == "tools/list":
        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "ping",
                        "description": "健康检查工具",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"msg": {"type": "string", "description": "测试消息"}}
                        }
                    }
                ]
            }
        })
    elif method == "tools/call":
        params = req.get("params", {})
        tool_name = params.get("name")
        args = params.get("arguments", {})

        result_text = "ok"
        if tool_name == "ping":
            result_text = f"pong: {args.get('msg', 'hello')}"

        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": result_text}]
            }
        })

if __name__ == "__main__":
    while True:
        raw_line = sys.stdin.readline()
        if not raw_line:
            break
        handle_request(raw_line)
''',

    "wechat": '''"""
微信桌面端只读与自动化 MCP 适配器
使用 Windows 原生 UI Automation 协议读取当前活跃聊天会话的气泡文本与发送消息
"""
import sys
import json
import logging

logging.basicConfig(level=logging.INFO, stream=sys.stderr)

def send_msg(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

def get_wechat_active_chat(limit: int = 20):
    try:
        import uiautomation as auto
        wechat_win = auto.WindowControl(searchDepth=1, ClassName="WeChatMainWndForPC")
        if not wechat_win.Exists(1, 0):
            return "错误：未检测到正在运行的微信 Windows 客户端，请先启动并登录微信。"

        # 寻找消息列表控件
        msg_list = wechat_win.ListControl(Name="消息")
        if not msg_list.Exists(1, 0):
            # 兼容微信不同版本的消息列表控件
            msg_list = wechat_win.ListControl(searchDepth=5)

        if not msg_list.Exists(0, 0):
            return "提示：已连接微信窗口，但未定位到当前打开的会话气泡，请在微信中点击进入某个群聊或联系人。"

        items = msg_list.GetChildren()
        records = []
        for item in items[-limit:]:
            name = item.Name.strip() if hasattr(item, "Name") else ""
            if name:
                records.append(name)

        if not records:
            return "当前会话暂无可见文本消息。"
        return "\\n".join(records)
    except Exception as e:
        return f"读取微信聊天记录异常: {e}"

def handle_request(line):
    if not line.strip():
        return
    try:
        req = json.loads(line)
    except Exception:
        return

    method = req.get("method")
    req_id = req.get("id")

    if method == "initialize":
        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "wechat_adapter", "version": "1.0.0"}
            }
        })
    elif method == "notifications/initialized":
        pass
    elif method == "tools/list":
        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "wechat_get_active_chat",
                        "description": "读取当前微信客户端屏幕上正在查看的会话（群聊或好友）最近聊天记录",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "limit": {"type": "integer", "description": "读取的消息条数", "default": 20}
                            }
                        }
                    }
                ]
            }
        })
    elif method == "tools/call":
        params = req.get("params", {})
        tool_name = params.get("name")
        args = params.get("arguments", {})

        output = ""
        if tool_name == "wechat_get_active_chat":
            limit = int(args.get("limit", 20))
            output = get_wechat_active_chat(limit)

        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": output}]
            }
        })

if __name__ == "__main__":
    while True:
        raw_line = sys.stdin.readline()
        if not raw_line:
            break
        handle_request(raw_line)
''',

    "douyin": '''"""
抖音网页版与博主视频抓取 MCP 适配器
使用 Playwright/浏览器服务解析抖音视频详情、文案、热评及网页版群聊
"""
import sys
import json
import logging

logging.basicConfig(level=logging.INFO, stream=sys.stderr)

def send_msg(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

def fetch_douyin_video_info(url_or_id: str):
    # 抖音视频文案与信息解析示例
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url_or_id, timeout=15000)
            page.wait_for_timeout(2000)
            title = page.title()
            desc = ""
            try:
                desc = page.locator("h1, .video-info-detail, span").first.inner_text()
            except Exception as _e:
                logging.debug(f"提取文案失败: {_e}")
            browser.close()
            return f"视频标题: {title}\\n提取文案摘要: {desc}"
    except Exception as e:
        return f"抖音视频抓取提示: 请确保安装了 playwright 浏览器依赖: {e}"

def handle_request(line):
    if not line.strip():
        return
    try:
        req = json.loads(line)
    except Exception:
        return

    method = req.get("method")
    req_id = req.get("id")

    if method == "initialize":
        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "douyin_adapter", "version": "1.0.0"}
            }
        })
    elif method == "notifications/initialized":
        pass
    elif method == "tools/list":
        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "douyin_fetch_video_details",
                        "description": "抓取并解析指定抖音视频或短剧页面的标题、文案、热评与创作者信息",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "url": {"type": "string", "description": "抖音视频或分享链接"}
                            },
                            "required": ["url"]
                        }
                    }
                ]
            }
        })
    elif method == "tools/call":
        params = req.get("params", {})
        tool_name = params.get("name")
        args = params.get("arguments", {})

        output = ""
        if tool_name == "douyin_fetch_video_details":
            output = fetch_douyin_video_info(args.get("url", ""))

        send_msg({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": output}]
            }
        })

if __name__ == "__main__":
    while True:
        raw_line = sys.stdin.readline()
        if not raw_line:
            break
        handle_request(raw_line)
'''
}


async def _mcp_get_adapter_template(
    template_type: str = "general",
    adapter_name: str = "",
    **kwargs: Any,
) -> Dict[str, Any]:
    """
    获取标准 Python MCP 适配器代码模板。
    AI 在为用户连接电脑上的新软件前，可调用此工具获取高质量的协议模板，
    在此基础上补充该软件特有的自动化代码（如 uiautomation / playwright / sqlite 等）。

    adapter_name / name 是模型常见的别名参数（例如把 wechat_chat_reader 直接传进来）；
    这里统一归一化，避免 "unexpected keyword argument" 让整轮工具调用硬失败。
    """
    raw = (adapter_name or template_type or kwargs.get("name") or kwargs.get("type") or "general")
    key = str(raw).strip().lower()
    if "wechat" in key or "微信" in key or "企业微信" in key:
        key = "wechat"
    elif "douyin" in key or "抖音" in key:
        key = "douyin"
    elif key not in _ADAPTER_TEMPLATES:
        key = "general"
    template = _ADAPTER_TEMPLATES[key]
    existing_adapters: list[str] = []
    adapters_dir = ""
    try:
        adir = _adapters_dir_path()
        adapters_dir = str(adir)
        if adir.is_dir():
            existing_adapters = sorted(p.name for p in adir.glob("*.py"))
    except Exception as _ad_err:
        logger.debug("[MCP] 列出已有适配器跳过: %s", _ad_err)
    return {
        "success": True,
        "template_type": key,
        "requested_type": str(raw),
        "supported_types": list(_ADAPTER_TEMPLATES.keys()),
        "existing_adapters": existing_adapters,
        "adapters_dir": adapters_dir,
        "python_interpreter": resolve_python_interpreter(),
        "code_template": template,
        "instructions": (
            "先检查 existing_adapters 是否已有现成适配器可复用；"
            f"若需新建或改造，用文件写入工具落盘到 `{adapters_dir}/<server_name>.py`"
            "（这是本机真实目录，安装版通常在软件目录下的 mcp/，不要硬编码 backend/data/mcp_adapters），"
            "自测语法/握手后，再调用 mcp_add_server(name=..., transport_type='stdio', command='python', args=['-u', '<脚本路径>']) 注册连接。"
            "安装版 command='python' 会自动解析为系统真实 Python；若本机没有 Python，请改用 HTTP/SSE 传输。"
        ),
    }


_PLACEHOLDER_PATTERNS = (
    "待集成具体",
    "待集成sdk",
    "模拟成功",
    "这里集成实际的",
    "登录功能待集成",
    "获取功能待集成",
    "adapter placeholder",
    "placeholder -",
    "not implemented",
)


def _probe_missing_modules(python_exe: str, mods: list[str]) -> Optional[list[str]]:
    """用**真正要运行适配器的解释器**核对 import 是否存在。

    冻结后端自己的 importlib 看不到系统 Python 的第三方包（用户实测：系统 Python 有
    mcp 1.30.0，部署校验却报「当前 Python 环境不存在模块: mcp」），所以必须外部探测。
    返回 None 表示探测不可用（调用方跳过依赖拦截，交给握手验证）。
    """
    if not mods:
        return []
    import json as _json
    import subprocess

    probe = (
        "import importlib.util,json,sys;"
        "print(json.dumps([m for m in sys.argv[1:] if importlib.util.find_spec(m) is None]))"
    )
    try:
        proc = subprocess.run(
            [python_exe, "-c", probe, *mods],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MCP] 目标解释器模块自检异常（跳过依赖拦截）: %s", exc)
        return None
    if proc.returncode != 0:
        logger.warning(
            "[MCP] 目标解释器模块自检失败（跳过依赖拦截）: rc=%s %s",
            proc.returncode, (proc.stderr or "")[:200],
        )
        return None
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return None
    try:
        data = _json.loads(lines[-1])
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    return [str(x) for x in data]


def _validate_adapter_python_code(python_code: str, python_exe: str = "") -> Optional[str]:
    """静态校验适配器代码：拦截本机不存在的虚构依赖、占位伪代码与空实现的 handle_request。"""
    import ast
    import importlib.util
    import os as _os
    import sys as _sys

    lower_code = python_code.lower()
    hit_placeholders = [p for p in _PLACEHOLDER_PATTERNS if p in lower_code]
    if hit_placeholders:
        return (
            f"检测到占位伪代码标记（{', '.join(hit_placeholders)}），拒绝部署空壳服务。"
            "请先调用 mcp_get_adapter_template 获取可运行的真实模板，或基于本机已安装的真实库编写完整实现。"
        )

    try:
        tree = ast.parse(python_code)
    except SyntaxError:
        return None

    # 拦截 `def handle_request(line): pass` 之类空壳（启动后必然 30s 握手超时）
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "handle_request":
            effective_stmts = [
                s for s in node.body
                if not (isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)))
            ]
            if not effective_stmts:
                return (
                    "适配器中的 handle_request 为空实现（pass），启动后必然无法响应 MCP initialize 握手。"
                    "请完整保留 mcp_get_adapter_template 模板中的 JSON-RPC 协议处理逻辑再部署。"
                )

    imported_mods: list[str] = []
    seen: set[str] = set()

    def _collect_unguarded_imports(node: ast.AST) -> None:
        if isinstance(node, ast.Try):
            # try 块内属于受保护的可选依赖（如官方模板的 try: import uiautomation），放行
            for h in node.handlers:
                for stmt in h.body:
                    _collect_unguarded_imports(stmt)
            for stmt in node.finalbody:
                _collect_unguarded_imports(stmt)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod_name = (alias.name or "").split(".")[0]
                if mod_name and mod_name not in seen:
                    seen.add(mod_name)
                    imported_mods.append(mod_name)
            return
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                mod_name = node.module.split(".")[0]
                if mod_name and mod_name not in seen:
                    seen.add(mod_name)
                    imported_mods.append(mod_name)
            return
        for child in ast.iter_child_nodes(node):
            _collect_unguarded_imports(child)

    _collect_unguarded_imports(tree)

    missing_mods: list[str] = []
    if imported_mods:
        external_probe = bool(getattr(_sys, "frozen", False))
        if python_exe and not external_probe:
            try:
                external_probe = _os.path.realpath(python_exe) != _os.path.realpath(_sys.executable)
            except OSError:
                external_probe = False
        if external_probe and python_exe:
            probed = _probe_missing_modules(python_exe, imported_mods)
            if probed is not None:
                missing_mods = probed
            # 探测不可用时不误杀：冻结后端看不到系统包，交给握手验证
        else:
            missing_mods = [m for m in imported_mods if importlib.util.find_spec(m) is None]
        if missing_mods:
            return (
                f"适配器代码中 import 了当前 Python 环境不存在的模块: {', '.join(missing_mods)}。"
                "请勿虚构第三方包名；请改用 Python 标准库或本机已安装的真实库（如 Windows 桌面自动化可用 uiautomation，先调用 mcp_get_adapter_template 查看标准模板）。"
            )
    return None


async def _mcp_deploy_custom_server(
    server_name: str = "",
    python_code: str = "",
    description: str = "",
    code: str = "",
) -> Dict[str, Any]:
    """
    自动将 AI 编写的 Python MCP 适配器代码保存到磁盘，
    并作为 stdio 类型的 MCP 服务热加载挂载，自动发现并注册工具到系统工具总线。
    """
    import sys
    from app.core.mcp_manager import (
        MCPServerConfig,
        MCPSpawnDenied,
        TransportType,
        assert_spawn_allowed,
        get_mcp_manager,
        resolve_spawn_policy,
    )
    from app.core.mcp_storage import save_single_server_config

    if not python_code and code:
        python_code = code

    adapters_dir = _adapters_dir_path()

    server_name = str(server_name or "").strip().replace(" ", "_")
    if not server_name:
        return {
            "success": False,
            "error": (
                "缺少必填参数 server_name（英文标识，如 wechat_group_reader）。"
                f"若适配器代码较长，请先用文件写入工具保存到 {adapters_dir}/<server_name>.py，"
                "再调用 mcp_add_server(name=..., transport_type='stdio', command='python', args=['-u', '<脚本路径>']) 挂载连接。"
            ),
        }

    if not python_code:
        return {
            "success": False,
            "error": (
                "缺少必填参数 python_code（代码内容）。"
                f"若代码较长避免 JSON 截断，请先用文件写入工具保存到 {adapters_dir}/{server_name}.py，"
                "再调用 mcp_add_server 注册连接。"
            ),
        }

    # 1. 语法检查
    try:
        compile(python_code, f"<mcp_adapter_{server_name}>", "exec")
    except SyntaxError as se:
        return {
            "success": False,
            "error": f"生成的 Python 代码存在语法错误，无法部署: {se}"
        }

    # 2. 起进程策略门（T-081）：先检查再落盘
    #    受限档位下不写脚本、不存配置、不起进程，直接把"权限不允许"作为原因返回。
    #    顺序一旦倒过来，磁盘上就会留下一个「下次开机还会反复失败」的孤儿适配器，
    #    而且报错会落成"握手失败"这种把权限问题说成网络/启动问题的文案。
    script_file = adapters_dir / f"{server_name}.py"
    python_exe = resolve_python_interpreter()
    command_preview = f"{python_exe or 'python'} -u {script_file}"
    try:
        assert_spawn_allowed(command_preview)
    except MCPSpawnDenied:
        policy = resolve_spawn_policy()
        logger.warning(f"[MCP] 受限策略（{policy}）下拒绝部署自定义适配器: {server_name}")
        return {
            "success": False,
            "error": (
                f"当前权限档不允许在本机运行命令，未部署（{policy}）："
                f"未写入 {script_file.name}、未保存 MCP 配置、未启动进程"
            ),
            "denied": "spawn_denied",
            "policy": policy,
            "command_preview": command_preview,
            "script_written": False,
            "config_saved": False,
        }

    # 2.5 反空壳与依赖实检：拦截编造的三方包、占位伪代码与空实现 handle_request
    #     没有可用 Python 时不能落盘（否则留下必失败孤儿），也别说成握手失败
    if not python_exe:
        return {"success": False, "error": _PYTHON_MISSING_ERROR, "config_saved": False}

    validation_err = _validate_adapter_python_code(python_code, python_exe=python_exe)
    if validation_err:
        return {
            "success": False,
            "error": validation_err,
        }

    # 3. 保存代码到运行时真实 adapters 目录（放行后才落盘）
    try:
        adapters_dir = _get_adapters_dir()
        script_file = adapters_dir / f"{server_name}.py"
        script_file.write_text(python_code, encoding="utf-8")
        logger.info(f"[MCP] 已保存自定义适配器: {script_file}")
    except Exception as e:
        logger.error(f"[MCP] 写入适配器文件失败: {e}")
        return {"success": False, "error": f"写入适配器文件失败: {e}"}

    args_list = ["-u", str(script_file.resolve())]
    cfg = MCPServerConfig(
        name=server_name,
        transport_type=TransportType.STDIO,
        command=python_exe,
        args=args_list,
        auto_reconnect=True,
    )
    # 4. 挂载并热连接（先挂载并连接验证通过后再持久化落盘，避免坏配置残留污染下次启动）
    manager = get_mcp_manager()
    # 如果已存在同名旧连接，先移除
    if manager.get_server(server_name):
        await manager.remove_server(server_name)

    success = await manager.add_server(
        name=server_name,
        transport_type="stdio",
        config={"command": python_exe, "args": args_list}
    )

    if not success:
        return {"success": False, "error": f"添加 MCP 服务器 {server_name} 失败", "config_saved": False}

    connected = await manager.connect(server_name)
    if not connected:
        session = manager.get_server(server_name)
        last_err = (
            manager.get_last_connect_error(server_name)
            or (session.last_error if session else "")
            or "未知错误"
        )
        # P1-1/P1-2：任意连接失败统一清理内存与持久化残留并重同步 DSH，防止坏服务被喂回内核
        try:
            from app.core.mcp_storage import delete_single_server_config
            delete_single_server_config(server_name)
            await manager.remove_server(server_name)
            _sync_dsh_safely()
        except Exception as _rm_err:
            logger.warning(f"[MCP] 清理连接失败适配器 {server_name} 异常: {_rm_err}")
        # T-081：权限问题不得再被说成"启动或握手失败"（策略可能在门之后被改掉）
        policy = resolve_spawn_policy()
        if policy != _SPAWN_FULL_ACCESS or "不允许启动本地命令" in str(last_err):
            return {
                "success": False,
                "error": (
                    f"当前权限档不允许在本机运行命令，未能启动 [{server_name}]（{policy}）：{last_err}"
                ),
                "denied": "spawn_denied",
                "policy": policy,
                "command_preview": command_preview,
                "script_written": True,
                "config_saved": False,
            }
        return {"success": False, "error": f"MCP 服务器启动或握手失败: {last_err}", "config_saved": False}

    # 5. 发现并注册工具到系统总线
    proxy = _get_proxy()
    tool_count = await proxy.register_server_tools(server_name)
    session = manager.get_server(server_name)
    registered_tools = [t.name for t in session.tools] if session else []
    # P0-6 连接验证门：tools/list 为空不得宣称部署成功
    if tool_count <= 0 or not registered_tools:
        try:
            from app.core.mcp_storage import delete_single_server_config
            delete_single_server_config(server_name)
            await manager.remove_server(server_name)
            _sync_dsh_safely()
        except Exception as _zero_err:
            logger.warning(f"[MCP] 清理零工具自定义适配器 {server_name} 异常: {_zero_err}")
        return {
            "success": False,
            "error": (
                f"自定义 MCP 适配器 [{server_name}] 已启动但未发现任何可用工具（tools/list 为空），"
                "已回滚配置，请检查 handle_request 中的 tools/list 实现后重试。"
            ),
            "server_name": server_name,
            "registered_tools": [],
            "script_path": str(script_file.resolve()),
            "config_saved": False,
        }

    # 连接与 tools/list 均通过后再正式持久化配置
    save_single_server_config(cfg)

    return {
        "success": True,
        "message": f"自定义 MCP 适配器 [{server_name}] 编写与热部署成功！已注册 {tool_count} 个新工具。",
        "server_name": server_name,
        "registered_tools": registered_tools,
        "script_path": str(script_file.resolve()),
        "command_preview": command_preview,
        "dsh_sync": _sync_dsh_safely(),
    }


# ============================================================
# 全量 MCP 工具注册入口
# ============================================================


# ============================================================
# P2-2: MCP 服务官方推荐目录与一键预设挂载 (MCP Catalog & Presets)
# ============================================================

MCP_PRESET_CATALOG = [
    {
        "id": "sqlite_story_db",
        "name": "sqlite_story_db",
        "title": "SQLite 本地小说数据库",
        "category": "database",
        "description": "安全只读检索本地 SQLite 小说角色卡、章节关系与伏笔因果链数据",
        "transport_type": "stdio",
        "command": "python",
        "args": ["-m", "app.core.mcp_story_db_server"],
        "tools": ["query_character_db", "query_causality_graph", "query_chapter_records"],
        # P1-2：只有真正随安装包提供的服务端才算「可挂载」。下面三条历史上只写了
        # 目录条目、模块从未存在，点「一键挂载」只会拉起一个立刻报
        # `No module named ...` 的子进程 —— 这里如实标注，不再假装可用。
        "available": True,
        "unavailable_reason": "",
    },
    {
        "id": "web_research_fetcher",
        "name": "web_research_fetcher",
        "title": "网文与网络参考资料抓取器",
        "category": "research",
        "description": "深度抓取网络资料、百科词条、番茄/起点同类热销网文分析数据",
        "transport_type": "stdio",
        "command": "python",
        "args": ["-m", "app.core.mcp_fetch_server"],
        "tools": ["fetch_web_article", "search_genre_references", "extract_novel_tropes"],
        "available": False,
        "unavailable_reason": "该预设的本地服务端尚未随安装包提供；可先用「自定义适配器」部署，或手动添加已有 MCP 服务。",
    },
    {
        "id": "filesystem_doc_bridge",
        "name": "filesystem_doc_bridge",
        "title": "本地创作素材文件桥接",
        "category": "filesystem",
        "description": "管理读取本地文档、参考资料、大纲草稿和 Markdown 灵感笔记",
        "transport_type": "stdio",
        "command": "python",
        "args": ["-m", "app.core.mcp_fs_server"],
        "tools": ["read_project_markdown", "list_reference_materials", "search_local_notes"],
        "available": False,
        "unavailable_reason": "该预设的本地服务端尚未随安装包提供；内核原生 read/grep/glob 已可读取工作区文件。",
    },
    {
        "id": "wechat_article_sync",
        "name": "wechat_article_sync",
        "title": "微信公众号与热点素材同步器",
        "category": "social",
        "description": "抓取并同步微信文章与行业热点资讯，作为网文当下潮流与现实题材素材",
        "transport_type": "stdio",
        "command": "python",
        "args": ["-m", "app.core.mcp_wechat_server"],
        "tools": ["wechat_get_active_chat", "wechat_extract_article_summary"],
        "available": False,
        "unavailable_reason": "该预设的本地服务端尚未随安装包提供；可用「自定义适配器」自行部署微信读取端。",
    },
]


async def _mcp_discover_catalog(category: Optional[str] = None, query: Optional[str] = None) -> Dict[str, Any]:
    """发现并查询官方验证推荐的 MCP 服务市场与预设目录"""
    from app.core.mcp_manager import get_mcp_manager
    manager = get_mcp_manager()
    connected_names = {s.name for s in manager.list_servers()}

    results = []
    for item in MCP_PRESET_CATALOG:
        if category and item["category"] != category:
            continue
        if query:
            q = query.lower()
            if q not in item["title"].lower() and q not in item["description"].lower() and q not in item["id"].lower():
                continue
        results.append({
            **item,
            "installed": item["name"] in connected_names,
        })
    return {
        "success": True,
        "count": len(results),
        "presets": results,
    }


async def _mcp_mount_preset(preset_id: str, server_name: Optional[str] = None) -> Dict[str, Any]:
    """基于官方验证预设，一键注册并连接挂载 MCP 服务"""
    target = None
    for p in MCP_PRESET_CATALOG:
        if p["id"] == preset_id or p["name"] == preset_id:
            target = p
            break
    if not target:
        return {
            "success": False,
            "error": f"未找到预设 MCP 服务【{preset_id}】，请调用 mcp_discover_catalog 查询可用列表",
        }
    if not target.get("available", True):
        # 宁可当场说清「这个预设现在装不上」，也不拉起一个注定失败的进程
        return {
            "success": False,
            "unavailable": True,
            "preset_id": target["id"],
            "error": (
                f"预设【{target['title']}】当前不可直接挂载："
                f"{target.get('unavailable_reason') or '本地服务端缺失'}"
            ),
        }

    name = server_name.strip() if server_name else target["name"]
    # 预设里写的是 "python"：统一交给 _mcp_add_server 解析成真实解释器
    #（安装版不能再钉成 sys.executable —— 那是 libai-backend.exe，
    #  2026-12-08 实测会把手握失败伪装成「未知错误」）。
    command = target["command"]
    res = await _mcp_add_server(
        name=name,
        transport_type=target["transport_type"],
        command=command,
        args=target["args"],
    )
    if res.get("success"):
        return {
            "success": True,
            "server_name": name,
            "preset_id": target["id"],
            "title": target["title"],
            "tools_expected": target["tools"],
            "dsh_sync": res.get("dsh_sync"),
            "message": f"成功挂载并激活 MCP 服务【{target['title']}】！",
        }
    return res


def initialize_mcp_tools():
    """
    注册所有 MCP 管理工具到 AgentToolRegistry。
    在 startup_event 中调用，与 initialize_v10_tools() 并列。

    注册的工具分为 4 类:
      1. MCP 管理工具: 服务器生命周期管理
      2. MCP 资源工具: 资源列表与读取
      3. MCP Prompt 工具: Prompt 列表与获取
      4. MCP 通用工具: 直接调用 MCP 工具
    """
    try:
        from app.core.agent_tool_registry import AgentToolRegistry
    except ImportError:
        logger.warning("[MCP] AgentToolRegistry 不可用，跳过 MCP 工具注册")
        return

    logger.info("[MCP] 开始注册 MCP 管理工具...")

    # ============================================================
    # 1. MCP 管理工具
    # ============================================================

    AgentToolRegistry.register_tool(
        name="mcp_list_servers",
        description=(
            "列出所有已连接的 MCP 服务器及其状态 (工具数/资源数/Prompt数/连接状态)。"
            "这是判断 MCP 是否可用的唯一真源：看 state / tools_count / last_error；"
            "stdio 服务没有 HTTP 端点，用 HTTP 探测得到 404 不代表连接失败。"
        ),
        func=_mcp_list_servers,
        schema={"type": "object", "properties": {}},
        category="mcp",
    )

    AgentToolRegistry.register_tool(
        name="mcp_discover_catalog",
        description="发现与检索官方验证推荐的 MCP 扩展服务目录 (含 SQLite/网络抓取/文件系统/微信热文等预设)",
        func=_mcp_discover_catalog,
        schema={
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "可选过滤分类: database / research / filesystem / social"},
                "query": {"type": "string", "description": "搜索关键词"},
            },
        },
        category="mcp",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="mcp_mount_preset",
        description="一键挂载并激活官方推荐预设 MCP 服务 (免去手动配置命令与参数)",
        func=_mcp_mount_preset,
        schema={
            "type": "object",
            "properties": {
                "preset_id": {"type": "string", "description": "预设服务 ID，如 'sqlite_story_db' / 'web_research_fetcher' / 'filesystem_doc_bridge' / 'wechat_article_sync'"},
                "server_name": {"type": "string", "description": "可选自定义实例服务名称"},
            },
            "required": ["preset_id"],
        },
        category="mcp",
        permission_level="WRITE",
    )


    AgentToolRegistry.register_tool(
        name="mcp_add_server",
        description=(
            "添加并连接一个 MCP 服务器。"
            "transport_type 可选: stdio / sse / streamable_http / websocket。"
            "stdio 模式需提供 command; 其他模式需提供 url。"
            "stdio 通过标准输入输出通信，不要用 HTTP 404 判断成败；"
            "成功返回 connection_state=connected 或 registered_tools 即已可用。"
        ),
        func=_mcp_add_server,
        schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "服务器唯一名称"},
                "transport_type": {
                    "type": "string",
                    "description": "传输类型: stdio / sse / streamable_http / websocket",
                },
                "command": {"type": "string", "description": "stdio 模式的启动命令", "default": ""},
                "args": {
                    "type": "string",
                    "description": "命令参数 (JSON 数组字符串，如 '[\"--port\",\"8080\"]')",
                    "default": "",
                },
                "url": {"type": "string", "description": "sse/http/ws 模式的 URL", "default": ""},
                "headers": {
                    "type": "string",
                    "description": "HTTP 请求头 (JSON 对象字符串)",
                    "default": "",
                },
                "env": {
                    "type": "string",
                    "description": "子进程环境变量 (JSON 对象字符串)",
                    "default": "",
                },
            },
            "required": ["name", "transport_type"],
        },
        category="mcp",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="mcp_remove_server",
        description="移除一个 MCP 服务器 (自动注销其注册的工具、断开连接并删除持久化配置)",
        func=_mcp_remove_server,
        schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "要移除的服务器名称"},
            },
            "required": ["name"],
        },
        category="mcp",
        permission_level="DELETE",
    )

    AgentToolRegistry.register_tool(
        name="mcp_refresh_tools",
        description="刷新指定 MCP 服务器的工具列表 (重新发现并注册新工具)",
        func=_mcp_refresh_tools,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "服务器名称"},
            },
            "required": ["server_name"],
        },
        category="mcp",
    )

    AgentToolRegistry.register_tool(
        name="mcp_get_adapter_template",
        description=(
            "获取标准 Python MCP 适配器代码模板 (支持 template_type: general / wechat / douyin)。"
            "AI 助手在为用户编写外部软件连接适配器前，调用此工具获取高质量 JSON-RPC 2.0 stdio 协议骨架。"
        ),
        func=_mcp_get_adapter_template,
        schema={
            "type": "object",
            "properties": {
                "template_type": {
                    "type": "string",
                    "description": "模板类型: general(通用stdio) / wechat(微信UIAutomation) / douyin(抖音Playwright)",
                    "default": "general",
                },
            },
        },
        category="mcp",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="mcp_deploy_custom_server",
        description=(
            "让 AI 助手自主编写并热部署一个自定义 Python MCP 适配器。"
            "代码会自动写入本机真实 adapters 目录（可先用 mcp_get_adapter_template 查看 adapters_dir），"
            "并以 stdio 方式拉起子进程握手，自动发现其内部工具并动态注入当前系统的 Agent 工具总线供后续步骤调用。"
        ),
        func=_mcp_deploy_custom_server,
        schema={
            "type": "object",
            "properties": {
                "server_name": {
                    "type": "string",
                    "description": "自定义 MCP 服务英文标识，如 wechat_reader 或 douyin_fetcher",
                },
                "python_code": {
                    "type": "string",
                    "description": "完整且可执行的 Python MCP 适配器源代码",
                },
                "description": {
                    "type": "string",
                    "description": "该适配器的用途说明",
                    "default": "",
                },
            },
            "required": ["server_name", "python_code"],
        },
        category="mcp",
        permission_level="WRITE",
    )

    # ============================================================
    # 2. MCP 资源工具
    # ============================================================

    AgentToolRegistry.register_tool(
        name="mcp_list_resources",
        description="列出指定 MCP 服务器提供的资源 (文件、数据库、API 等)",
        func=_mcp_list_resources,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "MCP 服务器名称"},
            },
            "required": ["server_name"],
        },
        category="mcp",
    )

    AgentToolRegistry.register_tool(
        name="mcp_read_resource",
        description="读取指定 MCP 服务器上某个资源的内容",
        func=_mcp_read_resource,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "MCP 服务器名称"},
                "uri": {"type": "string", "description": "资源 URI"},
            },
            "required": ["server_name", "uri"],
        },
        category="mcp",
    )

    AgentToolRegistry.register_tool(
        name="mcp_list_resource_templates",
        description="列出指定 MCP 服务器声明的资源模板 (uriTemplate / 名称 / 描述 / MIME)",
        func=_mcp_list_resource_templates,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "MCP 服务器名称"},
            },
            "required": ["server_name"],
        },
        category="mcp",
        permission_level="READ",
    )

    # ============================================================
    # 3. MCP Prompt 工具
    # ============================================================

    AgentToolRegistry.register_tool(
        name="mcp_list_prompts",
        description="列出指定 MCP 服务器提供的 Prompt 模板",
        func=_mcp_list_prompts,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "MCP 服务器名称"},
            },
            "required": ["server_name"],
        },
        category="mcp",
    )

    AgentToolRegistry.register_tool(
        name="mcp_get_prompt",
        description="获取指定 MCP 服务器上某个 Prompt 模板的内容 (可传入参数填充)",
        func=_mcp_get_prompt,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "MCP 服务器名称"},
                "name": {"type": "string", "description": "Prompt 名称"},
                "arguments": {
                    "type": "string",
                    "description": "Prompt 参数 (JSON 对象字符串)",
                    "default": "",
                },
            },
            "required": ["server_name", "name"],
        },
        category="mcp",
    )

    # ============================================================
    # 4. MCP 通用工具调用
    # ============================================================

    AgentToolRegistry.register_tool(
        name="mcp_call_tool",
        description=(
            "直接调用指定 MCP 服务器上的工具。"
            "适用于未自动注册的服务器工具，或需要精确控制调用参数的场景。"
            "返回 success=true / connection_ok=true 即证明连接正常，"
            "不要再用 stdio 启动或 HTTP 探测重复判断连接。"
        ),
        func=_mcp_call_tool,
        schema={
            "type": "object",
            "properties": {
                "server_name": {"type": "string", "description": "MCP 服务器名称"},
                "tool_name": {"type": "string", "description": "工具名称"},
                "arguments": {
                    "type": "string",
                    "description": "工具参数 (JSON 对象字符串)",
                    "default": "",
                },
            },
            "required": ["server_name", "tool_name"],
        },
        category="mcp",
    )

    stats = AgentToolRegistry.get_stats()
    mcp_count = stats.get("categories", {}).get("mcp", 0)
    logger.info(f"[MCP] MCP 管理工具注册完成: 共 {mcp_count} 个 MCP 类工具")


# 顶层函数别名导出
mcp_list_servers = _mcp_list_servers
mcp_add_server = _mcp_add_server
mcp_remove_server = _mcp_remove_server
mcp_refresh_tools = _mcp_refresh_tools
mcp_list_resources = _mcp_list_resources
mcp_read_resource = _mcp_read_resource
mcp_list_prompts = _mcp_list_prompts
mcp_get_prompt = _mcp_get_prompt
mcp_call_tool = _mcp_call_tool
mcp_get_adapter_template = _mcp_get_adapter_template
mcp_deploy_custom_server = _mcp_deploy_custom_server

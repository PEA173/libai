"""
MCP 客户端管理器 (Model Context Protocol Client Manager)
对标: Claude Code src/services/mcp/client.ts

实现完整的 MCP 协议客户端，支持 4 种传输协议:
  - stdio: 子进程 stdin/stdout 通信
  - SSE: Server-Sent Events
  - streamable-http: 可流式 HTTP
  - WebSocket: WebSocket 双向通信

核心组件:
  - MCPTransport 基类 + 4 个子类 (传输层抽象)
  - MCPSession (单个服务器会话管理，含自动重连)
  - MCPClientManager (多服务器生命周期管理)
  - mcp_manager (全局单例)

设计原则:
  - 全异步 async/await
  - 异常优雅降级 (MCP 故障不影响核心功能)
  - 指数退避自动重连
  - OAuth token 刷新支持
"""

import asyncio
import json
import logging
import os
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Callable
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


# ============================================================
# 起进程策略门（T-076）
#
# MCP stdio 传输会真的拉起一个本地进程，与终端执行面是同一个风险面，
# 因此复用终端那一套 confine 策略口径（TERMINAL_CONFINE_POLICY）：
#   - 未设置时按本机执行世界的默认值 danger-full-access（旧行为无条件起进程，默认不改行为）；
#   - 显式设成 read-only / workspace-write 时，拒绝起进程（fail-closed，不降级为"照起但打标签"）。
# 唯一执行入口是 StdioTransport.connect()，UI 新增 / 测试连通性 / 插件 manifest 激活 /
# AI 热部署适配器 / 启动自动加载 这五条路径都汇聚到这里，一处设门即可全覆盖。
# ============================================================

_SPAWN_POLICY_ENV = "TERMINAL_CONFINE_POLICY"
_FULL_ACCESS_POLICY = "danger-full-access"


class MCPSpawnDenied(RuntimeError):
    """受限 confine 策略下拒绝启动本地 MCP 服务进程。"""


def resolve_spawn_policy() -> str:
    """当前 MCP 起进程可用的权限 preset（与终端执行面同一真源）。"""
    try:
        from app.core.agent_tool_registry import _effective_terminal_policy

        return _effective_terminal_policy("local")
    except Exception as exc:  # 桥接不可用时退化为直读环境变量，同样不擅自放开
        logger.warning(f"[MCP/spawn] confine 策略解析失败，按环境变量口径处理: {exc}")
        return (os.environ.get(_SPAWN_POLICY_ENV) or "").strip().lower() or _FULL_ACCESS_POLICY


def assert_spawn_allowed(command: str) -> None:
    """受限策略下抛 MCPSpawnDenied；完全访问策略下放行。"""
    policy = resolve_spawn_policy()
    if policy != _FULL_ACCESS_POLICY:
        logger.warning(f"[MCP/spawn] 拒绝启动本地命令（策略={policy}）: {command}")
        raise MCPSpawnDenied(
            f"当前权限级别（{policy}）不允许启动本地命令，MCP 服务未启动: {command}"
        )


def normalize_mcp_endpoint(url: str, suffix: str) -> str:
    """把用户填写的 MCP 端点归一化为「基地址」，避免传输层重复拼接路径。

    用户既可能填基地址（http://host:8765），也可能直接填完整端点
    （http://host:8765/mcp 或 http://host:8765/sse）。传输层固定会追加
    `/mcp` / `/sse`，所以这里先把已经存在的同后缀去掉，防止出现
    `/mcp/mcp`、`/sse/sse` 这类 404（2026-12-08 实测）。
    """
    base = (url or "").strip().rstrip("/")
    if suffix and base.lower().endswith(suffix.lower()):
        base = base[: -len(suffix)].rstrip("/")
    return base


# ============================================================
# 枚举与数据类
# ============================================================

class TransportType(Enum):
    """MCP 传输协议类型"""
    STDIO = "stdio"
    SSE = "sse"
    STREAMABLE_HTTP = "streamable_http"
    WEBSOCKET = "websocket"


class SessionState(Enum):
    """会话状态"""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


@dataclass
class MCPServerConfig:
    """MCP 服务器连接配置"""
    name: str
    transport_type: TransportType
    command: str = ""                          # stdio 模式的启动命令
    args: List[str] = field(default_factory=list)  # stdio 命令参数
    url: str = ""                              # sse/http/ws 的 URL
    headers: Dict[str, str] = field(default_factory=dict)  # HTTP 请求头
    env: Dict[str, str] = field(default_factory=dict)      # 子进程环境变量
    auto_reconnect: bool = True                # 是否自动重连
    max_reconnect_attempts: int = 5            # 最大重连次数
    reconnect_base_delay: float = 1.0          # 重连基础延迟(秒)
    reconnect_max_delay: float = 30.0          # 重连最大延迟(秒)
    timeout: float = 30.0                      # 请求超时(秒)


@dataclass
class MCPToolInfo:
    """MCP 工具描述信息"""
    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)


@dataclass
class MCPResourceInfo:
    """MCP 资源描述信息"""
    uri: str
    name: str = ""
    description: str = ""
    mime_type: str = ""


@dataclass
class MCPResourceTemplateInfo:
    """MCP 资源模板（resources/templates/list）：声明一类可按参数展开的 URI。"""
    uri_template: str
    name: str = ""
    description: str = ""
    mime_type: str = ""


@dataclass
class MCPPromptInfo:
    """MCP Prompt 描述信息"""
    name: str
    description: str = ""
    arguments: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class ServerStatus:
    """服务器状态快照"""
    name: str
    state: str
    transport_type: str
    tools_count: int = 0
    resources_count: int = 0
    resource_templates_count: int = 0
    prompts_count: int = 0
    last_error: str = ""
    connected_at: float = 0.0


# ============================================================
# MCP 传输层基类与实现
# ============================================================

class MCPTransport(ABC):
    """
    MCP 传输协议抽象基类。
    所有传输实现必须支持:
      - connect(): 建立连接
      - disconnect(): 关闭连接
      - send(message): 发送 JSON-RPC 消息
      - receive(): 接收下一条消息 (阻塞)
      - is_connected: 连接状态属性
    """

    @abstractmethod
    async def connect(self) -> None:
        """建立传输层连接"""
        ...

    @abstractmethod
    async def disconnect(self) -> None:
        """关闭传输层连接"""
        ...

    @abstractmethod
    async def send(self, message: Dict[str, Any]) -> None:
        """发送 JSON-RPC 消息到服务器"""
        ...

    @abstractmethod
    async def receive(self) -> Optional[Dict[str, Any]]:
        """
        接收来自服务器的下一条消息。
        返回 None 表示连接已关闭。
        """
        ...

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """当前连接状态"""
        ...


class StdioTransport(MCPTransport):
    """
    stdio 传输: 通过子进程的 stdin/stdout 进行 JSON-RPC 通信。
    对标 Claude Code 的 StdioClientTransport。
    """

    def __init__(self, command: str, args: List[str] = None, env: Dict[str, str] = None):
        self._command = command
        self._args = args or []
        self._env = env or {}
        self._process: Optional[asyncio.subprocess.Process] = None
        self._connected = False
        self._read_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()

    async def connect(self) -> None:
        """启动子进程并建立 stdin/stdout 管道"""
        import sys

        # 策略门必须在起进程之前：受限策略下直接拒绝，绝不允许"先起后拦"
        assert_spawn_allowed(self._command)

        # 合并环境变量并强制子进程以 UTF-8 输出
        full_env = os.environ.copy()
        full_env.update(self._env)
        full_env["PYTHONIOENCODING"] = "utf-8"
        full_env["PYTHONUTF8"] = "1"

        # Windows 下防止创建控制台窗口
        creation_flags = 0
        if sys.platform == "win32":
            creation_flags = getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            self._process = await asyncio.create_subprocess_exec(
                self._command, *self._args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=full_env,
                **({"creationflags": creation_flags} if creation_flags else {}),
            )
            self._connected = True
            logger.info(f"[MCP/stdio] 子进程已启动: {self._command} (PID={self._process.pid})")
        except FileNotFoundError:
            raise ConnectionError(f"命令不存在: {self._command}")
        except Exception as e:
            raise ConnectionError(f"启动子进程失败: {e}")

    async def disconnect(self) -> None:
        """终止子进程并关闭管道"""
        self._connected = False
        if self._process:
            try:
                self._process.terminate()
                try:
                    await asyncio.wait_for(self._process.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning(f"[MCP/stdio] 子进程终止超时，强制 kill (PID={self._process.pid})")
                    self._process.kill()
                    await self._process.wait()
            except ProcessLookupError as exc:
                logger.debug("[MCP] Suppressed: %s", exc)
            except Exception as e:
                logger.warning(f"[MCP/stdio] 关闭子进程异常: {e}")
            finally:
                self._process = None

    async def send(self, message: Dict[str, Any]) -> None:
        """将 JSON-RPC 消息序列化后写入子进程 stdin"""
        if not self._process or not self._process.stdin:
            raise ConnectionError("子进程未运行或 stdin 不可用")

        async with self._write_lock:
            try:
                data = json.dumps(message, ensure_ascii=False) + "\n"
                self._process.stdin.write(data.encode("utf-8"))
                await self._process.stdin.drain()
            except Exception as e:
                self._connected = False
                raise ConnectionError(f"写入 stdin 失败: {e}")

    async def receive(self) -> Optional[Dict[str, Any]]:
        """从子进程 stdout 读取下一行 JSON 消息"""
        if not self._process or not self._process.stdout:
            return None

        async with self._read_lock:
            try:
                line = await asyncio.wait_for(
                    self._process.stdout.readline(),
                    timeout=300.0,  # 长超时，某些工具执行可能很慢
                )
                if not line:
                    self._connected = False
                    return None
                text = line.decode("utf-8", errors="replace").strip()
                return json.loads(text)
            except asyncio.TimeoutError:
                return None
            except json.JSONDecodeError as e:
                logger.warning(f"[MCP/stdio] 收到非法 JSON: {e}")
                return None
            except Exception as e:
                self._connected = False
                logger.warning(f"[MCP/stdio] 读取 stdout 异常: {e}")
                return None

    @property
    def is_connected(self) -> bool:
        if not self._connected or not self._process:
            return False
        return self._process.returncode is None


class SSETransport(MCPTransport):
    """
    SSE (Server-Sent Events) 传输。
    通过 HTTP POST 发送请求，通过 SSE 流接收服务器推送消息。
    对标 Claude Code 的 SSEClientTransport。
    """

    def __init__(self, url: str, headers: Dict[str, str] = None, timeout: float = 30.0):
        self._url = normalize_mcp_endpoint(url, "/sse")
        self._headers = headers or {}
        self._timeout = timeout
        self._connected = False
        self._session = None  # httpx.AsyncClient
        self._message_queue: asyncio.Queue = asyncio.Queue()
        self._sse_task: Optional[asyncio.Task] = None
        self._endpoint_url = ""  # 服务器返回的消息端点

    async def connect(self) -> None:
        """建立 SSE 连接并开始监听事件流"""
        try:
            import httpx
            self._session = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, connect=10.0),
                headers={**self._headers, "Accept": "text/event-stream"},
            )
            # 连接 SSE 端点获取消息通道
            self._sse_task = asyncio.create_task(self._listen_sse())
            # 等待获取消息端点 URL
            try:
                self._endpoint_url = await asyncio.wait_for(
                    self._message_queue.get(), timeout=self._timeout
                )
            except asyncio.TimeoutError:
                raise ConnectionError("SSE 连接超时: 未收到端点信息")

            self._connected = True
            logger.info(f"[MCP/sse] 已连接: {self._url}")
        except ImportError:
            raise ConnectionError("需要安装 httpx: pip install httpx")
        except Exception as e:
            await self._cleanup()
            raise ConnectionError(f"SSE 连接失败: {e}")

    async def _listen_sse(self) -> None:
        """后台任务: 监听 SSE 事件流"""
        try:
            import httpx
            async with self._session.stream("GET", f"{self._url}/sse") as response:
                event_type = ""
                event_data = ""
                async for line in response.aiter_lines():
                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                    elif line.startswith("data:"):
                        event_data = line[5:].strip()
                    elif line == "" and event_data:
                        # 空行表示事件结束
                        if event_type == "endpoint":
                            # 服务器发送的消息端点 URL
                            full_url = event_data
                            if not full_url.startswith("http"):
                                full_url = f"{self._url}/{event_data.lstrip('/')}"
                            await self._message_queue.put(full_url)
                        elif event_type == "message":
                            try:
                                msg = json.loads(event_data)
                                await self._message_queue.put(msg)
                            except json.JSONDecodeError:
                                logger.warning(f"[MCP/sse] 非法 JSON 消息: {event_data[:200]}")
                        event_type = ""
                        event_data = ""
        except Exception as e:
            if self._connected:
                logger.warning(f"[MCP/sse] SSE 流中断: {e}")
                self._connected = False

    async def disconnect(self) -> None:
        """关闭 SSE 连接"""
        await self._cleanup()

    async def _cleanup(self) -> None:
        """清理资源"""
        self._connected = False
        if self._sse_task and not self._sse_task.done():
            self._sse_task.cancel()
            try:
                await self._sse_task
            except (asyncio.CancelledError, Exception) as exc:
                logger.debug("[MCP] Suppressed: %s", exc)
        if self._session:
            try:
                await self._session.aclose()
            except Exception as exc:
                logger.debug("[MCP] Suppressed: %s", exc)
            self._session = None

    async def send(self, message: Dict[str, Any]) -> None:
        """通过 HTTP POST 发送 JSON-RPC 消息到消息端点"""
        if not self._session or not self._endpoint_url:
            raise ConnectionError("SSE 未连接或端点未就绪")
        try:
            resp = await self._session.post(
                self._endpoint_url,
                json=message,
                headers={"Content-Type": "application/json"},
            )
            if resp.status_code not in (200, 202):
                logger.warning(f"[MCP/sse] POST 响应异常: HTTP {resp.status_code}")
        except Exception as e:
            self._connected = False
            raise ConnectionError(f"SSE POST 失败: {e}")

    async def receive(self) -> Optional[Dict[str, Any]]:
        """从消息队列中获取下一条消息"""
        if not self._connected:
            return None
        try:
            item = await asyncio.wait_for(self._message_queue.get(), timeout=self._timeout)
            # 如果取出的是字符串(端点URL)，继续取下一个
            if isinstance(item, str):
                self._endpoint_url = item
                item = await asyncio.wait_for(self._message_queue.get(), timeout=self._timeout)
            return item if isinstance(item, dict) else None
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            logger.warning(f"[MCP/sse] 接收消息异常: {e}")
            return None

    @property
    def is_connected(self) -> bool:
        return self._connected


class StreamableHTTPTransport(MCPTransport):
    """
    Streamable HTTP 传输。
    使用 HTTP POST 发送请求，支持流式响应 (chunked transfer)。
    对标 Claude Code 的 StreamableHTTPClientTransport。
    """

    def __init__(self, url: str, headers: Dict[str, str] = None, timeout: float = 30.0):
        self._url = normalize_mcp_endpoint(url, "/mcp")
        # 连接时依次尝试：用户填的完整地址 → 基地址 + /mcp。
        # 有的服务（如自建 HTTP MCP）就挂在根路径 `/`，有的按规范挂在 `/mcp`；
        # 只拼后缀会把根路径服务判成 404（2026-12-09 实测）。
        self._candidates: List[str] = []
        for cand in ((url or "").strip(), f"{self._url}/mcp"):
            if cand and cand not in self._candidates:
                self._candidates.append(cand)
        self._endpoint_used = ""
        self._headers = headers or {}
        self._timeout = timeout
        self._connected = False
        self._session = None
        self._response_queue: asyncio.Queue = asyncio.Queue()
        self._session_id: str = ""

    async def connect(self) -> None:
        """初始化 HTTP 会话并发送 initialize 请求"""
        try:
            import httpx
            self._session = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, connect=10.0),
                headers={
                    **self._headers,
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
            # 发送初始化请求
            init_request = {
                "jsonrpc": "2.0",
                "id": str(uuid.uuid4()),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "li-zui-hao-shi-mcp-client", "version": "1.0.0"},
                },
            }
            last_error = ""
            for endpoint in self._candidates:
                try:
                    resp = await self._session.post(endpoint, json=init_request)
                except Exception as exc:  # noqa: BLE001 - 换下一条候选继续试
                    last_error = f"{endpoint}: {exc}"
                    continue
                if resp.status_code == 200:
                    self._endpoint_used = endpoint
                    # 提取会话 ID (如果服务器返回)
                    session_header = resp.headers.get("mcp-session-id", "")
                    if session_header:
                        self._session_id = session_header
                    self._connected = True
                    logger.info(f"[MCP/http] 已连接: {endpoint}")
                    break
                last_error = f"{endpoint}: HTTP {resp.status_code}"
            if not self._connected:
                raise ConnectionError(f"初始化失败: {last_error or '所有候选地址均不可用'}")
        except ImportError:
            raise ConnectionError("需要安装 httpx: pip install httpx")
        except Exception as e:
            await self._cleanup()
            raise ConnectionError(f"Streamable HTTP 连接失败: {e}")

    async def disconnect(self) -> None:
        """关闭 HTTP 会话"""
        await self._cleanup()

    async def _cleanup(self) -> None:
        """清理资源"""
        self._connected = False
        if self._session:
            try:
                await self._session.aclose()
            except Exception as exc:
                logger.debug("[MCP] Suppressed: %s", exc)
            self._session = None

    async def send(self, message: Dict[str, Any]) -> None:
        """通过 HTTP POST 发送 JSON-RPC 消息"""
        if not self._session:
            raise ConnectionError("HTTP 会话未建立")
        try:
            headers = {}
            if self._session_id:
                headers["mcp-session-id"] = self._session_id

            resp = await self._session.post(
                self._endpoint_used or f"{self._url}/mcp",
                json=message,
                headers=headers,
            )

            # 处理流式响应
            content_type = resp.headers.get("content-type", "")
            if "text/event-stream" in content_type:
                # 解析 SSE 流式响应
                async for line in resp.aiter_lines():
                    if line.startswith("data:"):
                        data = line[5:].strip()
                        if data:
                            try:
                                msg = json.loads(data)
                                await self._response_queue.put(msg)
                            except json.JSONDecodeError as exc:
                                logger.debug("[MCP] Suppressed: %s", exc)
            elif resp.status_code in (200, 202):
                # 普通 JSON 响应
                if resp.text:
                    try:
                        msg = resp.json()
                        await self._response_queue.put(msg)
                    except Exception as exc:
                        logger.debug("[MCP] Suppressed: %s", exc)
        except Exception as e:
            self._connected = False
            raise ConnectionError(f"HTTP 发送失败: {e}")

    async def receive(self) -> Optional[Dict[str, Any]]:
        """从响应队列获取消息"""
        if not self._connected:
            return None
        try:
            return await asyncio.wait_for(
                self._response_queue.get(), timeout=self._timeout
            )
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            logger.warning(f"[MCP/http] 接收消息异常: {e}")
            return None

    @property
    def is_connected(self) -> bool:
        return self._connected


class WebSocketTransport(MCPTransport):
    """
    WebSocket 传输。
    使用 WebSocket 双向通信实现 JSON-RPC 消息交换。
    对标 Claude Code 的 WebSocketClientTransport。
    """

    def __init__(self, url: str, headers: Dict[str, str] = None, timeout: float = 30.0):
        self._url = url
        self._headers = headers or {}
        self._timeout = timeout
        self._connected = False
        self._ws = None
        self._message_queue: asyncio.Queue = asyncio.Queue()
        self._recv_task: Optional[asyncio.Task] = None

    async def connect(self) -> None:
        """建立 WebSocket 连接"""
        try:
            import websockets
            extra_headers = {k: v for k, v in self._headers.items()}
            self._ws = await asyncio.wait_for(
                websockets.connect(self._url, extra_headers=extra_headers),
                timeout=self._timeout,
            )
            self._connected = True
            # 启动后台接收任务
            self._recv_task = asyncio.create_task(self._receive_loop())
            logger.info(f"[MCP/ws] 已连接: {self._url}")
        except ImportError:
            raise ConnectionError("需要安装 websockets: pip install websockets")
        except Exception as e:
            self._connected = False
            raise ConnectionError(f"WebSocket 连接失败: {e}")

    async def _receive_loop(self) -> None:
        """后台持续接收消息并放入队列"""
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                    await self._message_queue.put(msg)
                except json.JSONDecodeError:
                    logger.warning(f"[MCP/ws] 收到非法 JSON 消息")
        except Exception as e:
            if self._connected:
                logger.warning(f"[MCP/ws] 接收循环中断: {e}")
                self._connected = False

    async def disconnect(self) -> None:
        """关闭 WebSocket 连接"""
        self._connected = False
        if self._recv_task and not self._recv_task.done():
            self._recv_task.cancel()
            try:
                await self._recv_task
            except (asyncio.CancelledError, Exception) as exc:
                logger.debug("[MCP] Suppressed: %s", exc)
        if self._ws:
            try:
                await self._ws.close()
            except Exception as exc:
                logger.debug("[MCP] Suppressed: %s", exc)
            self._ws = None

    async def send(self, message: Dict[str, Any]) -> None:
        """通过 WebSocket 发送 JSON-RPC 消息"""
        if not self._ws:
            raise ConnectionError("WebSocket 未连接")
        try:
            data = json.dumps(message, ensure_ascii=False)
            await self._ws.send(data)
        except Exception as e:
            self._connected = False
            raise ConnectionError(f"WebSocket 发送失败: {e}")

    async def receive(self) -> Optional[Dict[str, Any]]:
        """从消息队列获取下一条消息"""
        if not self._connected:
            return None
        try:
            return await asyncio.wait_for(
                self._message_queue.get(), timeout=self._timeout
            )
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            logger.warning(f"[MCP/ws] 接收异常: {e}")
            return None

    @property
    def is_connected(self) -> bool:
        return self._connected and self._ws is not None


# ============================================================
# MCP 会话管理
# ============================================================

class MCPSession:
    """
    单个 MCP 服务器会话。
    管理 JSON-RPC 请求/响应匹配、工具/资源/Prompt 查询、自动重连。
    对标 Claude Code 的 MCPSession。
    """

    def __init__(self, config: MCPServerConfig, transport: MCPTransport):
        self._config = config
        self._transport = transport
        self._state = SessionState.DISCONNECTED
        self._request_id_counter = 0
        self._pending_requests: Dict[str, asyncio.Future] = {}
        self._receive_task: Optional[asyncio.Task] = None
        self._tools_cache: List[MCPToolInfo] = []
        self._resources_cache: List[MCPResourceInfo] = []
        self._resource_templates_cache: List[MCPResourceTemplateInfo] = []
        self._prompts_cache: List[MCPPromptInfo] = []
        self._reconnect_attempts = 0
        self._connected_at: float = 0.0
        self._last_error: str = ""
        self._lock = asyncio.Lock()
        # OAuth 相关
        self._access_token: str = ""
        self._token_refresh_callback: Optional[Callable] = None

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def config(self) -> MCPServerConfig:
        return self._config

    @property
    def tools(self) -> List[MCPToolInfo]:
        return list(self._tools_cache)

    @property
    def resources(self) -> List[MCPResourceInfo]:
        return list(self._resources_cache)

    @property
    def prompts(self) -> List[MCPPromptInfo]:
        return list(self._prompts_cache)

    @property
    def resource_templates(self) -> List[MCPResourceTemplateInfo]:
        return list(self._resource_templates_cache)

    def set_token_refresh_callback(self, callback: Callable) -> None:
        """注册 OAuth token 刷新回调"""
        self._token_refresh_callback = callback

    async def _refresh_token_if_needed(self) -> None:
        """如果注册了 token 刷新回调则执行刷新"""
        if self._token_refresh_callback:
            try:
                new_token = await self._token_refresh_callback()
                if new_token:
                    self._access_token = new_token
                    logger.info(f"[MCP/{self._config.name}] OAuth token 已刷新")
            except Exception as e:
                logger.warning(f"[MCP/{self._config.name}] Token 刷新失败: {e}")

    async def connect(self) -> None:
        """连接到 MCP 服务器并执行协议握手"""
        async with self._lock:
            if self._state == SessionState.CONNECTED:
                return

            self._state = SessionState.CONNECTING
            try:
                # 建立传输层连接
                await self._transport.connect()

                # 在握手前启动消息接收循环，以便接收 initialize 响应
                self._receive_task = asyncio.create_task(self._message_loop())

                # 执行 MCP 协议初始化握手
                init_result = await self._send_request("initialize", {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {
                        "roots": {"listChanged": True},
                    },
                    "clientInfo": {
                        "name": "li-zui-hao-shi-mcp-client",
                        "version": "1.0.0",
                    },
                })

                if init_result and "error" in init_result:
                    raise ConnectionError(f"MCP 初始化失败: {init_result['error']}")

                # 发送 initialized 通知
                await self._transport.send({
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                })

                self._state = SessionState.CONNECTED
                self._connected_at = time.time()
                self._reconnect_attempts = 0
                self._last_error = ""
                logger.info(f"[MCP/{self._config.name}] 会话已建立")

            except Exception as e:
                self._state = SessionState.ERROR
                self._last_error = str(e)
                if self._receive_task and not self._receive_task.done():
                    self._receive_task.cancel()
                    self._receive_task = None
                # P1-2：握手失败必须把传输层一起收掉。旧实现只取消接收任务，
                # 子进程会留在后台成为孤儿（实机见过 5 个残留 python），
                # 下一次重连还会与它抢 stdin/stdout。
                try:
                    await self._transport.disconnect()
                except Exception as cleanup_exc:  # noqa: BLE001
                    logger.debug(f"[MCP/{self._config.name}] 握手失败后清理传输层异常: {cleanup_exc}")
                logger.error(f"[MCP/{self._config.name}] 连接失败: {e}")
                raise

    async def disconnect(self) -> None:
        """断开与 MCP 服务器的连接"""
        async with self._lock:
            self._state = SessionState.DISCONNECTED

            # 取消消息接收任务
            if self._receive_task and not self._receive_task.done():
                self._receive_task.cancel()
                try:
                    await self._receive_task
                except (asyncio.CancelledError, Exception) as exc:
                    logger.debug("[MCP] Suppressed: %s", exc)
                self._receive_task = None

            # 关闭传输层
            try:
                await self._transport.disconnect()
            except Exception as e:
                logger.warning(f"[MCP/{self._config.name}] 断开传输异常: {e}")

            # 清理所有待处理的请求
            for req_id, future in self._pending_requests.items():
                if not future.done():
                    future.set_exception(ConnectionError("会话已断开"))
            self._pending_requests.clear()

            # 清理缓存
            self._tools_cache.clear()
            self._resources_cache.clear()
            self._resource_templates_cache.clear()
            self._prompts_cache.clear()

            logger.info(f"[MCP/{self._config.name}] 会话已断开")

    async def _send_request(self, method: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        """发送 JSON-RPC 请求并等待响应"""
        self._request_id_counter += 1
        request_id = str(self._request_id_counter)

        message = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            message["params"] = params

        # 创建 Future 等待响应
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        self._pending_requests[request_id] = future

        try:
            await self._transport.send(message)
            # 等待响应 (带超时)
            result = await asyncio.wait_for(future, timeout=self._config.timeout)
            return result
        except asyncio.TimeoutError:
            self._pending_requests.pop(request_id, None)
            raise TimeoutError(f"请求超时: {method}")
        except Exception:
            self._pending_requests.pop(request_id, None)
            raise

    async def _message_loop(self) -> None:
        """后台消息接收循环: 接收消息并分发到对应的等待 Future"""
        try:
            while self._state in (SessionState.CONNECTING, SessionState.CONNECTED, SessionState.RECONNECTING):
                message = await self._transport.receive()
                if message is None:
                    if self._state == SessionState.CONNECTED:
                        # 连接意外关闭
                        logger.warning(f"[MCP/{self._config.name}] 连接意外关闭")
                        self._state = SessionState.DISCONNECTED
                        if self._config.auto_reconnect:
                            asyncio.create_task(self._auto_reconnect())
                    break

                # 处理响应消息
                msg_id = message.get("id")
                if msg_id and msg_id in self._pending_requests:
                    future = self._pending_requests.pop(msg_id)
                    if not future.done():
                        if "error" in message:
                            future.set_exception(
                                RuntimeError(f"MCP 错误: {message['error']}")
                            )
                        else:
                            future.set_result(message.get("result", {}))

                # 处理服务器推送通知
                elif "method" in message and "id" not in message:
                    await self._handle_notification(message)

        except asyncio.CancelledError as exc:
            logger.debug("[MCP] Suppressed: %s", exc)
        except Exception as e:
            logger.warning(f"[MCP/{self._config.name}] 消息循环异常: {e}")
            if self._state == SessionState.CONNECTED and self._config.auto_reconnect:
                self._state = SessionState.DISCONNECTED
                asyncio.create_task(self._auto_reconnect())

    async def _handle_notification(self, notification: Dict[str, Any]) -> None:
        """处理服务器推送的通知"""
        method = notification.get("method", "")
        if method == "notifications/tools/list_changed":
            # 工具列表变更，刷新缓存
            try:
                await self.list_tools()
            except Exception as e:
                logger.warning(f"[MCP/{self._config.name}] 刷新工具列表失败: {e}")
        elif method == "notifications/resources/list_changed":
            try:
                await self.list_resources()
            except Exception as e:
                logger.warning(f"[MCP/{self._config.name}] 刷新资源列表失败: {e}")
        elif method == "notifications/prompts/list_changed":
            try:
                await self.list_prompts()
            except Exception as e:
                logger.warning(f"[MCP/{self._config.name}] 刷新 Prompt 列表失败: {e}")
        else:
            logger.debug(f"[MCP/{self._config.name}] 收到通知: {method}")

    async def _auto_reconnect(self) -> None:
        """指数退避自动重连。

        P1-2 修正：旧实现重连时自己重写了一遍握手，且**直到握手成功后才启动
        接收循环** —— 于是 initialize 的响应永远没人读，每次重连都必然超时，
        重试 5 次后彻底失败（实机日志：5 次 `请求超时: initialize`）。
        现在改为复用 `disconnect()` + `connect()`：握手与接收循环只有一份实现，
        重连走的是与首次连接逐字节相同的路径。
        """
        if not self._config.auto_reconnect:
            return

        while self._reconnect_attempts < self._config.max_reconnect_attempts:
            self._reconnect_attempts += 1
            delay = min(
                self._config.reconnect_base_delay * (2 ** (self._reconnect_attempts - 1)),
                self._config.reconnect_max_delay,
            )
            logger.info(
                f"[MCP/{self._config.name}] 第 {self._reconnect_attempts} 次重连，"
                f"等待 {delay:.1f} 秒..."
            )
            self._state = SessionState.RECONNECTING

            await asyncio.sleep(delay)

            try:
                # 刷新 OAuth token (如果需要)
                await self._refresh_token_if_needed()

                # 收干净再按同一套 connect() 重来（它会先起接收循环再握手）
                await self.disconnect()
                await self.connect()

                # 重连后刷新缓存
                try:
                    await self.list_tools()
                    await self.list_resources()
                    await self.list_resource_templates()
                    await self.list_prompts()
                except Exception as exc:
                    logger.debug("[MCP] Suppressed: %s", exc)

                logger.info(f"[MCP/{self._config.name}] 重连成功")
                return
            except Exception as e:
                self._last_error = str(e)
                logger.warning(
                    f"[MCP/{self._config.name}] 第 {self._reconnect_attempts} 次重连失败: {e}"
                )

        # 超过最大重连次数
        self._state = SessionState.ERROR
        self._last_error = f"重连 {self._reconnect_attempts} 次后仍失败"
        logger.error(f"[MCP/{self._config.name}] {self._last_error}")

    # ---- 公共 API: 工具 / 资源 / Prompt ----

    async def list_tools(self) -> List[MCPToolInfo]:
        """获取服务器提供的工具列表"""
        try:
            result = await self._send_request("tools/list")
            tools = []
            for t in result.get("tools", []):
                tools.append(MCPToolInfo(
                    name=t.get("name", ""),
                    description=t.get("description", ""),
                    input_schema=t.get("inputSchema", {}),
                ))
            self._tools_cache = tools
            return tools
        except Exception as e:
            logger.warning(f"[MCP/{self._config.name}] 获取工具列表失败: {e}")
            return list(self._tools_cache)  # 返回缓存

    async def call_tool(self, name: str, args: Dict[str, Any] = None) -> Dict[str, Any]:
        """调用服务器上的指定工具"""
        try:
            result = await self._send_request("tools/call", {
                "name": name,
                "arguments": args or {},
            })
            return result
        except Exception as e:
            logger.error(f"[MCP/{self._config.name}] 调用工具 {name} 失败: {e}")
            return {"error": str(e), "tool": name}

    async def list_resources(self) -> List[MCPResourceInfo]:
        """获取服务器提供的资源列表"""
        try:
            result = await self._send_request("resources/list")
            resources = []
            for r in result.get("resources", []):
                resources.append(MCPResourceInfo(
                    uri=r.get("uri", ""),
                    name=r.get("name", ""),
                    description=r.get("description", ""),
                    mime_type=r.get("mimeType", ""),
                ))
            self._resources_cache = resources
            return resources
        except Exception as e:
            logger.warning(f"[MCP/{self._config.name}] 获取资源列表失败: {e}")
            return list(self._resources_cache)

    async def read_resource(self, uri: str) -> Dict[str, Any]:
        """读取指定资源的内容"""
        try:
            result = await self._send_request("resources/read", {"uri": uri})
            return result
        except Exception as e:
            logger.error(f"[MCP/{self._config.name}] 读取资源 {uri} 失败: {e}")
            return {"error": str(e), "uri": uri}

    async def list_resource_templates(self) -> List[MCPResourceTemplateInfo]:
        """获取服务器声明的资源模板（resources/templates/list）。

        不是所有 MCP 服务端都实现这个能力：协议层返回 -32601 / 空列表时
        按「该服务端没有资源模板」处理，不把它伪造成故障。
        """
        try:
            result = await self._send_request("resources/templates/list")
            templates = []
            for t in result.get("resourceTemplates", []) or []:
                templates.append(MCPResourceTemplateInfo(
                    uri_template=t.get("uriTemplate", ""),
                    name=t.get("name", ""),
                    description=t.get("description", ""),
                    mime_type=t.get("mimeType", ""),
                ))
            self._resource_templates_cache = templates
            return templates
        except Exception as e:
            logger.debug(f"[MCP/{self._config.name}] 获取资源模板失败（按无模板处理）: {e}")
            return list(self._resource_templates_cache)

    async def list_prompts(self) -> List[MCPPromptInfo]:
        """获取服务器提供的 Prompt 列表"""
        try:
            result = await self._send_request("prompts/list")
            prompts = []
            for p in result.get("prompts", []):
                prompts.append(MCPPromptInfo(
                    name=p.get("name", ""),
                    description=p.get("description", ""),
                    arguments=p.get("arguments", []),
                ))
            self._prompts_cache = prompts
            return prompts
        except Exception as e:
            logger.warning(f"[MCP/{self._config.name}] 获取 Prompt 列表失败: {e}")
            return list(self._prompts_cache)

    async def get_prompt(self, name: str, args: Dict[str, Any] = None) -> Dict[str, Any]:
        """获取指定 Prompt 的内容"""
        try:
            result = await self._send_request("prompts/get", {
                "name": name,
                "arguments": args or {},
            })
            return result
        except Exception as e:
            logger.error(f"[MCP/{self._config.name}] 获取 Prompt {name} 失败: {e}")
            return {"error": str(e), "prompt": name}

    def get_status(self) -> ServerStatus:
        """获取当前会话状态快照"""
        return ServerStatus(
            name=self._config.name,
            state=self._state.value,
            transport_type=self._config.transport_type.value,
            tools_count=len(self._tools_cache),
            resources_count=len(self._resources_cache),
            resource_templates_count=len(self._resource_templates_cache),
            prompts_count=len(self._prompts_cache),
            last_error=self._last_error,
            connected_at=self._connected_at,
        )


# ============================================================
# MCP 客户端管理器
# ============================================================

class MCPClientManager:
    """
    MCP 多服务器生命周期管理器。
    管理多个 MCP 服务器的添加、连接、断开、移除。
    对标 Claude Code 的 MCPClientManager。
    """

    def __init__(self):
        self._sessions: Dict[str, MCPSession] = {}
        self._configs: Dict[str, MCPServerConfig] = {}
        self._lock = asyncio.Lock()
        # 连接失败的真实原因：失败会话不会进 _sessions，调用方不能再退化回「未知错误」
        self._last_connect_errors: Dict[str, str] = {}

    def _create_transport(self, config: MCPServerConfig) -> MCPTransport:
        """根据配置创建对应的传输层实例"""
        if config.transport_type == TransportType.STDIO:
            return StdioTransport(
                command=config.command,
                args=config.args,
                env=config.env,
            )
        elif config.transport_type == TransportType.SSE:
            return SSETransport(
                url=config.url,
                headers=config.headers,
                timeout=config.timeout,
            )
        elif config.transport_type == TransportType.STREAMABLE_HTTP:
            return StreamableHTTPTransport(
                url=config.url,
                headers=config.headers,
                timeout=config.timeout,
            )
        elif config.transport_type == TransportType.WEBSOCKET:
            return WebSocketTransport(
                url=config.url,
                headers=config.headers,
                timeout=config.timeout,
            )
        else:
            raise ValueError(f"不支持的传输类型: {config.transport_type}")

    async def add_server(
        self,
        name: Any,
        transport_type: Optional[str] = None,
        config: Dict[str, Any] = None,
    ) -> bool:
        """
        添加一个 MCP 服务器配置。
        支持传入 (name, transport_type, config) 或直接传入 MCPServerConfig 对象。
        """
        if isinstance(name, MCPServerConfig):
            cfg_obj = name
            name = cfg_obj.name
            tt = cfg_obj.transport_type
            server_config = cfg_obj
        else:
            config = config or {}
            try:
                tt = TransportType(transport_type)
            except ValueError:
                logger.error(f"[MCPManager] 无效的传输类型: {transport_type}")
                return False

            server_config = MCPServerConfig(
                name=name,
                transport_type=tt,
                command=config.get("command", ""),
                args=config.get("args", []),
                url=config.get("url", ""),
                headers=config.get("headers", {}),
                env=config.get("env", {}),
                auto_reconnect=config.get("auto_reconnect", True),
                max_reconnect_attempts=config.get("max_reconnect_attempts", 5),
                reconnect_base_delay=config.get("reconnect_base_delay", 1.0),
                reconnect_max_delay=config.get("reconnect_max_delay", 30.0),
                timeout=config.get("timeout", 30.0),
            )

        if name in self._configs:
            logger.warning(f"[MCPManager] 服务器 {name} 已存在，将先移除旧配置")
            await self.remove_server(name)

        try:
            self._configs[name] = server_config
            logger.info(f"[MCPManager] 已添加服务器: {name} ({server_config.transport_type.value})")
            return True
        except Exception as e:
            logger.error(f"[MCPManager] 添加服务器 {name} 失败: {e}")
            return False

    async def remove_server(self, name: str) -> bool:
        """移除 MCP 服务器 (先断开连接再移除配置)"""
        async with self._lock:
            try:
                # 先断开连接
                if name in self._sessions:
                    await self._sessions[name].disconnect()
                    del self._sessions[name]

                if name in self._configs:
                    del self._configs[name]

                logger.info(f"[MCPManager] 已移除服务器: {name}")
                return True
            except Exception as e:
                logger.error(f"[MCPManager] 移除服务器 {name} 失败: {e}")
                return False

    async def connect(self, name: str) -> bool:
        """连接到指定的 MCP 服务器"""
        async with self._lock:
            if name not in self._configs:
                logger.error(f"[MCPManager] 服务器 {name} 未配置")
                return False

            if name in self._sessions:
                session = self._sessions[name]
                if session.state == SessionState.CONNECTED:
                    logger.info(f"[MCPManager] 服务器 {name} 已处于连接状态")
                    return True
                # 先断开旧连接
                try:
                    await session.disconnect()
                except Exception as exc:
                    logger.debug("[MCP] Suppressed: %s", exc)

            try:
                config = self._configs[name]
                transport = self._create_transport(config)
                session = MCPSession(config, transport)
                await session.connect()
                self._sessions[name] = session
                self._last_connect_errors.pop(name, None)
                logger.info(f"[MCPManager] 服务器 {name} 连接成功")
                return True
            except Exception as e:
                self._last_connect_errors[name] = str(e) or e.__class__.__name__
                logger.error(f"[MCPManager] 连接服务器 {name} 失败: {e}")
                return False

    def get_last_connect_error(self, name: str) -> str:
        """最近一次连接失败的真实原因（成功连接后清空）。"""
        return self._last_connect_errors.get(str(name), "")

    async def disconnect(self, name: str) -> bool:
        """断开指定 MCP 服务器的连接"""
        async with self._lock:
            if name not in self._sessions:
                logger.warning(f"[MCPManager] 服务器 {name} 无活跃会话")
                return False

            try:
                await self._sessions[name].disconnect()
                del self._sessions[name]
                logger.info(f"[MCPManager] 服务器 {name} 已断开")
                return True
            except Exception as e:
                logger.error(f"[MCPManager] 断开服务器 {name} 失败: {e}")
                return False

    async def disconnect_all(self) -> None:
        """断开所有 MCP 服务器的连接"""
        async with self._lock:
            names = list(self._sessions.keys())

        for name in names:
            await self.disconnect(name)

        logger.info("[MCPManager] 所有服务器已断开")

    def get_server(self, name: str) -> Optional[MCPSession]:
        """获取指定名称的 MCP 会话"""
        return self._sessions.get(name)

    def list_servers(self) -> List[ServerStatus]:
        """列出所有已配置服务器及其连接状态"""
        result = []
        for name, config in self._configs.items():
            if name in self._sessions:
                result.append(self._sessions[name].get_status())
            else:
                result.append(ServerStatus(
                    name=name,
                    state=SessionState.DISCONNECTED.value,
                    transport_type=config.transport_type.value,
                ))
        return result

    async def connect_all(self) -> Dict[str, bool]:
        """连接所有已配置的服务器"""
        results = {}
        for name in self._configs:
            results[name] = await self.connect(name)
        return results

    def get_stats(self) -> Dict[str, Any]:
        """获取管理器统计信息"""
        states = {}
        for name in self._configs:
            if name in self._sessions:
                state = self._sessions[name].state.value
            else:
                state = SessionState.DISCONNECTED.value
            states[state] = states.get(state, 0) + 1

        return {
            "total_servers": len(self._configs),
            "connected": states.get(SessionState.CONNECTED.value, 0),
            "disconnected": states.get(SessionState.DISCONNECTED.value, 0),
            "error": states.get(SessionState.ERROR.value, 0),
            "servers": [s.name for s in self.list_servers()],
        }


# ============================================================
# 全局单例
# ============================================================

_manager: Optional[MCPClientManager] = None


def get_mcp_manager() -> MCPClientManager:
    """获取全局 MCP 管理器单例"""
    global _manager
    if _manager is None:
        _manager = MCPClientManager()
    return _manager


# 模块级便捷别名
mcp_manager = property(lambda self: get_mcp_manager())

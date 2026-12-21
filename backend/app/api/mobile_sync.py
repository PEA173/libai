"""
梨最好食小说创作软件 - 手机访问与实时同屏路由
提供：
1. 局域网网卡与 IP 智能探测
2. 公网隧道与外部访问地址配置
3. 实时同屏 WebSocket 信令中枢（设备注册、页面状态随动、遥控指令、同屏流）
"""
import os
import json
import socket
import logging
import asyncio
import subprocess
import threading
import shutil
import re
import time
from typing import Dict, List, Any, Optional
from datetime import datetime

import psutil
import httpx
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException, Body, Depends, Request
from app.middleware.auth import require_destructive_auth, _is_remote, _client_key, pin_cookie_header
from pydantic import BaseModel, Field

from app.core import remote_access
from app.core.paths import REPO_ROOT
from app.core.remote_access import DEFAULT_FRONTEND_PORT

logger = logging.getLogger(__name__)

router = APIRouter(tags=["手机访问与同屏"])

# 配置与 PIN 真源在 app.core.remote_access（哈希存储/限流/迁移/默认关）；
# 这里保留旧名字供本模块内部与既有测试使用。
CONFIG_PATH = remote_access.CONFIG_PATH


def _load_config() -> Dict[str, Any]:
    return remote_access.load_config()


def _save_config(data: Dict[str, Any]) -> None:
    remote_access.save_config(data)


_MAX_SCREEN_FRAME_CHARS = 2_000_000


def _valid_screen_frame(frame: str) -> bool:
    """镜像帧只认 jpeg/png data URL，体积封顶，空帧/坏帧不转发。"""
    if len(frame) < 100 or len(frame) > _MAX_SCREEN_FRAME_CHARS:
        return False
    return frame.startswith("data:image/jpeg;base64,") or frame.startswith("data:image/png;base64,")


VIRTUAL_ADAPTER_PATTERNS = [
    "farmer", "clash", "meta", "mihomo", "tun", "tap", "wsl", "vethernet",
    "vmware", "virtualbox", "vbox", "docker", "loopback", "tailscale",
    "zerotier", "wireguard", "nordlynx", "pseudo", "hyper-v", "npcap",
]


def _is_virtual_adapter(name: str) -> bool:
    lname = name.lower()
    return any(p in lname for p in VIRTUAL_ADAPTER_PATTERNS)


def _is_valid_lan_ipv4(ip: str) -> bool:
    """过滤代理软件虚拟 Fake-IP、回环和 Windows 内部链路地址"""
    if ip.startswith("198.18.") or ip.startswith("127.") or ip.startswith("169.254.") or ip.startswith("0."):
        return False
    return (
        ip.startswith("192.168.")
        or ip.startswith("10.")
        or any(ip.startswith(f"172.{i}.") for i in range(16, 32))
    )


def _detect_network_ips() -> List[Dict[str, Any]]:
    """探测本机所有可用的 IPv4 地址，智能过滤代理/虚拟网卡并按物理Wi-Fi/以太网优先级排序"""
    ips = []
    outbound_ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        cand_outbound = s.getsockname()[0]
        s.close()
        if _is_valid_lan_ipv4(cand_outbound):
            outbound_ip = cand_outbound
    except Exception as e:
        logger.debug(f"[MobileSync] 获取默认出口路由失败: {e}")

    config = _load_config()
    preferred_ip = config.get("preferred_ip", "")

    try:
        stats = psutil.net_if_stats()
    except Exception as e_stat:
        logger.debug(f"[MobileSync] 获取网卡状态失败: {e_stat}")
        stats = {}

    try:
        for name, addrs in psutil.net_if_addrs().items():
            st = stats.get(name)
            if st is not None and not st.isup:
                continue

            if _is_virtual_adapter(name):
                continue

            for addr in addrs:
                if addr.family == socket.AF_INET:
                    ip = addr.address
                    if not _is_valid_lan_ipv4(ip):
                        continue

                    lower_name = name.lower()
                    is_wifi = any(w in lower_name for w in ["wlan", "wi-fi", "wifi", "无线"])
                    is_eth = any(e in lower_name for e in ["ethernet", "以太网", "eth"])

                    score = 0
                    if preferred_ip and ip == preferred_ip:
                        score += 1000
                    if is_wifi:
                        score += 100
                    elif is_eth:
                        score += 80
                    if outbound_ip and ip == outbound_ip:
                        score += 50

                    ips.append({
                        "name": name,
                        "ip": ip,
                        "is_lan": True,
                        "is_recommended": False,
                        "score": score,
                        "type": "wifi" if is_wifi else ("ethernet" if is_eth else "other")
                    })
    except Exception as e:
        logger.error(f"[MobileSync] 网卡探测失败: {e}")

    ips.sort(key=lambda x: x["score"], reverse=True)
    if ips:
        ips[0]["is_recommended"] = True

    return ips


# ============================================================
# WebSocket 实时同屏连接池管理
# ============================================================
class DeviceConnection:
    def __init__(self, ws: WebSocket, device_id: str, device_type: str, device_name: str, room_id: str):
        self.ws = ws
        self.device_id = device_id
        self.device_type = device_type  # 'pc' or 'mobile'
        self.device_name = device_name
        self.room_id = room_id
        self.connected_at = datetime.now().isoformat()
        self.last_seen = datetime.now().isoformat()
        self.latency_ms = 0


class MobileSyncHub:
    def __init__(self):
        # device_id -> DeviceConnection
        self.connections: Dict[str, DeviceConnection] = {}
        # room_id -> set of device_ids
        self.rooms: Dict[str, set] = {}
        # room_id -> last known sync state
        self.last_room_states: Dict[str, Dict[str, Any]] = {}

    async def connect(self, ws: WebSocket, device_id: str, device_type: str, device_name: str, room_id: str = "default_room") -> DeviceConnection:
        await ws.accept()
        conn = DeviceConnection(ws, device_id, device_type, device_name, room_id)
        self.connections[device_id] = conn
        if room_id not in self.rooms:
            self.rooms[room_id] = set()
        self.rooms[room_id].add(device_id)

        # 广播新设备加入
        await self.broadcast_to_room(room_id, {
            "type": "DEVICE_JOINED",
            "device": {
                "id": device_id,
                "type": device_type,
                "name": device_name,
                "connected_at": conn.connected_at,
            },
            "device_count": len(self.rooms[room_id]),
        }, exclude_device_id=None)

        # 如果房间有最新状态，推送给新加入的设备
        if device_type == "mobile" and _load_config().get("sync_enabled", False) and room_id in self.last_room_states:
            try:
                await ws.send_json({
                    "type": "SYNC_STATE",
                    "payload": self.last_room_states[room_id],
                })
            except Exception as e:
                logger.debug(f"[MobileSync] 推送初始状态异常: {e}")

        return conn

    async def disconnect(self, device_id: str, ws: Optional[WebSocket] = None):
        if device_id in self.connections:
            conn = self.connections[device_id]
            # 校验断开的连接是否为当前持有的 WebSocket 实例，防止重连竞态误踢新连接
            if ws is not None and getattr(conn, "ws", None) is not ws:
                return
            self.connections.pop(device_id, None)
            room_id = conn.room_id
            if room_id in self.rooms:
                self.rooms[room_id].discard(device_id)
                if not self.rooms[room_id]:
                    del self.rooms[room_id]
                else:
                    await self.broadcast_to_room(room_id, {
                        "type": "DEVICE_LEFT",
                        "device_id": device_id,
                        "device_count": len(self.rooms[room_id]),
                    })

    async def broadcast_to_room(self, room_id: str, message: Dict[str, Any], exclude_device_id: Optional[str] = None, only_device_types: Optional[set] = None) -> int:
        """广播并返回真正送达的设备数（遥控回执靠它，0=没人收到）。

        only_device_types 非空时只发给该类型设备：镜像帧只给移动端，
        绝不回灌 PC 端污染本机画面（2026-12-19 纯色空白闪烁事故）。
        """
        device_ids = self.rooms.get(room_id, set()).copy()
        dead_devices = []
        delivered = 0
        for did in device_ids:
            if did == exclude_device_id:
                continue
            conn = self.connections.get(did)
            if not conn:
                dead_devices.append(did)
                continue
            if only_device_types and conn.device_type not in only_device_types:
                continue
            try:
                await conn.ws.send_json(message)
                delivered += 1
            except Exception as e:
                logger.debug(f"[MobileSync] broadcast send error: {e}")
                dead_devices.append(did)

        for did in dead_devices:
            await self.disconnect(did)
        return delivered

    def get_room_devices(self, room_id: str = "default_room") -> List[Dict[str, Any]]:
        device_ids = self.rooms.get(room_id, set())
        results = []
        for did in device_ids:
            conn = self.connections.get(did)
            if conn:
                results.append({
                    "id": conn.device_id,
                    "type": conn.device_type,
                    "name": conn.device_name,
                    "connected_at": conn.connected_at,
                    "latency_ms": conn.latency_ms,
                })
        return results


sync_hub = MobileSyncHub()

# ============================================================
# 远程访问目标端口解析（T-445）
# ============================================================
# 界面文案纪律：中性、不说内部名词
_RECONNECT_NOTICE = "线路不稳定，正在重连"


def _backend_port() -> int:
    """后端实际监听端口（正式打包版优先读取桌面端注入的 LIZUI_PORT / PORT，避免写死 8000）。"""
    env_port = os.environ.get("LIZUI_PORT") or os.environ.get("PORT")
    if env_port:
        try:
            p = int(env_port)
            if 1 <= p <= 65535:
                return p
        except ValueError as e_port:
            logger.debug(f"[MobileSync] 环境变量端口解析失败({env_port}): {e_port}")
    try:
        from app.core.pipeline_config import settings

        return int(getattr(settings, "PORT", 8000) or 8000)
    except Exception as e_import:
        logger.debug(f"[MobileSync] 读取后端端口失败，回退 8000: {e_import}")
        return 8000


def _static_host_ready() -> bool:
    """前端构建产物是否已由后端托管（决定隧道指哪个端口）。"""
    try:
        from app.core.remote_web import static_host_enabled

        return bool(static_host_enabled())
    except Exception as e_import:
        logger.debug(f"[MobileSync] 静态托管探测失败，按未启用处理: {e_import}")
        return False


def _resolve_tunnel_target(config: Dict[str, Any]) -> tuple:
    """返回 (目标端口, 模式)。模式 auto 时：有构建产物指后端，否则指 Vite。"""
    mode = str(config.get("tunnel_target") or "auto").strip().lower()
    try:
        frontend_port = int(config.get("frontend_port") or DEFAULT_FRONTEND_PORT)
    except (TypeError, ValueError):
        frontend_port = DEFAULT_FRONTEND_PORT

    if mode in ("dev", "frontend", "vite"):
        return frontend_port, "dev"
    if mode in ("prod", "backend", "static"):
        return _backend_port(), "prod"
    if _static_host_ready():
        return _backend_port(), "prod"
    return frontend_port, "dev"


# ============================================================
# Cloudflare Quick Tunnel 零配置自动化公网隧道管理 (借鉴 dsh-pocket 架构)
# ============================================================
class CloudflareTunnelManager:
    """Cloudflare 快速隧道管理（T-445 远程访问优化）

    一次装配同时解决三件事：
    1. **单端口**：前端构建产物由后端托管时，隧道直接指后端端口（一个端口、一套
       缓存）；仍走 Vite 开发服务器时保持旧行为（5200）。
    2. **线路参数**：--protocol / --ha-connections / --retries / --edge-ip-version
       可配置，默认值来自实测（见 docs/T-445-远程访问优化.md）。
    3. **异常自动重连**：进程意外退出后由守护线程按退避间隔拉起，并向界面暴露
       中性状态（"线路不稳定，正在重连"），不把内部日志原文抛给用户。
    """

    # 进程被打断/网络切换后重启的最大退避间隔（秒）
    _MAX_BACKOFF = 15.0

    def __init__(self):
        self._proc: Optional[subprocess.Popen] = None
        self._url: str = ""
        self._last_url: str = ""
        self._running: bool = False
        self._error: str = ""
        self._notice: str = ""
        self._phase: str = "idle"          # idle | connecting | online | reconnecting
        self._target_port: int = 0
        self._target_mode: str = ""
        self._thread: Optional[threading.Thread] = None
        self._supervisor: Optional[threading.Thread] = None
        self._stopping: bool = False
        self._restarts: int = 0
        self._lock = threading.Lock()

    def find_binary(self) -> Optional[str]:
        """查找本机可用的 cloudflared 可执行文件。

        优先检查环境变量与软件根目录自带工具，再回退到系统 PATH 与常见安装路径。
        """
        env_bin = os.environ.get("CLOUDFLARED_BIN", "").strip()
        if env_bin and os.path.isfile(env_bin):
            return env_bin

        exe_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
        repo_root = str(REPO_ROOT)
        # 可选引擎一键补齐落点（data/engines/cloudflared/）优先于随包/系统
        data_dir = os.environ.get("LIZUI_DATA_DIR", "").strip() or os.path.join(
            repo_root, "backend", "data")
        for _name in (exe_name, "cloudflared.exe"):
            downloaded = os.path.join(data_dir, "engines", "cloudflared", _name)
            if os.path.isfile(downloaded):
                return downloaded
        candidates = [
            os.path.join(repo_root, "bin", exe_name),
            os.path.join(repo_root, "runtime", exe_name),
            os.path.join(repo_root, "backend", "bin", exe_name),
            os.path.join(repo_root, "tools", exe_name),
            os.path.join(repo_root, exe_name),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate

        found = shutil.which("cloudflared")
        if found and os.path.isfile(found):
            return found

        if os.name == "nt":
            win_candidates = [
                r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
                r"C:\Program Files\cloudflared\cloudflared.exe",
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "cloudflared", "cloudflared.exe"),
                os.path.join(os.path.expanduser("~"), ".cloudflared", "cloudflared.exe"),
            ]
            for candidate in win_candidates:
                if candidate and os.path.isfile(candidate):
                    return candidate

        return None

    def get_status(self, include_pin: bool = False) -> Dict[str, Any]:
        bin_path = self.find_binary()
        # PIN 明文只在本进程内存；本机回环请求展示时确保有一个可用 PIN
        # （重启后首次展示自动轮换，旧二维码失效），远程请求绝不下发明文。
        pin = remote_access.ensure_pin() if include_pin else remote_access.current_pin_if_known()

        if self._proc is not None and self._proc.poll() is not None:
            # 进程已退出但守护线程还没接管：这里只反映事实，不在这里抢着重连
            self._running = False

        return {
            "installed": bin_path is not None,
            "binary_path": bin_path or "",
            "running": self._running,
            "url": self._url if self._running else "",
            "last_url": self._last_url,
            "pin": pin if include_pin else "",
            "pin_set": remote_access.pin_is_set(),
            "error": self._error,
            "notice": self._notice,
            "phase": self._phase,
            "target_port": self._target_port,
            "target_mode": self._target_mode,
            "restarts": self._restarts,
        }

    def update_pin(self, custom_pin: Optional[str] = None) -> str:
        if custom_pin and str(custom_pin).strip():
            return remote_access.set_custom_pin(str(custom_pin).strip())
        return remote_access.rotate_pin()

    # ------------------------------------------------------------------
    # 启动参数装配
    # ------------------------------------------------------------------
    def _build_cmd(self, bin_path: str, port: int, config: Dict[str, Any]) -> List[str]:
        # 默认 http2：实测 quic 与 http2 的首屏几乎持平（见 docs/T-445），
        # 但长连接 SSE 只有 http2 隧道能把首帧送达（quic 隧道 11s 后 502），
        # 对话流走的是 SSE，所以选 http2。
        protocol = str(config.get("tunnel_protocol") or "http2").strip().lower()
        if protocol not in ("quic", "http2"):
            protocol = "http2"
        try:
            ha_connections = int(config.get("tunnel_ha_connections") or 4)
            retries = int(config.get("tunnel_retries") or 5)
        except (TypeError, ValueError):
            ha_connections, retries = 4, 5

        cmd = [
            bin_path,
            "tunnel",
            "--url", f"http://127.0.0.1:{port}",
            "--http-host-header", f"localhost:{port}",
            "--no-prechecks",
            "--protocol", protocol,
            # 一条 edge 连接抖动就整条抖动；4 条并发由 cloudflared 自己挑最快的那条。
            # 注意：快速隧道（--url）实测仍固定单连接（日志 ha-connections:1），
            # 真正生效需要命名隧道 + 配置文件，见 docs/T-445。
            "--ha-connections", str(ha_connections),
            "--retries", str(retries),
            "--no-autoupdate",
        ]
        edge_ip = str(config.get("tunnel_edge_ip_version") or "").strip()
        if edge_ip in ("4", "6"):
            cmd += ["--edge-ip-version", edge_ip]
        return cmd

    def _spawn_locked(self) -> bool:
        """在持锁状态下拉起一个 cloudflared 进程（调用方负责加锁）。"""
        bin_path = self.find_binary()
        if not bin_path:
            self._error = "未检测到 cloudflared 组件，可在设置→本地推理引擎→可选引擎一键补齐"
            self._phase = "idle"
            return False

        config = _load_config()
        port, mode = _resolve_tunnel_target(config)
        self._target_port, self._target_mode = port, mode

        # 核心防御机制 (借鉴自 dsh-pocket): 彻底清除代理环境变量，
        # 避免 Clash/v2ray/TUN 代理劫持 edge 连接导致 Cloudflare Error 1033
        env = os.environ.copy()
        for proxy_key in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
            env.pop(proxy_key, None)

        cmd = self._build_cmd(bin_path, port, config)
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,   # 不读 stdout 就别接管道，否则缓冲区写满会卡死进程
                stderr=subprocess.PIPE,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except Exception as e:
            logger.error(f"[MobileSync] 启动 cloudflared 进程异常: {e}")
            self._error = f"启动失败: {str(e)}"
            self._phase = "idle"
            return False

        self._proc = proc
        self._running = True
        remote_access.ensure_pin()
        remote_access.update_config(tunnel_active=True)
        try:
            from app.core.pipeline_config import settings as _s
            _s.TUNNEL_AUTH_REQUIRED = True
        except Exception:
            pass
        self._phase = "connecting"
        logger.info(f"[MobileSync] cloudflared 已启动 → 127.0.0.1:{port}（模式={mode}，{' '.join(cmd[1:])}）")
        self._thread = threading.Thread(target=self._read_logs, args=(proc,), daemon=True)
        self._thread.start()
        return True

    def _read_logs(self, proc: subprocess.Popen) -> None:
        url_pattern = re.compile(r"https://([a-zA-Z0-9-]+\.trycloudflare\.com)")
        try:
            for line in iter(proc.stderr.readline, ""):
                if not line:
                    break
                line_str = line.strip()
                if "Registered tunnel connection" in line_str:
                    self._phase = "online"
                    self._notice = ""
                    self._error = ""
                elif "ERR" in line_str or "failed to" in line_str.lower():
                    self._error = line_str
                m = url_pattern.search(line_str)
                if m:
                    self._url = f"https://{m.group(1)}"
                    self._last_url = self._url
                    self._error = ""
                    logger.info(f"[MobileSync] Cloudflare Quick Tunnel 捕获到公网地址: {self._url}")
                    # 临时隧道地址只写 tunnel_url，绝不覆盖用户自建域名
                    remote_access.update_config(tunnel_url=self._url, tunnel_active=True)
        except Exception as ex:
            logger.debug(f"[MobileSync] 读取 stderr 异常: {ex}")
        finally:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception as e_term:
                    logger.debug(f"[MobileSync] 终止进程异常: {e_term}")

    def _supervise_loop(self) -> None:
        """守护线程：进程退出就按退避间隔拉起，直到 stop_tunnel 明确要求停止。"""
        delay = 2.0
        while True:
            with self._lock:
                if self._stopping:
                    return
                proc = self._proc
                if proc is None:
                    if not self._spawn_locked():
                        self._phase = "reconnecting"
                        self._notice = _RECONNECT_NOTICE
                        ok = False
                    else:
                        ok = True
                    if not ok:
                        time.sleep(delay)
                        delay = min(delay * 1.5, self._MAX_BACKOFF)
                        continue
                    delay = 2.0
                    continue

            proc.wait()

            with self._lock:
                if self._stopping:
                    return
                self._running = False
                self._url = ""
                self._proc = None
                self._phase = "reconnecting"
                self._notice = _RECONNECT_NOTICE
                self._restarts += 1
                restarts = self._restarts

            logger.warning(
                f"[MobileSync] 公网隧道进程退出，{delay:.0f}s 后自动重连（第 {restarts} 次）"
            )
            time.sleep(delay)
            delay = min(delay * 1.5, self._MAX_BACKOFF)

    def start_tunnel(self, frontend_port: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if not self.find_binary():
                self._error = "未检测到 cloudflared 组件，可在设置→本地推理引擎→可选引擎一键补齐"
                return {"success": False, "msg": self._error}

            if self._running and self._proc and self._proc.poll() is None:
                return {
                    "success": True,
                    "url": self._url,
                    "pin": remote_access.ensure_pin(),
                    "msg": "隧道已在运行中",
                }

            if frontend_port:
                # 调用方显式要的端口只作为「开发模式」的兜底；静态托管可用时仍指后端，
                # 否则一条隧道会绕过全部缓存策略（见 _resolve_tunnel_target）。
                config = _load_config()
                config["frontend_port"] = int(frontend_port)
                _save_config(config)

            self._stopping = False
            self._error = ""
            self._url = ""
            self._notice = ""
            self._restarts = 0

            if not self._spawn_locked():
                return {"success": False, "msg": self._error or "公网隧道启动失败"}

            if self._supervisor is None or not self._supervisor.is_alive():
                self._supervisor = threading.Thread(target=self._supervise_loop, daemon=True)
                self._supervisor.start()

        # 等待至多 25 秒获取 trycloudflare.com 地址 (跳过预检后通常 3-5 秒获取到)
        for _ in range(50):
            if self._url:
                break
            if not self._running:
                break
            time.sleep(0.5)

        if self._url:
            return {
                "success": True,
                "url": self._url,
                "pin": remote_access.ensure_pin(),
                "target_port": self._target_port,
                "target_mode": self._target_mode,
                "msg": f"公网隧道已就绪: {self._url}",
            }

        err_detail = self._error or "未能获取到 trycloudflare 地址，请检查本地网络"
        return {
            "success": False,
            "msg": f"公网隧道启动未就绪: {err_detail}",
            "target_port": self._target_port,
            "target_mode": self._target_mode,
        }

    def stop_tunnel(self) -> Dict[str, Any]:
        was_running = self._running or bool(_load_config().get("tunnel_active"))
        with self._lock:
            self._stopping = True
            self._phase = "idle"
            self._notice = ""
            if self._proc is not None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=3)
                except Exception as e:
                    logger.debug(f"[MobileSync] 优雅终止失败，强制 kill: {e}")
                    try:
                        self._proc.kill()
                    except Exception as e_kill:
                        logger.debug(f"[MobileSync] kill 异常: {e_kill}")
                finally:
                    self._proc = None
            self._running = False
            self._url = ""
            try:
                from app.core.pipeline_config import settings as _s
                _s.TUNNEL_AUTH_REQUIRED = False
            except Exception:
                pass
            remote_access.update_config(tunnel_active=False, tunnel_url="")
            # 停隧道即轮换 PIN：已扫码/已泄露的旧 PIN 立即失效
            if was_running:
                remote_access.rotate_pin()
            return {"success": True, "msg": "公网隧道已停止", "pin_rotated": was_running}

tunnel_manager = CloudflareTunnelManager()

# ============================================================
# 局域网远程监听（显式开启才绑 0.0.0.0，默认回环红线不放松）
# ============================================================
class LanRemoteListener:
    """独立局域网监听：主后端始终绑 127.0.0.1，用户显式开启局域网远程后，
    这里另起一个 0.0.0.0 监听（独立端口）服务同一 ASGI 应用；关闭即停监听。
    鉴权由 AuthMiddleware 统一执行（远程 /api 必须 PIN 或设备密钥）。
    开发模式无静态构建产物时，非 /api 页面请求代理到 Vite 开发服，
    使扫码打开的页面能真正加载；打包模式静态托管已在主应用内，直接透传。
    """

    def __init__(self):
        self._server = None
        self._thread: Optional[threading.Thread] = None
        self._port: int = 0
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return bool(self._server is not None and self._thread is not None and self._thread.is_alive())

    @property
    def port(self) -> int:
        return self._port if self.running else 0

    def _gateway(self, app, frontend_port: int):
        async def gateway(scope, receive, send):
            path = scope.get("path") or "/"
            if scope.get("type") == "http" and not _static_host_ready() \
                    and not path.startswith(("/api", "/ws", "/health")):
                await self._proxy_to_frontend(scope, receive, send, frontend_port)
                return
            if scope.get("type") == "websocket" and not path.startswith("/api"):
                # 开发服 HMR 通道不对外开放；页面本身不依赖它
                await send({"type": "websocket.close", "code": 4404})
                return
            await app(scope, receive, send)
        return gateway

    async def _proxy_to_frontend(self, scope, receive, send, frontend_port: int):
        body = b""
        while True:
            message = await receive()
            if message["type"] == "http.request":
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            elif message["type"] == "http.disconnect":
                return
        path = scope.get("path") or "/"
        qs = (scope.get("query_string") or b"").decode("latin-1")
        url = f"http://127.0.0.1:{frontend_port}{path}" + (f"?{qs}" if qs else "")
        headers = {
            k.decode("latin-1"): v.decode("latin-1")
            for k, v in scope.get("headers", [])
            if k.decode("latin-1").lower() not in ("host", "content-length", "accept-encoding")
        }
        try:
            async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
                async with client.stream(scope.get("method", "GET"), url, headers=headers, content=body) as resp:
                    resp_headers = [
                        (k.lower().encode("latin-1"), v.encode("latin-1"))
                        for k, v in resp.headers.items()
                        if k.lower() not in ("content-length", "content-encoding", "transfer-encoding", "connection")
                    ]
                    # 扫码落地页经代理返回时同样种 PIN cookie（与静态托管口径一致）
                    cookie = pin_cookie_header(scope)
                    if cookie:
                        resp_headers.append((b"set-cookie", cookie.encode("latin-1")))
                    await send({"type": "http.response.start", "status": resp.status_code, "headers": resp_headers})
                    async for chunk in resp.aiter_raw():
                        await send({"type": "http.response.body", "body": chunk, "more_body": True})
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
        except Exception as e:
            logger.warning("[MobileSync] 局域网页面代理到前端开发服失败: %s", e)
            payload = json.dumps({"detail": "页面暂时打不开，请确认电脑端软件正在运行"}, ensure_ascii=False).encode("utf-8")
            await send({"type": "http.response.start", "status": 502,
                        "headers": [(b"content-type", b"application/json; charset=utf-8")]})
            await send({"type": "http.response.body", "body": payload})

    def start(self, app, preferred_port: int, frontend_port: int) -> Dict[str, Any]:
        with self._lock:
            if self.running:
                return {"success": True, "port": self._port, "msg": "局域网远程已在运行"}
            import uvicorn

            last_err = ""
            for port in range(preferred_port, preferred_port + 20):
                config = uvicorn.Config(
                    self._gateway(app, frontend_port),
                    host="0.0.0.0",
                    port=port,
                    log_level="warning",
                    access_log=False,
                    lifespan="off",  # 主应用启动事件已在主监听跑过，禁止重跑
                )
                server = uvicorn.Server(config)
                thread = threading.Thread(target=server.run, daemon=True, name=f"lan-remote-{port}")
                thread.start()
                for _ in range(60):
                    if getattr(server, "started", False):
                        break
                    if not thread.is_alive():
                        break
                    time.sleep(0.05)
                if getattr(server, "started", False) and thread.is_alive():
                    self._server, self._thread, self._port = server, thread, port
                    logger.info("[MobileSync] 局域网远程监听已开启 0.0.0.0:%s（PIN 鉴权）", port)
                    return {"success": True, "port": port, "msg": "局域网远程已开启"}
                last_err = f"端口 {port} 不可用"
                try:
                    server.should_exit = True
                except Exception:
                    pass
            return {"success": False, "port": 0, "msg": f"局域网远程开启失败：{last_err}"}

    def stop(self) -> None:
        with self._lock:
            server, thread = self._server, self._thread
            self._server, self._thread, self._port = None, None, 0
        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=3)
        logger.info("[MobileSync] 局域网远程监听已关闭")


lan_listener = LanRemoteListener()


def auto_start_remote_access(app) -> Dict[str, Any]:
    """后端启动时按配置开启远程访问（不依赖打开设置页）。

    由 main.py 启动事件在后台线程调用：复位崩溃残留的 tunnel_active，
    局域网远程已开启则拉起监听，随启动自动开启隧道则拉起隧道。
    """
    result: Dict[str, Any] = {"lan": None, "tunnel": None}
    try:
        cfg = _load_config()
        if cfg.get("tunnel_active") and not tunnel_manager._running:
            remote_access.update_config(tunnel_active=False, tunnel_url="")
            cfg = _load_config()
        if cfg.get("lan_remote_enabled"):
            remote_access.ensure_pin()
            frontend_port = int(os.environ.get("FRONTEND_PORT", cfg.get("frontend_port") or DEFAULT_FRONTEND_PORT))
            result["lan"] = lan_listener.start(app, int(cfg.get("lan_port") or remote_access.DEFAULT_LAN_PORT), frontend_port)
            if result["lan"].get("success"):
                remote_access.update_config(lan_port=result["lan"]["port"])
        if cfg.get("auto_start_tunnel"):
            remote_access.ensure_pin()
            result["tunnel"] = tunnel_manager.start_tunnel()
    except Exception as e:
        logger.warning("[MobileSync] 远程访问自启异常: %s", e)
        result["error"] = str(e)
    return result




# ============================================================
# REST 接口定义
# ============================================================

@router.get("/network")
@router.get("/ips")
async def get_network_info(request: Request):
    """获取本机局域网 IP 列表、远程访问状态与同步开关（只读，不再有自启副作用；
    随启动自动开启由后端启动钩子 auto_start_remote_access 负责）。"""
    ips = _detect_network_ips()
    config = _load_config()
    preferred_ip = config.get("preferred_ip", "")
    matched_pref = next((i["ip"] for i in ips if i["ip"] == preferred_ip), None)
    primary_ip = matched_pref or (ips[0]["ip"] if ips else "127.0.0.1")
    devices = sync_hub.get_room_devices("default_room")
    port_val = int(os.environ.get("FRONTEND_PORT", config.get("frontend_port") or DEFAULT_FRONTEND_PORT))
    tunnel_status = tunnel_manager.get_status(include_pin=not _is_remote(request.scope))
    lan_enabled = bool(config.get("lan_remote_enabled"))
    # 二维码端口 = 局域网监听实际端口；未开启时回配置优选端口供界面展示状态，
    # 界面在未开启时不展示二维码（扫了连不上不许装能用）。
    lan_port = lan_listener.port or int(config.get("lan_port") or remote_access.DEFAULT_LAN_PORT)
    return {
        "success": True,
        "data": {
            "ips": ips,
            "primary_ip": primary_ip,
            "preferred_ip": preferred_ip,
            "port": lan_port,
            "lan_port": lan_port,
            "lan_remote_enabled": lan_enabled,
            "lan_listening": lan_listener.running,
            "frontend_port": port_val,
            "backend_port": _backend_port(),
            "static_host_enabled": _static_host_ready(),
            "tunnel_target_port": tunnel_status["target_port"] or _resolve_tunnel_target(config)[0],
            # 自建域名与临时隧道地址分开下发，互不覆盖
            "custom_public_url": config.get("custom_public_url", ""),
            "public_url": config.get("custom_public_url", ""),
            "tunnel_url": tunnel_status["url"] or config.get("tunnel_url", ""),
            "auto_start_tunnel": bool(config.get("auto_start_tunnel", False)),
            "sync_enabled": bool(config.get("sync_enabled", False)),
            "screen_mirror_enabled": bool(config.get("screen_mirror_enabled", False)),
            "allow_remote_control": bool(config.get("allow_remote_control", False)),
            "room_id": "default_room",
            "connected_devices": devices,
            "device_count": len(devices),
            "tunnel": tunnel_status,
        }
    }


class LanRemoteRequest(BaseModel):
    enabled: bool = Field(..., description="是否开启局域网远程访问")


@router.post("/lan-remote", dependencies=[Depends(require_destructive_auth)])
def set_lan_remote(payload: LanRemoteRequest, request: Request):
    """显式开启/关闭局域网远程：开启才监听 0.0.0.0 且 PIN 鉴权自动生效；
    关闭停监听并轮换 PIN（旧二维码立即失效）。同步 def 走线程池，不堵事件循环。"""
    config = _load_config()
    if payload.enabled:
        pin = remote_access.ensure_pin()
        frontend_port = int(os.environ.get("FRONTEND_PORT", config.get("frontend_port") or DEFAULT_FRONTEND_PORT))
        res = lan_listener.start(
            request.app,
            int(config.get("lan_port") or remote_access.DEFAULT_LAN_PORT),
            frontend_port,
        )
        if not res.get("success"):
            return {"success": False, "msg": res.get("msg", "局域网远程开启失败"),
                    "data": {"lan_remote_enabled": False, "lan_listening": False}}
        remote_access.update_config(lan_remote_enabled=True, lan_port=res["port"])
        return {"success": True, "msg": "局域网远程已开启，扫码即可连接",
                "data": {"lan_remote_enabled": True, "lan_listening": True,
                         "lan_port": res["port"], "pin": pin}}
    lan_listener.stop()
    remote_access.update_config(lan_remote_enabled=False)
    remote_access.rotate_pin()
    return {"success": True, "msg": "局域网远程已关闭，旧二维码已失效",
            "data": {"lan_remote_enabled": False, "lan_listening": False, "pin_rotated": True}}


class SavePublicUrlRequest(BaseModel):
    public_url: Optional[str] = None
    publicUrl: Optional[str] = None

    def get_url(self) -> str:
        return (self.public_url or self.publicUrl or "").strip()


@router.post("/public-url", dependencies=[Depends(require_destructive_auth)])
async def save_public_url(payload: SavePublicUrlRequest):
    """保存/清除用户自建公网域名。空值=清除；临时隧道域名拒绝保存为固定域名；
    隧道启停只动 tunnel_url，永不覆盖这里。"""
    url = payload.get_url()
    if url and not (url.startswith("http://") or url.startswith("https://")):
        url = "https://" + url
    if url and "trycloudflare.com" in url:
        return {"success": False,
                "data": {"custom_public_url": _load_config().get("custom_public_url", "")},
                "msg": "这个地址是临时分配的，隧道关闭后即失效，不能保存为固定公网域名"}
    previous = _load_config().get("custom_public_url", "")
    remote_access.update_config(custom_public_url=url, public_url=url)
    if previous and not url:
        # 清除自建域名 = 关掉这一路远程，轮换 PIN 使旧二维码失效
        remote_access.rotate_pin()
    return {
        "success": True,
        "data": {"custom_public_url": url, "public_url": url, "publicUrl": url},
        "msg": "公网访问地址已清除" if not url else "公网访问地址已更新",
    }


class TestUrlRequest(BaseModel):
    url: Optional[str] = None
    target_url: Optional[str] = None

    def get_url(self) -> str:
        return (self.url or self.target_url or "").strip()


@router.post("/test-url", dependencies=[Depends(require_destructive_auth)])
async def test_url_connectivity(payload: TestUrlRequest):
    """测试指定 URL 的网络连通性（含 SSRF 协议与敏感目标校验）"""
    from urllib.parse import urlparse
    target = payload.get_url()
    if not target:
        raise HTTPException(status_code=400, detail="URL 不能为空")

    if not (target.startswith("http://") or target.startswith("https://")):
        target = "https://" + target if "trycloudflare" in target else "http://" + target

    parsed = urlparse(target)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="仅支持 HTTP/HTTPS 地址")
    host_lower = parsed.hostname.lower()
    if host_lower in ("169.254.169.254", "metadata.google.internal") or host_lower.startswith("169.254."):
        raise HTTPException(status_code=403, detail="禁止访问受保护的链路本地地址")

    start_t = datetime.now()
    try:
        # trust_env=False 避免系统代理对本地域名的劫持或干扰
        async with httpx.AsyncClient(timeout=6.0, verify=False, trust_env=False) as client:
            resp = await client.get(target)
            elapsed_ms = int((datetime.now() - start_t).total_seconds() * 1000)
            return {
                "success": True,
                "reachable": True,
                "status_code": resp.status_code,
                "latency_ms": elapsed_ms,
                "msg": f"连接成功 (HTTP {resp.status_code}, 耗时 {elapsed_ms}ms)"
            }
    except httpx.ConnectTimeout:
        elapsed_ms = int((datetime.now() - start_t).total_seconds() * 1000)
        return {
            "success": True,
            "reachable": False,
            "latency_ms": elapsed_ms,
            "msg": f"连接超时 (耗时 {elapsed_ms}ms)，请检查目标主机或服务是否开启"
        }
    except httpx.ConnectError:
        elapsed_ms = int((datetime.now() - start_t).total_seconds() * 1000)
        return {
            "success": True,
            "reachable": False,
            "latency_ms": elapsed_ms,
            "msg": "无法建立连接 (域名无法解析或服务器拒绝连接)"
        }
    except Exception as e:
        elapsed_ms = int((datetime.now() - start_t).total_seconds() * 1000)
        err_msg = str(e).strip() or type(e).__name__
        return {
            "success": True,
            "reachable": False,
            "latency_ms": elapsed_ms,
            "msg": f"无法连通: {err_msg}"
        }




class SavePreferredIpRequest(BaseModel):
    ip: str = Field(..., description="用户偏好的局域网 IP")


@router.post("/preferred-ip", dependencies=[Depends(require_destructive_auth)])
async def save_preferred_ip(payload: SavePreferredIpRequest):
    """保存用户偏好的局域网 IP，免除每次手动点选"""
    config = _load_config()
    config["preferred_ip"] = payload.ip.strip()
    _save_config(config)
    return {"success": True, "data": {"preferred_ip": config["preferred_ip"]}, "msg": "局域网 IP 偏好已记忆"}


class ToggleAutoTunnelRequest(BaseModel):
    auto_start: bool = Field(..., description="是否随服务自动启动公网隧道")


@router.post("/tunnel/auto-start", dependencies=[Depends(require_destructive_auth)])
async def set_tunnel_auto_start(payload: ToggleAutoTunnelRequest):
    """设置是否随服务自动开启公网隧道"""
    config = _load_config()
    config["auto_start_tunnel"] = payload.auto_start
    _save_config(config)
    return {"success": True, "data": {"auto_start_tunnel": payload.auto_start}, "msg": "公网隧道自启设置已更新"}

# ============================================================
# Cloudflare Tunnel 快速公网隧道 REST 控制接口
# ============================================================

@router.get("/tunnel/status")
async def get_tunnel_status(request: Request):
    """隧道状态；PIN 仅直连回环可见，远程只回 pin_set。"""
    return {"success": True, "data": tunnel_manager.get_status(include_pin=not _is_remote(request.scope))}


class StartTunnelRequest(BaseModel):
    frontend_port: Optional[int] = None
    frontendPort: Optional[int] = None

    def get_frontend_port(self) -> Optional[int]:
        # 不传就是 None：让 _resolve_tunnel_target 按「有没有生产托管」自己决定，
        # 硬编码 5200 会把隧道钉死在 Vite 开发服务器上（T-445 的根因）。
        return self.frontend_port or self.frontendPort or None


@router.post("/tunnel/start", dependencies=[Depends(require_destructive_auth)])
async def start_tunnel(payload: StartTunnelRequest = Body(default_factory=StartTunnelRequest)):
    """一键开启 Cloudflare 快速隧道 (手机直连 4G/5G)"""
    res = tunnel_manager.start_tunnel(frontend_port=payload.get_frontend_port())
    return res


@router.post("/tunnel/stop", dependencies=[Depends(require_destructive_auth)])
async def stop_tunnel():
    """停止 Cloudflare 公网隧道"""
    res = tunnel_manager.stop_tunnel()
    return res


class UpdatePinRequest(BaseModel):
    pin: Optional[str] = Field(None, description="自定义安全 PIN 码")


@router.post("/tunnel/pin", dependencies=[Depends(require_destructive_auth)])
async def update_pin(payload: UpdatePinRequest = Body(...)):
    """更新或重置公网访问安全 PIN 码"""
    new_pin = tunnel_manager.update_pin(payload.pin)
    return {
        "success": True,
        "data": {
            "pin": new_pin
        },
        "msg": "安全 PIN 已更新"
    }


class UpdateMobileSyncFeaturesRequest(BaseModel):
    sync_enabled: Optional[bool] = None
    screen_mirror_enabled: Optional[bool] = None
    allow_remote_control: Optional[bool] = None
    syncEnabled: Optional[bool] = None
    screenMirrorEnabled: Optional[bool] = None
    allowRemoteControl: Optional[bool] = None


@router.post("/features", dependencies=[Depends(require_destructive_auth)])
async def update_mobile_sync_features(payload: UpdateMobileSyncFeaturesRequest):
    """更新并持久化手机同步/同屏/远控三大开关"""
    config = _load_config()
    if payload.sync_enabled is not None:
        config["sync_enabled"] = payload.sync_enabled
    elif payload.syncEnabled is not None:
        config["sync_enabled"] = payload.syncEnabled

    if payload.screen_mirror_enabled is not None:
        config["screen_mirror_enabled"] = payload.screen_mirror_enabled
    elif payload.screenMirrorEnabled is not None:
        config["screen_mirror_enabled"] = payload.screenMirrorEnabled

    if payload.allow_remote_control is not None:
        config["allow_remote_control"] = payload.allow_remote_control
    elif payload.allowRemoteControl is not None:
        config["allow_remote_control"] = payload.allowRemoteControl


    _save_config(config)
    saved = _load_config()
    return {
        "success": True,
        "data": {
            "sync_enabled": bool(saved.get("sync_enabled", False)),
            "screen_mirror_enabled": bool(saved.get("screen_mirror_enabled", False)),
            "allow_remote_control": bool(saved.get("allow_remote_control", False)),
        },
        "msg": "同步设置已保存",
    }


# ============================================================
# WebSocket 实时同屏信令端点
# ============================================================

@router.websocket("/sync/ws")
async def websocket_mobile_sync(websocket: WebSocket):
    """
    实时同屏 WebSocket 端点：
    - 协议握手、设备注册与安全 PIN 门禁
    - 路由随动、正文与编辑器同屏同步（受 sync_enabled 控制）
    - 移动端遥控指令下发与处理（受 allow_remote_control 控制）
    - 实时画面流中继（受 screen_mirror_enabled 控制）
    """
    query_params = websocket.query_params
    device_id = query_params.get("device_id", f"dev_{int(datetime.now().timestamp()*1000)}")
    device_type = query_params.get("device_type", "pc")
    if device_type not in ("pc", "mobile"):
        device_type = "pc"
    if _is_remote(websocket.scope):
        device_type = "mobile"  # 远程来源强制移动端，自报 pc 也不能推帧/收遥控
    device_name = query_params.get("device_name", "移动设备")
    room_id = query_params.get("room_id", "default_room")
    pin = query_params.get("pin") or query_params.get("token") or ""

    if not pin:
        # 扫码落地时种的 cookie 也可作凭据（页面内 WS 自动携带）
        for part in (websocket.headers.get("cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "libai_pin" and value.strip():
                pin = value.strip()
                break
    if _is_remote(websocket.scope):
        ok = False
        if remote_access.remote_access_enabled():
            ok, _locked = remote_access.verify_pin(pin, _client_key(websocket.scope))
        if not ok:
            logger.warning("[MobileSync] 移动设备 PIN 校验失败: id=%s", device_id)
            await websocket.close(code=4003, reason="PIN 码校验失败")
            return

    conn = await sync_hub.connect(websocket, device_id, device_type, device_name, room_id)

    try:
        while True:
            raw_msg = await websocket.receive_text()
            try:
                data = json.loads(raw_msg)
            except Exception as e:
                logger.debug(f"[MobileSync] 解析客户端消息失败: {e}")
                continue

            msg_type = data.get("type")
            curr_cfg = _load_config()

            # 1. 状态同步 (从电脑广播到手机，或反之)
            if msg_type == "SYNC_STATE":
                if not curr_cfg.get("sync_enabled", False):
                    continue
                payload = data.get("payload", {})
                sync_hub.last_room_states[room_id] = payload
                if device_type != "pc":
                    continue
                await sync_hub.broadcast_to_room(room_id, {
                    "type": "SYNC_STATE",
                    "payload": payload,
                    "sender_id": device_id,
                }, exclude_device_id=device_id, only_device_types={"mobile"})

            # 2. 遥控动作 (如手机翻页、保存、插入笔记)
            elif msg_type == "REMOTE_ACTION":
                action = data.get("action")
                if not curr_cfg.get("allow_remote_control", False):
                    await websocket.send_json({
                        "type": "REMOTE_ACTION_RESULT",
                        "action": action, "ok": False,
                        "message": "桌面端已关闭远程控制权限",
                    })
                    continue
                payload = data.get("payload")
                delivered = await sync_hub.broadcast_to_room(room_id, {
                    "type": "REMOTE_ACTION",
                    "action": action,
                    "payload": payload,
                    "sender_id": device_id,
                }, exclude_device_id=device_id)
                if delivered == 0:
                    await websocket.send_json({
                        "type": "REMOTE_ACTION_RESULT",
                        "action": action, "ok": False,
                        "message": "电脑端未连接，指令没有送达",
                    })

            # 2b. 电脑端执行回执 → 转发回手机（成功只认这条，不认发送本身）
            elif msg_type == "REMOTE_ACTION_RESULT":
                await sync_hub.broadcast_to_room(room_id, {
                    "type": "REMOTE_ACTION_RESULT",
                    "action": data.get("action"),
                    "ok": bool(data.get("ok")),
                    "message": str(data.get("message") or ""),
                    "sender_id": device_id,
                }, exclude_device_id=device_id)

            # 3. 屏幕实时流帧 (PC 捕获的实时画布帧或屏幕截图)
            elif msg_type == "SCREEN_FRAME":
                if not curr_cfg.get("screen_mirror_enabled", False):
                    continue
                # 只有 PC 端能推帧；帧必须是图片 data URL 且体积有上限，
                # 坏帧/超大帧直接丢弃，不让远程端闪纯色空白页。
                if device_type != "pc":
                    continue
                frame_data = data.get("frame")
                if not isinstance(frame_data, str) or not _valid_screen_frame(frame_data):
                    continue
                await sync_hub.broadcast_to_room(room_id, {
                    "type": "SCREEN_FRAME",
                    "frame": frame_data,
                    "sender_id": device_id,
                }, exclude_device_id=device_id, only_device_types={"mobile"})

            # 4. 心跳保活与测速
            elif msg_type == "PING":
                client_ts = data.get("ts", 0)
                await websocket.send_json({
                    "type": "PONG",
                    "ts": client_ts,
                    "server_ts": int(datetime.now().timestamp() * 1000)
                })

    except WebSocketDisconnect:
        await sync_hub.disconnect(device_id, websocket)
    except Exception as e:
        logger.warning(f"[MobileSync] WebSocket 连接异常: {e}")
        await sync_hub.disconnect(device_id, websocket)


# ========== 随身灵感闪记与局域网 P2P 双向漫游（不足 4 闭环） ==========

class MobileMemoSyncRequest(BaseModel):
    memos: List[Dict[str, Any]] = Field(default_factory=list, description="手机端离线暂存的灵感列表")


class MobileMemoMergeRequest(BaseModel):
    memo_id: str = Field(..., description="闪记灵感ID")
    novel_id: str = Field(..., description="目标小说工程ID")
    chapter_id: Optional[str] = Field(None, description="可选绑定的章节ID")


@router.get("/memo/list")
async def list_mobile_memos(novel_id: Optional[str] = None, limit: int = 50):
    """查询局域网同步过来的随身灵感闪记"""
    try:
        from app.services.mobile_memo_service import MobileMemoService
        items = MobileMemoService.list_memos(novel_id=novel_id, limit=limit)
        return {"code": 0, "message": "success", "data": items}
    except Exception as e:
        logger.error(f"[MobileSync] 获取灵感闪记列表失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": []}


@router.post("/memo/sync")
async def sync_mobile_memos(req: MobileMemoSyncRequest):
    """手机端通过局域网端对端（P2P）批量同步闪记灵感到电脑"""
    try:
        from app.services.mobile_memo_service import MobileMemoService
        res = MobileMemoService.batch_sync_from_mobile(req.memos)
        return {"code": 0, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[MobileSync] 批量同步闪记失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/memo/merge")
async def merge_mobile_memo_to_novel(req: MobileMemoMergeRequest):
    """将移动端闪记灵感一键并入小说创作灵感知识库"""
    try:
        from app.services.mobile_memo_service import MobileMemoService
        res = await MobileMemoService.merge_to_novel_inspiration(
            memo_id=req.memo_id,
            target_novel_id=req.novel_id,
            chapter_id=req.chapter_id,
        )
        if not res.get("success"):
            return {"code": 400, "message": res.get("message") or "并入失败", "data": res}
        return {"code": 0, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[MobileSync] 并入小说灵感库失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


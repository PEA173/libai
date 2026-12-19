"""
Ollama 边车管理器（Sidecar Pattern）
- 打包环境智能路径解析（PyInstaller _MEIPASS 适配）
- 孤儿进程 PID 双重校验清理
- 端口占用精准探测与故障诊断
- 跨平台静默启动（Windows CREATE_NO_WINDOW / POSIX chmod）
"""

import os
import re
import sys
import json
import asyncio
import logging
import shutil
import socket
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import List, Dict, Optional, Tuple

from app.core import locality

logger = logging.getLogger(__name__)


# ==================== 跨平台辅助函数 ====================

def get_platform_ext() -> str:
    """获取当前平台可执行文件后缀"""
    return ".exe" if sys.platform == "win32" else ""


# ==================== 引擎二进制来源（内置优先 / 系统兜底） ====================
# 四态：embedded = 随软件走的 bin/**（旧包）；downloaded = 可选引擎一键下载到
# <data>/engines/ollama/ 的那份（2026-12-19 起安装包不再内置 ollama.exe）；
# system = 用户机器上自己装的 Ollama；missing = 都没有。
# 状态里必须能说清"这次用的是哪一份"，否则"内置引擎"这句话无法被证伪（T-185）。
BINARY_SOURCE_EMBEDDED = "embedded"
BINARY_SOURCE_DOWNLOADED = "downloaded"
BINARY_SOURCE_SYSTEM = "system"
BINARY_SOURCE_MISSING = "missing"

# 与 embedded 同待遇的来源（软件自有那份：可 chmod、可挂 GPU 运行库目录）
OWN_BINARY_SOURCES = (BINARY_SOURCE_EMBEDDED, BINARY_SOURCE_DOWNLOADED)


def downloaded_ollama_binary(data_dir: str = "") -> str:
    """可选引擎下载落点：<data>/engines/ollama/ollama.exe（与 optional_engines 同口径）。"""
    ext = get_platform_ext()
    engines_dir = os.environ.get("LIBAI_ENGINES_DIR", "").strip()
    if engines_dir:
        return os.path.join(engines_dir, "ollama", f"ollama{ext}")
    base = data_dir or os.environ.get("LIZUI_DATA_DIR", "").strip()
    if not base:
        base = str(Path(__file__).resolve().parent.parent.parent / "data")
    return os.path.join(base, "engines", "ollama", f"ollama{ext}")


def system_ollama_candidates() -> List[str]:
    """系统安装的 ollama 可执行文件候选（按优先级）：LOCALAPPDATA → ProgramFiles → PATH。"""
    ext = get_platform_ext()
    name = f"ollama{ext}"
    candidates: List[str] = []
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        candidates.append(os.path.join(local_app_data, "Programs", "Ollama", name))
    program_files = os.environ.get("ProgramFiles", "")
    if program_files:
        candidates.append(os.path.join(program_files, "Ollama", name))
    found = shutil.which(name)
    if found:
        candidates.append(found)
    return candidates


def _ollama_binary_has_gpu_libs(binary_path: str) -> bool:
    """检查给定 ollama 可执行文件同级 lib/ollama 目录下是否具备 CUDA/Vulkan GPU 加速库。"""
    if not binary_path or not os.path.isfile(binary_path):
        return False
    try:
        info = probe_engine_libraries("ollama", binary_path)
        libs = info.get("libraries") or {}
        return bool(libs.get(ACCEL_LIB_CUDA) or libs.get(ACCEL_LIB_VULKAN))
    except Exception:
        return False


def resolve_engine_binary(
    binary_path: str,
    candidates: Optional[List[str]] = None,
    downloaded_path: Optional[str] = None,
) -> Tuple[str, str]:
    """
    解析引擎可执行文件，返回 (路径, 来源)。

    优先策略：
    1. 内置存在且具备 GPU 加速库 → 直接用内置（embedded）；
    2. 内置存在但缺少 GPU 加速库（精简 CPU 版）→ 若本机已安装带 GPU 运行库的系统 Ollama，
       自动升级使用系统版（system），避免 60 tok/s 的显卡被拖成 1~3 tok/s 纯 CPU；
    3. 否则内置存在则用内置，内置缺失再回退任意可用系统版，两份都没有返回 missing。
    candidates 可注入，供测试完全离线地枚举"系统那份"。
    """
    embedded = binary_path or ""
    system_list = system_ollama_candidates() if candidates is None else candidates
    downloaded = downloaded_ollama_binary() if downloaded_path is None else downloaded_path

    # 可选引擎下载的那份与内置同级：内置缺失时优先用它（用户明确装的），
    # 但同样遵守 GPU 库优先规则（带 GPU 库的系统版可升级替代纯 CPU 自有版）。
    own_path, own_source = (embedded, BINARY_SOURCE_EMBEDDED)
    if not (embedded and os.path.isfile(embedded)) and downloaded and os.path.isfile(downloaded):
        own_path, own_source = downloaded, BINARY_SOURCE_DOWNLOADED

    if own_path and os.path.isfile(own_path):
        embedded = own_path
        if _ollama_binary_has_gpu_libs(embedded):
            return embedded, own_source
        for candidate in system_list:
            if candidate and os.path.isfile(candidate) and _ollama_binary_has_gpu_libs(candidate):
                logger.info(
                    "[Ollama] 内置二进制缺少 GPU 加速库，自动切换至带 GPU 运行库的系统 Ollama: %s",
                    candidate,
                )
                return candidate, BINARY_SOURCE_SYSTEM
        return embedded, own_source

    for candidate in system_list:
        if candidate and os.path.isfile(candidate):
            return candidate, BINARY_SOURCE_SYSTEM
    return embedded, BINARY_SOURCE_MISSING


def _apply_engine_perf_env(env: Dict[str, str]) -> None:
    """
    注入 Ollama 推理引擎的性能开关（就地修改 env）。

    对齐高性能推理框架的两项基础能力：
    1. KV cache 量化（OLLAMA_KV_CACHE_TYPE=q8_0）
       —— 显存不变的前提下 KV cache 占用约减半，6GB 级显卡可直接换来
          约两倍的可用上下文，等价于推理框架里的 KV cache 显存优化。
    2. 融合 attention kernel（OLLAMA_FLASH_ATTENTION=1）
       —— 仅 compute capability >= 7.0 有效；Pascal/SM6.x（如 GTX 1060）
          开启不但无收益还可能拖慢，故按硬件能力门控，探测失败一律不开。

    尊重用户系统环境变量：已显式配置的项一律不覆盖。
    """
    env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")

    if "OLLAMA_FLASH_ATTENTION" in env:
        return
    try:
        from app.core.vram_detector import supports_flash_attention
        if supports_flash_attention():
            env["OLLAMA_FLASH_ATTENTION"] = "1"
            logger.info("[Ollama] 引擎开关: Flash Attention 开启 (compute capability >= 7.0)")
        else:
            logger.info("[Ollama] 引擎开关: Flash Attention 跳过 (GPU 架构低于 SM7.0)")
    except Exception as e:
        logger.warning(f"[Ollama] 引擎开关: Flash Attention 能力探测失败，按关闭处理: {e}")


def resolve_paths():
    """
    智能路径解析（核心打包适配）：
    1. 生产环境（打包后）：数据持久化在 sys.executable 同级目录，二进制优先外部回退 _MEIPASS。
    2. 开发环境：使用源码目录下的相对路径。
    """
    ext = get_platform_ext()

    if getattr(sys, 'frozen', False):
        # PyInstaller 打包状态
        exe_dir = os.path.dirname(sys.executable)

        # 二进制文件：优先从可执行文件同级查找（避免 GPU 库反复解压到临时目录）
        binary_path = os.path.join(exe_dir, "bin", f"ollama{ext}")
        if not os.path.exists(binary_path):
            meipass_dir = getattr(sys, '_MEIPASS', '')
            binary_path = os.path.join(meipass_dir, "bin", f"ollama{ext}")

        # 数据目录优先使用桌面端注入的安装目录 data/，绝不放进 _MEIPASS
        data_dir = os.environ.get("LIZUI_DATA_DIR") or os.path.join(exe_dir, "data")
    else:
        # 源码开发状态
        base_dir = Path(__file__).resolve().parent.parent.parent
        binary_path = str(base_dir / "bin" / f"ollama{ext}")
        data_dir = os.environ.get("LIZUI_DATA_DIR") or str(base_dir / "data")

    # 默认模型落点在软件目录内（优先 LIZUI_MODELS_DIR = <安装目录>/models，否则 <data_dir>/models）；
    # 若用户通过界面显式指定了自定义目录（存于 <data_dir>/models_dir.json），则优先使用用户目录。
    default_models_dir = os.environ.get("LIZUI_MODELS_DIR") or os.path.join(data_dir, "models")
    custom_models_dir = _read_custom_models_dir(data_dir)
    models_dir = custom_models_dir or default_models_dir
    try:
        os.makedirs(models_dir, exist_ok=True)
        os.makedirs(data_dir, exist_ok=True)
    except OSError as exc:
        logger.debug("[Ollama] 创建本地模型/数据目录失败: %s", exc)

    pid_file_path = os.path.join(data_dir, "ollama.pid")

    return binary_path, models_dir, pid_file_path


def _custom_models_dir_file(data_dir: str) -> str:
    return os.path.join(data_dir, "models_dir.json")


def _read_custom_models_dir(data_dir: str) -> Optional[str]:
    cfg_path = _custom_models_dir_file(data_dir)
    if not os.path.isfile(cfg_path):
        return None
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        val = str((payload or {}).get("models_dir") or "").strip()
        return val if val and os.path.isabs(val) else None
    except Exception as exc:
        logger.debug("[Ollama] 读取自定义模型目录配置跳过: %s", exc)
        return None


def legacy_ollama_models_dir() -> str:
    """系统 Ollama 的模型目录（默认 ~/.ollama/models）。

    只作为**搬迁来源**出现在迁移工具里；引擎运行期一律不读这里。
    """
    return os.path.join(os.path.expanduser("~"), ".ollama", "models")


def is_inside(path: str, root: str) -> bool:
    """path 是否落在 root 之内（符号链接先解析成真实路径再比）。"""
    if not path or not root:
        return False
    try:
        real_path = os.path.normcase(os.path.realpath(path))
        real_root = os.path.normcase(os.path.realpath(root))
    except OSError:
        return False
    return real_path == real_root or real_path.startswith(real_root + os.sep)


def is_port_open(host: str, port: int) -> bool:
    """Socket 探测端口是否已被物理监听（区分 Ollama 与非 AI 进程占用）"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect((host, port))
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def is_pid_running_as_ollama(pid: int) -> bool:
    """双重校验：PID 存在性 + 进程名包含 'ollama'（防止误杀无关进程）"""
    try:
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            output = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                creationflags=creationflags,
            ).decode(errors="ignore")
            return "ollama" in output.lower()
        else:
            # POSIX: 信号 0 检测存活
            try:
                os.kill(pid, 0)
            except OSError:
                return False

            # macOS / BSD: ps 命令
            try:
                output = subprocess.check_output(
                    ["ps", "-p", str(pid), "-o", "comm="],
                    stderr=subprocess.DEVNULL,
                ).decode(errors="ignore").strip()
                if "ollama" in os.path.basename(output).lower():
                    return True
            except Exception as exc:
                logger.debug("[OllamaManager] Suppressed: %s", exc)

            # Linux: /proc 文件系统
            comm_path = f"/proc/{pid}/comm"
            if os.path.exists(comm_path):
                with open(comm_path, "r") as f:
                    return "ollama" in f.read().strip().lower()

    except Exception as exc:
        logger.debug("[OllamaManager] Suppressed: %s", exc)
    return False


def safe_kill_process(pid: int) -> bool:
    """跨平台安全终止进程（Windows taskkill / POSIX kill -9）"""
    try:
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["taskkill", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        else:
            os.kill(pid, signal.SIGKILL)
        return True
    except Exception:
        return False


# ==================== Windows 子进程包装器 ====================

class _PopenWrapper:
    """将 subprocess.Popen 包装为兼容 asyncio.Process 的接口（支持 Windows creationflags）"""

    def __init__(self, proc: subprocess.Popen):
        self._proc = proc

    @property
    def pid(self) -> int:
        return self._proc.pid

    @property
    def returncode(self):
        return self._proc.poll()

    def terminate(self):
        self._proc.terminate()

    def kill(self):
        self._proc.kill()

    async def wait(self):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._proc.wait)


# ==================== 核心管理器 ====================

class EmbeddedOllamaManager:
    """
    内置 Ollama 边车管理器
    - 优先启动内置 bin/ollama.exe（沙盒化）
    - PID 双重校验清理孤儿进程
    - 端口强占诊断
    - 跨平台静默启动
    - 启动状态缓存 + 模型列表缓存（避免每次请求重复探测）
    """

    # 缓存 TTL（秒）
    _STATUS_CACHE_TTL = 5.0    # 运行状态缓存 5 秒
    _MODELS_CACHE_TTL = 30.0   # 模型列表缓存 30 秒

    def __init__(self):
        self.process = None
        # PHASE 5-F：host/port/base_url 来自统一 Runtime 配置（model_config.json runtimeConfig）
        try:
            from app.core.llm_helper import get_runtime_config
            _rc = get_runtime_config("ollama")
            self.host = _rc.get("host", "127.0.0.1")
            self.port = int(_rc.get("port", 11434))
        except Exception:
            self.host = "127.0.0.1"
            self.port = 11434
        self.base_url = f"http://{self.host}:{self.port}"
        self.binary_path, self.models_dir, self.pid_file_path = resolve_paths()
        # data_dir 必须始终锚定到软件数据目录（即使 models_dir 被用户改到其他盘符）
        self.data_dir = os.path.dirname(self.pid_file_path)
        self.default_models_dir = os.environ.get("LIZUI_MODELS_DIR") or os.path.join(self.data_dir, "models")
        self.app_dir = os.path.dirname(self.data_dir)
        # binary_path = 最终真正会被拉起的那一份；embedded_binary_path = 随软件走的那份"本该在哪"。
        # 两者不同就说明回退到了系统安装的 Ollama —— 状态页必须把这件事说出来。
        self.embedded_binary_path = self.binary_path
        self.binary_path, self.binary_source = resolve_engine_binary(
            self.binary_path, downloaded_path=downloaded_ollama_binary(self.data_dir)
        )
        self._start_lock = None  # 延迟创建，避免 __init__ 中无 event loop
        self._is_starting = False
        self._started_at: float = 0
        # 状态缓存
        self._status_cache: Optional[bool] = None
        self._status_cache_time: float = 0
        self._models_cache: Optional[List[str]] = None
        self._models_cache_time: float = 0
        self._has_checked_system_conflict: bool = False

    @property
    def models_dir_in_app_dir(self) -> bool:
        """模型落点是否真在软件目录内（界面据此如实展示，不猜）。"""
        return is_inside(self.models_dir, self.app_dir)

    @property
    def is_custom_models_dir(self) -> bool:
        return os.path.normcase(os.path.abspath(self.models_dir)) != os.path.normcase(os.path.abspath(self.default_models_dir))

    def set_models_dir(self, new_dir: str) -> str:
        """持久化切换本地模型存储目录（支持指向用户电脑上已有 GGUF 模型的文件夹）。"""
        raw = str(new_dir or "").strip().strip('"').strip("'")
        if not raw or not os.path.isabs(raw):
            raise ValueError("请提供有效的绝对文件夹路径")
        normalized = os.path.normpath(raw)
        os.makedirs(normalized, exist_ok=True)
        os.makedirs(self.data_dir, exist_ok=True)
        cfg_path = _custom_models_dir_file(self.data_dir)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"models_dir": normalized}, f, ensure_ascii=False, indent=2)
        self.models_dir = normalized
        logger.info("[Ollama] 本地模型存储目录已切换为: %s", normalized)
        return normalized

    def reset_models_dir(self) -> str:
        """恢复默认本地模型存储目录。"""
        cfg_path = _custom_models_dir_file(self.data_dir)
        try:
            if os.path.isfile(cfg_path):
                os.remove(cfg_path)
        except OSError as exc:
            logger.debug("[Ollama] 清理自定义模型目录配置跳过: %s", exc)
        os.makedirs(self.default_models_dir, exist_ok=True)
        self.models_dir = self.default_models_dir
        logger.info("[Ollama] 本地模型存储目录已恢复默认: %s", self.models_dir)
        return self.models_dir

    def refresh_binary(self) -> Tuple[str, str]:
        """重新解析引擎二进制（可选引擎下载完成后热可用，无需重启梨白）。"""
        self.binary_path, self.binary_source = resolve_engine_binary(
            self.embedded_binary_path,
            downloaded_path=downloaded_ollama_binary(self.data_dir),
        )
        return self.binary_path, self.binary_source

    @property
    def start_lock(self):
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        return self._start_lock

    async def _kill_system_ollama_if_needed(self) -> bool:
        """
        检测并停止系统安装的 Ollama（非本项目内嵌实例）。
        返回 True 表示已停止系统 Ollama，False 表示无需操作。
        """
        try:
            import subprocess
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            # 用 tasklist 获取 ollama.exe 进程的 PID
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq ollama.exe", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5, creationflags=creationflags,
            )
            if result.returncode != 0:
                return False

            my_binary = os.path.normpath(self.binary_path).lower()
            # 检查是否有非内嵌的 ollama 进程
            # 系统安装路径特征
            system_ollama_path = os.path.normpath(
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama")
            ).lower()
            killed = False
            for line in result.stdout.strip().split("\n"):
                line = line.strip()
                if not line or "ollama.exe" not in line.lower():
                    continue
                # CSV 格式: "ollama.exe","PID","Session","Session#","Mem Usage"
                parts = line.replace('"', '').split(",")
                if len(parts) < 2:
                    continue
                try:
                    pid = int(parts[1])
                except ValueError:
                    continue
                # 用 wmic 获取可执行路径（精确判断）
                try:
                    path_result = subprocess.run(
                        ["powershell", "-NoProfile", "-Command",
                         f"(Get-Process -Id {pid}).Path"],
                        capture_output=True, text=True, timeout=3, creationflags=creationflags,
                    )
                    exe_path = path_result.stdout.strip().lower()
                except Exception:
                    exe_path = ""
                # 跳过自身内嵌实例
                if exe_path and my_binary in exe_path:
                    continue
                # 仅杀掉系统安装路径下的 Ollama
                if system_ollama_path in exe_path or (not exe_path and is_pid_running_as_ollama(pid)):
                    logger.info(f"[Ollama] 检测到系统 Ollama 进程 (PID={pid})，正在停止...")
                    safe_kill_process(pid)
                    killed = True
            return killed
        except Exception as e:
            logger.debug(f"[Ollama] 检测系统 Ollama 异常: {e}")
            return False

    async def is_ollama_responding(self, use_cache: bool = True) -> bool:
        """检查 Ollama 服务接口是否正常响应（带缓存，5 秒 TTL）"""
        now = time.monotonic()
        if use_cache and self._status_cache is not None:
            if (now - self._status_cache_time) < self._STATUS_CACHE_TTL:
                return self._status_cache

        try:
            import httpx
            async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                result = resp.status_code == 200
        except Exception:
            result = False

        self._status_cache = result
        self._status_cache_time = now
        return result

    def _cleanup_old_pid_file(self):
        """读取历史 PID 文件，校验并清理孤儿 Ollama 进程"""
        if not os.path.exists(self.pid_file_path):
            return

        try:
            with open(self.pid_file_path, "r") as f:
                old_pid = int(f.read().strip())

            if is_pid_running_as_ollama(old_pid):
                # 防误杀：若为本实例刚刚启动的合法边车（30秒内），绝不自杀
                if self.process and getattr(self.process, 'pid', None) == old_pid and (time.monotonic() - self._started_at < 30.0):
                    logger.info(f"[Ollama] PID {old_pid} 正在暖机启动中，保护进程避免误杀")
                    return
                logger.info(f"检测到历史残留孤儿进程 (PID: {old_pid})，正在安全清理...")
                safe_kill_process(old_pid)

            os.remove(self.pid_file_path)
        except ValueError:
            try:
                os.remove(self.pid_file_path)
            except OSError as exc:
                logger.debug("[OllamaManager] Suppressed: %s", exc)
        except Exception as e:
            logger.warning(f"孤儿进程清理异常: {e}")

    def _write_pid_file(self, pid: int):
        """将当前 PID 写入文件供下次启动时校验"""
        try:
            os.makedirs(os.path.dirname(self.pid_file_path), exist_ok=True)
            with open(self.pid_file_path, "w") as f:
                f.write(str(pid))
        except Exception as e:
            logger.warning(f"写入 PID 文件失败: {e}")

    async def start_service(self) -> bool:
        """
        启动内置 Ollama 边车（含并发锁 + 端口探测 + 孤儿清理）
        秒级返回，不阻塞 FastAPI 启动。实际就绪等待由 API 层温控完成。
        带状态缓存：已确认运行中的服务 5 秒内不重复探测。
        """
        # 快速路径：已确认运行中，直接返回（不再杀掉系统 Ollama）
        if await self.is_ollama_responding(use_cache=True):
            self._has_checked_system_conflict = True
            return True

        if self._is_starting:
            async with self.start_lock:
                return True

        async with self.start_lock:
            self._is_starting = True
            try:
                # 1. 端口物理占用探测
                if is_port_open(self.host, self.port):
                    if await self.is_ollama_responding(use_cache=False):
                        # 直接复用现有 Ollama 实例（无论系统还是内嵌），不杀掉系统 Ollama
                        # 杀掉系统 Ollama 会导致正在加载的模型被卸载，影响对话
                        logger.info("[Ollama] 服务已在运行，复用现有实例")
                        self._status_cache = True
                        self._status_cache_time = time.monotonic()
                        return True
                    else:
                        self._cleanup_old_pid_file()
                        if is_port_open(self.host, self.port):
                            logger.error(
                                f"[Ollama] 端口 {self.port} 被非 Ollama 进程占用，"
                                f"请检查并关闭冲突程序"
                            )
                            return False

                # 2. 清理上次崩溃残留的孤儿进程
                self._cleanup_old_pid_file()

                # 3. 校验二进制是否存在（缺失时先刷新解析：可选引擎刚下载完即可热启动）
                if not os.path.isfile(self.binary_path):
                    self.refresh_binary()
                if not os.path.isfile(self.binary_path):
                    logger.warning(
                        f"[Ollama] 没有可用的引擎可执行文件（内置 {self.embedded_binary_path} 缺失，"
                        f"可选引擎未下载，系统也未安装 ollama）：不启动，"
                        f"可在设置 → 本地推理引擎 → 可选引擎一键下载"
                    )
                    return False

                # 4. POSIX 平台赋予执行权限（只碰软件自带那份，不改用户装在自己目录里的文件）
                if sys.platform != "win32" and self.binary_source in OWN_BINARY_SOURCES:
                    try:
                        os.chmod(self.binary_path, 0o755)
                    except Exception as e:
                        logger.warning(f"[Ollama] 赋予执行权限失败: {e}")

                # 5. 沙盒化环境变量
                os.makedirs(self.models_dir, exist_ok=True)
                env = os.environ.copy()
                env["OLLAMA_HOST"] = f"{self.host}:{self.port}"
                env["OLLAMA_MODELS"] = self.models_dir
                env["OLLAMA_NOPRUNE"] = "1"
                env["OLLAMA_KEEP_ALIVE"] = "1m"  # 低配保护：1 分钟无调用自动释放显存
                _apply_engine_perf_env(env)

                # 若使用内置 Ollama 且软件数据目录已补齐 GPU 加速库，自动通过 OLLAMA_LIBRARY_PATH 挂载
                if self.binary_source in OWN_BINARY_SOURCES and not env.get("OLLAMA_LIBRARY_PATH"):
                    try:
                        from app.services.ollama_gpu_runtime import runtime_lib_dir
                        rt_lib = runtime_lib_dir(self.data_dir)
                        if os.path.isdir(rt_lib):
                            env["OLLAMA_LIBRARY_PATH"] = rt_lib
                            logger.info("[Ollama] 已挂载持久化 GPU 加速库目录: %s", rt_lib)
                    except Exception as exc:
                        logger.debug("[Ollama] 检查持久化 GPU 库目录跳过: %s", exc)

                # 6. 加速决策：这次真的能用 GPU 吗（探测说 CPU 就按 CPU 起，不赌）
                clear_accel_forced("ollama")
                accel_plan = accel_state("ollama", binary_path=self.binary_path)
                if accel_plan.get("kind") == ACCEL_VULKAN:
                    env["OLLAMA_VULKAN"] = "1"
                elif accel_plan.get("kind") == ACCEL_CUDA:
                    env.pop("OLLAMA_VULKAN", None)
                logger.info(f"[Ollama] 加速决策: {accel_plan['kind']} —— {accel_plan['reason']}")

                # 后台自动体检并在需要时两阶段补齐 GPU 运行库（非阻塞、单测自动跳过）
                try:
                    from app.services.ollama_gpu_runtime import schedule_auto_gpu_runtime
                    schedule_auto_gpu_runtime(self)
                except Exception as exc:
                    logger.debug("[Ollama] 调度自动 GPU 库补齐跳过: %s", exc)

                # 7. 拉起进程（秒级返回，不等待 API 就绪）
                logger.info(f"[Ollama] 正在启动: {self.binary_path}")
                proc = subprocess.Popen([self.binary_path, "serve"], **self._popen_kwargs(env))
                self.process = _PopenWrapper(proc)
                self._write_pid_file(proc.pid)
                self._started_at = time.monotonic()
                logger.info(f"[Ollama] 进程已秒级挂起 (PID={proc.pid})")

                # 8. GPU 后端起来就死（库找不到 / 驱动不匹配）⇒ 回退 CPU 重试一次
                if accel_plan["kind"] != ACCEL_CPU and await self._died_during_accel_init():
                    await self._terminate_current(timeout=5.0)
                    fallback = record_gpu_init_failed(
                        "ollama",
                        f"{accel_plan['kind']} 后端在启动后 {_ACCEL_STARTUP_GRACE_S:.0f}s 内退出",
                    )
                    logger.warning(f"[Ollama] {fallback['reason']}")
                    proc = subprocess.Popen([self.binary_path, "serve"], **self._popen_kwargs(env, force_cpu=True))
                    self.process = _PopenWrapper(proc)
                    self._write_pid_file(proc.pid)
                    self._started_at = time.monotonic()
                    logger.info(f"[Ollama] 已用 CPU 回退重启 (PID={proc.pid})")
                return True

            except FileNotFoundError:
                logger.error(f"[Ollama] 二进制文件不存在: {self.binary_path}")
                return False
            except Exception as e:
                logger.error(f"[Ollama] 启动异常: {e}")
                return False
            finally:
                self._is_starting = False

    def _popen_kwargs(self, env: Dict[str, str], force_cpu: bool = False) -> Dict:
        """子进程启动参数；force_cpu=True 时把引擎钉死在 CPU 后端。"""
        run_env = dict(env)
        if force_cpu:
            _apply_cpu_only_env(run_env)
        popen_kwargs: Dict = {
            "env": run_env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return popen_kwargs

    async def _died_during_accel_init(self, grace_s: Optional[float] = None) -> bool:
        """GPU 后端加载失败通常表现为进程启动后几秒内直接退出（找不到库 / 驱动不匹配）。"""
        grace = _ACCEL_STARTUP_GRACE_S if grace_s is None else max(0.0, float(grace_s))
        deadline = time.monotonic() + grace
        while True:
            proc = self.process
            if proc is None or getattr(proc, "returncode", None) is not None:
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.1)

    async def _terminate_current(self, timeout: float = 5.0) -> None:
        """回退前把半死的进程收掉（不回退就直接重启会留下两个抢端口的实例）。"""
        proc = self.process
        if proc is None:
            return
        try:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        except Exception as e:
            logger.debug(f"[Ollama] 回退前停止进程异常: {e}")
        finally:
            self.process = None

    async def stop_service(self):
        """精准关闭内嵌 Ollama 进程并清理 PID 缓存"""
        if self.process:
            pid = self.process.pid
            logger.info(f"[Ollama] 正在关闭进程 (PID={pid})...")
            try:
                self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    logger.warning("[Ollama] terminate 超时，强制 kill")
                    self.process.kill()
                    await self.process.wait()
                logger.info("[Ollama] 进程已安全退出")
            except Exception as e:
                logger.error(f"[Ollama] 关闭进程异常: {e}")
            finally:
                self.process = None

        # 清理 PID 文件
        if os.path.exists(self.pid_file_path):
            try:
                os.remove(self.pid_file_path)
            except OSError as exc:
                logger.debug("[OllamaManager] Suppressed: %s", exc)

    async def get_models_cached(self) -> List[str]:
        """获取 Ollama 已注册模型列表（带缓存，30 秒 TTL）"""
        now = time.monotonic()
        if self._models_cache is not None:
            if (now - self._models_cache_time) < self._MODELS_CACHE_TTL:
                return self._models_cache

        try:
            import httpx
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                if resp.status_code == 200:
                    models = [m.get("name", "") for m in resp.json().get("models", [])]
                    self._models_cache = models
                    self._models_cache_time = now
                    return models
        except Exception as exc:
            logger.debug("[OllamaManager] Suppressed: %s", exc)

        return self._models_cache or []

    def invalidate_cache(self):
        """手动失效所有缓存（模型注册/删除后调用）"""
        self._status_cache = None
        self._status_cache_time = 0
        self._models_cache = None
        self._models_cache_time = 0

    async def health_check(self) -> dict:
        """诊断 Ollama 引擎运行状态（含兜底 PID 检测）"""
        is_running = await self.is_ollama_responding(use_cache=True)
        is_embedded_running = False
        pid = None

        if self.process:
            is_embedded_running = True
            pid = self.process.pid
        elif os.path.exists(self.pid_file_path):
            # 兜底：进程句柄丢失但 PID 文件仍在
            try:
                with open(self.pid_file_path, "r") as f:
                    saved_pid = int(f.read().strip())
                if is_pid_running_as_ollama(saved_pid) and is_running:
                    is_embedded_running = True
                    pid = saved_pid
            except Exception as exc:
                logger.debug("[OllamaManager] Suppressed: %s", exc)

        return {
            "is_running": is_running,
            "is_embedded": is_embedded_running,
            "pid": pid,
            "models_dir": self.models_dir,
            "models_dir_in_app_dir": is_inside(self.models_dir, self.app_dir),
            "app_dir": self.app_dir,
            "binary_path": self.binary_path,
            "binary_source": self.binary_source,
            "embedded_binary_path": self.embedded_binary_path,
        }


# ==================== 模块级单例（供 main.py 直接调用） ====================

_manager: Optional[EmbeddedOllamaManager] = None


def get_manager() -> EmbeddedOllamaManager:
    """获取全局单例管理器"""
    global _manager
    if _manager is None:
        _manager = EmbeddedOllamaManager()
    return _manager


async def check_ollama_running() -> bool:
    """快速检测 Ollama 是否在运行（带缓存）"""
    return await get_manager().is_ollama_responding(use_cache=True)


# ==================== 以下为原有业务函数 ====================

# 兜底默认值（Provider 默认端口）。业务层禁止直接使用此常量发起请求，
# 一律通过 app.core.llm_helper.get_runtime_base_url("ollama") 读取正式配置。
OLLAMA_BASE_URL = "http://127.0.0.1:11434"
MODELS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "models"


async def get_ollama_models() -> List[str]:
    """获取 Ollama 中已注册的模型列表（带 30 秒缓存）"""
    return await get_manager().get_models_cached()


async def register_gguf_to_ollama(
    gguf_path: str,
    model_name: Optional[str] = None,
) -> Dict:
    """将本地 GGUF 文件注册到 Ollama"""
    gguf_path = os.path.abspath(gguf_path)

    if not os.path.exists(gguf_path):
        return {"success": False, "message": f"文件不存在: {gguf_path}", "model_name": ""}

    if not gguf_path.lower().endswith(".gguf"):
        return {"success": False, "message": "文件不是 .gguf 格式", "model_name": ""}

    if not model_name:
        model_name = Path(gguf_path).stem
        model_name = model_name.replace(" ", "-").replace("(", "").replace(")", "")

    if not await check_ollama_running():
        return {"success": False, "message": "Ollama 服务未运行，请先启动 Ollama", "model_name": ""}

    existing_models = await get_ollama_models()
    if any(model_name in m for m in existing_models):
        return {"success": True, "message": f"模型 {model_name} 已在 Ollama 中注册", "model_name": model_name}

    import tempfile

    # 使用绝对路径（Ollama 不支持相对路径），统一正斜杠避免转义
    abs_path = os.path.abspath(gguf_path)
    safe_gguf_path = abs_path.replace("\\", "/")
    modelfile_content = f"FROM {safe_gguf_path}\n"

    try:
        # Modelfile 落点固定在软件目录内（审计 A10）
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.Modelfile', delete=False, encoding='utf-8',
            dir=str(locality.tmp_dir()),
        ) as f:
            f.write(modelfile_content)
            modelfile_path = f.name

        try:
            mgr = get_manager()
            ollama_cmd = mgr.binary_path
            if not os.path.isfile(ollama_cmd):
                ollama_cmd = "ollama"

            env = locality.child_env()  # C9：子进程 TMP/TEMP 也改道到软件目录内
            env["OLLAMA_HOST"] = f"{mgr.host}:{mgr.port}"
            env["OLLAMA_MODELS"] = str(mgr.models_dir)

            cmd = [ollama_cmd, "create", model_name, "-f", modelfile_path]
            process = await asyncio.create_subprocess_exec(
                *cmd,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **({"creationflags": 0x08000000} if sys.platform == "win32" else {}),
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=300)

            if process.returncode == 0:
                logger.info(f"[Ollama] 模型注册成功: {model_name}")
                get_manager().invalidate_cache()
                return {"success": True, "message": f"模型 {model_name} 已成功注册到 Ollama", "model_name": model_name}
            else:
                error_msg = stderr.decode('utf-8', errors='replace')
                # 内嵌 Ollama 的 llama-quantize 版本太旧时回退到系统 Ollama CLI
                if "without compatibility patches" in error_msg or "llama-quantize" in error_msg:
                    system_ollama = os.path.join(
                        os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"
                    )
                    if os.path.isfile(system_ollama):
                        logger.info(f"[Ollama] 内嵌 Ollama 验证失败，尝试使用系统 Ollama CLI: {system_ollama}")
                        process2 = await asyncio.create_subprocess_exec(
                            system_ollama, "create", model_name, "-f", modelfile_path,
                            env=env,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                            **({"creationflags": 0x08000000} if sys.platform == "win32" else {}),
                        )
                        stdout2, stderr2 = await asyncio.wait_for(process2.communicate(), timeout=300)
                        if process2.returncode == 0:
                            logger.info(f"[Ollama] 通过系统 Ollama CLI 注册成功: {model_name}")
                            get_manager().invalidate_cache()
                            return {"success": True, "message": f"模型 {model_name} 已成功注册到 Ollama", "model_name": model_name}
                        else:
                            error_msg = stderr2.decode('utf-8', errors='replace')
                            logger.error(f"[Ollama] 系统 Ollama CLI 注册也失败: {error_msg}")
                logger.error(f"[Ollama] 模型注册失败: {error_msg}")
                return {"success": False, "message": f"注册失败: {error_msg[:200]}", "model_name": ""}
        finally:
            os.unlink(modelfile_path)

    except asyncio.TimeoutError:
        return {"success": False, "message": "Ollama 注册超时（300秒）", "model_name": ""}
    except FileNotFoundError:
        return {"success": False, "message": "未找到 ollama 命令，请确认 Ollama 已安装", "model_name": ""}
    except Exception as e:
        return {"success": False, "message": f"注册异常: {str(e)[:200]}", "model_name": ""}


async def scan_and_register_local_models(
    models_dir: str,
) -> List[Dict]:
    """扫描目录下的所有 GGUF 文件并自动注册到 Ollama"""
    results = []

    if not os.path.exists(models_dir):
        logger.warning(f"[Ollama] 模型目录不存在: {models_dir}")
        return results

    gguf_files = [f for f in os.listdir(models_dir) if f.lower().endswith(".gguf")]

    if not gguf_files:
        logger.info(f"[Ollama] 目录下无 GGUF 文件: {models_dir}")
        return results

    logger.info(f"[Ollama] 发现 {len(gguf_files)} 个 GGUF 文件，开始注册...")

    for gguf_path in gguf_files:
        full_path = os.path.join(models_dir, gguf_path)
        result = await register_gguf_to_ollama(full_path)
        results.append(result)

    return results


async def test_ollama_model(model_name: str) -> Dict:
    """测试 Ollama 中的模型是否可用"""
    import time

    try:
        import httpx
        from app.core.llm_helper import get_runtime_base_url
        start_time = time.perf_counter()

        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
            resp = await client.post(
                f"{get_runtime_base_url('ollama').rstrip('/')}/v1/chat/completions",
                json={
                    "model": model_name,
                    "messages": [{"role": "user", "content": "."}],
                    "max_tokens": 1,
                    "temperature": 0.1,
                }
            )

            latency_ms = int((time.perf_counter() - start_time) * 1000)

            if resp.status_code == 200:
                return {"success": True, "latency_ms": latency_ms, "message": "连接正常"}
            else:
                return {"success": False, "latency_ms": latency_ms, "message": f"HTTP {resp.status_code}"}

    except httpx.TimeoutException:
        return {"success": False, "latency_ms": 0, "message": "连接超时"}
    except Exception as e:
        return {"success": False, "latency_ms": 0, "message": str(e)[:200]}


# ==================== 兼容旧接口 ====================

class OllamaSidecarManager:
    """兼容旧代码的管理器类"""

    @classmethod
    def start_embedded_ollama(cls) -> bool:
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                return True
            return loop.run_until_complete(get_manager().start_service())
        except Exception:
            return False

    @classmethod
    def stop_embedded_ollama(cls):
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(get_manager().stop_service())
            else:
                loop.run_until_complete(get_manager().stop_service())
        except Exception as exc:
            logger.debug("[OllamaManager] Suppressed: %s", exc)

    @classmethod
    async def health_check(cls) -> dict:
        return await get_manager().health_check()

    @classmethod
    async def list_models(cls) -> list:
        return await get_ollama_models()

    @classmethod
    async def create_model(cls, model_name: str, gguf_path: str) -> dict:
        return await register_gguf_to_ollama(gguf_path, model_name)

# ============================================================================
# GPU 加速探测与选择（T-188）
# ============================================================================
# 语义红线（本段存在的唯一理由）：
# 1. 「用什么在跑」必须是探测结果，不是配置口号：装了大卡 ≠ 能把层卸载上去。
#    有显卡但没有 GPU 后端运行库时，如实报 CPU，并把缺哪个库写进 reason。
# 2. verified_by 只在引擎真的起来、并且真跑过一次推理之后才是 runtime；
#    任何纯探测路径（含本段所有分支）永远只能产出 probe —— 没有推测分支能产出 runtime。
# 3. GPU 后端起来就死（库/驱动不匹配）⇒ 自动回退 CPU 并重启一次，状态里写明回退原因。
ACCEL_CPU = "cpu"
ACCEL_CUDA = "cuda"
ACCEL_VULKAN = "vulkan"

ACCEL_VERIFIED_PROBE = "probe"
ACCEL_VERIFIED_RUNTIME = "runtime"

# 本项目读不到引擎内部的层分派时用这个哨兵值（不许填 0 假装「没卸载」）
ACCEL_GPU_LAYERS_DISPATCHED = -1

# 上游发布包里的 GPU 后端文件名（读发布包结构得到，见 docs/gpu-accel-deps.md）：
#   ollama（Windows 安装包/绿色包）:
#     lib/ollama/ggml-cuda.dll 或 lib/ollama/cuda_v12/ggml-cuda.dll
#     + cudart64_12.dll / cublas64_12.dll / cublasLt64_12.dll（CUDA 12 运行时，随包带）
#     lib/ollama/ggml-vulkan.dll（Vulkan 后端，不依赖 CUDA 工具包）
#   llama.cpp（Windows 预编译包，本项目的 backend/bin 就是这一套）:
#     ggml-cuda.dll / ggml-vulkan.dll 直接放在 llama-server.exe 同目录
ACCEL_LIB_CUDA = "ggml-cuda.dll"
ACCEL_LIB_VULKAN = "ggml-vulkan.dll"
ACCEL_CUDA_RUNTIME_PREFIXES = ("cudart64_", "cublas64_", "cublaslt64_", "cudnn")

# CUDA Windows 驱动下限（CUDA 12.0 要求 >= 527.41；CUDA 13.0 要求 >= 580.65）
_CUDA_MIN_DRIVER = {12: (527, 41), 13: (580, 65)}
# CUDA 13 起不再支持 Pascal/Volta（SM < 7.5）；CUDA 12 仍覆盖 SM 5.0+
_CUDA_MIN_COMPUTE = {12: (5, 0), 13: (7, 5)}

# GPU 后端加载失败的表现是「起来几秒内直接退出」，这个窗口就是判据
_ACCEL_STARTUP_GRACE_S = 3.0
_ACCEL_HW_CACHE_TTL_S = 10.0

_accel_lock = threading.Lock()
# engine -> 已回退 CPU 的强制决策（GPU 初始化失败后写入，下次真启动时重新探测）
_accel_forced: Dict[str, Dict] = {}
# engine -> 运行时实测证据（只在真跑过一次推理后写入）
_accel_runtime_evidence: Dict[str, Dict] = {}
_accel_hw_cache: Dict[str, object] = {"at": 0.0, "value": None}


def _default_engine_dir() -> str:
    return str(Path(__file__).resolve().parent.parent.parent / "bin")


def engine_library_dir(engine: str, binary_path: str = "") -> str:
    """GPU 后端库应该在哪：ollama 优先 <exe 同级>/lib/ollama，若缺失则检查软件数据目录 runtime/ollama-gpu/lib/ollama。"""
    if engine == "ollama":
        override = os.environ.get("OLLAMA_LIBRARY_PATH", "").strip()
        if override:
            return override
        base = os.path.dirname(binary_path) if binary_path else _default_engine_dir()
        sibling = os.path.join(base, "lib", "ollama")
        if os.path.isdir(sibling):
            return sibling
        # 仅当探测的是内置默认 bin 目录（而非单测 tmp_path 假二进制）时，检查软件数据目录下的持久化 GPU 加速库
        default_bin = os.path.normcase(os.path.abspath(_default_engine_dir()))
        cur_base = os.path.normcase(os.path.abspath(base))
        if cur_base == default_bin or getattr(sys, "frozen", False):
            try:
                from app.services.ollama_gpu_runtime import runtime_lib_dir
                data_dir = os.environ.get("LIZUI_DATA_DIR") or os.path.dirname(resolve_paths()[2])
                rt_lib = runtime_lib_dir(data_dir)
                if os.path.isdir(rt_lib):
                    return rt_lib
            except Exception as exc:
                logger.debug("[Accel] 检查持久化 GPU 库目录跳过: %s", exc)
        return sibling
    return os.path.dirname(binary_path) if binary_path else _default_engine_dir()


def _list_library_files(directory: str) -> List[str]:
    try:
        return [name.lower() for name in os.listdir(directory)]
    except OSError:
        return []


def probe_engine_libraries(engine: str, binary_path: str = "") -> Dict:
    """引擎目录里到底有没有 GPU 后端库：按文件名查，不按配置猜。"""
    lib_dir = engine_library_dir(engine, binary_path)
    flat = _list_library_files(lib_dir)
    nested: Dict[str, List[str]] = {}
    for sub in ("cuda_v12", "cuda_v13", "vulkan"):
        nested[sub] = _list_library_files(os.path.join(lib_dir, sub))
    all_names = flat + [name for files in nested.values() for name in files]
    cuda_runtime = sorted({name for name in all_names if name.startswith(ACCEL_CUDA_RUNTIME_PREFIXES)})
    cuda_major: Optional[int] = None
    for name in all_names:
        matched = re.match(r"cudart64_(\d+)\.dll$", name)
        if matched:
            cuda_major = int(matched.group(1))
            break
    if cuda_major is None:
        for sub, files in nested.items():
            if files and sub.startswith("cuda_v"):
                cuda_major = int(sub.rsplit("_v", 1)[1])
                break
    return {
        "lib_dir": lib_dir,
        "libraries": {
            ACCEL_LIB_CUDA: any(name.startswith(ACCEL_LIB_CUDA) for name in all_names),
            ACCEL_LIB_VULKAN: any(name.startswith(ACCEL_LIB_VULKAN) for name in all_names),
        },
        "cuda_runtime": cuda_runtime,
        "cuda_major": cuda_major,
    }


def detect_vulkan_loader() -> bool:
    """系统有没有 Vulkan 加载器。有加载器 ≠ 显卡真能跑 Vulkan，所以它只是必要条件之一。"""
    if sys.platform == "win32":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        return any(
            os.path.isfile(os.path.join(root, sub, "vulkan-1.dll"))
            for sub in ("System32", "SysWOW64")
        )
    try:
        import ctypes.util

        return bool(ctypes.util.find_library("vulkan"))
    except Exception as e:
        logger.debug(f"[Accel] Vulkan 加载器探测失败: {e}")
        return False


def _version_tuple(text: str) -> Optional[Tuple[int, int]]:
    parts = re.findall(r"\d+", text or "")
    if len(parts) < 2:
        return None
    return int(parts[0]), int(parts[1])


def probe_hardware(use_cache: bool = True) -> Dict:
    """显卡型号 / 驱动 / 可用显存 / 计算能力（一次 nvidia-smi 面，带 10 秒缓存）。"""
    now = time.monotonic()
    cached = _accel_hw_cache.get("value")
    if use_cache and cached is not None and (now - float(_accel_hw_cache["at"])) < _ACCEL_HW_CACHE_TTL_S:
        return dict(cached)  # type: ignore[arg-type]
    info: Dict = {
        "gpu_name": "",
        "driver_version": "",
        "vram_total_gb": 0.0,
        "vram_free_gb": 0.0,
        "compute_cap": None,
        "vulkan_loader": False,
        "error": "",
    }
    try:
        from app.core.vram_detector import detect_compute_capability, detect_gpu

        gpu = detect_gpu()
        name = (getattr(gpu, "name", "") or "").strip()
        if name and name.lower() != "unknown":
            info["gpu_name"] = name
            info["driver_version"] = (getattr(gpu, "driver_version", "") or "").strip()
            info["vram_total_gb"] = float(getattr(gpu, "total_vram_gb", 0.0) or 0.0)
            info["vram_free_gb"] = float(getattr(gpu, "free_vram_gb", 0.0) or 0.0)
            cap = detect_compute_capability()
            if cap:
                info["compute_cap"] = (int(cap[0]), int(cap[1]))
    except Exception as e:
        info["error"] = str(e)[:120]
        logger.warning(f"[Accel] 硬件探测失败，按无独显处理: {e}")
    info["vulkan_loader"] = detect_vulkan_loader()
    if use_cache:
        _accel_hw_cache["at"] = now
        _accel_hw_cache["value"] = dict(info)
    return info


def build_accel_probe(
    engine: str,
    binary_path: str = "",
    hardware: Optional[Dict] = None,
    libraries: Optional[Dict] = None,
) -> Dict:
    """把硬件事实与库事实拼成一份探测快照（纯数据，无副作用，测试可完全注入）。"""
    hw = hardware if hardware is not None else probe_hardware()
    libs = libraries if libraries is not None else probe_engine_libraries(engine, binary_path)
    lib_flags = dict(libs.get("libraries") or {})
    return {
        "engine": engine,
        "gpu_name": hw.get("gpu_name") or "",
        "driver_version": hw.get("driver_version") or "",
        "vram_total_gb": float(hw.get("vram_total_gb") or 0.0),
        "vram_free_gb": float(hw.get("vram_free_gb") or 0.0),
        "compute_cap": hw.get("compute_cap"),
        "vulkan_loader": bool(hw.get("vulkan_loader")),
        "lib_dir": libs.get("lib_dir") or "",
        "libraries": {
            ACCEL_LIB_CUDA: bool(lib_flags.get(ACCEL_LIB_CUDA)),
            ACCEL_LIB_VULKAN: bool(lib_flags.get(ACCEL_LIB_VULKAN)),
        },
        "cuda_runtime": list(libs.get("cuda_runtime") or []),
        "cuda_major": libs.get("cuda_major"),
    }


def describe_gpu(probe: Dict) -> str:
    """显卡事实的一句话摘要（型号 / 显存 / 驱动 / 计算能力），reason 里必须有真数字。"""
    name = probe.get("gpu_name") or "未知显卡"
    facts: List[str] = []
    total = float(probe.get("vram_total_gb") or 0.0)
    if total > 0:
        facts.append(f"{total:.1f}GB 显存")
    if probe.get("driver_version"):
        facts.append(f"驱动 {probe['driver_version']}")
    cap = probe.get("compute_cap")
    if cap:
        facts.append(f"SM{cap[0]}.{cap[1]}")
    return name + ("（" + " / ".join(facts) + "）" if facts else "")


def _accel_plan(kind: str, gpu_layers: int, reason: str, verified_by: str = ACCEL_VERIFIED_PROBE) -> Dict:
    return {"kind": kind, "gpu_layers": int(gpu_layers), "reason": reason, "verified_by": verified_by}


def decide_accel(probe: Dict) -> Dict:
    """探测快照 ⇒ 加速决策。顺序固定：CUDA → Vulkan → CPU，每一步都要说清为什么。"""
    gpu = probe.get("gpu_name") or ""
    if not gpu:
        return _accel_plan(
            ACCEL_CPU,
            0,
            "只能用 CPU：本机没有可用的 NVIDIA 显卡（nvidia-smi 未列出设备）；"
            "自动加速只认 NVIDIA 显卡，不会在没核实到设备时硬开 Vulkan",
        )

    desc = describe_gpu(probe)
    libs = probe.get("libraries") or {}
    cuda_runtime = list(probe.get("cuda_runtime") or [])
    cuda_major = probe.get("cuda_major")
    driver = _version_tuple(probe.get("driver_version") or "")
    cap = probe.get("compute_cap")

    cuda_blockers: List[str] = []
    if not libs.get(ACCEL_LIB_CUDA):
        cuda_blockers.append(f"引擎目录缺 {ACCEL_LIB_CUDA}")
    if not cuda_runtime:
        cuda_blockers.append("缺 CUDA 运行时库（cudart64_*.dll / cublas64_*.dll）")
    if not cuda_blockers:
        need_driver = _CUDA_MIN_DRIVER.get(int(cuda_major)) if cuda_major else None
        need_cap = _CUDA_MIN_COMPUTE.get(int(cuda_major)) if cuda_major else None
        if need_driver:
            if driver is None:
                cuda_blockers.append("读不到显卡驱动版本")
            elif driver < need_driver:
                cuda_blockers.append(
                    f"驱动 {probe.get('driver_version')} 低于 CUDA {cuda_major} 运行库要求的 "
                    f"{need_driver[0]}.{need_driver[1]}"
                )
        if need_cap and cap and (int(cap[0]), int(cap[1])) < need_cap:
            cuda_blockers.append(
                f"显卡架构 SM{cap[0]}.{cap[1]} 低于 CUDA {cuda_major} 要求的 "
                f"SM{need_cap[0]}.{need_cap[1]}（Pascal/Volta 已不在该运行库支持范围）"
            )
    if not cuda_blockers:
        return _accel_plan(
            ACCEL_CUDA,
            ACCEL_GPU_LAYERS_DISPATCHED,
            f"用 CUDA 跑：检测到 {desc}；引擎目录有 {ACCEL_LIB_CUDA} 与 CUDA {cuda_major} 运行时"
            f"（{', '.join(cuda_runtime[:3]) or '随包运行时'}），驱动与显卡架构都在 CUDA {cuda_major} 支持范围内",
        )

    vulkan_blockers: List[str] = []
    if not libs.get(ACCEL_LIB_VULKAN):
        vulkan_blockers.append(f"引擎目录缺 {ACCEL_LIB_VULKAN}")
    if not probe.get("vulkan_loader"):
        vulkan_blockers.append("系统没有 Vulkan 加载器（vulkan-1.dll）")
    if not vulkan_blockers:
        return _accel_plan(
            ACCEL_VULKAN,
            ACCEL_GPU_LAYERS_DISPATCHED,
            f"用 Vulkan 跑：检测到 {desc}；引擎目录有 {ACCEL_LIB_VULKAN}、系统也有 Vulkan 加载器。"
            f"CUDA 用不了（{'；'.join(cuda_blockers)}），Vulkan 走显卡驱动、不需要 CUDA 工具包",
        )

    return _accel_plan(
        ACCEL_CPU,
        0,
        f"只能用 CPU：检测到 {desc}，但 CUDA 用不了（{'；'.join(cuda_blockers)}），"
        f"Vulkan 也用不了（{'；'.join(vulkan_blockers)}）",
    )


def accel_state(
    engine: str,
    binary_path: str = "",
    hardware: Optional[Dict] = None,
    libraries: Optional[Dict] = None,
) -> Dict:
    """引擎当前该用什么跑（kind / gpu_layers / reason / verified_by）。只读，不启动任何进程。"""
    with _accel_lock:
        forced = dict(_accel_forced.get(engine) or {})
        evidence = dict(_accel_runtime_evidence.get(engine) or {})
    if forced:
        plan = forced
    else:
        try:
            plan = decide_accel(build_accel_probe(engine, binary_path, hardware=hardware, libraries=libraries))
        except Exception as e:
            logger.warning(f"[Accel] {engine} 加速探测失败，按 CPU 处理: {e}")
            plan = _accel_plan(ACCEL_CPU, 0, f"只能用 CPU：加速探测失败（{str(e)[:80]}）")
    if evidence and evidence.get("kind") == plan.get("kind"):
        plan = dict(plan)
        plan["verified_by"] = ACCEL_VERIFIED_RUNTIME
        plan["reason"] = str(plan.get("reason") or "") + "；运行时实测已确认（" + str(evidence.get("detail") or "一次真实推理") + "）"
    return plan


def record_inference_verified(engine: str, detail: str = "") -> Dict:
    """引擎真的起来并真跑过一次推理之后才调用（当前唯一调用点：POST /api/ollama/benchmark）。"""
    plan = accel_state(engine)
    entry = {
        "kind": plan.get("kind"),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "detail": detail or "一次真实推理",
    }
    with _accel_lock:
        _accel_runtime_evidence[engine] = entry
    return accel_state(engine)


def record_gpu_init_failed(engine: str, detail: str = "") -> Dict:
    """GPU 后端起来就死之后调用：把该引擎钉成 CPU，并把回退事实写进 reason。"""
    plan = _accel_plan(
        ACCEL_CPU,
        0,
        f"只能用 CPU：GPU 后端初始化失败（{detail or '引擎在加载 GPU 后端后退出'}），"
        "已自动回退 CPU 并重启一次，引擎现在用的是 CPU",
    )
    with _accel_lock:
        _accel_forced[engine] = plan
        _accel_runtime_evidence.pop(engine, None)
    return dict(plan)


def clear_accel_forced(engine: Optional[str] = None) -> None:
    """每次真启动都重新探测：上一次的回退标记不能永久粘住。"""
    with _accel_lock:
        if engine is None:
            _accel_forced.clear()
        else:
            _accel_forced.pop(engine, None)


def reset_accel_state(engine: Optional[str] = None) -> None:
    """测试用：清空回退标记与运行时证据。"""
    with _accel_lock:
        if engine is None:
            _accel_forced.clear()
            _accel_runtime_evidence.clear()
        else:
            _accel_forced.pop(engine, None)
            _accel_runtime_evidence.pop(engine, None)
    _accel_hw_cache["at"] = 0.0
    _accel_hw_cache["value"] = None


def _apply_cpu_only_env(env: Dict[str, str]) -> None:
    """强制只用 CPU 后端（GPU 初始化失败后的确定性回退，见 ollama 的 OLLAMA_LLM_LIBRARY）。"""
    env["OLLAMA_LLM_LIBRARY"] = "cpu"
    env["CUDA_VISIBLE_DEVICES"] = ""
    env["HIP_VISIBLE_DEVICES"] = ""
    env["GGML_VK_VISIBLE_DEVICES"] = ""
    env.pop("OLLAMA_VULKAN", None)


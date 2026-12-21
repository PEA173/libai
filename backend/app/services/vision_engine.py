"""本地视觉模型引擎托管（llama-server 边车，T-276）。

背景：视觉模型不是 Ollama 里的条目，而是 bin/llama-server.exe 起在 8090 的独立进程。
以前它靠人手起 —— 机器重启 / 手 kill 之后进程就没了，而「分析模型」下拉仍列着它，
用户点分析只会拿到 601/503。本模块把这台边车纳入软件生命周期：

  ready         8090 上已经可用（可能是别处起的，绝不重复拉起第二份）
  warming       进程已拉起，模型还在加载（冷启动实测约 90s，最多等 180s）
  failed        拉起失败 / 加载超时
  model_missing 固定路径下没有模型文件 —— 如实报错，绝不下载
  stopped       没在跑，也没在等

红线：
1. 一个固定二进制、一个固定模型目录、一个固定端口；start 幂等，重复调用复用同一进程。
2. 模型文件不存在就不启动、不下载、不猜路径。
3. 对外只回中性一句（「视觉模型文件不存在」/「请稍后再试」），命令行、路径、
   上游状态码一律只进日志。
4. 数据就地（D-25）：模型只从软件根目录内读，启动参数里绝不出现目录外的模型路径。

盘符映射（T-316）：
llama-server 的 mtmd 加载器读不动**非 ASCII 路径**的 --mmproj（日志里 `read_at: open
failed … errno=2`），同一条非 ASCII 路径上的主模型却读得动 —— 这是那个二进制的坑。
T-282 / T-314 曾把 mmproj 复制到软件目录外（F:\\t282）绕开，违反「数据必须留在软件根
目录内」。现在的做法：启动前把**软件根目录** subst 成一个空闲 ASCII 盘符，只把 argv 里
的 -m / --mmproj 换成 `<L>:\\backend\\data\\models\\vision\\…` 这种纯 ASCII 路径 ——
文件一个都不动、仍在软件目录内。停止时 `subst <L>: /D` 解除；崩溃残留下次启动前按
samefile 认领复用，不重复 subst。

性能（T-314 实测，本机 CPU 推理）：
  768px 缩图 ≈ 139–175s；512px 缩图 ≈ 115s。
  瓶颈是解码速度 6.7–12 token/s，不是图片编码或传输。因此本机实测能跑完的配置是
  `-c 4096`（prompt ≈1400 + max_tokens 700 仍需余量）、`--parallel 1`、`-t 3`。
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ==================== 状态 ====================

STATE_READY = "ready"
STATE_WARMING = "warming"
STATE_FAILED = "failed"
STATE_MODEL_MISSING = "model_missing"
STATE_STOPPED = "stopped"

STATES = (STATE_READY, STATE_WARMING, STATE_FAILED, STATE_MODEL_MISSING, STATE_STOPPED)

#: T-426：本地引擎的三态文案（本地端点只看「引擎是否在跑」，不做鉴权探测）
#: 「未启动」下给一句可执行下一步，与前端 COVER_ANALYZE_FAILURE_COPY.local_model_down.action 同字。
STATE_LABEL_RUNNING = "运行中"
STATE_LABEL_STARTING = "启动中"
STATE_LABEL_STOPPED = "未启动"
START_HINT = "去『本地推理引擎』点启动"


def describe_state(state: Optional[str]) -> str:
    """引擎状态 → 界面文案（ready 运行中 / warming 启动中 / 其余未启动）。"""
    if state == STATE_READY:
        return STATE_LABEL_RUNNING
    if state == STATE_WARMING:
        return STATE_LABEL_STARTING
    return STATE_LABEL_STOPPED


def is_running_state(state: Optional[str]) -> bool:
    return state == STATE_READY

MODEL_ID = "qwen2.5-vl-3b-instruct"

#: 引擎实际的上下文窗口：`_build_command` 里的 `-c` 就用这个常量（只此一处真值，T-370）。
#: 界面上的「窗口」显示它，而不是让本地模型落回「未识别」。
CONTEXT_WINDOW = 4096

# 中性文案：不出现端口号、路径、命令行、状态码（这些只进日志）
MSG_MODEL_MISSING = "视觉模型文件不存在，可在设置→本地推理引擎→可选引擎一键补齐"
MSG_WARMING_TIMEOUT = "视觉模型加载超时，请稍后再试"
MSG_START_FAILED = "视觉模型暂时无法启动，请稍后再试"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8090
WARMUP_TIMEOUT_S = 180.0
POLL_INTERVAL_S = 2.0
PROBE_TIMEOUT_S = 1.5
STOP_TIMEOUT_S = 10.0
_LOG_MAX_BYTES = 4 * 1024 * 1024

# 盘符映射：从 Z 往 D 找空闲盘符（跳过 A/B 软驱与 C 系统盘）
SUBST_LETTERS = "ZYXWVUTSRQPONMLKJIHGFED"
SUBST_STATE_NAME = "vision_engine.subst"


# ==================== 路径解析 ====================

def resolve_paths() -> Tuple[str, str, str, str]:
    """返回 (引擎可执行文件, 视觉模型目录, pid 文件, 日志文件)。

    源码态落在 backend/ 下；打包态落在 sys.executable 同级（与 ollama_manager 同约定）。
    """
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        bin_dir = base / "bin"
        data_dir = base / "data"
    else:
        backend = Path(__file__).resolve().parents[2]
        bin_dir = backend / "bin"
        data_dir = backend / "data"

    exe_name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    model_dir = data_dir / "models" / "vision" / MODEL_ID
    return (
        str(bin_dir / exe_name),
        str(model_dir),
        str(data_dir / "vision_engine.pid"),
        str(data_dir / "logs" / "llama-server.log"),
    )


def resolve_root() -> str:
    """软件根目录（映射盘符要锚在它上面）：源码态是仓库根，打包态是 exe 同级。"""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve().parent)
    return str(Path(__file__).resolve().parents[3])


# ==================== 盘符映射（subst） ====================

def _decode_console(raw: bytes) -> str:
    """解 subst 的控制台输出（中文路径在 cp936/GBK 下，非 Windows 退 utf-8）。"""
    for enc in ("mbcs", "oem", "utf-8"):
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", "replace")


def run_subst(args: List[str]) -> Tuple[int, str]:
    """跑一次 subst（无参数 = 列出映射）。返回 (返回码, 文本)，永不抛。"""
    try:
        completed = subprocess.run(
            ["subst", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return int(completed.returncode), _decode_console(completed.stdout or b"")
    except Exception as e:  # subst 不存在 / 被策略拦
        return 1, f"{type(e).__name__}: {e}"


def parse_subst_letters(text: str) -> List[str]:
    """从 `subst` 列表里取已占用的盘符（只解析开头的 ASCII 字母，目标路径不可靠可忽略）。"""
    letters: List[str] = []
    for line in (text or "").splitlines():
        head = line.strip()[:3].upper()
        if len(head) >= 2 and head[0].isalpha() and head[0].isascii() and head[1] == ":":
            if head[0] not in letters:
                letters.append(head[0])
    return letters


def letter_in_use(letter: str) -> bool:
    """这个盘符是否已被占用（真实磁盘或已有 subst 映射）。"""
    try:
        return bool(os.path.exists(f"{letter}:\\"))
    except OSError:
        return True


# ==================== 跨平台探测 / 收进程 ====================

def is_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    """物理端口探测：区分「有人监听」与「没人管」。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, int(port)))
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def pid_is_llama_server(pid: int) -> bool:
    """PID 身份校验：进程存在且确实是 llama-server（防止 pid 复用误杀无关进程）。"""
    try:
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            output = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                creationflags=flags,
            ).decode(errors="ignore")
            return "llama-server" in output.lower()
        os.kill(int(pid), 0)
        try:
            comm = Path(f"/proc/{int(pid)}/comm").read_text(errors="ignore").strip()
            return "llama-server" in comm.lower()
        except OSError:
            return True
    except Exception:
        return False


def kill_pid(pid: int) -> bool:
    """跨平台强制终止（Windows taskkill / POSIX SIGKILL）。"""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/PID", str(int(pid))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            os.kill(int(pid), 9)
        return True
    except Exception as e:
        logger.warning("[VisionEngine] 终止进程失败 (pid=%s): %s", pid, e)
        return False


class _PopenWrapper:
    """把 subprocess.Popen 包成 asyncio.Process 那样的接口（Windows creationflags 需要 Popen）。"""

    def __init__(self, proc: subprocess.Popen):
        self._proc = proc

    @property
    def pid(self) -> int:
        return self._proc.pid

    @property
    def returncode(self):
        return self._proc.poll()

    def terminate(self) -> None:
        self._proc.terminate()

    def kill(self) -> None:
        self._proc.kill()

    async def wait(self) -> int:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._proc.wait)


# ==================== 管理器 ====================

class VisionEngineManager:
    """一台固定端口的 llama-server 边车：探测 / 拉起 / 暖机可见 / 收掉。

    构造参数里的 spawn / probe / port_open / clock 都是注入点，测试用桩替换，
    生产默认走真实子进程 + HTTP 探测。
    """

    def __init__(
        self,
        *,
        binary_path: Optional[str] = None,
        model_dir: Optional[str] = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        pid_file: Optional[str] = None,
        log_file: Optional[str] = None,
        warmup_timeout_s: float = WARMUP_TIMEOUT_S,
        poll_interval_s: float = POLL_INTERVAL_S,
        probe_timeout_s: float = PROBE_TIMEOUT_S,
        root_dir: Optional[str] = None,
        spawn: Optional[Callable[[List[str]], Any]] = None,
        probe: Optional[Callable[[], Any]] = None,
        port_open: Optional[Callable[[str, int], bool]] = None,
        clock: Optional[Callable[[], float]] = None,
        subst_run: Optional[Callable[[List[str]], Tuple[int, str]]] = None,
        drive_probe: Optional[Callable[[str], bool]] = None,
    ):
        exe, default_model_dir, default_pid_file, default_log_file = resolve_paths()
        self.binary_path = binary_path or exe
        self.model_dir = model_dir or default_model_dir
        self.host = host
        self.port = int(port)
        self.base_url = f"http://{self.host}:{self.port}"
        self.pid_file = pid_file or default_pid_file
        self.log_file = log_file or default_log_file
        self.root_dir = root_dir or resolve_root()
        pid_dir = os.path.dirname(self.pid_file) or "."
        self.subst_file = os.path.join(pid_dir, SUBST_STATE_NAME)
        self.warmup_timeout_s = float(warmup_timeout_s)
        self.poll_interval_s = float(poll_interval_s)
        self.probe_timeout_s = float(probe_timeout_s)
        self._spawn_fn = spawn or self._spawn_process
        self._probe_fn = probe or self._probe_http
        self._port_open_fn = port_open or is_port_open
        self._clock = clock or time.monotonic
        self._subst_run = subst_run or run_subst
        self._drive_probe = drive_probe or letter_in_use

        self.process = None
        self._log_handle = None
        self._lock_obj: Optional[asyncio.Lock] = None
        self._warm_task: Optional[asyncio.Task] = None
        self._state = STATE_STOPPED
        self._error = ""
        self._started_at = 0.0
        self._ready_ms: Optional[int] = None
        self._managed = False
        self._drive: Optional[str] = None

    # ---------- 基础 ----------

    @property
    def _lock(self) -> asyncio.Lock:
        if self._lock_obj is None:
            self._lock_obj = asyncio.Lock()
        return self._lock_obj

    def _elapsed_ms(self) -> int:
        if self._ready_ms is not None:
            return self._ready_ms
        if not self._started_at:
            return 0
        return max(0, int((self._clock() - self._started_at) * 1000))

    def _pid(self) -> Optional[int]:
        proc = self.process
        return getattr(proc, "pid", None) if proc is not None else None

    def _process_alive(self) -> bool:
        proc = self.process
        if proc is None:
            return False
        return getattr(proc, "returncode", None) is None

    def _snapshot(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "state": self._state,
            "base_url": self.base_url,
            "model": MODEL_ID,
            "context_window": CONTEXT_WINDOW,
            "elapsed_ms": self._elapsed_ms(),
            "pid": self._pid(),
            "managed": bool(self._managed and self._process_alive()),
        }
        if self._drive:
            data["drive"] = f"{self._drive}:"
        if self._error:
            data["error"] = self._error
        return data

    # ---------- 模型文件（本模块不下载；补齐走可选引擎 vision 一键下载） ----------

    def _model_dir_candidates(self) -> List[str]:
        """固定模型目录 + 可选引擎一键补齐落点（data/engines/vision/<id>）。"""
        dirs = [self.model_dir] if self.model_dir else []
        try:
            data_dir = Path(self.model_dir).resolve().parents[2]
            dirs.append(str(data_dir / "engines" / "vision" / MODEL_ID))
        except Exception:
            pass
        return dirs

    def model_files(self) -> Optional[Tuple[str, str]]:
        """固定目录（或可选引擎补齐目录）里的 (主模型, mmproj)；缺任何一件都返回 None。"""
        for directory in self._model_dir_candidates():
            pair = self._model_pair_in(directory)
            if pair is not None:
                return pair
        logger.warning("[VisionEngine] 模型文件不完整（主模型/mmproj 缺件，可在可选引擎一键补齐）")
        return None

    @staticmethod
    def _model_pair_in(directory: str) -> Optional[Tuple[str, str]]:
        if not directory or not os.path.isdir(directory):
            return None
        gguf: Optional[str] = None
        mmproj: Optional[str] = None
        try:
            names = sorted(os.listdir(directory))
        except OSError as e:
            logger.warning("[VisionEngine] 模型目录不可读: %s", e)
            return None
        for name in names:
            if not name.lower().endswith(".gguf"):
                continue
            path = os.path.join(directory, name)
            if name.lower().startswith("mmproj"):
                mmproj = path
            elif gguf is None:
                gguf = path
        if gguf and mmproj:
            return gguf, mmproj
        return None

    # ---------- 盘符映射（给 llama-server 纯 ASCII 路径，文件不搬家） ----------

    def _subst_supported(self) -> bool:
        return sys.platform.startswith("win")

    def _state_letter(self) -> Optional[str]:
        """上次建立映射时记下的盘符（崩溃残留靠它认领）。"""
        try:
            with open(self.subst_file, "r") as f:
                letter = f.read().strip().upper()[:1]
        except OSError:
            return None
        return letter if letter and letter.isalpha() and letter.isascii() else None

    def _write_state_letter(self, letter: Optional[str]) -> None:
        if not letter:
            return
        try:
            os.makedirs(os.path.dirname(self.subst_file), exist_ok=True)
            with open(self.subst_file, "w") as f:
                f.write(letter)
        except OSError as e:
            logger.warning("[VisionEngine] 写映射记录失败: %s", e)

    def _clear_state_letter(self) -> None:
        try:
            if os.path.exists(self.subst_file):
                os.remove(self.subst_file)
        except OSError as e:
            logger.debug("[VisionEngine] 删映射记录失败: %s", e)

    def _listing_letters(self) -> List[str]:
        """当前已有的 subst 映射盘符。"""
        if not self._subst_supported():
            return []
        rc, out = self._subst_run([])
        if rc != 0:
            logger.debug("[VisionEngine] 读取 subst 列表失败（rc=%s）: %s", rc, out.strip())
            return []
        return parse_subst_letters(out)

    def _mapped_path(self, path: str, drive: Optional[str]) -> str:
        """软件根目录内的路径 → `<L>:\\rel`；不在根内或没有映射就原样返回。"""
        if not drive or not path:
            return path
        try:
            rel = os.path.relpath(path, self.root_dir)
        except ValueError:
            return path
        if rel.startswith(".."):
            return path
        return f"{drive}:\\{rel}"

    def _mapping_matches(self, letter: str, files: Optional[Tuple[str, str]]) -> bool:
        """这个盘符真的映射到我们的模型文件吗 —— 用 samefile 判定，不比对控制台文本。

        `subst` 列表里的目标路径受控制台编码影响（中文会变成乱码），字符串比对不可靠；
        直接问文件系统「这两个名字是不是同一个文件」才是硬证据。
        """
        if files is None:
            return False
        try:
            for real in files:
                mapped = self._mapped_path(real, letter)
                if mapped == real or not os.path.isfile(mapped):
                    return False
                if not os.path.samefile(mapped, real):
                    return False
            return True
        except OSError:
            return False

    def _free_letter(self, used: List[str]) -> Optional[str]:
        taken = {str(u).upper() for u in used}
        for letter in SUBST_LETTERS:
            if letter in taken or self._drive_probe(letter):
                continue
            return letter
        return None

    def _known_letters(self) -> List[str]:
        letters: List[str] = []
        recorded = self._state_letter()
        if recorded:
            letters.append(recorded)
        for letter in self._listing_letters():
            if letter not in letters:
                letters.append(letter)
        return letters

    def _ensure_mapping(self) -> Optional[str]:
        """启动前把软件根目录映射成空闲 ASCII 盘符。

        返回盘符（如 `Z`）；拿不到映射就返回 None，调用方回退原始路径再试一次。
        绝不复制/移动模型文件 —— 映射只是给同一条路径起一个纯 ASCII 的别名。
        """
        self._drive = None
        if not self._subst_supported():
            logger.info("[VisionEngine] 非 Windows，跳过盘符映射")
            return None
        files = self.model_files()
        if files is None:
            return None
        try:
            rel = os.path.relpath(files[1], self.root_dir)
        except ValueError:
            logger.warning("[VisionEngine] 模型目录与软件根目录不同卷，无法映射")
            return None
        if rel.startswith(".."):
            logger.warning("[VisionEngine] 模型不在软件根目录内（%s），不建立盘符映射", self.root_dir)
            return None

        # ① 上次崩溃遗留的映射还指着我们的模型 ⇒ 直接复用，不重复 subst
        for letter in self._known_letters():
            if self._mapping_matches(letter, files):
                self._write_state_letter(letter)
                self._drive = letter
                logger.info("[VisionEngine] 复用已有盘符映射 %s: -> %s（上次遗留）", letter, self.root_dir)
                return letter

        # ② 找空闲盘符并新建映射
        letter = self._free_letter(self._listing_letters())
        if letter is None:
            logger.warning("[VisionEngine] 没有空闲盘符可映射，回退原始路径")
            return None
        rc, out = self._subst_run([f"{letter}:", self.root_dir])
        if rc != 0:
            logger.warning("[VisionEngine] subst %s: 映射失败（rc=%s）: %s", letter, rc, out.strip())
            return None
        if not self._mapping_matches(letter, files):
            logger.warning("[VisionEngine] subst %s: 已执行但模型路径不可达，回退原始路径", letter)
            self._subst_run([f"{letter}:", "/D"])
            return None
        self._write_state_letter(letter)
        self._drive = letter
        logger.info("[VisionEngine] 已建立盘符映射 %s: -> %s", letter, self.root_dir)
        return letter

    def _release_mapping(self) -> None:
        """解除映射（含崩溃遗留、不是这轮建立的那份），stop 后不留残影。"""
        self._drive = None
        if not self._subst_supported():
            self._clear_state_letter()
            return
        targets: List[str] = []
        recorded = self._state_letter()
        if recorded:
            targets.append(recorded)
        files = self.model_files()
        for letter in self._listing_letters():
            if letter not in targets and self._mapping_matches(letter, files):
                targets.append(letter)
        for letter in targets:
            rc, out = self._subst_run([f"{letter}:", "/D"])
            if rc == 0:
                logger.info("[VisionEngine] 已解除盘符映射 %s:", letter)
            else:
                logger.warning("[VisionEngine] 解除盘符映射 %s: 失败（rc=%s）: %s", letter, rc, out.strip())
        self._clear_state_letter()

    # ---------- 探测 ----------

    def _probe_blocking(self) -> bool:
        """同步探测（在子线程里跑）：socket 级 timeout 同时兜住建连与读。

        不用 httpx：在 Windows 上连一个没人监听的端口不会立刻 RST，httpx 的
        connect 超时触发后 aclose 还要再等一轮，整次探测会被拖到 3~4s。
        """
        import http.client

        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.probe_timeout_s)
        try:
            conn.request("GET", "/health")
            resp = conn.getresponse()
            resp.read(64)
            if resp.status != 200:
                logger.debug("[VisionEngine] %s/health -> %s（未就绪）", self.base_url, resp.status)
                return False
            return True
        finally:
            conn.close()

    async def _probe_http(self) -> bool:
        """GET /health，整次探测（含建连）硬上限 probe_timeout_s + 0.5s 余量。"""
        budget = self.probe_timeout_s
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._probe_blocking), timeout=budget + 0.5)
        except asyncio.TimeoutError:
            logger.debug("[VisionEngine] %s/health 探测超时（%.1fs）", self.base_url, budget)
            return False
        except Exception as e:
            logger.debug("[VisionEngine] %s/health 探测未通: %s", self.base_url, e)
            return False

    async def _probe(self) -> bool:
        try:
            return bool(await self._probe_fn())
        except Exception as e:
            logger.debug("[VisionEngine] 探测异常（按未就绪处理）: %s", e)
            return False

    async def _refresh_state(self) -> str:
        """刷新一次状态：探测优先，其次暖机/失败结论，最后看模型文件在不在。"""
        if await self._probe():
            if self._state != STATE_READY:
                logger.info("[VisionEngine] 引擎就绪（耗时 %sms）", self._elapsed_ms())
            self._state = STATE_READY
            self._error = ""
            if self._ready_ms is None and self._started_at:
                self._ready_ms = self._elapsed_ms()
            return self._state

        if self._state == STATE_WARMING:
            if self.process is not None and not self._process_alive():
                self._state = STATE_FAILED
                self._error = MSG_START_FAILED
                logger.error("[VisionEngine] 暖机期间进程已退出 (pid=%s)", self._pid())
            return self._state

        if self.model_files() is None:
            self._state = STATE_MODEL_MISSING
            self._error = MSG_MODEL_MISSING
            return self._state

        # 之前 ready 现在探不到 ⇒ 引擎掉了；failed 是上一轮的结论，保留到下次 start/stop
        if self._state == STATE_READY:
            self._state = STATE_STOPPED
            self._error = ""
        return self._state

    # ---------- 对外：状态 ----------

    async def status(self) -> Dict[str, Any]:
        await self._refresh_state()
        return self._snapshot()

    # ---------- 对外：启动 ----------

    async def start(self) -> Dict[str, Any]:
        """幂等拉起。已在服务 → 复用；暖机中 → 复用同一进程；否则按需拉起一份。"""
        async with self._lock:
            # ① 已经能用了：绝不再拉第二份
            if await self._probe():
                if self._state != STATE_READY:
                    logger.info("[VisionEngine] %s 已在服务，复用现有进程（不重复拉起）", self.base_url)
                self._state = STATE_READY
                self._error = ""
                return self._snapshot()

            # ② 暖机中：同一个进程，重复 start 不重复拉起
            if self._state == STATE_WARMING and (self.process is None or self._process_alive()):
                logger.info("[VisionEngine] 已在暖机，复用同一进程 (pid=%s)", self._pid())
                return self._snapshot()

            # ③ 模型文件必须先在；不在就如实说，不下载、不启动
            files = self.model_files()
            if files is None:
                logger.warning("[VisionEngine] 视觉模型文件缺失: %s（不下载，不启动）", self.model_dir)
                self._state = STATE_MODEL_MISSING
                self._error = MSG_MODEL_MISSING
                return self._snapshot()
            gguf, mmproj = files

            # ④ 可执行文件必须在
            if not os.path.isfile(self.binary_path):
                logger.error("[VisionEngine] 引擎可执行文件缺失: %s", self.binary_path)
                self._state = STATE_FAILED
                self._error = MSG_START_FAILED
                return self._snapshot()

            # ⑤ 端口被占但没就绪：多半是别人正在加载（比如用户手动起的），跟踪暖机而不是抢端口
            if self._port_open_fn(self.host, self.port):
                logger.warning(
                    "[VisionEngine] %s 已被占用但尚未就绪，按暖机跟踪（不重复拉起）", self.base_url
                )
                self._state = STATE_WARMING
                self._error = ""
                self._started_at = self._started_at or self._clock()
                self._ready_ms = None
                self._schedule_warm_watch()
                return self._snapshot()

            # ⑥ 清掉上次崩溃残留（身份校验后再杀）
            self._cleanup_stale_pid()

            # ⑦ 盘符映射：给自己一条纯 ASCII 的模型路径（文件一个都不搬）
            drive = self._ensure_mapping()

            # ⑧ 拉起：映射路径失败 ⇒ 原路径再试一次；两次都失败才认输
            proc = None
            for argv in self._command_attempts(gguf, mmproj, drive):
                logger.info("[VisionEngine] 正在拉起: %s", " ".join(argv))
                try:
                    self._log_handle = self._open_log()
                    proc = self._spawn_fn(argv)
                except Exception as e:
                    logger.error("[VisionEngine] 拉起失败（模型路径 %s）: %s", argv[1], e)
                    self._close_log()
                    proc = None
                    continue
                break
            if proc is None:
                self._release_mapping()
                self._state = STATE_FAILED
                self._error = MSG_START_FAILED
                return self._snapshot()

            self.process = proc
            self._managed = True
            self._started_at = self._clock()
            self._ready_ms = None
            self._write_pid_file(self._pid())
            self._state = STATE_WARMING
            self._error = ""
            logger.info(
                "[VisionEngine] 已拉起 (pid=%s)，进入暖机，最长等 %.0fs", self._pid(), self.warmup_timeout_s
            )
            self._schedule_warm_watch()
            return self._snapshot()

    def _command_attempts(self, gguf: str, mmproj: str, drive: Optional[str]) -> List[List[str]]:
        """先按映射盘符的纯 ASCII 路径拉起；映射不可用 / 拉起失败 ⇒ 原路径再试一次。"""
        attempts: List[List[str]] = []
        if drive:
            attempts.append(self._build_command(gguf, mmproj, drive=drive))
        plain = self._build_command(gguf, mmproj, drive=None)
        if plain not in attempts:
            attempts.append(plain)
        return attempts

    def _build_command(self, gguf: str, mmproj: str, drive: Optional[str] = None) -> List[str]:
        """llama-server 命令行。

        -m / --mmproj 在有映射时一律换成 `<L>:\\…` 的纯 ASCII 路径：这个二进制的 mtmd
        加载器读不动非 ASCII 的 --mmproj（read_at: open failed … errno=2），主模型却不挑。
        -c 4096 --parallel 1 -t 3 是本机实测能跑完的配置（prompt ≈1400 + max_tokens 700
        仍需余量；瓶颈是解码 6.7–12 token/s，不是图片）。
        """
        return [
            self.binary_path,
            "-m", self._mapped_path(gguf, drive),
            "--mmproj", self._mapped_path(mmproj, drive),
            "--host", self.host,
            "--port", str(self.port),
            "-c", str(CONTEXT_WINDOW),
            "--parallel", "1",
            "-t", "3",
            "-ngl", "99",
        ]

    # ---------- 对外：等待 / 停止 ----------

    async def wait_ready(self) -> Dict[str, Any]:
        """等暖机落定（ready / failed），供需要串行等待的调用方使用。"""
        task = self._warm_task
        if task is not None and not task.done():
            try:
                await task
            except Exception as e:
                logger.warning("[VisionEngine] 暖机等待异常: %s", e)
        return await self.status()

    async def stop(self) -> Dict[str, Any]:
        async with self._lock:
            self._cancel_warm_watch()
            await self._terminate_current()
            self._cleanup_stale_pid()
            self._release_mapping()      # 盘符映射随进程一起收掉，不留残影
            self._state = STATE_STOPPED
            self._error = ""
            self._started_at = 0.0
            self._ready_ms = None
            self._managed = False
            # 收完再探一次：如果 8090 上还有别人起的实例在服务，如实报 ready（我们只是没杀它）
            await self._refresh_state()
            return self._snapshot()

    def stop_sync(self) -> None:
        """同步收尾（应用退出钩子用；此时可能已经没有事件循环）。"""
        pid = self._pid()
        if pid is None:
            pid = self._read_pid_file()
        if pid and pid_is_llama_server(pid):
            logger.info("[VisionEngine] 退出钩子收掉引擎进程 (pid=%s)", pid)
            kill_pid(pid)
        else:
            logger.info("[VisionEngine] 退出钩子：没有需要收掉的引擎进程")
        self.process = None
        self._managed = False
        self._close_log()
        self._remove_pid_file()
        try:
            self._release_mapping()
        except Exception as e:      # 退出路径不许抛
            logger.warning("[VisionEngine] 退出钩子解除映射异常: %s", e)

    async def _terminate_current(self) -> None:
        proc = self.process
        if proc is not None:
            pid = getattr(proc, "pid", None)
            logger.info("[VisionEngine] 正在关闭引擎进程 (pid=%s)", pid)
            try:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=STOP_TIMEOUT_S)
                except asyncio.TimeoutError:
                    logger.warning("[VisionEngine] terminate 超时，强制 kill")
                    proc.kill()
                    await proc.wait()
            except Exception as e:
                logger.warning("[VisionEngine] 关闭进程异常（改走 taskkill）: %s", e)
                if pid:
                    kill_pid(pid)
            finally:
                self.process = None
        else:
            pid = self._read_pid_file()
            if pid and pid_is_llama_server(pid):
                logger.info("[VisionEngine] 按 pid 文件收掉残留进程 (pid=%s)", pid)
                kill_pid(pid)
        self._close_log()

    # ---------- 暖机看护 ----------

    def _schedule_warm_watch(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("[VisionEngine] 无事件循环，跳过暖机看护")
            return
        self._warm_task = loop.create_task(self._wait_until_ready())

    def _cancel_warm_watch(self) -> None:
        task = self._warm_task
        self._warm_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _wait_until_ready(self) -> None:
        deadline = self._started_at + self.warmup_timeout_s
        while True:
            if await self._probe():
                self._state = STATE_READY
                self._error = ""
                self._ready_ms = self._elapsed_ms()
                logger.info("[VisionEngine] 暖机完成，耗时 %sms", self._ready_ms)
                return
            if self.process is not None and not self._process_alive():
                self._state = STATE_FAILED
                self._error = MSG_START_FAILED
                logger.error("[VisionEngine] 暖机期间进程退出 (pid=%s)", self._pid())
                return
            if self._clock() >= deadline:
                self._state = STATE_FAILED
                self._error = MSG_WARMING_TIMEOUT
                logger.error("[VisionEngine] 暖机超时（%.0fs），收掉进程", self.warmup_timeout_s)
                await self._terminate_current()
                return
            await asyncio.sleep(self.poll_interval_s)

    # ---------- pid 文件 / 日志 ----------

    def _read_pid_file(self) -> Optional[int]:
        try:
            with open(self.pid_file, "r") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return None

    def _write_pid_file(self, pid: Optional[int]) -> None:
        if not pid:
            return
        try:
            os.makedirs(os.path.dirname(self.pid_file), exist_ok=True)
            with open(self.pid_file, "w") as f:
                f.write(str(int(pid)))
        except OSError as e:
            logger.warning("[VisionEngine] 写 pid 文件失败: %s", e)

    def _remove_pid_file(self) -> None:
        try:
            if os.path.exists(self.pid_file):
                os.remove(self.pid_file)
        except OSError as e:
            logger.debug("[VisionEngine] 删 pid 文件失败: %s", e)

    def _cleanup_stale_pid(self) -> None:
        pid = self._read_pid_file()
        if pid is not None:
            if pid == self._pid():
                return
            if pid_is_llama_server(pid):
                logger.info("[VisionEngine] 清理残留引擎进程 (pid=%s)", pid)
                kill_pid(pid)
            self._remove_pid_file()

    def _open_log(self):
        try:
            path = self.log_file
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                if os.path.getsize(path) > _LOG_MAX_BYTES:
                    logger.info("[VisionEngine] 日志超过 %s 字节，重新开始写", _LOG_MAX_BYTES)
                    os.remove(path)
            except OSError as e:
                logger.debug("[VisionEngine] 日志轮转跳过: %s", e)
            return open(path, "ab")
        except OSError as e:
            logger.warning("[VisionEngine] 日志文件不可写，改为丢弃输出: %s", e)
            return None

    def _close_log(self) -> None:
        handle = self._log_handle
        self._log_handle = None
        if handle is not None:
            try:
                handle.close()
            except Exception as e:
                logger.debug("[VisionEngine] 关闭日志句柄异常: %s", e)

    def _spawn_process(self, argv: List[str]):
        kwargs: Dict[str, Any] = {
            "stdout": self._log_handle if self._log_handle is not None else subprocess.DEVNULL,
            "stderr": subprocess.STDOUT,
            "cwd": os.path.dirname(self.binary_path) or None,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return _PopenWrapper(subprocess.Popen(argv, **kwargs))


# ==================== 模型配置联动 ====================

def is_vision_model_entry(entry: Dict[str, Any]) -> bool:
    """这条模型配置是不是「本机视觉引擎」这一条（前端据 engine_state 显示加载中）。"""
    if not isinstance(entry, dict):
        return False
    if str(entry.get("modelId") or "") == MODEL_ID:
        return True
    base = str(entry.get("baseUrl") or "")
    if not base:
        return False
    return f":{DEFAULT_PORT}" in base and (
        "127.0.0.1" in base or "localhost" in base or "[::1]" in base
    )


#: 能力标签：本地视觉引擎同时能对话和看图（前端据 capabilities 出标签）
LOCAL_ENGINE_CAPABILITIES = ("chat", "vision")


def normalize_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """把「伪装成云端 OpenAI 兼容的本地引擎条目」归一成本地口径（T-370，读时归一）。

    历史数据里这条模型是用户手工添加的 `provider: "custom"` + `base_url` 指到
    llama-server 的 OpenAI 兼容口，于是被并进「自定义 OpenAI 兼容」和云端模型混列、
    窗口还落成「未识别」。这里只**归一返回视图**：

      local_engine   True —— 前端据它归入「本地模型」分组（不参与密钥轮换那套云端概念）
      context_window CONTEXT_WINDOW —— 引擎真跑的窗口，不再显示「未识别」
      capabilities   幂等补上 chat / vision（只加不删）

    **绝不回写 provider**：那个字段是 llm_helper 的路由依据（见 llm_helper 里
    8090 回环端点免 Key 的那条注释），改成未知 provider 会打断封面分析调用。
    非视觉条目原样返回（不产生副本，调用方可按 is 判断）。
    """
    if not is_vision_model_entry(entry):
        return entry
    out = dict(entry)
    caps = [c for c in (entry.get("capabilities") or []) if isinstance(c, str)]
    for cap in LOCAL_ENGINE_CAPABILITIES:
        if cap not in caps:
            caps.append(cap)
    out["capabilities"] = caps
    out["local_engine"] = True
    out["context_window"] = CONTEXT_WINDOW
    return out


# ==================== 单例 + 退出钩子 ====================

_manager: Optional[VisionEngineManager] = None


def get_manager() -> VisionEngineManager:
    global _manager
    if _manager is None:
        _manager = VisionEngineManager()
    return _manager


def handle_app_exit() -> None:
    """应用退出钩子：把本进程拉起的引擎收掉，不留孤儿进程。"""
    try:
        get_manager().stop_sync()
    except Exception as e:
        logger.warning("[VisionEngine] 退出钩子异常（不影响退出）: %s", e)


EXIT_HOOK_REGISTERED = False
atexit.register(handle_app_exit)
EXIT_HOOK_REGISTERED = True

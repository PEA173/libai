"""
统一 Runtime 管理核心 (PHASE 5-G)
================================
职责：
- 唯一 Runtime 管理核心：统一管理 Ollama 与 llama-server 两个 Runtime 的生命周期
- 状态机：NOT_CONFIGURED / STOPPED / STARTING / LOADING / READY / RUNNING / ERROR / STOPPING
- READY 三重判定：进程存在 + endpoint 可访问 + 模型已加载 + 真实 Chat Completion 可执行
- START / STOP / RESTART / STATUS / HEALTH_CHECK

架构约束（PHASE 5-D / 5-E）：
- API 层只能调用本模块（Runtime Manager）
- 业务 Service 不能自己管理 Runtime
- Ollama 由 EmbeddedOllamaManager 负责（组合复用，不重复实现）
- llama-server 是独立一等 Provider，由 LlamaServerRuntime 负责，绝不伪装成 Ollama
- 所有 endpoint 来自 model_config.json 的 runtimeConfig（禁止业务层硬编码）
"""

import asyncio
import logging
import os
import socket
import subprocess
import sys
import time
from enum import Enum
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class RuntimeState(str, Enum):
    """Runtime 生命周期状态（禁止只用 true/false 表达状态）"""
    NOT_CONFIGURED = "NOT_CONFIGURED"  # 未配置（无模型/无二进制）
    STOPPED = "STOPPED"                # 已停止
    STARTING = "STARTING"              # 进程启动中
    LOADING = "LOADING"                # 进程在、模型加载中
    READY = "READY"                    # 进程 + endpoint + 模型 + 真实 Chat 全部通过
    RUNNING = "RUNNING"                # 已就绪且有业务请求在推理
    ERROR = "ERROR"                    # 启动/运行失败
    STOPPING = "STOPPING"              # 停止中


def _is_port_open(host: str, port: int) -> bool:
    """Socket 探测端口是否已被物理监听"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect((host, port))
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def _resolve_project_root() -> Path:
    """解析项目根目录（backend/ 的上一级）"""
    return Path(__file__).resolve().parent.parent.parent.parent


# ============ GPU 层卸载 / Flash Attention 判定（T-026）============
# 历史包袱：llm_helper 的 llama_server 默认 startupArgs 曾写死 gpuLayers=999
# （= 全层卸载）。在 6GB 卡上跑 7B 会溢到共享内存，出词速度反而塌陷。
# 现在 999 只当「未指定」的旧哨兵，实际层数按可用显存估算。

def _explicit_gpu_layers(raw) -> Optional[int]:
    """显式层数（0..998 的整数）→ int；auto / 缺省 / 旧哨兵 999 → None（交给估算）。"""
    from app.core import vram_detector as vd

    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in ("", "auto", "estimate"):
            return None
        try:
            raw = int(text)
        except ValueError:
            return None
    if not isinstance(raw, int):
        return None
    if raw < 0 or raw >= vd.GPU_LAYERS_LEGACY_ALL:
        return None
    return raw


def _available_vram_gb() -> float:
    """有效可用显存（GB）。探测失败一律按 0 处理 → 纯 CPU，绝不放任全层上卡。"""
    try:
        from app.core import vram_detector as vd

        return float(vd.get_effective_free_vram(vd.detect_gpu()))
    except Exception as e:
        logger.warning(f"[llama-server] 显存探测失败，按 0 处理（纯 CPU 推理）: {e}")
        return 0.0


_GGUF_META_CACHE: Dict[str, Dict] = {}


def _gguf_meta(model_path: str) -> Dict:
    """GGUF 头元数据（block_count / file_type）。进程内缓存，按大小+mtime 失效。"""
    from app.core import vram_detector as vd

    if not model_path:
        return {}
    try:
        stat = os.stat(model_path)
    except OSError as e:
        logger.warning(f"[llama-server] 模型文件不可读，层数信息缺失: {model_path} ({e})")
        return {}
    cached = _GGUF_META_CACHE.get(model_path)
    if cached and cached.get("_size") == stat.st_size and cached.get("_mtime") == int(stat.st_mtime):
        return cached
    meta = vd.read_gguf_layer_meta(model_path)
    if meta:
        meta["_size"] = stat.st_size
        meta["_mtime"] = int(stat.st_mtime)
        _GGUF_META_CACHE[model_path] = meta
    return meta


def resolve_flash_attn_state(configured="auto") -> str:
    """Flash Attention 实际生效状态：on / off / unsupported。

    语义：显式关闭 → off；想要开启（True/auto）但硬件架构不满足门控 → unsupported；
    否则 on。老卡（SM6.x）上强行开启只会拖慢或直接起不来，所以门控优先于配置。
    """
    try:
        from app.core import vram_detector as vd

        supported = vd.supports_flash_attention()
    except Exception as e:
        logger.warning(f"[llama-server] Flash Attention 能力探测失败，按不支持处理: {e}")
        supported = False

    if configured is False or str(configured).strip().lower() in ("off", "0", "false"):
        return "off"
    return "on" if supported else "unsupported"


class LlamaServerRuntime:
    """
    llama-server 一等 Provider Runtime（PHASE 5-E / 5-G）
    - 独立进程生命周期管理（与 Ollama 完全隔离）
    - 启动参数全部来自 runtimeConfig（model path / host / port / ctx / gpu layers / offline / no-webui）
    - READY 判定：进程存在 + endpoint 可访问 + 模型已加载 + 真实 Chat Completion 可执行
    - 模型权重缺失时明确标记 BLOCKED，绝不假装已安装
    """

    def __init__(self, config: Optional[dict] = None):
        from app.core.llm_helper import get_runtime_config
        self._cfg = config or get_runtime_config("llama_server")
        self._state = RuntimeState.NOT_CONFIGURED
        self._error = ""
        self._process: Optional[subprocess.Popen] = None
        self._pid: Optional[int] = None
        self._started_at: float = 0.0
        self._model_path: str = ""
        self._model_loaded: bool = False
        self._last_health: dict = {}
        # 最近一次启动实际下发的 -ngl 决策（供 /api/ollama/engines 只读展示）
        self._gpu_layers: Optional[Dict] = None
        # 最近一次启动实际下发的 --flash-attn 生效状态（on/off/unsupported）
        self._flash_attn: str = ""

    # ---------- 属性 ----------
    @property
    def state(self) -> RuntimeState:
        return self._state

    @property
    def error(self) -> str:
        return self._error

    @property
    def pid(self) -> Optional[int]:
        return self._pid

    @property
    def base_url(self) -> str:
        return self._cfg.get("baseUrl", "").rstrip("/")

    @property
    def host(self) -> str:
        return self._cfg.get("host", "127.0.0.1")

    @property
    def port(self) -> int:
        return int(self._cfg.get("port", 8080))

    def _set_state(self, state: RuntimeState, error: str = ""):
        self._state = state
        self._error = error
        logger.info(f"[LlamaServer] 状态 → {state.value}" + (f" ({error})" if error else ""))

    # ---------- GPU 层卸载决策 ----------
    @property
    def gpu_layers(self) -> Optional[Dict]:
        """最近一次启动实际使用的 GPU 层卸载（未启动过为 None）。"""
        return self._gpu_layers

    @property
    def flash_attn(self) -> str:
        """最近一次启动实际下发的 --flash-attn 状态；未启动过为空串。"""
        return self._flash_attn

    def _resolve_gpu_layers(
        self,
        startup: dict,
        model_path: str,
        available_vram_gb: Optional[float] = None,
    ) -> Dict:
        """决定 --gpu-layers 的取值：显式配置优先，否则按显存估算。

        返回 {offloaded, total, estimated, per_layer_gb, budget_gb, available_gb, source}，
        其中 offloaded/total/estimated 三项即 /api/ollama/engines 的 gpu_layers 契约。
        """
        from app.core import vram_detector as vd

        available = _available_vram_gb() if available_vram_gb is None else max(0.0, float(available_vram_gb))
        raw = startup.get("gpuLayers", "auto")
        explicit = _explicit_gpu_layers(raw)
        meta = _gguf_meta(model_path)
        block_count = int(meta.get("block_count") or 0)
        model_bytes = int(meta.get("file_size_bytes") or 0)

        # 预算预留与真源对齐：KV(ctx) + 固定开销，按模型体积推参数量现算
        try:
            ctx_length = int(startup.get("ctxSize") or 4096)
        except (TypeError, ValueError):
            ctx_length = 4096
        from app.services import vram_estimate as _vram

        reserve_gb = _vram.runtime_reserve_gb(
            context_length=ctx_length,
            file_size_gb=(model_bytes / vd.GB) or None,
        )

        if explicit is not None:
            info = {
                "offloaded": explicit,
                "total": block_count or explicit,
                "estimated": False,
                "per_layer_gb": 0.0,
                "budget_gb": round(max(0.0, available - reserve_gb), 2),
                "available_gb": round(available, 2),
                "source": "config",
            }
            return info

        text = str(raw).strip().lower()
        if text not in ("", "auto", "estimate", "none"):
            if text == str(vd.GPU_LAYERS_LEGACY_ALL):
                logger.info(
                    f"[llama-server] gpuLayers={raw} 是旧的「全层卸载」哨兵值，改按可用显存估算"
                )
            else:
                logger.warning(f"[llama-server] gpuLayers 配置值不可用（{raw!r}），按显存估算")

        if block_count <= 0 and model_bytes > 0:
            # GGUF 头读不到（损坏/新版本格式）但文件在：按文件大小粗估层数，
            # 只求「单层占用」这个比值可用，别直接甩 999 全层上卡。
            block_count = vd.guess_block_count_from_size(model_bytes)
            logger.warning(
                f"[llama-server] GGUF 头解析不到层数，按文件大小粗估 {block_count} 层"
                f"（{model_bytes / vd.GB:.2f}GB，estimated=true）"
            )

        info = vd.estimate_gpu_layers(
            available, model_bytes, block_count,
            reserve_gb=reserve_gb, context_length=ctx_length,
        )
        info["available_gb"] = round(available, 2)
        if info["source"] == "fallback":
            logger.warning(
                f"[llama-server] 模型层数/大小信息读不到（{os.path.basename(model_path) or '未知模型'}），"
                f"--gpu-layers 回退 {info['offloaded']} 并标记 estimated=true"
            )
        elif info["source"] == "no_gpu":
            logger.info("[llama-server] 未检测到可用显存，--gpu-layers=0（纯 CPU 推理）")
        return info

    def resolved_gpu_layers(self, available_vram_gb: Optional[float] = None) -> Optional[Dict]:
        """当前配置将下发的 -ngl（**不启动引擎**，供状态页只读展示）。

        已启动过且留下决策记录时直接复用；否则按当前配置 + 当前显存重算。
        """
        if self._gpu_layers is not None:
            return dict(self._gpu_layers)
        try:
            startup = self._cfg.get("startupArgs", {}) or {}
            model_path = self._model_path or self._resolve_model_path()
            return dict(self._resolve_gpu_layers(startup, model_path, available_vram_gb=available_vram_gb))
        except Exception as e:
            logger.warning(f"[llama-server] -ngl 估算失败，状态页显示为空: {e}")
            return None

    # ---------- 模型文件解析 ----------
    def _resolve_model_path(self) -> str:
        """解析模型文件绝对路径。返回空字符串表示未找到（BLOCKED）。"""
        # 1. 从 model_config.json 的 local-qwen2.5-1.5b 条目读取 localPath
        try:
            from app.core.llm_helper import load_model_config
            config = load_model_config()
            for m in config.get("models", []):
                if m.get("provider") == "llama_server":
                    lp = m.get("localPath", "")
                    if lp:
                        cand = Path(lp)
                        if not cand.is_absolute():
                            cand = _resolve_project_root() / cand
                        if cand.exists():
                            return str(cand)
                        self._model_path = str(cand)
                        return ""
        except Exception as exc:
            logger.debug("[RuntimeManager] Suppressed: %s", exc)
        # 2. 回退：扫描 runtimeConfig.modelsDir 下的 .gguf
        models_dir = self._cfg.get("modelsDir", "")
        if models_dir:
            md = Path(models_dir)
            if not md.is_absolute():
                md = _resolve_project_root() / md
            if md.is_dir():
                ggufs = sorted(md.glob("*.gguf"))
                if ggufs:
                    return str(ggufs[0])
        return ""

    # ---------- 生命周期 ----------
    async def start(self) -> bool:
        """启动 llama-server 进程（模型权重缺失时返回 False 并标记 BLOCKED/ERROR）"""
        if self._state in (RuntimeState.READY, RuntimeState.RUNNING):
            return True
        if self._state == RuntimeState.STARTING:
            return False

        self._set_state(RuntimeState.STARTING)

        # 1. 校验二进制
        binary = self._cfg.get("binaryPath", "")
        bin_path = Path(binary)
        if not bin_path.is_absolute():
            if getattr(sys, "frozen", False):
                frozen_cand = Path(sys.executable).resolve().parent / "bin" / bin_path.name
                bin_path = frozen_cand if frozen_cand.exists() else (_resolve_project_root() / bin_path)
            else:
                bin_path = _resolve_project_root() / bin_path
        if not bin_path.exists():
            self._set_state(RuntimeState.ERROR, f"llama-server 二进制不存在: {bin_path}")
            return False

        # 2. 校验模型文件（权重缺失 → BLOCKED）
        model_path = self._resolve_model_path()
        if not model_path:
            self._set_state(
                RuntimeState.ERROR,
                f"BLOCKED: Qwen2.5 1.5B 模型权重缺失（期望路径: {self._model_path or self._cfg.get('modelsDir')}），"
                f"请下载 GGUF 文件后重试",
            )
            return False

        # 3. 端口占用检查
        if _is_port_open(self.host, self.port):
            # 已有服务在端口上：尝试复用（可能是外部 llama-server）
            if await self._probe_ready():
                self._set_state(RuntimeState.READY)
                return True
            self._set_state(RuntimeState.ERROR, f"端口 {self.port} 被占用且非可用 llama-server 服务")
            return False

        # 4. 组装启动参数（全部来自 runtimeConfig，禁止硬编码）
        startup = self._cfg.get("startupArgs", {}) or {}
        cmd = [str(bin_path)]
        cmd += ["--model", model_path]
        cmd += ["--host", self.host]
        cmd += ["--port", str(self.port)]
        ctx = int(startup.get("ctxSize", 8192))
        if ctx > 0:
            cmd += ["--ctx-size", str(ctx)]
        # GPU 层卸载：显式配置优先，否则按「可用显存 / 单层占用」估算后 clamp。
        # 历史值 999（全层卸载）只当旧哨兵 —— 6GB 卡上跑 7B 会溢到共享内存，越卸载越慢。
        gpu_info = self._resolve_gpu_layers(startup, model_path)
        self._gpu_layers = dict(gpu_info)
        gpu = int(gpu_info["offloaded"])
        if gpu >= 0:
            cmd += ["--gpu-layers", str(gpu)]
        logger.info(
            f"[llama-server] gpu-layers={gpu_info['offloaded']}/{gpu_info['total']} "
            f"(estimated={str(bool(gpu_info['estimated'])).lower()}, "
            f"可用显存={float(gpu_info.get('available_gb') or 0.0):.1f}GB)"
        )
        threads = int(startup.get("threads", 0))
        if threads > 0:
            cmd += ["--threads", str(threads)]

        # ===== 引擎性能参数（对齐高性能推理框架的 KV cache 优化 / 融合 kernel / 批调度）=====
        # KV cache 量化：显存不变前提下 KV 占用约减半，直接换来更大的可用上下文。
        # 默认 q8_0；显式配置 "" 可关闭。
        kv_type = str(startup.get("kvCacheType", "") or "").strip()
        if kv_type:
            cmd += ["--cache-type-k", kv_type, "--cache-type-v", kv_type]

        # Flash Attention 融合 kernel：二进制支持 on/off/auto 三态，
        # auto 由 llama.cpp 依据后端架构自行判定，避免在老卡（SM6.x）上强行开启。
        fa = startup.get("flashAttn", "auto")
        fa_mode = "auto" if fa == "auto" else ("on" if fa else "off")
        cmd += ["--flash-attn", fa_mode]
        self._flash_attn = resolve_flash_attn_state(fa)

        # 并发槽 + continuous batching：槽位按显存预算开启，>1 才启用连续批处理。
        parallel = int(startup.get("parallel", 1) or 1)
        cmd += ["--parallel", str(max(1, parallel))]
        if parallel > 1:
            cmd += ["--cont-batching"]

        # 投机解码草稿模型（对标 confidence-scheduled verification）：
        # 显式配置有效草稿模型才启用，缺失时警告并跳过，绝不静默降级。
        draft = str(startup.get("draftModelPath", "") or "").strip()
        if draft:
            draft_path = Path(draft)
            if not draft_path.is_absolute():
                draft_path = _resolve_project_root() / draft_path
            if draft_path.exists():
                cmd += ["--model-draft", str(draft_path)]
            else:
                logger.warning(f"[LlamaServer] 草稿模型不存在，投机解码跳过: {draft_path}")

        # 慢盘场景：禁用 mmap 避免随机缺页抖动（默认关闭，按机器配置开启）
        if startup.get("noMmap", False):
            cmd += ["--no-mmap"]

        if startup.get("offline", True):
            cmd += ["--offline"]
        if startup.get("noWebui", True):
            cmd += ["--no-webui"]

        logger.info(f"[LlamaServer] 启动命令: {' '.join(cmd)}")

        # 5. 拉起进程（静默，无窗口）
        popen_kwargs = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            self._process = subprocess.Popen(cmd, **popen_kwargs)
            self._pid = self._process.pid
            self._started_at = time.monotonic()
        except Exception as e:
            self._set_state(RuntimeState.ERROR, f"llama-server 进程启动失败: {e}")
            return False

        # 6. 等待就绪（LOADING → READY）
        self._set_state(RuntimeState.LOADING)
        ready = await self._wait_until_ready(timeout=120.0)
        if ready:
            self._set_state(RuntimeState.READY)
            return True

        self._set_state(
            RuntimeState.ERROR,
            f"llama-server 启动超时或模型加载失败（模型: {os.path.basename(model_path)}）",
        )
        return False

    async def _probe_ready(self) -> bool:
        """探测当前 endpoint 是否已就绪（复用外部实例场景）"""
        try:
            import httpx
            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                resp = await client.get(f"{self.base_url}/v1/models")
                if resp.status_code == 200:
                    data = resp.json()
                    models = data.get("data", [])
                    self._model_loaded = len(models) > 0
                    return self._model_loaded
        except Exception:
            return False
        return False

    async def _wait_until_ready(self, timeout: float = 120.0) -> bool:
        """等待 endpoint + 模型加载 + 真实 Chat Completion 全部通过"""
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            if self._process and self._process.poll() is not None:
                self._error = f"llama-server 进程异常退出 (code={self._process.returncode})"
                return False
            try:
                import httpx
                async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                    # 1. endpoint 可访问 + 模型已加载
                    resp = await client.get(f"{self.base_url}/v1/models")
                    if resp.status_code == 200:
                        models = resp.json().get("data", [])
                        if models:
                            self._model_loaded = True
                            # 2. 真实 Chat Completion 可执行
                            chat_ok = await self._real_chat_completion(client)
                            if chat_ok:
                                return True
            except Exception as exc:
                logger.debug("[RuntimeManager] Suppressed: %s", exc)
            await asyncio.sleep(2.0)
        return False

    async def _real_chat_completion(self, client) -> bool:
        """真实 /v1/chat/completions 调用（禁止 Mock）"""
        try:
            resp = await client.post(
                f"{self.base_url}/v1/chat/completions",
                json={
                    "model": "qwen2.5:1.5b",
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                    "temperature": 0.0,
                    "stream": False,
                },
                timeout=30.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                choices = data.get("choices", [])
                return bool(choices) and bool(choices[0].get("message", {}).get("content") is not None)
        except Exception:
            return False
        return False

    async def stop(self) -> None:
        """停止 llama-server 进程"""
        if self._state == RuntimeState.STOPPING:
            return
        self._set_state(RuntimeState.STOPPING)
        if self._process and self._process.poll() is None:
            try:
                self._process.terminate()
                try:
                    self._process.wait(timeout=10.0)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=5.0)
            except Exception as e:
                logger.warning(f"[LlamaServer] 停止进程异常: {e}")
        self._process = None
        self._pid = None
        self._model_loaded = False
        self._set_state(RuntimeState.STOPPED)

    async def restart(self) -> bool:
        """重启 llama-server"""
        await self.stop()
        return await self.start()

    # ---------- 状态 / 健康 ----------
    async def status(self) -> dict:
        """返回完整状态（含 READY 三重判定证据）"""
        info = {
            "provider": "llama_server",
            "state": self._state.value,
            "error": self._error,
            "pid": self._pid,
            "baseUrl": self.base_url,
            "host": self.host,
            "port": self.port,
            "modelLoaded": self._model_loaded,
            "startedAt": self._started_at,
        }
        # 进程在但状态未同步时，实时探测
        if self._state in (RuntimeState.READY, RuntimeState.RUNNING):
            info["health"] = await self.health_check()
        return info

    async def health_check(self) -> dict:
        """健康检查：进程 + endpoint + 模型 + 真实 Chat"""
        result = {
            "process": bool(self._process and self._process.poll() is None),
            "endpoint": False,
            "modelLoaded": self._model_loaded,
            "chatCompletion": False,
            "ready": False,
        }
        try:
            import httpx
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                resp = await client.get(f"{self.base_url}/v1/models")
                if resp.status_code == 200:
                    result["endpoint"] = True
                    result["modelLoaded"] = len(resp.json().get("data", [])) > 0
                    result["chatCompletion"] = await self._real_chat_completion(client)
        except Exception as exc:
            logger.debug("[RuntimeManager] Suppressed: %s", exc)
        result["ready"] = (
            result["process"] and result["endpoint"] and result["modelLoaded"] and result["chatCompletion"]
        )
        self._last_health = result
        return result


class RuntimeManager:
    """
    统一 Runtime 管理核心（唯一入口）
    - 管理 Ollama（组合 EmbeddedOllamaManager）与 llama-server（LlamaServerRuntime）
    - API 层只能调用本类
    """

    def __init__(self):
        from app.core.ollama_manager import get_manager as _get_ollama_mgr
        self._ollama = _get_ollama_mgr()
        self._llama_server = LlamaServerRuntime()

    @property
    def ollama(self):
        return self._ollama

    @property
    def llama_server(self) -> LlamaServerRuntime:
        return self._llama_server

    async def start_runtime(self, runtime_name: str) -> bool:
        """启动指定 Runtime（ollama / llama_server）"""
        if runtime_name == "llama_server":
            return await self._llama_server.start()
        if runtime_name == "ollama":
            return await self._ollama.start_service()
        return False

    async def stop_runtime(self, runtime_name: str) -> None:
        """停止指定 Runtime"""
        if runtime_name == "llama_server":
            await self._llama_server.stop()
        elif runtime_name == "ollama":
            await self._ollama.stop_service()

    async def restart_runtime(self, runtime_name: str) -> bool:
        """重启指定 Runtime"""
        if runtime_name == "llama_server":
            return await self._llama_server.restart()
        if runtime_name == "ollama":
            await self._ollama.stop_service()
            return await self._ollama.start_service()
        return False

    async def get_status(self) -> dict:
        """获取全部 Runtime 状态"""
        ollama_health = await self._ollama.health_check()
        llama_status = await self._llama_server.status()
        return {
            "ollama": {
                "provider": "ollama",
                "state": (RuntimeState.READY if ollama_health.get("is_running") else RuntimeState.STOPPED).value,
                "isRunning": ollama_health.get("is_running", False),
                "pid": ollama_health.get("pid"),
                "baseUrl": self._ollama.base_url,
                "modelsDir": ollama_health.get("models_dir"),
            },
            "llama_server": llama_status,
        }

    async def health_check(self, runtime_name: str = "") -> dict:
        """健康检查（runtime_name 为空时检查全部）"""
        if runtime_name == "llama_server":
            return await self._llama_server.health_check()
        if runtime_name == "ollama":
            return {"is_running": await self._ollama.is_ollama_responding(use_cache=False)}
        return {
            "ollama": {"is_running": await self._ollama.is_ollama_responding(use_cache=False)},
            "llama_server": await self._llama_server.health_check(),
        }


# 全局单例
_runtime_manager: Optional[RuntimeManager] = None


def get_runtime_manager() -> RuntimeManager:
    """获取统一 Runtime 管理核心单例（API 层唯一入口）"""
    global _runtime_manager
    if _runtime_manager is None:
        _runtime_manager = RuntimeManager()
    return _runtime_manager

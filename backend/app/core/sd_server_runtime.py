"""
stable-diffusion.cpp (sd-server) 本地生图边车引擎运行时管理器

架构与 llama-server 完全同构：
  - 绿色免 Python 打包：二进制隔离存放在 backend/bin/sd-server/（不与 llama-server 的 ggml.dll 冲突）
  - 监听 127.0.0.1:18081，暴露 OpenAI 兼容接口 POST /v1/images/generations
  - 自动针对 ≤6.5GB 显存（如 GTX 1060 6GB）启用 --offload-to-cpu / --vae-on-cpu / --vae-tiling
  - 通过 <sd_cpp_extra_args>{...}</sd_cpp_extra_args> 透传 steps / cfg_scale / seed / negative_prompt
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import json
import logging
import os
import platform
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

SD_SERVER_HOST = "127.0.0.1"
SD_SERVER_PORT = int(os.environ.get("SD_SERVER_PORT", "18081"))
SD_SERVER_BASE_URL = f"http://{SD_SERVER_HOST}:{SD_SERVER_PORT}/v1"

# 推荐的 6GB 显存友好网文封面生图模型组合（均为开源可商 / 社区主流模型）
RECOMMENDED_SD_MODELS: List[Dict[str, Any]] = [
    {
        "id": "z_image_turbo_q4",
        "name": "Z-Image-Turbo (GGUF Q4)",
        "badge": "综合首选 · 8步极速",
        "license": "Apache 2.0 免费可商",
        "vram_required": "6 GB（GTX 1060 可跑）",
        "size": "约 6.4 GB（含 Qwen3-4B + VAE）",
        "best_for": "写实造景 / 盐言电影空镜 / 番茄七猫半写实",
        "description": "阿里通义开源 6B 模型，8 步极速出图，电影氛围与光影极强，原生理解中英文提示词。",
        "files": [
            {"role": "diffusion", "filename": "z_image_turbo-Q4_0.gguf", "note": "扩散主模型"},
            {"role": "llm", "filename": "Qwen3-4B-Q4_K_M.gguf", "note": "文本编码器（与 FLUX.2 Klein 共用）"},
            {"role": "vae", "filename": "ae.safetensors", "note": "VAE 解码器"},
        ],
        "default_steps": 8,
        "default_cfg": 1.0,
        "model_mode": "diffusion",
        "search_url": "https://modelscope.cn/models?name=z_image_turbo+gguf",
    },
    {
        "id": "flux2_klein_4b_q4",
        "name": "FLUX.2 [klein] 4B (GGUF Q4)",
        "badge": "速度最快 · 4步出图",
        "license": "Apache 2.0 免费可商",
        "vram_required": "4~6 GB（最省显存）",
        "size": "约 2.6 GB（共用 Qwen3-4B）",
        "best_for": "都市现实 / 科幻机甲 / 极简现代风格",
        "description": "Black Forest Labs 开源 4B 轻量化版本，仅需 4 步出图，在 6GB 显存上最轻快。",
        "files": [
            {"role": "diffusion", "filename": "flux-2-klein-4b-Q4_K_M.gguf", "note": "扩散主模型"},
            {"role": "llm", "filename": "Qwen3-4B-Q4_K_M.gguf", "note": "文本编码器（与 Z-Image 共用）"},
            {"role": "vae", "filename": "flux2_vae.safetensors", "note": "FLUX.2 VAE 解码器"},
        ],
        "default_steps": 4,
        "default_cfg": 1.0,
        "model_mode": "diffusion",
        "search_url": "https://modelscope.cn/models?name=flux+klein+4b+gguf",
    },
    {
        "id": "illustrious_xl_sdxl",
        "name": "Illustrious XL / 国风 SDXL",
        "badge": "二次元 & 古言人设专用",
        "license": "开源社区模型",
        "vram_required": "6 GB（自动开启分块卸载）",
        "size": "约 4.2~6.5 GB（单文件）",
        "best_for": "飞卢二次元 / 女频古言厚涂 / 仙侠人物",
        "description": "单文件 .safetensors / .gguf 开箱即用，古装仙侠美男美女与二次元漫剧立绘表现最稳。",
        "files": [
            {"role": "checkpoint", "filename": "illustriousXL_v10.safetensors", "note": "单文件整合权重"},
        ],
        "default_steps": 20,
        "default_cfg": 6.5,
        "model_mode": "checkpoint",
        "search_url": "https://modelscope.cn/models?name=Illustrious+XL",
    },
]


def sd_models_dir() -> Path:
    d = DATA_DIR / "sd_models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_sd_server_binary() -> Optional[Path]:
    """定位 sd-server 可执行文件（兼容开发源码目录与 Electron 打包目录）。"""
    exe_name = "sd-server.exe" if platform.system().lower() == "windows" else "sd-server"
    candidates: List[Path] = []
    env_bin = os.environ.get("SD_SERVER_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin))

    # 1. 开发源码目录：backend/bin/sd-server/sd-server.exe
    repo_backend = Path(__file__).resolve().parents[2]
    candidates.append(repo_backend / "bin" / "sd-server" / exe_name)
    candidates.append(repo_backend / "bin" / exe_name)

    # 2. 打包目录：resources/backend/bin/sd-server/sd-server.exe（含 PyInstaller 6 _internal 目录）
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "bin" / "sd-server" / exe_name)
        candidates.append(exe_dir / "_internal" / "bin" / "sd-server" / exe_name)
        candidates.append(exe_dir.parent / "backend" / "bin" / "sd-server" / exe_name)
        candidates.append(exe_dir.parent / "bin" / "sd-server" / exe_name)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "bin" / "sd-server" / exe_name)

    for c in candidates:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    return None


def _is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan_local_sd_models() -> Dict[str, Any]:
    """扫描本地生图模型目录（sd_models/），自动识别主模型、VAE 与文本编码器。"""
    mdir = sd_models_dir()
    main_models: List[Dict[str, Any]] = []
    vaes: List[Dict[str, Any]] = []
    text_encoders: List[Dict[str, Any]] = []

    exts = {".gguf", ".safetensors", ".ckpt"}
    for p in sorted(mdir.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        low = p.name.lower()
        size_mb = round(p.stat().st_size / (1024 * 1024), 1)
        entry = {
            "name": p.name,
            "path": str(p),
            "size_mb": size_mb,
            "ext": p.suffix.lower(),
        }
        if "vae" in low or low in ("ae.safetensors", "ae.sft"):
            vaes.append(entry)
        elif any(k in low for k in ("qwen3", "qwen2", "t5xxl", "clip_l", "clip_g", "umt5")):
            text_encoders.append(entry)
        else:
            is_diffusion = any(k in low for k in ("z_image", "z-image", "flux", "qwen-image", "chroma"))
            entry["model_mode"] = "diffusion" if is_diffusion else "checkpoint"
            main_models.append(entry)

    return {
        "models_dir": str(mdir),
        "main_models": main_models,
        "vaes": vaes,
        "text_encoders": text_encoders,
    }


def _detect_low_vram() -> bool:
    """探测是否属于 ≤6.5GB 显存（自动开启低显存卸载优化，防止 1060 6G 显存溢出）。"""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            shell=False,
            text=True,
            timeout=3,
        ).strip()
        first = out.splitlines()[0].strip()
        if first.isdigit():
            return int(first) <= 6800
    except Exception as exc:
        logger.debug("[sd-server] 显存探测失败，默认启用低显存优化: %s", exc)
    return True


class SDServerRuntime:
    """stable-diffusion.cpp sd-server 边车进程托管器（单例）。"""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._active_model: str = ""
        self._active_model_name: str = ""
        self._started_at: float = 0.0
        self._last_error: str = ""
        self._lock = asyncio.Lock()

    def is_running(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        return _is_port_open(SD_SERVER_HOST, SD_SERVER_PORT)

    def status(self) -> Dict[str, Any]:
        bin_path = find_sd_server_binary()
        vulkan_ready = bool(bin_path and (bin_path.parent / "ggml-vulkan.dll").is_file()) if platform.system().lower() == "windows" else bool(bin_path)
        scanned = scan_local_sd_models()
        running = self.is_running()
        if not running and self._proc is not None and self._proc.poll() is not None:
            self._proc = None
        return {
            "available": bin_path is not None,
            "binary_path": str(bin_path) if bin_path else "",
            "vulkan_ready": vulkan_ready,
            "backend": "Vulkan GPU" if vulkan_ready else "CPU",
            "running": running,
            "pid": self._proc.pid if (self._proc and self._proc.poll() is None) else None,
            "port": SD_SERVER_PORT,
            "base_url": SD_SERVER_BASE_URL,
            "active_model": self._active_model,
            "active_model_name": self._active_model_name,
            "uptime_s": int(time.time() - self._started_at) if (running and self._started_at) else 0,
            "low_vram_recommended": _detect_low_vram(),
            "last_error": self._last_error,
            "models_dir": scanned["models_dir"],
            "scanned_models": scanned["main_models"],
            "vaes": scanned["vaes"],
            "text_encoders": scanned["text_encoders"],
            "recommended_models": RECOMMENDED_SD_MODELS,
        }

    async def start(
        self,
        model_path: str,
        *,
        vae_path: str = "",
        llm_path: str = "",
        low_vram: Optional[bool] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            bin_path = find_sd_server_binary()
            if not bin_path:
                self._last_error = "未找到 sd-server 可执行文件"
                return {"success": False, "error": self._last_error}

            mp = Path((model_path or "").strip())
            if not mp.is_file():
                self._last_error = f"模型文件不存在：{model_path}"
                return {"success": False, "error": self._last_error}

            # 如果已启动其他模型，先优雅关闭
            if self._proc is not None and self._proc.poll() is None:
                self._stop_sync()

            low_name = mp.name.lower()
            is_diffusion = any(k in low_name for k in ("z_image", "z-image", "flux", "qwen-image", "chroma"))

            cmd: List[str] = [
                str(bin_path),
                "--listen-ip", SD_SERVER_HOST,
                "--listen-port", str(SD_SERVER_PORT),
            ]
            if is_diffusion:
                cmd.extend(["--diffusion-model", str(mp)])
            else:
                cmd.extend(["-m", str(mp)])

            if vae_path and Path(vae_path).is_file():
                cmd.extend(["--vae", str(vae_path)])
            if llm_path and Path(llm_path).is_file():
                cmd.extend(["--llm", str(llm_path)])

            use_low_vram = _detect_low_vram() if low_vram is None else bool(low_vram)
            if use_low_vram:
                cmd.extend(["--offload-to-cpu", "--vae-on-cpu", "--vae-tiling"])

            creationflags = subprocess.CREATE_NO_WINDOW if platform.system().lower() == "windows" else 0
            try:
                self._last_error = ""
                logger.info("[sd-server] 启动本地生图引擎: %s", " ".join(cmd))
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(bin_path.parent),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    creationflags=creationflags,
                )
            except Exception as exc:
                self._last_error = f"拉起 sd-server 失败：{exc}"
                return {"success": False, "error": self._last_error}

            # 等待端口就绪（最长 45 秒，大模型加载需时间）
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    out = ""
                    try:
                        raw = self._proc.stdout.read() if self._proc.stdout else b""
                        out = raw.decode("utf-8", errors="ignore")[-400:]
                    except Exception as exc:
                        logger.debug("[sd-server] 读取退出输出失败: %s", exc)
                    self._last_error = f"sd-server 启动后提前退出（code={self._proc.returncode}）：{out or '请确认模型与配套 VAE/编码器完整'}"
                    self._proc = None
                    return {"success": False, "error": self._last_error}
                if _is_port_open(SD_SERVER_HOST, SD_SERVER_PORT, timeout=0.4):
                    self._active_model = str(mp)
                    self._active_model_name = mp.name
                    self._started_at = time.time()
                    return {"success": True, "status": self.status()}
                await asyncio.sleep(0.5)

            self._last_error = "sd-server 启动超时（45s），可能模型文件较大或显存不足"
            self._stop_sync()
            return {"success": False, "error": self._last_error}

    def _stop_sync(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
        except Exception as exc:
            logger.debug("[sd-server] 停止进程异常: %s", exc)
        finally:
            self._proc = None
            self._active_model = ""
            self._active_model_name = ""
            self._started_at = 0.0

    async def stop(self) -> Dict[str, Any]:
        async with self._lock:
            self._stop_sync()
            return {"success": True, "status": self.status()}

    async def generate_image(
        self,
        prompt: str,
        *,
        negative_prompt: str = "",
        width: int = 600,
        height: int = 800,
        steps: Optional[int] = None,
        cfg_scale: Optional[float] = None,
        seed: Optional[int] = None,
    ) -> bytes:
        """调用 sd-server OpenAI 兼容 /v1/images/generations 接口并返回 PNG 字节。"""
        if not self.is_running():
            raise RuntimeError("本地生图引擎 (sd-server) 尚未启动，请先在「本地推理引擎」页启动生图模型")

        # 尺寸对齐到 64 的倍数（扩散模型硬要求）
        w = max(256, min(1536, (int(width) // 64) * 64))
        h = max(256, min(1536, (int(height) // 64) * 64))

        extra_args: Dict[str, Any] = {}
        if seed is not None:
            extra_args["seed"] = int(seed)
        if steps is not None:
            extra_args["steps"] = int(steps)
        else:
            low = (self._active_model_name or "").lower()
            if "klein" in low:
                extra_args["steps"] = 4
            elif "turbo" in low or "z_image" in low or "z-image" in low:
                extra_args["steps"] = 8
        if cfg_scale is not None:
            extra_args["cfg_scale"] = float(cfg_scale)
        elif any(k in (self._active_model_name or "").lower() for k in ("turbo", "z_image", "z-image", "flux")):
            extra_args["cfg_scale"] = 1.0
        if negative_prompt:
            extra_args["negative_prompt"] = negative_prompt

        final_prompt = prompt.strip()
        if extra_args:
            final_prompt = f"{final_prompt} <sd_cpp_extra_args>{json.dumps(extra_args, ensure_ascii=False)}</sd_cpp_extra_args>"

        payload = {
            "prompt": final_prompt,
            "n": 1,
            "size": f"{w}x{h}",
            "response_format": "b64_json",
        }
        async with httpx.AsyncClient(timeout=300.0) as client:
            resp = await client.post(f"{SD_SERVER_BASE_URL}/images/generations", json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"sd-server 生图失败（HTTP {resp.status_code}）：{resp.text[:300]}")
            data = resp.json()
            items = data.get("data") or []
            if not items or not items[0].get("b64_json"):
                raise RuntimeError("sd-server 未返回有效图像数据")
            return base64.b64decode(items[0]["b64_json"])


_SD_RUNTIME = SDServerRuntime()
atexit.register(_SD_RUNTIME._stop_sync)


def get_sd_runtime() -> SDServerRuntime:
    return _SD_RUNTIME

"""
stable-diffusion.cpp (sd-server) 本地生图边车引擎运行时管理器

架构与 llama-server 完全同构：
  - 绿色免 Python 打包：二进制隔离存放在可写目录（开发态 backend/bin/sd-server/，打包态 DATA_DIR/sd_server_bin/）
  - 支持首次按需下载 CUDA / Vulkan / CPU 官方二进制（带 SHA-256 校验与断点续传）
  - 支持三档推荐生图模型直链下载（ModelScope 实测可达 + SHA-256 + 断点续传 + 共用 Qwen3-4B 跳过）
  - 监听 127.0.0.1:18081，暴露 OpenAI 兼容接口 POST /v1/images/generations
  - 启动超时按模型分档（90~120s）+ /v1/models 健康探测 + 三级 OOM 自动降档自愈
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import hashlib
import json
import logging
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

import httpx

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

SD_SERVER_HOST = "127.0.0.1"
SD_SERVER_PORT = int(os.environ.get("SD_SERVER_PORT", "18081"))
SD_SERVER_BASE_URL = f"http://{SD_SERVER_HOST}:{SD_SERVER_PORT}/v1"

# stable-diffusion.cpp 官方 Windows x64 发行版按需下载清单（实测 GitHub Releases API digest）
SD_BINARY_RELEASE_TAG = "master-1202-825c96f"
SD_BINARY_MANIFEST: Dict[str, Dict[str, Any]] = {
    "vulkan": {
        "id": "vulkan",
        "label": "Vulkan GPU（推荐 · 仅 31 MB，兼容 N 卡/A 卡/核显）",
        "backend_name": "Vulkan GPU",
        "archives": [
            {
                "filename": "sd-master-825c96f-bin-win-vulkan-x64.zip",
                "url": "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1202-825c96f/sd-master-825c96f-bin-win-vulkan-x64.zip",
                "size": 32512225,
                "sha256": "0b856088d958a88bc0abcd974b2a2e018c1967cd0414fecd4107e2af6e3156ee",
            }
        ],
    },
    "cuda": {
        "id": "cuda",
        "label": "CUDA 12 GPU（NVIDIA 显卡满血加速 · 约 947 MB）",
        "backend_name": "CUDA GPU",
        "archives": [
            {
                "filename": "sd-master-825c96f-bin-win-cuda12-x64.zip",
                "url": "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1202-825c96f/sd-master-825c96f-bin-win-cuda12-x64.zip",
                "size": 429643071,
                "sha256": "082c34c77d091c05c8d4009dda274efb934690a25be624e7d5e8fcf034d65bd1",
            },
            {
                "filename": "cudart-sd-bin-win-cu12-x64.zip",
                "url": "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1202-825c96f/cudart-sd-bin-win-cu12-x64.zip",
                "size": 563452046,
                "sha256": "fe20366827d357c00797eebb58244dddab7fd9a348d70090c3871004c320f38d",
            },
        ],
    },
    "cpu": {
        "id": "cpu",
        "label": "CPU 通用模式（无独立显卡兜底 · 约 20 MB）",
        "backend_name": "CPU",
        "archives": [
            {
                "filename": "sd-master-825c96f-bin-win-cpu-x64.zip",
                "url": "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1202-825c96f/sd-master-825c96f-bin-win-cpu-x64.zip",
                "size": 20481330,
                "sha256": "999c719c181b11be4297de52a4ebd53b4d551ee60e3c0e50e860c4f5cd37abbd",
            }
        ],
    },
}

# 推荐显存分档封面生图模型组合（ModelScope 文件直链 + 精确大小 + SHA-256，均实测 HTTP 206）
RECOMMENDED_SD_MODELS: List[Dict[str, Any]] = [
    {
        "id": "flux2_klein_4b_q4",
        "name": "FLUX.2 [klein] 4B (GGUF Q4)",
        "badge": "6G 显存首选 · 4步极速",
        "license": "Apache 2.0 免费可商",
        "vram_required": "4~6 GB（最省显存）",
        "min_vram_mb": 4096,
        "recommended_resolution": "768x1024",
        "size": "约 5.1 GB（含共用 Qwen3-4B + VAE）",
        "best_for": "都市现实 / 科幻机甲 / 6GB 显卡主力封面",
        "description": "4B 轻量化扩散模型，仅需 4 步极速出图，在 6GB 显存（如 GTX 1060）上最轻快稳定。",
        "files": [
            {
                "role": "diffusion",
                "filename": "flux-2-klein-4b-Q4_K_M.gguf",
                "note": "扩散主模型",
                "url": "https://modelscope.cn/models/unsloth/FLUX.2-klein-4B-GGUF/resolve/master/flux-2-klein-4b-Q4_K_M.gguf",
                "size": 2604311104,
                "sha256": "0b25d143c8469b342bc5af3bce92b783bf6b0636d285f7b2f75e38af63af9a15",
            },
            {
                "role": "llm",
                "filename": "Qwen3-4B-Q4_K_M.gguf",
                "note": "文本编码器（与 Z-Image 共用，只需下载一次）",
                "url": "https://modelscope.cn/models/Qwen/Qwen3-4B-GGUF/resolve/master/Qwen3-4B-Q4_K_M.gguf",
                "size": 2497280256,
                "sha256": "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
            },
            {
                "role": "vae",
                "filename": "flux2-vae.safetensors",
                "note": "FLUX.2 VAE 解码器",
                "url": "https://modelscope.cn/models/Comfy-Org/flux2-dev/resolve/master/split_files/vae/flux2-vae.safetensors",
                "size": 336213556,
                "sha256": "d64f3a68e1cc4f9f4e29b6e0da38a0204fe9a49f2d4053f0ec1fa1ca02f9c4b5",
            },
        ],
        "default_steps": 4,
        "default_cfg": 1.0,
        "model_mode": "diffusion",
        "search_url": "https://modelscope.cn/models/unsloth/FLUX.2-klein-4B-GGUF",
    },
    {
        "id": "z_image_turbo_q4",
        "name": "Z-Image-Turbo (GGUF Q4)",
        "badge": "8G 显存首选 · 8步均衡",
        "license": "Apache 2.0 免费可商",
        "vram_required": "6~8 GB（GTX 1060 可跑，8G 更佳）",
        "min_vram_mb": 6144,
        "recommended_resolution": "832x1216",
        "size": "约 6.1 GB（含共用 Qwen3-4B + VAE）",
        "best_for": "写实造景 / 盐言电影空镜 / 番茄七猫半写实",
        "description": "阿里通义开源 6B 模型，8 步极速出图，电影氛围与光影极强，原生理解中英文提示词。",
        "files": [
            {
                "role": "diffusion",
                "filename": "z_image_turbo-Q4_0.gguf",
                "note": "扩散主模型",
                "url": "https://modelscope.cn/models/leejet/Z-Image-Turbo-GGUF/resolve/master/z_image_turbo-Q4_0.gguf",
                "size": 3683370944,
                "sha256": "2bc57986874c84f7ec6d02d9d7070a53b0029954a0e38a6e1342eb91095572f5",
            },
            {
                "role": "llm",
                "filename": "Qwen3-4B-Q4_K_M.gguf",
                "note": "文本编码器（与 FLUX.2 Klein 共用，只需下载一次）",
                "url": "https://modelscope.cn/models/Qwen/Qwen3-4B-GGUF/resolve/master/Qwen3-4B-Q4_K_M.gguf",
                "size": 2497280256,
                "sha256": "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
            },
            {
                "role": "vae",
                "filename": "ae.safetensors",
                "note": "VAE 解码器",
                "url": "https://modelscope.cn/models/Comfy-Org/z_image_turbo/resolve/master/split_files/vae/ae.safetensors",
                "size": 335304388,
                "sha256": "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38",
            },
        ],
        "default_steps": 8,
        "default_cfg": 1.0,
        "model_mode": "diffusion",
        "search_url": "https://modelscope.cn/models/leejet/Z-Image-Turbo-GGUF",
    },
    {
        "id": "illustrious_xl_sdxl",
        "name": "Illustrious XL / 国风 SDXL",
        "badge": "12G 显存首选 · 二次元古言",
        "license": "开源社区模型",
        "vram_required": "8~12 GB（6G 自动分块卸载）",
        "min_vram_mb": 8192,
        "recommended_resolution": "1024x1536",
        "size": "约 6.5 GB（单文件开箱即用）",
        "best_for": "飞卢二次元 / 女频古言厚涂 / 仙侠人物",
        "description": "单文件 .safetensors 开箱即用，古装仙侠美男美女与二次元漫剧立绘表现最稳。",
        "files": [
            {
                "role": "checkpoint",
                "filename": "Illustrious-XL-v0.1.safetensors",
                "note": "单文件整合权重",
                "url": "https://modelscope.cn/models/AI-ModelScope/Illustrious-xl-early-release-v0/resolve/master/Illustrious-XL-v0.1.safetensors",
                "size": 6938040760,
                "sha256": "3e15ba00387db678ab4a099f75771c4f5ac67fda9e7100a01d263eaf30145aa9",
            },
        ],
        "default_steps": 20,
        "default_cfg": 6.5,
        "model_mode": "checkpoint",
        "search_url": "https://modelscope.cn/models/AI-ModelScope/Illustrious-xl-early-release-v0",
    },
]

_OOM_KEYWORDS = (
    "out of memory",
    "cuda out of memory",
    "vk_error_out_of_device_memory",
    "failed to allocate",
    "not enough memory",
    "bad_alloc",
    "ggml_backend_cuda_buffer",
    "ggml_backend_vk_buffer",
    "cublas_status_alloc_failed",
)

_GPU_CACHE_LOCK = threading.Lock()
_GPU_CACHE_AT: float = 0.0
_GPU_CACHE_VAL: Optional[Dict[str, Any]] = None


def sd_models_dir() -> Path:
    d = DATA_DIR / "sd_models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sd_server_bin_dir() -> Path:
    """返回可写的 sd-server 二进制安装目录。"""
    if getattr(sys, "frozen", False):
        d = DATA_DIR / "sd_server_bin"
    else:
        d = Path(__file__).resolve().parents[2] / "bin" / "sd-server"
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_sd_server_binary() -> Optional[Path]:
    """定位 sd-server 可执行文件（兼容按需下载目录、开发源码目录与 Electron 打包目录）。"""
    exe_name = "sd-server.exe" if platform.system().lower() == "windows" else "sd-server"
    candidates: List[Path] = []
    env_bin = os.environ.get("SD_SERVER_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin))

    # 1. 按需下载的可写数据目录
    candidates.append(DATA_DIR / "sd_server_bin" / exe_name)

    # 2. 开发源码目录：backend/bin/sd-server/sd-server.exe
    repo_backend = Path(__file__).resolve().parents[2]
    candidates.append(repo_backend / "bin" / "sd-server" / exe_name)
    candidates.append(repo_backend / "bin" / exe_name)

    # 3. 打包目录：resources/backend/bin/sd-server/sd-server.exe（含 PyInstaller 6 _internal 目录）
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


async def _probe_sd_server_ready(port: int = SD_SERVER_PORT) -> bool:
    """探测 sd-server HTTP /v1/models 是否真正就绪（避免仅端口打开但模型尚未加载完成）。"""
    if not _is_port_open(SD_SERVER_HOST, port, timeout=0.35):
        return False
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"http://{SD_SERVER_HOST}:{port}/v1/models")
            if resp.status_code < 500:
                return True
    except Exception as exc:
        logger.debug("[sd-server] /v1/models 探针暂未就绪: %s", exc)
    return False


def detect_gpu_profile(*, force_refresh: bool = False) -> Dict[str, Any]:
    """探测本机显卡与显存分档，返回推荐二进制档位与推荐生图模型 ID。"""
    global _GPU_CACHE_AT, _GPU_CACHE_VAL
    now = time.monotonic()
    with _GPU_CACHE_LOCK:
        if not force_refresh and _GPU_CACHE_VAL is not None and (now - _GPU_CACHE_AT) < 60.0:
            return dict(_GPU_CACHE_VAL)

    gpu_name = ""
    vram_mb = 0
    has_nvidia = False
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if platform.system().lower() == "windows" else 0
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            shell=False,
            text=True,
            timeout=3,
            creationflags=creationflags,
        ).strip()
        if out:
            parts = [p.strip() for p in out.splitlines()[0].split(",")]
            if parts:
                gpu_name = parts[0]
                has_nvidia = True
            if len(parts) >= 2 and parts[1].isdigit():
                vram_mb = int(parts[1])
    except Exception as exc:
        logger.debug("[sd-server] nvidia-smi 探测失败，按低显存保守策略处理: %s", exc)

    low_vram_recommended = True if vram_mb <= 0 else (vram_mb <= 6800)
    if vram_mb >= 11500:
        recommended_model_id = "illustrious_xl_sdxl"
        recommended_resolution = "1024x1536"
        vram_tier = "12GB+"
    elif vram_mb >= 7500:
        recommended_model_id = "z_image_turbo_q4"
        recommended_resolution = "832x1216"
        vram_tier = "8GB"
    else:
        recommended_model_id = "flux2_klein_4b_q4"
        recommended_resolution = "768x1024"
        vram_tier = "6GB"

    # Windows 下 NVIDIA 显卡推荐 CUDA（用户也可手动选轻量的 Vulkan 31MB）；非 N 卡推荐 Vulkan；其余 CPU
    if has_nvidia:
        recommended_binary_variant = "cuda"
    elif platform.system().lower() == "windows":
        recommended_binary_variant = "vulkan"
    else:
        recommended_binary_variant = "cpu"

    profile = {
        "gpu_name": gpu_name,
        "vram_mb": vram_mb,
        "vram_tier": vram_tier,
        "has_nvidia": has_nvidia,
        "low_vram_recommended": low_vram_recommended,
        "recommended_binary_variant": recommended_binary_variant,
        "recommended_model_id": recommended_model_id,
        "recommended_resolution": recommended_resolution,
    }
    with _GPU_CACHE_LOCK:
        _GPU_CACHE_AT = now
        _GPU_CACHE_VAL = dict(profile)
    return profile


def _detect_low_vram() -> bool:
    """兼容既有接口：探测是否属于 ≤6.8GB 低显存。"""
    return bool(detect_gpu_profile().get("low_vram_recommended", True))


def _is_file_installed(mdir: Path, filename: str, expected_size: int = 0) -> bool:
    """判断模型文件是否已完整落盘（兼容子目录）。"""
    direct = mdir / filename
    candidates = [direct] if direct.is_file() else [p for p in mdir.rglob(filename) if p.is_file()]
    for p in candidates:
        try:
            st_size = p.stat().st_size
            if expected_size > 0:
                if st_size == expected_size:
                    return True
            elif st_size > 1024 * 1024:
                return True
        except OSError:
            continue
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


def _enrich_recommended_models(mdir: Path, recommended_model_id: str) -> List[Dict[str, Any]]:
    """为推荐模型清单补充每件文件的本地已装状态，便于前端一键下载/补齐。"""
    enriched: List[Dict[str, Any]] = []
    for rec in RECOMMENDED_SD_MODELS:
        files_out: List[Dict[str, Any]] = []
        installed_count = 0
        missing_files: List[str] = []
        for f in rec.get("files", []):
            fname = str(f.get("filename", ""))
            expected_size = int(f.get("size", 0) or 0)
            installed = _is_file_installed(mdir, fname, expected_size)
            if installed:
                installed_count += 1
            else:
                missing_files.append(fname)
            files_out.append({**f, "installed": installed})
        enriched.append(
            {
                **rec,
                "files": files_out,
                "installed_count": installed_count,
                "total_files": len(files_out),
                "is_complete": len(files_out) > 0 and installed_count == len(files_out),
                "missing_files": missing_files,
                "recommended_for_gpu": rec["id"] == recommended_model_id,
            }
        )
    return enriched


def _sha256_file(path: Path, cancel_event: Optional[threading.Event] = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("下载已取消")
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> List[str]:
    """安全解压 zip 中的可执行文件与动态库到 target_dir（防路径穿越）。"""
    extracted: List[str] = []
    target_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            name = Path(member.filename).name
            if not name or name in (".", ".."):
                continue
            low = name.lower()
            if not (low.endswith(".exe") or low.endswith(".dll") or low.endswith(".so") or low.endswith(".dylib") or low == "sd-server"):
                continue
            dest = target_dir / name
            tmp_dest = target_dir / f"{name}.tmp"
            with zf.open(member, "r") as src, tmp_dest.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            tmp_dest.replace(dest)
            extracted.append(name)
    return extracted


def _is_oom_text(text: str) -> bool:
    import re as _re
    low = (text or "").lower()
    if any(k in low for k in _OOM_KEYWORDS):
        return True
    return bool(_re.search(r"\boom\b", low))


def _startup_timeout_for(model_name: str, low_vram: bool) -> float:
    low = (model_name or "").lower()
    if "klein" in low:
        return 90.0
    if "z_image" in low or "z-image" in low or "turbo" in low:
        return 120.0
    return 120.0


def _model_weight_rank(model_name: str) -> int:
    """按显存占用排序（越大越重）：XL(3) > Z-Image(2) > Klein(1) > 其他(2)。"""
    low = (model_name or "").lower()
    if "klein" in low:
        return 1
    if "z_image" in low or "z-image" in low or "turbo" in low:
        return 2
    if "xl" in low or "illustrious" in low or "sdxl" in low:
        return 3
    return 2


def _match_companion_files(model_path: Path, scanned: Dict[str, Any]) -> Tuple[str, str]:
    """为指定主模型自动匹配合适的 VAE 与文本编码器路径。"""
    low = model_path.name.lower()
    vae_path = ""
    llm_path = ""
    vaes = scanned.get("vaes") or []
    llms = scanned.get("text_encoders") or []

    if "klein" in low:
        for v in vaes:
            if "flux2" in v["name"].lower():
                vae_path = v["path"]
                break
        if not vae_path and vaes:
            vae_path = vaes[0]["path"]
        for l in llms:
            if "qwen3" in l["name"].lower():
                llm_path = l["path"]
                break
    elif "z_image" in low or "z-image" in low or "turbo" in low:
        for v in vaes:
            if v["name"].lower() in ("ae.safetensors", "ae.sft"):
                vae_path = v["path"]
                break
        if not vae_path and vaes:
            vae_path = vaes[0]["path"]
        for l in llms:
            if "qwen3" in l["name"].lower():
                llm_path = l["path"]
                break
    return vae_path, llm_path


class SDDownloadManager:
    """sd-server 二进制与生图模型断点续传下载器（单任务后台线程，带 SHA-256 校验）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict[str, Any] = self._idle_state()

    @staticmethod
    def _idle_state() -> Dict[str, Any]:
        return {
            "active": False,
            "kind": "",
            "target_id": "",
            "stage": "idle",
            "message": "",
            "current_file": "",
            "file_index": 0,
            "file_total": 0,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "speed_bps": 0,
            "error": "",
            "updated_at": 0.0,
        }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)
            self._state["updated_at"] = time.time()

    def is_busy(self) -> bool:
        with self._lock:
            return bool(self._state.get("active"))

    def cancel(self) -> Dict[str, Any]:
        with self._lock:
            if not self._state.get("active"):
                return dict(self._state)
        self._cancel.set()
        self._update(stage="cancelling", message="正在取消下载…")
        return self.snapshot()

    def start_binary_download(self, variant: str = "auto") -> Dict[str, Any]:
        with self._lock:
            if self._state.get("active"):
                return {"success": False, "error": "已有下载任务正在进行，请稍候或先取消当前任务", "download": dict(self._state)}
            if variant == "auto" or not variant:
                variant = str(detect_gpu_profile().get("recommended_binary_variant", "vulkan"))
            spec = SD_BINARY_MANIFEST.get(variant)
            if not spec:
                return {"success": False, "error": f"不支持的引擎档位：{variant}", "download": dict(self._state)}

            self._cancel.clear()
            archives = spec["archives"]
            total_bytes = sum(int(a.get("size", 0) or 0) for a in archives)
            self._state = {
                **self._idle_state(),
                "active": True,
                "kind": "binary",
                "target_id": variant,
                "stage": "downloading",
                "message": f"正在下载本地生图引擎（{spec['backend_name']}）…",
                "file_total": len(archives),
                "total_bytes": total_bytes,
                "updated_at": time.time(),
            }
            self._thread = threading.Thread(
                target=self._run_binary_download,
                args=(variant, spec),
                daemon=True,
                name=f"sd-bin-dl-{variant}",
            )
            self._thread.start()
            return {"success": True, "download": dict(self._state)}

    def start_model_download(self, model_id: str) -> Dict[str, Any]:
        with self._lock:
            if self._state.get("active"):
                return {"success": False, "error": "已有下载任务正在进行，请稍候或先取消当前任务", "download": dict(self._state)}
            rec = next((r for r in RECOMMENDED_SD_MODELS if r["id"] == model_id), None)
            if not rec:
                return {"success": False, "error": f"未找到推荐模型：{model_id}", "download": dict(self._state)}

            self._cancel.clear()
            files = rec["files"]
            total_bytes = sum(int(f.get("size", 0) or 0) for f in files)
            self._state = {
                **self._idle_state(),
                "active": True,
                "kind": "model",
                "target_id": model_id,
                "stage": "downloading",
                "message": f"准备下载 {rec['name']}…",
                "file_total": len(files),
                "total_bytes": total_bytes,
                "updated_at": time.time(),
            }
            self._thread = threading.Thread(
                target=self._run_model_download,
                args=(rec,),
                daemon=True,
                name=f"sd-model-dl-{model_id}",
            )
            self._thread.start()
            return {"success": True, "download": dict(self._state)}

    def _download_one_file(
        self,
        *,
        url: str,
        dest: Path,
        expected_size: int,
        expected_sha256: str,
        base_completed_bytes: int,
        overall_total_bytes: int,
        file_index: int,
        file_total: int,
        display_name: str,
    ) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        existing_part = part.stat().st_size if part.is_file() else 0
        if expected_size > 0 and existing_part > expected_size:
            part.unlink(missing_ok=True)
            existing_part = 0

        headers: Dict[str, str] = {"User-Agent": "LibaiDesktop/1.0 (sd-downloader)"}
        if existing_part > 0:
            headers["Range"] = f"bytes={existing_part}-"

        self._update(
            stage="downloading",
            current_file=display_name,
            file_index=file_index,
            file_total=file_total,
            message=f"正在下载 {display_name}（{file_index}/{file_total}）…",
        )

        last_ts = time.monotonic()
        last_bytes = existing_part
        downloaded_for_file = existing_part

        with httpx.Client(timeout=httpx.Timeout(connect=20.0, read=60.0, write=30.0, pool=20.0), follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 416 and expected_size > 0 and existing_part == expected_size:
                    pass
                elif resp.status_code in (200, 206):
                    mode = "ab" if (resp.status_code == 206 and existing_part > 0) else "wb"
                    if mode == "wb":
                        downloaded_for_file = 0
                        last_bytes = 0
                    with part.open(mode) as fh:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                            if self._cancel.is_set():
                                raise InterruptedError("下载已取消")
                            if not chunk:
                                continue
                            fh.write(chunk)
                            downloaded_for_file += len(chunk)
                            now = time.monotonic()
                            if (now - last_ts) >= 0.4:
                                dt = max(0.05, now - last_ts)
                                speed = int((downloaded_for_file - last_bytes) / dt)
                                total_done = base_completed_bytes + downloaded_for_file
                                pct = round(min(99.5, (total_done / overall_total_bytes) * 100.0), 1) if overall_total_bytes > 0 else 0.0
                                self._update(
                                    downloaded_bytes=total_done,
                                    percent=pct,
                                    speed_bps=max(0, speed),
                                )
                                last_ts = now
                                last_bytes = downloaded_for_file
                else:
                    raise RuntimeError(f"下载失败（HTTP {resp.status_code}），请稍后重试")

        if expected_size > 0 and part.stat().st_size != expected_size:
            raise RuntimeError(f"{display_name} 文件大小校验失败（期望 {expected_size} B，实际 {part.stat().st_size} B）")

        if expected_sha256:
            self._update(stage="verifying", message=f"正在校验 {display_name} 完整性（SHA-256）…", speed_bps=0)
            actual_hash = _sha256_file(part, cancel_event=self._cancel)
            if actual_hash != expected_sha256.lower():
                part.unlink(missing_ok=True)
                raise RuntimeError(f"{display_name} 完整性校验未通过，已清理损坏缓存，请重新下载")

        part.replace(dest)

    def _run_binary_download(self, variant: str, spec: Dict[str, Any]) -> None:
        bin_dir = sd_server_bin_dir()
        cache_dir = DATA_DIR / "sd_downloads"
        cache_dir.mkdir(parents=True, exist_ok=True)
        archives = spec["archives"]
        overall_total = sum(int(a.get("size", 0) or 0) for a in archives)
        completed_bytes = 0
        try:
            for idx, arc in enumerate(archives, start=1):
                if self._cancel.is_set():
                    raise InterruptedError("下载已取消")
                zip_dest = cache_dir / arc["filename"]
                arc_size = int(arc.get("size", 0) or 0)
                arc_sha = str(arc.get("sha256", "") or "")
                need_dl = True
                if zip_dest.is_file() and (arc_size == 0 or zip_dest.stat().st_size == arc_size):
                    if not arc_sha or _sha256_file(zip_dest, cancel_event=self._cancel) == arc_sha.lower():
                        need_dl = False
                if need_dl:
                    self._download_one_file(
                        url=arc["url"],
                        dest=zip_dest,
                        expected_size=arc_size,
                        expected_sha256=arc_sha,
                        base_completed_bytes=completed_bytes,
                        overall_total_bytes=overall_total,
                        file_index=idx,
                        file_total=len(archives),
                        display_name=arc["filename"],
                    )
                completed_bytes += arc_size
                self._update(
                    stage="extracting",
                    message=f"正在解压 {arc['filename']}…",
                    downloaded_bytes=completed_bytes,
                    speed_bps=0,
                )
                _safe_extract_zip(zip_dest, bin_dir)

            bin_found = find_sd_server_binary()
            if not bin_found:
                raise RuntimeError("解压完成但未找到 sd-server 可执行文件，请尝试切换其他档位重新下载")
            if platform.system().lower() == "windows" and not (bin_found.parent / "stable-diffusion.dll").is_file():
                logger.warning("[sd-server] 解压目录缺少 stable-diffusion.dll，请留意运行日志")

            self._update(
                active=False,
                stage="done",
                percent=100.0,
                downloaded_bytes=overall_total,
                speed_bps=0,
                error="",
                message=f"本地生图引擎（{spec['backend_name']}）安装完成",
            )
        except InterruptedError:
            self._update(active=False, stage="cancelled", speed_bps=0, message="下载已取消", error="")
        except Exception as exc:
            logger.warning("[sd-server] 引擎下载失败 (%s): %s", variant, exc)
            self._update(active=False, stage="error", speed_bps=0, error=str(exc), message=f"引擎下载失败：{exc}")

    def _run_model_download(self, rec: Dict[str, Any]) -> None:
        mdir = sd_models_dir()
        files = rec["files"]
        overall_total = sum(int(f.get("size", 0) or 0) for f in files)
        completed_bytes = 0
        try:
            for idx, f in enumerate(files, start=1):
                if self._cancel.is_set():
                    raise InterruptedError("下载已取消")
                fname = str(f["filename"])
                fsize = int(f.get("size", 0) or 0)
                fsha = str(f.get("sha256", "") or "")
                furl = str(f.get("url", "") or "")
                dest = mdir / fname

                if _is_file_installed(mdir, fname, fsize):
                    completed_bytes += fsize
                    pct = round(min(99.5, (completed_bytes / overall_total) * 100.0), 1) if overall_total > 0 else 0.0
                    self._update(
                        current_file=fname,
                        file_index=idx,
                        downloaded_bytes=completed_bytes,
                        percent=pct,
                        message=f"{fname} 已存在，跳过（{idx}/{len(files)}）",
                    )
                    continue

                if not furl:
                    raise RuntimeError(f"{fname} 缺少直链下载地址")

                self._download_one_file(
                    url=furl,
                    dest=dest,
                    expected_size=fsize,
                    expected_sha256=fsha,
                    base_completed_bytes=completed_bytes,
                    overall_total_bytes=overall_total,
                    file_index=idx,
                    file_total=len(files),
                    display_name=fname,
                )
                completed_bytes += fsize

            self._update(
                active=False,
                stage="done",
                percent=100.0,
                downloaded_bytes=overall_total,
                speed_bps=0,
                error="",
                message=f"{rec['name']} 已全部下载并校验完成",
            )
        except InterruptedError:
            self._update(active=False, stage="cancelled", speed_bps=0, message="下载已取消", error="")
        except Exception as exc:
            logger.warning("[sd-server] 模型下载失败 (%s): %s", rec["id"], exc)
            self._update(active=False, stage="error", speed_bps=0, error=str(exc), message=f"模型下载失败：{exc}")


class SDServerRuntime:
    """stable-diffusion.cpp sd-server 边车进程托管器（单例）。"""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._active_model: str = ""
        self._active_model_name: str = ""
        self._active_vae: str = ""
        self._active_llm: str = ""
        self._active_low_vram: bool = True
        self._started_at: float = 0.0
        self._last_error: str = ""
        self._log_tail: Deque[str] = deque(maxlen=200)
        self._log_lock = threading.Lock()
        self._lock = asyncio.Lock()
        self._downloader = SDDownloadManager()

    def _drain_proc_output(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                if not raw:
                    break
                line = raw.decode("utf-8", errors="ignore").rstrip()
                if line:
                    with self._log_lock:
                        self._log_tail.append(line)
        except Exception as exc:
            logger.debug("[sd-server] 读取进程日志结束: %s", exc)

    def _recent_logs(self, lines: int = 30) -> str:
        with self._log_lock:
            return "\n".join(list(self._log_tail)[-lines:])

    def is_running(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        return _is_port_open(SD_SERVER_HOST, SD_SERVER_PORT)

    def download_status(self) -> Dict[str, Any]:
        return self._downloader.snapshot()

    def start_binary_download(self, variant: str = "auto") -> Dict[str, Any]:
        return self._downloader.start_binary_download(variant)

    def start_model_download(self, model_id: str) -> Dict[str, Any]:
        return self._downloader.start_model_download(model_id)

    def cancel_download(self) -> Dict[str, Any]:
        return self._downloader.cancel()

    def status(self) -> Dict[str, Any]:
        bin_path = find_sd_server_binary()
        is_win = platform.system().lower() == "windows"
        cuda_ready = bool(bin_path and (bin_path.parent / "ggml-cuda.dll").is_file()) if is_win else False
        vulkan_ready = bool(bin_path and (bin_path.parent / "ggml-vulkan.dll").is_file()) if is_win else bool(bin_path)
        if cuda_ready:
            backend = "CUDA GPU"
        elif vulkan_ready:
            backend = "Vulkan GPU"
        else:
            backend = "CPU"

        scanned = scan_local_sd_models()
        gpu = detect_gpu_profile()
        running = self.is_running()
        if not running and self._proc is not None and self._proc.poll() is not None:
            self._proc = None

        mdir = Path(scanned["models_dir"])
        recommended = _enrich_recommended_models(mdir, str(gpu.get("recommended_model_id", "flux2_klein_4b_q4")))

        return {
            "available": bin_path is not None,
            "binary_path": str(bin_path) if bin_path else "",
            "cuda_ready": cuda_ready,
            "vulkan_ready": vulkan_ready,
            "backend": backend,
            "running": running,
            "pid": self._proc.pid if (self._proc and self._proc.poll() is None) else None,
            "port": SD_SERVER_PORT,
            "base_url": SD_SERVER_BASE_URL,
            "active_model": self._active_model,
            "active_model_name": self._active_model_name,
            "active_low_vram": self._active_low_vram,
            "uptime_s": int(time.time() - self._started_at) if (running and self._started_at) else 0,
            "low_vram_recommended": gpu["low_vram_recommended"],
            "gpu_name": gpu["gpu_name"],
            "vram_mb": gpu["vram_mb"],
            "vram_tier": gpu["vram_tier"],
            "recommended_binary_variant": gpu["recommended_binary_variant"],
            "recommended_model_id": gpu["recommended_model_id"],
            "recommended_resolution": gpu["recommended_resolution"],
            "binary_variants": [
                {"id": k, "label": v["label"], "backend_name": v["backend_name"]}
                for k, v in SD_BINARY_MANIFEST.items()
            ],
            "download": self._downloader.snapshot(),
            "last_error": self._last_error,
            "models_dir": scanned["models_dir"],
            "scanned_models": scanned["main_models"],
            "vaes": scanned["vaes"],
            "text_encoders": scanned["text_encoders"],
            "recommended_models": recommended,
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
            return await self._start_unlocked(
                model_path,
                vae_path=vae_path,
                llm_path=llm_path,
                low_vram=low_vram,
            )

    async def _start_unlocked(
        self,
        model_path: str,
        *,
        vae_path: str = "",
        llm_path: str = "",
        low_vram: Optional[bool] = None,
    ) -> Dict[str, Any]:
        bin_path = find_sd_server_binary()
        if not bin_path:
            self._last_error = "尚未安装本地生图引擎，请先点击「一键下载引擎」"
            return {"success": False, "error": self._last_error}

        mp = Path((model_path or "").strip())
        if not mp.is_file():
            self._last_error = f"模型文件不存在：{model_path}"
            return {"success": False, "error": self._last_error}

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

        with self._log_lock:
            self._log_tail.clear()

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
            threading.Thread(
                target=self._drain_proc_output,
                args=(self._proc,),
                daemon=True,
                name="sd-server-log-drain",
            ).start()
        except Exception as exc:
            self._last_error = f"拉起本地生图引擎失败：{exc}"
            return {"success": False, "error": self._last_error}

        timeout_s = _startup_timeout_for(mp.name, use_low_vram)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                tail = self._recent_logs(20)[-400:]
                if _is_oom_text(tail):
                    self._last_error = "显存不足，本地生图引擎启动时退出；建议开启「低显存保护」或切换更轻量模型"
                else:
                    self._last_error = f"本地生图引擎启动后提前退出（code={self._proc.returncode}）：{tail or '请确认模型与配套 VAE/编码器完整'}"
                self._proc = None
                return {"success": False, "error": self._last_error}
            if await _probe_sd_server_ready(SD_SERVER_PORT):
                self._active_model = str(mp)
                self._active_model_name = mp.name
                self._active_vae = vae_path or ""
                self._active_llm = llm_path or ""
                self._active_low_vram = use_low_vram
                self._started_at = time.time()
                return {"success": True, "status": self.status()}
            await asyncio.sleep(0.5)

        self._last_error = f"本地生图引擎启动超时（{int(timeout_s)}s），可能模型文件较大或显存不足"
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
            self._active_vae = ""
            self._active_llm = ""
            self._started_at = 0.0

    async def stop(self) -> Dict[str, Any]:
        async with self._lock:
            self._stop_sync()
            return {"success": True, "status": self.status()}

    async def _post_generate_once(
        self,
        prompt: str,
        *,
        negative_prompt: str,
        width: int,
        height: int,
        steps: Optional[int],
        cfg_scale: Optional[float],
        seed: Optional[int],
    ) -> bytes:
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

    def _find_smaller_local_model(self, current_model_name: str) -> Optional[Tuple[str, str, str]]:
        """查找比当前模型更轻量的已安装本地模型（XL -> Z-Image -> Klein）。"""
        cur_rank = _model_weight_rank(current_model_name)
        scanned = scan_local_sd_models()
        candidates = [
            m for m in scanned.get("main_models", [])
            if m["name"] != current_model_name and _model_weight_rank(m["name"]) < cur_rank
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda m: _model_weight_rank(m["name"]), reverse=True)
        chosen = Path(candidates[0]["path"])
        vae_path, llm_path = _match_companion_files(chosen, scanned)
        return str(chosen), vae_path, llm_path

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
        """调用 sd-server 生成图像，内置三级 OOM 自愈降档（低显存卸载 -> 降分辨率 -> 切更小模型）。"""
        if not self.is_running():
            raise RuntimeError("本地生图引擎尚未启动，请先在「本地推理引擎」页启动生图模型")

        cur_w = max(256, min(1536, (int(width) // 64) * 64))
        cur_h = max(256, min(1536, (int(height) // 64) * 64))

        try:
            return await self._post_generate_once(
                prompt,
                negative_prompt=negative_prompt,
                width=cur_w,
                height=cur_h,
                steps=steps,
                cfg_scale=cfg_scale,
                seed=seed,
            )
        except Exception as first_exc:
            tail = self._recent_logs(25)
            crashed = self._proc is not None and self._proc.poll() is not None
            if not (_is_oom_text(str(first_exc)) or _is_oom_text(tail) or crashed):
                raise

            logger.warning("[sd-server] 检测到显存不足或进程异常，启动三级 OOM 自愈: %s", first_exc)

            # 第 1 级：未开启低显存卸载时，开启 --offload-to-cpu --vae-on-cpu --vae-tiling 重试
            if self._active_model and not self._active_low_vram:
                self._last_error = "显存不足，已自动开启低显存卸载保护重试"
                res = await self.start(
                    self._active_model,
                    vae_path=self._active_vae,
                    llm_path=self._active_llm,
                    low_vram=True,
                )
                if res.get("success"):
                    try:
                        return await self._post_generate_once(
                            prompt,
                            negative_prompt=negative_prompt,
                            width=cur_w,
                            height=cur_h,
                            steps=steps,
                            cfg_scale=cfg_scale,
                            seed=seed,
                        )
                    except Exception as e1:
                        logger.warning("[sd-server] OOM 第 1 级重试失败: %s", e1)

            # 第 2 级：逐档降低分辨率（严格小于当前尺寸，避免同尺寸重复尝试）
            downscale_targets: List[Tuple[int, int]] = []
            for cand_w, cand_h in ((768, 1024), (512, 704)):
                if (cand_w * cand_h) < (cur_w * cur_h):
                    downscale_targets.append((cand_w, cand_h))

            for next_w, next_h in downscale_targets:
                if self._active_model and not self.is_running():
                    await self.start(
                        self._active_model,
                        vae_path=self._active_vae,
                        llm_path=self._active_llm,
                        low_vram=True,
                    )
                if not self.is_running():
                    break
                self._last_error = f"显存不足，已自动降为 {next_w}×{next_h} 重试"
                try:
                    return await self._post_generate_once(
                        prompt,
                        negative_prompt=negative_prompt,
                        width=next_w,
                        height=next_h,
                        steps=steps,
                        cfg_scale=cfg_scale,
                        seed=seed,
                    )
                except Exception as e2:
                    logger.warning("[sd-server] OOM 第 2 级降分辨率 (%dx%d) 失败: %s", next_w, next_h, e2)

            # 第 3 级：切换本机已安装的更轻量模型（XL -> Z-Image -> Klein）
            smaller = self._find_smaller_local_model(self._active_model_name)
            if smaller is not None:
                sm_model, sm_vae, sm_llm = smaller
                sm_name = Path(sm_model).name
                self._last_error = f"显存不足，已自动切换更轻量模型（{sm_name}）重试"
                res = await self.start(
                    sm_model,
                    vae_path=sm_vae,
                    llm_path=sm_llm,
                    low_vram=True,
                )
                if res.get("success"):
                    try:
                        return await self._post_generate_once(
                            prompt,
                            negative_prompt=negative_prompt,
                            width=min(cur_w, 768),
                            height=min(cur_h, 1024),
                            steps=None,
                            cfg_scale=None,
                            seed=seed,
                        )
                    except Exception as e3:
                        logger.warning("[sd-server] OOM 第 3 级换模型 (%s) 失败: %s", sm_name, e3)

            self._last_error = "显存不足，已尝试低显存卸载与降分辨率重试但仍失败，请换用更轻量的生图模型"
            raise RuntimeError(self._last_error) from first_exc


_SD_RUNTIME = SDServerRuntime()
atexit.register(_SD_RUNTIME._stop_sync)


def get_sd_runtime() -> SDServerRuntime:
    return _SD_RUNTIME

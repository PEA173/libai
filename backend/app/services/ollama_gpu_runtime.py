"""
Ollama 两阶段渐进式 GPU 运行库按需补齐服务（A + B + C + 1 + 2 结合）。

设计目标：
1. 保持安装包轻量（不把 1.4 GB CUDA 运行库打进安装包）；
2. 软件安装/更新首次启动时，若本机有独显且未安装带 GPU 库的系统 Ollama：
   - 第 1 阶段（秒级生效）：通过 HTTP Range 只从官方 zip 拉取 `lib/ollama/vulkan/*` + 基础库
     （压缩仅 ~14 MB），解压到 `<软件数据目录>/runtime/ollama-gpu/lib/ollama/`，几秒内从 CPU 1~3 tok/s 提到 40~50 tok/s；
   - 第 2 阶段（N 卡后台升满血）：若为 NVIDIA 显卡且驱动支持 CUDA 12/13，后台静默按文件补齐
     `lib/ollama/cuda_v12/*` 或 `cuda_v13/*`（支持断点/按文件续传），完成后无缝切至满血 CUDA（~60 tok/s）；
3. 存放在 `<软件数据目录>/runtime/ollama-gpu/`，软件覆盖更新时不被清空，版本一致直接复用；
4. 全程复用 4 条国内 GitHub 镜像（免代理直连）+ 直连兜底，单测环境（PYTEST_CURRENT_TEST）自动跳过联网。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import struct
import subprocess
import threading
import time
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

# 默认与内置 backend/bin/ollama.exe 对齐的版本号（运行时也会自动探测真实版本）
DEFAULT_OLLAMA_VERSION = "0.30.11"

# 国内免代理实测可用的 GitHub Release 镜像 + 直连兜底
GITHUB_RELEASE_MIRRORS: Tuple[str, ...] = (
    "https://hk.gh-proxy.com/https://github.com/ollama/ollama/releases/download/v{ver}/ollama-windows-amd64.zip",
    "https://gh-proxy.com/https://github.com/ollama/ollama/releases/download/v{ver}/ollama-windows-amd64.zip",
    "https://ghfile.geekertao.top/https://github.com/ollama/ollama/releases/download/v{ver}/ollama-windows-amd64.zip",
    "https://ghfast.top/https://github.com/ollama/ollama/releases/download/v{ver}/ollama-windows-amd64.zip",
    "https://github.com/ollama/ollama/releases/download/v{ver}/ollama-windows-amd64.zip",
)


@dataclass
class ZipEntryMeta:
    name: str
    compress_type: int
    comp_size: int
    uncomp_size: int
    local_header_offset: int
    crc32: int


class OllamaGpuRuntimeInstaller:
    """单例管理两阶段 GPU 运行库下载、解压与状态汇报。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._async_lock: Optional[asyncio.Lock] = None
        self._running = False
        self._auto_triggered = False
        self._status: Dict[str, Any] = {
            "state": "idle",  # idle | checking | downloading_vulkan | vulkan_ready | downloading_cuda | cuda_ready | skipped | error
            "stage": "",
            "percent": 0.0,
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "message": "",
            "runtime_dir": "",
            "ollama_version": "",
            "installed_tiers": [],
            "recommended_cuda_tier": None,
            "updated_at": 0.0,
        }

    def _get_async_lock(self) -> asyncio.Lock:
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        return self._async_lock

    def _update_status(self, **kwargs: Any) -> None:
        with self._lock:
            self._status.update(kwargs)
            self._status["updated_at"] = round(time.time(), 2)

    def get_status(self, data_dir: str = "") -> Dict[str, Any]:
        with self._lock:
            snap = dict(self._status)
        if data_dir:
            rt_dir = runtime_root_dir(data_dir)
            snap["runtime_dir"] = rt_dir
            manifest = read_runtime_manifest(data_dir)
            if manifest:
                snap["installed_tiers"] = list(manifest.get("installed_tiers") or [])
                if not snap["ollama_version"]:
                    snap["ollama_version"] = str(manifest.get("ollama_version") or "")
        return snap

    async def ensure_background(self, mgr: Any, mode: str = "auto") -> Dict[str, Any]:
        """
        执行两阶段渐进式补齐。
        mode:
          - "auto": 自动按显卡决定（先 Vulkan，N 卡再自动补齐 CUDA）
          - "vulkan": 仅补齐 Vulkan（~14 MB）
          - "cuda": 强制补齐适合当前 N 卡的 CUDA 运行库
        """
        if os.environ.get("PYTEST_CURRENT_TEST") and mode == "auto":
            self._update_status(state="skipped", message="测试环境跳过联网补齐")
            return self.get_status(mgr.data_dir)

        lock = self._get_async_lock()
        if lock.locked():
            return self.get_status(mgr.data_dir)

        async with lock:
            self._running = True
            try:
                return await self._run_pipeline(mgr, mode=mode)
            except Exception as exc:
                logger.warning("[OllamaGpuRuntime] 补齐流程异常: %s", exc)
                self._update_status(
                    state="error",
                    message=f"加速库下载失败：{str(exc)[:120]}",
                )
                return self.get_status(mgr.data_dir)
            finally:
                self._running = False

    async def _run_pipeline(self, mgr: Any, mode: str = "auto") -> Dict[str, Any]:
        from app.core.ollama_manager import (
            BINARY_SOURCE_SYSTEM,
            _ollama_binary_has_gpu_libs,
            clear_accel_forced,
            probe_hardware,
        )

        data_dir = mgr.data_dir
        rt_root = runtime_root_dir(data_dir)
        lib_ollama_dir = runtime_lib_dir(data_dir)
        self._update_status(state="checking", runtime_dir=rt_root, message="正在检测显卡与本地加速库...")

        # 1. 若已经在使用带 GPU 库的系统 Ollama，无需重复下载
        if mgr.binary_source == BINARY_SOURCE_SYSTEM and _ollama_binary_has_gpu_libs(mgr.binary_path):
            self._update_status(
                state="skipped",
                stage="system_gpu",
                percent=100.0,
                message="已自动复用本机带 GPU 运行库的系统 Ollama，无需额外下载",
            )
            return self.get_status(data_dir)

        # 2. 探测硬件显卡能力
        hw = probe_hardware()
        gpu_name = str(hw.get("gpu_name") or "").strip()
        gpu_low = gpu_name.lower()
        if any(k in gpu_low for k in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla")):
            gpu_vendor = "nvidia"
        elif any(k in gpu_low for k in ("amd", "radeon")):
            gpu_vendor = "amd"
        elif "intel" in gpu_low:
            gpu_vendor = "intel"
        else:
            gpu_vendor = "unknown" if gpu_name else "none"
        driver_ver = str(hw.get("driver_version") or "")
        raw_cap = hw.get("compute_cap")
        compute_cap = (
            f"{raw_cap[0]}.{raw_cap[1]}"
            if isinstance(raw_cap, (tuple, list)) and len(raw_cap) >= 2
            else ""
        )

        if gpu_vendor == "none" and not gpu_name:
            self._update_status(
                state="skipped",
                stage="no_gpu",
                percent=100.0,
                message="未检测到独立显卡，跳过 GPU 加速库下载",
            )
            return self.get_status(data_dir)

        ollama_ver = detect_ollama_version(mgr.embedded_binary_path or mgr.binary_path)
        recommended_cuda = select_cuda_tier(gpu_vendor, driver_ver, compute_cap)
        self._update_status(
            ollama_version=ollama_ver,
            recommended_cuda_tier=recommended_cuda,
        )

        manifest = read_runtime_manifest(data_dir)
        same_version = bool(manifest and manifest.get("ollama_version") == ollama_ver)
        installed_tiers: List[str] = list(manifest.get("installed_tiers") or []) if same_version else []

        # 校验磁盘文件真实存在
        has_vulkan = (
            "vulkan" in installed_tiers
            and os.path.isfile(os.path.join(lib_ollama_dir, "vulkan", "ggml-vulkan.dll"))
        )
        has_cuda = bool(
            recommended_cuda
            and recommended_cuda in installed_tiers
            and os.path.isfile(os.path.join(lib_ollama_dir, recommended_cuda, "ggml-cuda.dll"))
        )

        need_vulkan = (mode in ("auto", "vulkan")) and not has_vulkan
        need_cuda = bool(recommended_cuda) and (mode in ("auto", "cuda")) and not has_cuda

        if not need_vulkan and not need_cuda:
            final_state = "cuda_ready" if has_cuda else ("vulkan_ready" if has_vulkan else "skipped")
            self._update_status(
                state=final_state,
                percent=100.0,
                installed_tiers=installed_tiers,
                message="GPU 加速库已就绪（保存在软件目录内）",
            )
            return self.get_status(data_dir)

        # 3. 探测可用镜像并读取官方 zip 末尾中央目录（仅 ~64KB）
        mirror_url, entries = await self._resolve_mirror_and_entries(ollama_ver)
        if not mirror_url or not entries:
            raise RuntimeError("暂无法连接加速库镜像源，请稍后重试")

        os.makedirs(lib_ollama_dir, exist_ok=True)

        # 4. 第 1 阶段：秒级拉取 Vulkan 加速库（~14MB + 核心 ggml-base.dll）
        if need_vulkan:
            vulkan_entries = _filter_entries_for_tier(entries, "vulkan")
            if vulkan_entries:
                total_bytes = sum(e.comp_size for e in vulkan_entries)
                self._update_status(
                    state="downloading_vulkan",
                    stage="vulkan",
                    percent=0.0,
                    downloaded_mb=0.0,
                    total_mb=round(total_bytes / (1024 * 1024), 1),
                    message="第 1 阶段：正在补齐轻量 Vulkan 显卡加速库（约 14 MB）...",
                )
                await self._download_and_extract_entries(
                    mirror_url,
                    vulkan_entries,
                    rt_root,
                    stage_state="downloading_vulkan",
                    stage_label="第 1 阶段：正在补齐 Vulkan 加速库",
                )
                if "vulkan" not in installed_tiers:
                    installed_tiers.append("vulkan")
                write_runtime_manifest(data_dir, ollama_ver, installed_tiers)
                clear_accel_forced("ollama")
                self._update_status(
                    state="vulkan_ready",
                    stage="vulkan",
                    percent=100.0,
                    installed_tiers=list(installed_tiers),
                    message="Vulkan 显卡加速库已就绪（保存在软件目录内）",
                )
                await self._restart_ollama_if_idle(mgr, "Vulkan 加速库已就绪")

        # 5. 第 2 阶段：NVIDIA 显卡后台静默升级满血 CUDA（cuda_v13 / cuda_v12）
        if need_cuda and recommended_cuda:
            cuda_entries = _filter_entries_for_tier(entries, recommended_cuda)
            if cuda_entries:
                total_bytes = sum(e.comp_size for e in cuda_entries)
                tier_label = recommended_cuda.upper().replace("_V", " ")
                self._update_status(
                    state="downloading_cuda",
                    stage=recommended_cuda,
                    percent=0.0,
                    downloaded_mb=0.0,
                    total_mb=round(total_bytes / (1024 * 1024), 1),
                    message=f"第 2 阶段：Vulkan 已就绪，正在后台补齐 {tier_label} 满血加速库...",
                )
                await self._download_and_extract_entries(
                    mirror_url,
                    cuda_entries,
                    rt_root,
                    stage_state="downloading_cuda",
                    stage_label=f"第 2 阶段：正在后台升级 {tier_label} 加速库",
                )
                if recommended_cuda not in installed_tiers:
                    installed_tiers.append(recommended_cuda)
                write_runtime_manifest(data_dir, ollama_ver, installed_tiers)
                clear_accel_forced("ollama")
                self._update_status(
                    state="cuda_ready",
                    stage=recommended_cuda,
                    percent=100.0,
                    installed_tiers=list(installed_tiers),
                    message=f"{tier_label} 满血显卡加速库已就绪（保存在软件目录内）",
                )
                await self._restart_ollama_if_idle(mgr, f"{tier_label} 加速库已就绪")

        return self.get_status(data_dir)

    async def _restart_ollama_if_idle(self, mgr: Any, reason: str) -> None:
        """仅当内置 Ollama 正在运行且当前无模型驻留推理时平滑重启，使新 GPU 库立即生效。"""
        try:
            if not await mgr.is_ollama_responding(use_cache=False):
                return
            # 检查 /api/ps 是否有正在加载/活跃的模型，有则不打断用户，等下次自动生效
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                r = await client.get(f"{mgr.base_url}/api/ps")
                if r.status_code == 200:
                    running_models = (r.json() or {}).get("models") or []
                    if running_models:
                        logger.info("[OllamaGpuRuntime] %s，当前有模型驻留，将在下次重启引擎时自动切换", reason)
                        return
            logger.info("[OllamaGpuRuntime] %s，引擎空闲，正在平滑重启切换 GPU 加速...", reason)
            await mgr.stop_service()
            await mgr.start_service()
            mgr.invalidate_cache()
        except Exception as exc:
            logger.debug("[OllamaGpuRuntime] 平滑重启引擎跳过: %s", exc)

    async def _resolve_mirror_and_entries(
        self, ollama_ver: str
    ) -> Tuple[Optional[str], List[ZipEntryMeta]]:
        """遍历国内镜像，找到支持 Range 的可用源并解析 ZIP 中央目录。"""
        for tmpl in GITHUB_RELEASE_MIRRORS:
            url = tmpl.format(ver=ollama_ver)
            try:
                entries = await asyncio.to_thread(_fetch_zip_central_directory, url)
                if entries:
                    logger.info("[OllamaGpuRuntime] 命中加速库镜像: %s (%d 条目)", url, len(entries))
                    return url, entries
            except Exception as exc:
                logger.debug("[OllamaGpuRuntime] 镜像探测失败 (%s): %s", url, exc)
        return None, []

    async def _download_and_extract_entries(
        self,
        url: str,
        entries: List[ZipEntryMeta],
        dest_root: str,
        stage_state: str,
        stage_label: str,
    ) -> None:
        total_comp = max(1, sum(e.comp_size for e in entries))
        completed_comp = 0

        for entry in entries:
            target_path = os.path.join(dest_root, *entry.name.split("/"))
            if entry.name.endswith("/"):
                os.makedirs(target_path, exist_ok=True)
                continue

            # 断点/按文件续传：目标文件已存在且字节数完全匹配则直接跳过
            if os.path.isfile(target_path):
                try:
                    if os.path.getsize(target_path) == entry.uncomp_size:
                        completed_comp += entry.comp_size
                        pct = min(99.5, round(completed_comp * 100.0 / total_comp, 1))
                        self._update_status(
                            state=stage_state,
                            percent=pct,
                            downloaded_mb=round(completed_comp / (1024 * 1024), 1),
                            total_mb=round(total_comp / (1024 * 1024), 1),
                            message=f"{stage_label} ({pct:.0f}%)",
                        )
                        continue
                except OSError as exc:
                    logger.debug("[OllamaGpuRuntime] 读取已存在文件大小跳过 (%s): %s", target_path, exc)

            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            base_done = completed_comp

            def _on_chunk(delta: int) -> None:
                nonlocal base_done
                base_done += delta
                pct = min(99.5, round(base_done * 100.0 / total_comp, 1))
                self._update_status(
                    state=stage_state,
                    percent=pct,
                    downloaded_mb=round(base_done / (1024 * 1024), 1),
                    total_mb=round(total_comp / (1024 * 1024), 1),
                    message=f"{stage_label} ({pct:.0f}%)",
                )

            await asyncio.to_thread(_range_download_and_extract_entry, url, entry, target_path, _on_chunk)
            completed_comp += entry.comp_size


# ==================== 路径与清单工具 ====================

def runtime_root_dir(data_dir: str) -> str:
    return os.path.join(data_dir, "runtime", "ollama-gpu")


def runtime_lib_dir(data_dir: str) -> str:
    return os.path.join(runtime_root_dir(data_dir), "lib", "ollama")


def _manifest_path(data_dir: str) -> str:
    return os.path.join(runtime_root_dir(data_dir), "manifest.json")


def read_runtime_manifest(data_dir: str) -> Optional[Dict[str, Any]]:
    path = _manifest_path(data_dir)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_runtime_manifest(data_dir: str, ollama_ver: str, installed_tiers: List[str]) -> None:
    os.makedirs(runtime_root_dir(data_dir), exist_ok=True)
    path = _manifest_path(data_dir)
    tmp = path + ".tmp"
    payload = {
        "ollama_version": ollama_ver,
        "installed_tiers": sorted(set(installed_tiers)),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def detect_ollama_version(binary_path: str) -> str:
    """探测 ollama.exe 客户端版本号（如 0.30.11），失败回退默认版本。"""
    if binary_path and os.path.isfile(binary_path):
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [binary_path, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=creationflags,
            )
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            m = re.search(r"(\d+\.\d+\.\d+)", out)
            if m:
                return m.group(1)
        except Exception as exc:
            logger.debug("[OllamaGpuRuntime] 探测 ollama 版本失败: %s", exc)
    return DEFAULT_OLLAMA_VERSION


def _parse_ver_tuple(ver: str) -> Optional[Tuple[int, int]]:
    m = re.match(r"^\s*(\d+)\.(\d+)", str(ver or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def select_cuda_tier(gpu_vendor: str, driver_version: str, compute_capability: str) -> Optional[str]:
    """
    根据 NVIDIA 显卡驱动与计算能力选择最优 CUDA 加速包：
    - RTX 20+ (SM >= 7.5) 且驱动 >= 580.65 → cuda_v13（压缩体积更小 ~501 MB）
    - GTX 10 / 16 / RTX 系列 (SM >= 5.0) 且驱动 >= 527.41 → cuda_v12（~887 MB）
    - 非 NVIDIA 显卡或驱动过旧 → None（只用 Vulkan）
    """
    if str(gpu_vendor or "").lower() != "nvidia":
        return None
    drv = _parse_ver_tuple(driver_version)
    cc = _parse_ver_tuple(compute_capability)
    if drv is None:
        return "cuda_v12"
    if drv >= (580, 65) and (cc is not None and cc >= (7, 5)):
        return "cuda_v13"
    if drv >= (527, 41) and (cc is None or cc >= (5, 0)):
        return "cuda_v12"
    return None


def _filter_entries_for_tier(entries: List[ZipEntryMeta], tier: str) -> List[ZipEntryMeta]:
    """
    从官方 ollama-windows-amd64.zip 目录中筛选指定加速层级所需的最小文件集：
    - vulkan: lib/ollama/ggml-base.dll + lib/ollama/vulkan/*
    - cuda_v12 / cuda_v13: lib/ollama/ggml-base.dll + lib/ollama/<tier>/*
    """
    prefix = f"lib/ollama/{tier}/"
    selected: List[ZipEntryMeta] = []
    for e in entries:
        low = e.name.lower()
        if low == "lib/ollama/ggml-base.dll" or low.startswith(prefix):
            selected.append(e)
    return selected


# ==================== 纯 Python HTTP Range ZIP 局部拉取器 ====================

def _fetch_zip_central_directory(url: str) -> List[ZipEntryMeta]:
    """仅通过 HTTP Range 拉取 zip 末尾 EOCD 与中央目录（约 64 KB），零整包下载。"""
    with httpx.Client(timeout=20.0, follow_redirects=True, trust_env=False) as client:
        head = client.head(url)
        if head.status_code >= 400:
            raise RuntimeError(f"HEAD HTTP {head.status_code}")
        total = int(head.headers.get("content-length") or 0)
        if total <= 22:
            raise RuntimeError("Invalid zip content-length")

        tail_start = max(0, total - 65557)
        tail_resp = client.get(url, headers={"Range": f"bytes={tail_start}-{total - 1}"})
        if tail_resp.status_code not in (200, 206):
            raise RuntimeError(f"Tail Range HTTP {tail_resp.status_code}")
        buf = tail_resp.content
        eocd_pos = buf.rfind(b"PK\x05\x06")
        if eocd_pos < 0:
            raise RuntimeError("ZIP EOCD signature not found")

        cd_size, cd_offset = struct.unpack_from("<II", buf, eocd_pos + 12)
        cd_resp = client.get(url, headers={"Range": f"bytes={cd_offset}-{cd_offset + cd_size - 1}"})
        if cd_resp.status_code not in (200, 206):
            raise RuntimeError(f"CD Range HTTP {cd_resp.status_code}")
        return parse_zip_central_directory(cd_resp.content)


def parse_zip_central_directory(cd: bytes) -> List[ZipEntryMeta]:
    """解析标准 ZIP Central Directory 字节流（纯函数，便于离线单测）。"""
    entries: List[ZipEntryMeta] = []
    pos = 0
    total = len(cd)
    while pos + 46 <= total:
        if cd[pos : pos + 4] != b"PK\x01\x02":
            break
        compress_type = struct.unpack_from("<H", cd, pos + 10)[0]
        crc32_val, comp_size, uncomp_size, name_len, extra_len, comment_len = struct.unpack_from(
            "<IIIHHH", cd, pos + 16
        )
        local_offset = struct.unpack_from("<I", cd, pos + 42)[0]
        name = cd[pos + 46 : pos + 46 + name_len].decode("utf-8", "replace")
        pos += 46 + name_len + extra_len + comment_len
        entries.append(
            ZipEntryMeta(
                name=name,
                compress_type=compress_type,
                comp_size=comp_size,
                uncomp_size=uncomp_size,
                local_header_offset=local_offset,
                crc32=crc32_val,
            )
        )
    return entries


def _range_download_and_extract_entry(
    url: str,
    entry: ZipEntryMeta,
    target_path: str,
    on_chunk: Optional[Callable[[int], None]] = None,
) -> None:
    """使用 HTTP Range 流式下载单个 ZIP 条目并边下边解压、校验 CRC32，原子落盘。"""
    tmp_path = target_path + ".downloading"
    with httpx.Client(timeout=httpx.Timeout(connect=20.0, read=60.0, write=20.0, pool=20.0), follow_redirects=True, trust_env=False) as client:
        # 1. 先读 30 字节 Local File Header 获取精确数据起始偏移
        lh_end = entry.local_header_offset + 29
        lh_resp = client.get(url, headers={"Range": f"bytes={entry.local_header_offset}-{lh_end}"})
        if lh_resp.status_code not in (200, 206) or len(lh_resp.content) < 30:
            raise RuntimeError(f"Local header Range failed for {entry.name}")
        if lh_resp.content[:4] != b"PK\x03\x04":
            raise RuntimeError(f"Invalid local header signature for {entry.name}")
        fn_len, ex_len = struct.unpack_from("<HH", lh_resp.content, 26)
        data_start = entry.local_header_offset + 30 + fn_len + ex_len
        data_end = data_start + entry.comp_size - 1

        if entry.comp_size == 0:
            with open(tmp_path, "wb"):
                pass
            os.replace(tmp_path, target_path)
            return

        decompressor = zlib.decompressobj(-zlib.MAX_WBITS) if entry.compress_type == 8 else None
        if entry.compress_type not in (0, 8):
            raise RuntimeError(f"Unsupported ZIP compression method {entry.compress_type} for {entry.name}")

        crc_running = 0
        try:
            with client.stream("GET", url, headers={"Range": f"bytes={data_start}-{data_end}"}) as resp:
                if resp.status_code not in (200, 206):
                    raise RuntimeError(f"Entry Range HTTP {resp.status_code} for {entry.name}")
                with open(tmp_path, "wb") as out_f:
                    for chunk in resp.iter_bytes(chunk_size=262144):
                        if not chunk:
                            continue
                        if on_chunk:
                            on_chunk(len(chunk))
                        raw_out = decompressor.decompress(chunk) if decompressor else chunk
                        if raw_out:
                            out_f.write(raw_out)
                            crc_running = zlib.crc32(raw_out, crc_running)
                    if decompressor:
                        tail = decompressor.flush()
                        if tail:
                            out_f.write(tail)
                            crc_running = zlib.crc32(tail, crc_running)
            if (crc_running & 0xFFFFFFFF) != (entry.crc32 & 0xFFFFFFFF):
                raise RuntimeError(f"CRC32 mismatch for {entry.name}")
            os.replace(tmp_path, target_path)
        except Exception:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError as exc:
                    logger.debug("[OllamaGpuRuntime] 清理临时下载文件跳过 (%s): %s", tmp_path, exc)
            raise


# ==================== 全局单例 ====================

_installer: Optional[OllamaGpuRuntimeInstaller] = None


def get_gpu_runtime_installer() -> OllamaGpuRuntimeInstaller:
    global _installer
    if _installer is None:
        _installer = OllamaGpuRuntimeInstaller()
    return _installer


def schedule_auto_gpu_runtime(mgr: Any) -> None:
    """在软件启动/拉起 Ollama 时触发一次后台自动体检与两阶段 GPU 加速库补齐（非阻塞）。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    installer = get_gpu_runtime_installer()
    if installer._auto_triggered:
        return
    installer._auto_triggered = True
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(installer.ensure_background(mgr, mode="auto"))
    except RuntimeError:
        logger.debug("[OllamaGpuRuntime] 无运行中事件循环，延迟触发自动补齐")

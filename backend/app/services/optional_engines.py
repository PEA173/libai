"""optional_engines.py — 可选引擎（LibreOffice 文档预览 / Ollama 本地模型）按需下载服务。

背景（2026-12-19 用户拍板）：安装包瘦身，两个大组件不再随包内置——
- LibreOffice WASM 文档预览引擎（@deepseek-ai/libreoffice-kit-wasm，安装后约 145 MB）：
  此前随 DSH 运行时 tar 内置，消费方是 DSH 内部 office 工具 / 文档预览侧栏
  （dsh-office-kit 按 node_modules 相对解析该包；缺失时如实报 unavailable，不崩溃）。
- Ollama 本地模型引擎（ollama.exe，约 35 MB）：此前随包内置在 backend/bin/，
  消费方是 ollama_manager 边车（本地模型推理）。

形态（用户定）：首次安装时 NSIS 自定义页勾选（明示体积），未勾选也可事后在
「设置 → 本地推理引擎 → 可选引擎」一键安装；安装失败不阻断主程序，设置里可重试。

本服务职责：
1. 状态如实：未下载就是未下载（not_installed），绝不假装可用；已有内置/系统版本时
   明示来源（bundled/system），不重复下载。
2. 下载：进度落下载中心任务表（kind=engine）；.part 临时文件 + HTTP Range 断点续传；
   校验哈希（LibreOffice: npm integrity sha512；Ollama: 官方 zip 中央目录 CRC32，
   可选 sha256 配置）；校验不过删除残片并报失败，可重试。
3. 原子落位：先解压/落到 staging 目录，校验必需文件后整体 os.replace 换入
   <data>/engines/<id>/（数据目录随更新保留，更新不重下）；失败回滚旧版本。
4. 下载后热可用（不要求重启梨白）：
   - LibreOffice：把持久化目录 junction/symlink 挂进 DSH 运行时
     node_modules/@deepseek-ai/libreoffice-kit-wasm；DSH 更新换掉 runtime 后，
     每次状态查询/启动都会自动重新挂载。dsh-office-kit 对缺失包不缓存失败，
     挂载后下一次文档预览请求即可用。
   - Ollama：刷新 ollama_manager 的二进制解析（downloaded 来源）并尝试拉起服务；
     拉起失败只报「已下载、启动失败可重试」，不把安装判失败。
5. 首次启动消费安装器勾选：NSIS 把勾选写到 <data>/engines/installer-selection.json，
   后端启动后消费一次并后台下载；失败不阻断启动，设置页可见失败并可重试。

下载源配置（按优先级）：
- 环境变量 LIBAI_ENGINE_LIBREOFFICE_URL / LIBAI_ENGINE_OLLAMA_URL（及 _SHA256/_SHA512）
  —— 本地源模拟测试与私有镜像走这里；
- 内置默认源：LibreOffice 走 npm registry 官方 tgz（版本与 DSH 运行时锁定一致，
  integrity 取自 backend/dsh-runtime/package-lock.json）；Ollama 走与 GPU 运行库
  相同的官方 zip 镜像列表，只 Range 拉取 zip 内的 ollama.exe 条目（不下整包）。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

# 与 backend/dsh-runtime/package-lock.json 中 @deepseek-ai/libreoffice-kit-wasm 锁定一致
LIBREOFFICE_VERSION = "0.2.3"
LIBREOFFICE_NPM_URL = (
    "https://registry.npmjs.org/@deepseek-ai/libreoffice-kit-wasm/-/"
    f"libreoffice-kit-wasm-{LIBREOFFICE_VERSION}.tgz"
)
LIBREOFFICE_NPM_SHA512_B64 = (
    "g81zHATxolq/HKRglfrSO2gQgj4RZ//nJo98BcTIs9l8GPU4STNcWwplx5CE6Iy/20lZFbwT9jvGw1Key9xZmg=="
)

ENGINE_LIBREOFFICE = "libreoffice"
ENGINE_OLLAMA = "ollama"
ENGINE_ASR = "asr"

# 语音识别模型（sherpa-onnx 中英流式）。2026-12-19 实地核 HuggingFace 作者仓
# csukuangfj/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20 文件清单：
# encoder int8 173.5MB / decoder fp32 13.2MB（官方不推荐 int8 decoder）/
# joiner int8 3.1MB / tokens.txt 55KB。单文件 resolve 下载，只补缺的：
# 典型残缺包（随包带了 encoder/joiner/tokens、漏 decoder）只下约 13MB。
ASR_MODEL_NAME = "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20"
ASR_HF_BASE = (
    "https://huggingface.co/csukuangfj/"
    "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20/resolve/main"
)
ASR_MODEL_FILES = (
    "encoder-epoch-99-avg-1.int8.onnx",
    "decoder-epoch-99-avg-1.onnx",
    "joiner-epoch-99-avg-1.int8.onnx",
    "tokens.txt",
)


@dataclass(frozen=True)
class EngineSpec:
    engine_id: str
    title: str
    purpose: str
    approx_size_mb: int  # 安装后占用（界面明示用，下载体积可能不同）
    version: str
    artifact_kind: str  # "tgz" | "zip_entry" | "multi_file"
    required_files: Tuple[str, ...]  # 相对安装目录，校验用
    default_urls: Tuple[str, ...]
    default_sha512_b64: str = ""
    zip_entry_name: str = ""
    # multi_file: (相对安装目录路径, 下载文件名)；default_urls[0] 为源前缀
    multi_files: Tuple[Tuple[str, str], ...] = ()


def _ollama_mirror_urls() -> Tuple[str, ...]:
    try:
        from app.services.ollama_gpu_runtime import DEFAULT_OLLAMA_VERSION, GITHUB_RELEASE_MIRRORS

        return tuple(t.format(ver=DEFAULT_OLLAMA_VERSION) for t in GITHUB_RELEASE_MIRRORS)
    except Exception:
        return ()


def _ollama_version() -> str:
    try:
        from app.services.ollama_gpu_runtime import DEFAULT_OLLAMA_VERSION

        return DEFAULT_OLLAMA_VERSION
    except Exception:
        return ""


SPECS: Dict[str, EngineSpec] = {
    ENGINE_LIBREOFFICE: EngineSpec(
        engine_id=ENGINE_LIBREOFFICE,
        title="文档预览引擎（LibreOffice）",
        purpose="在对话与侧栏里预览 Word / Excel / PPT 等 Office 文档（转 PDF 渲染）。不装不影响写小说与云端模型。",
        approx_size_mb=145,
        version=LIBREOFFICE_VERSION,
        artifact_kind="tgz",
        required_files=("package.json", "assets/dsoffice.wasm"),
        default_urls=(LIBREOFFICE_NPM_URL,),
        default_sha512_b64=LIBREOFFICE_NPM_SHA512_B64,
    ),
    ENGINE_OLLAMA: EngineSpec(
        engine_id=ENGINE_OLLAMA,
        title="本地模型引擎（Ollama）",
        purpose="在这台电脑上离线跑本地大模型（GGUF / Ollama 模型）。不装不影响云端模型；本机已装 Ollama 时会自动复用系统那份。",
        approx_size_mb=35,
        version=_ollama_version(),
        artifact_kind="zip_entry",
        required_files=("ollama.exe",),
        default_urls=_ollama_mirror_urls(),
        zip_entry_name="ollama.exe",
    ),
    ENGINE_ASR: EngineSpec(
        engine_id=ENGINE_ASR,
        title="语音输入模型（本地识别）",
        purpose="AI 对话框语音输入的本地识别模型（中英流式，说话边出字，不联网）。"
                "随包模型残缺时只下载缺的文件补齐；全缺时约下载 190MB。",
        approx_size_mb=190,
        version="2023-02-20",
        artifact_kind="multi_file",
        required_files=tuple(f"{ASR_MODEL_NAME}/{name}" for name in ASR_MODEL_FILES),
        default_urls=(ASR_HF_BASE,),
        multi_files=tuple((f"{ASR_MODEL_NAME}/{name}", name) for name in ASR_MODEL_FILES),
    ),
}


# ==================== 路径 ====================

def default_data_dir() -> Path:
    env = (os.environ.get("LIZUI_DATA_DIR") or "").strip()
    if env:
        return Path(env)
    # backend/app/services/optional_engines.py -> backend/data
    return Path(__file__).resolve().parents[2] / "data"


def engines_root(data_dir: Optional[Path] = None) -> Path:
    env = (os.environ.get("LIBAI_ENGINES_DIR") or "").strip()
    if env:
        return Path(env)
    return (data_dir or default_data_dir()) / "engines"


def engine_install_dir(engine_id: str, data_dir: Optional[Path] = None) -> Path:
    return engines_root(data_dir) / engine_id


def downloaded_ollama_path(data_dir: Optional[Path] = None) -> Path:
    return engine_install_dir(ENGINE_OLLAMA, data_dir) / "ollama.exe"


def installer_selection_path(data_dir: Optional[Path] = None) -> Path:
    return engines_root(data_dir) / "installer-selection.json"


# ==================== 下载源配置 ====================

@dataclass
class SourceConfig:
    urls: List[str]
    sha256_hex: str = ""
    sha512_b64: str = ""
    source_label: str = "default"  # default | env


def resolve_source(spec: EngineSpec) -> SourceConfig:
    env_prefix = f"LIBAI_ENGINE_{spec.engine_id.upper()}"
    env_url = (os.environ.get(f"{env_prefix}_URL") or "").strip()
    env_sha256 = (os.environ.get(f"{env_prefix}_SHA256") or "").strip().lower()
    env_sha512 = (os.environ.get(f"{env_prefix}_SHA512") or "").strip()
    if env_url:
        return SourceConfig(
            urls=[env_url],
            sha256_hex=env_sha256,
            sha512_b64=env_sha512,
            source_label="env",
        )
    return SourceConfig(
        urls=list(spec.default_urls),
        sha256_hex=env_sha256,
        sha512_b64=env_sha512 or spec.default_sha512_b64,
        source_label="default",
    )


# ==================== 状态 ====================

@dataclass
class _TaskState:
    state: str = "idle"  # idle | downloading | verifying | installing | failed
    percent: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    message: str = ""
    error: str = ""
    updated_at: float = 0.0


class OptionalEngineService:
    """单例服务；data_dir / node_modules 发现可注入，便于本地源模拟测试。"""

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        dsh_node_modules: Optional[Path] = None,
    ) -> None:
        self._data_dir = data_dir
        self._dsh_node_modules = dsh_node_modules
        self._lock = threading.Lock()
        self._tasks: Dict[str, _TaskState] = {eid: _TaskState() for eid in SPECS}
        self._running: Dict[str, asyncio.Task] = {}

    # ---------- 路径助手 ----------
    @property
    def data_dir(self) -> Path:
        return self._data_dir or default_data_dir()

    def install_dir(self, engine_id: str) -> Path:
        return engine_install_dir(engine_id, self.data_dir)

    def _manifest_path(self, engine_id: str) -> Path:
        return self.install_dir(engine_id) / "installed.json"

    def _read_manifest(self, engine_id: str) -> Dict[str, Any]:
        try:
            data = json.loads(self._manifest_path(engine_id).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _is_installed_on_disk(self, spec: EngineSpec) -> bool:
        root = self.install_dir(spec.engine_id)
        return all((root / rel).is_file() for rel in spec.required_files)

    # ---------- LibreOffice 挂载 ----------
    def _dsh_node_modules_candidates(self) -> List[Path]:
        env = (os.environ.get("LIBAI_DSH_NODE_MODULES") or "").strip()
        if env:
            return [Path(env)]
        if self._dsh_node_modules is not None:
            return [self._dsh_node_modules]
        candidates: List[Path] = []
        try:
            from app.core.dsh_bridge import _packaged_app_root

            app_root = _packaged_app_root()
            if app_root is not None:
                candidates.append(app_root / "runtime" / "dsh" / "node_modules")
        except Exception:
            pass
        # 开发态：backend/dsh-runtime/node_modules
        candidates.append(Path(__file__).resolve().parents[2] / "dsh-runtime" / "node_modules")
        return candidates

    def _libreoffice_runtime_target(self) -> Optional[Path]:
        for nm in self._dsh_node_modules_candidates():
            if (nm / "@deepseek-ai").is_dir():
                return nm / "@deepseek-ai" / "libreoffice-kit-wasm"
        return None

    def _libreoffice_availability(self) -> Dict[str, Any]:
        """available = DSH 运行时里真能解析到该包；source 区分 bundled/downloaded/missing。"""
        target = self._libreoffice_runtime_target()
        installed = self._is_installed_on_disk(SPECS[ENGINE_LIBREOFFICE])
        if target is not None and (target / "package.json").is_file():
            try:
                resolved = target.resolve()
            except OSError:
                resolved = target
            store = self.install_dir(ENGINE_LIBREOFFICE)
            try:
                is_store = resolved == store.resolve()
            except OSError:
                is_store = False
            return {
                "available": True,
                "availability_source": "downloaded" if (is_store or installed) else "bundled",
                "runtime_path": str(target),
            }
        return {
            "available": False,
            "availability_source": "missing",
            "runtime_path": str(target) if target else "",
        }

    def ensure_libreoffice_linked(self) -> Dict[str, Any]:
        """已下载但运行时里缺包（DSH 更新换掉 runtime / 首次挂载）时重新挂载。幂等。"""
        avail = self._libreoffice_availability()
        if avail["available"]:
            return avail
        if not self._is_installed_on_disk(SPECS[ENGINE_LIBREOFFICE]):
            return avail
        target = self._libreoffice_runtime_target()
        if target is None:
            logger.warning("[OptionalEngines] LibreOffice 已下载，但未找到 DSH 运行时 node_modules，暂无法挂载")
            return avail
        store = self.install_dir(ENGINE_LIBREOFFICE)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                # 残缺目录/断链：先挪走再挂，避免覆盖未知内容
                trash = target.with_name(f".libreoffice-kit-wasm.broken-{uuid.uuid4().hex[:8]}")
                os.replace(target, trash)
                shutil.rmtree(trash, ignore_errors=True)
            linked = False
            if sys.platform == "win32":
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(target), str(store)],
                    capture_output=True, text=True, timeout=30,
                )
                linked = proc.returncode == 0 and (target / "package.json").is_file()
            else:
                try:
                    os.symlink(store, target, target_is_directory=True)
                    linked = (target / "package.json").is_file()
                except OSError:
                    linked = False
            if not linked:
                shutil.copytree(store, target)
            logger.info("[OptionalEngines] LibreOffice 已挂载进 DSH 运行时: %s", target)
        except Exception as exc:
            logger.warning("[OptionalEngines] LibreOffice 挂载失败（下次状态查询重试）: %s", exc)
        return self._libreoffice_availability()

    # ---------- Ollama 可用性 ----------
    def _ollama_availability(self) -> Dict[str, Any]:
        downloaded = downloaded_ollama_path(self.data_dir)
        if downloaded.is_file():
            return {"available": True, "availability_source": "downloaded", "runtime_path": str(downloaded)}
        # 内置（旧包/开发态 backend/bin）或系统安装：如实标来源，不假装是下载的
        try:
            from app.core.ollama_manager import (
                BINARY_SOURCE_EMBEDDED,
                BINARY_SOURCE_SYSTEM,
                resolve_engine_binary,
                resolve_paths,
            )

            embedded_path, _models, _pid = resolve_paths()
            path, source = resolve_engine_binary(
                embedded_path, downloaded_path=str(downloaded)
            )
            if source == BINARY_SOURCE_EMBEDDED and os.path.isfile(path):
                return {"available": True, "availability_source": "bundled", "runtime_path": path}
            if source == BINARY_SOURCE_SYSTEM and os.path.isfile(path):
                return {"available": True, "availability_source": "system", "runtime_path": path}
        except Exception as exc:
            logger.debug("[OptionalEngines] Ollama 可用性探测跳过: %s", exc)
        return {"available": False, "availability_source": "missing", "runtime_path": str(downloaded)}

    # ---------- 语音模型可用性 ----------
    def _asr_availability(self) -> Dict[str, Any]:
        installed = self._is_installed_on_disk(SPECS[ENGINE_ASR])
        try:
            from app.services import asr_engine

            detail = asr_engine.status_detail()
        except Exception as exc:
            logger.debug("[OptionalEngines] ASR 可用性探测跳过: %s", exc)
            detail = {"available": False, "model_dir": ""}
        if detail.get("available"):
            return {
                "available": True,
                "availability_source": "downloaded" if installed else "bundled",
                "runtime_path": detail.get("model_dir", ""),
            }
        return {
            "available": False,
            "availability_source": "missing",
            "runtime_path": detail.get("model_dir", ""),
        }

    # ---------- 状态汇总 ----------
    def status(self, engine_id: str) -> Dict[str, Any]:
        spec = SPECS[engine_id]
        if engine_id == ENGINE_LIBREOFFICE:
            avail = self.ensure_libreoffice_linked()
        elif engine_id == ENGINE_ASR:
            avail = self._asr_availability()
        else:
            avail = self._ollama_availability()
        installed = self._is_installed_on_disk(spec)
        manifest = self._read_manifest(engine_id)
        with self._lock:
            task = self._tasks[engine_id]
            task_snap = {
                "state": task.state,
                "percent": task.percent,
                "downloaded_bytes": task.downloaded_bytes,
                "total_bytes": task.total_bytes,
                "message": task.message,
                "error": task.error,
            }
        if task_snap["state"] in ("downloading", "verifying", "installing"):
            state = task_snap["state"]
        elif installed or avail["available"]:
            state = "installed"
        elif task_snap["state"] == "failed":
            state = "failed"
        else:
            state = "not_installed"
        source = resolve_source(spec)
        return {
            "id": spec.engine_id,
            "title": spec.title,
            "purpose": spec.purpose,
            "approx_size_mb": spec.approx_size_mb,
            "version": manifest.get("version") or spec.version,
            "state": state,
            "installed": installed,
            "available": bool(avail["available"]),
            "availability_source": avail["availability_source"],
            "install_path": str(self.install_dir(engine_id)),
            "runtime_path": avail.get("runtime_path", ""),
            "percent": task_snap["percent"] if state in ("downloading", "verifying", "installing") else (100.0 if state == "installed" else 0.0),
            "downloaded_bytes": task_snap["downloaded_bytes"],
            "total_bytes": task_snap["total_bytes"],
            "message": task_snap["message"],
            "error": task_snap["error"] if state == "failed" else "",
            "download_source_configured": bool(source.urls),
            "hash_verified": bool(manifest.get("hash_verified")) if installed else None,
            "installed_at": manifest.get("installed_at", ""),
            "hot_available": True,  # 两引擎下载后均无需重启梨白（见模块说明）
            "restart_required": False,
        }

    def list_status(self) -> List[Dict[str, Any]]:
        return [self.status(eid) for eid in (ENGINE_OLLAMA, ENGINE_LIBREOFFICE, ENGINE_ASR)]

    # ---------- 安装入口 ----------
    def start_install(self, engine_id: str) -> Dict[str, Any]:
        """启动后台下载（幂等：已在下载返回当前进度；已安装且可用直接返回）。"""
        if engine_id not in SPECS:
            raise KeyError(engine_id)
        current = self.status(engine_id)
        if current["state"] in ("downloading", "verifying", "installing"):
            return current
        if current["state"] == "installed":
            # ASR 例外：随包 int8 decoder 兜底可用但未补齐 fp32 时，允许一键补齐
            if not (engine_id == ENGINE_ASR and not current["installed"]):
                return current
        task = self._running.get(engine_id)
        if task is not None and not task.done():
            return current
        loop = asyncio.get_running_loop()
        self._running[engine_id] = loop.create_task(self._install_async(engine_id))
        # 立即把状态翻成 downloading，避免前端点完还看到「未下载」
        self._update_task(engine_id, state="downloading", percent=0.0, error="",
                          message="正在准备下载…")
        return self.status(engine_id)

    async def _install_async(self, engine_id: str) -> Dict[str, Any]:
        try:
            await asyncio.to_thread(self._install_blocking, engine_id)
        except Exception as exc:
            logger.warning("[OptionalEngines] %s 安装失败: %s", engine_id, exc)
            self._update_task(
                engine_id, state="failed",
                error=f"下载失败：{str(exc)[:300]}",
                message="下载失败，可重试（已下载部分会断点续传）",
            )
            self._record_center(engine_id, status="failed", message=str(exc)[:300])
            return self.status(engine_id)
        # 热可用激活（失败不判安装失败）
        try:
            if engine_id == ENGINE_LIBREOFFICE:
                avail = self.ensure_libreoffice_linked()
                if not avail["available"]:
                    self._update_task(
                        engine_id, state="idle",
                        message="已下载；梨白内核就绪后自动挂载，文档预览随后可用（无需重启梨白）",
                    )
            elif engine_id == ENGINE_ASR:
                from app.services import asr_engine

                asr_engine.reset_recognizer()
                # 补齐后立刻后台预热，第一次点击不用等模型加载
                asr_engine.prewarm_async()
            else:
                await self._activate_ollama()
        except Exception as exc:
            logger.warning("[OptionalEngines] %s 激活失败（已下载，可重试启动）: %s", engine_id, exc)
            self._update_task(engine_id, state="idle",
                              message=f"已下载，但自动激活失败：{str(exc)[:160]}。可在本页重试启动。")
        return self.status(engine_id)

    async def _activate_ollama(self) -> None:
        from app.core.ollama_manager import get_manager

        mgr = get_manager()
        refresh = getattr(mgr, "refresh_binary", None)
        if callable(refresh):
            refresh()
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return
        started = await mgr.start_service()
        if not started:
            self._update_task(
                ENGINE_OLLAMA, state="idle",
                message="已下载；引擎未能自动启动，可在本页点「启动引擎」重试（无需重启梨白）",
            )

    # ---------- 下载与落位（阻塞线程） ----------
    def _update_task(self, engine_id: str, **kwargs: Any) -> None:
        with self._lock:
            task = self._tasks[engine_id]
            for key, value in kwargs.items():
                setattr(task, key, value)
            task.updated_at = time.time()

    def _record_center(self, engine_id: str, *, status: str, percent: float = 0.0,
                       current: int = 0, total: int = 0, message: str = "") -> None:
        try:
            from app.services.download_task_store import record_task

            spec = SPECS[engine_id]
            record_task(
                kind="engine",
                ref_id=engine_id,
                title=spec.title,
                status=status,
                percent=percent,
                current=current,
                total=total,
                message=message,
                dest_path=str(self.install_dir(engine_id)),
                throttle_seconds=1.0 if status == "downloading" else 0,
            )
        except Exception as exc:
            logger.debug("[OptionalEngines] 下载中心登记跳过: %s", exc)

    def _progress(self, engine_id: str, downloaded: int, total: int) -> None:
        percent = round(downloaded * 100.0 / total, 1) if total > 0 else 0.0
        self._update_task(
            engine_id, state="downloading", percent=min(99.0, percent),
            downloaded_bytes=downloaded, total_bytes=total,
            message=f"正在下载… {downloaded // (1024 * 1024)} / "
                    f"{(total // (1024 * 1024)) if total else '?'} MB",
        )
        self._record_center(engine_id, status="downloading", percent=percent,
                            current=downloaded, total=total)

    def _install_blocking(self, engine_id: str) -> None:
        spec = SPECS[engine_id]
        source = resolve_source(spec)
        if not source.urls:
            raise RuntimeError("未配置下载源（LIBAI_ENGINE_*_URL），无法下载")
        root = engines_root(self.data_dir)
        root.mkdir(parents=True, exist_ok=True)
        if spec.artifact_kind == "multi_file":
            self._install_multi_file(spec, source, root)
            return
        part_path = root / f".{engine_id}.part"
        self._record_center(engine_id, status="downloading", percent=0, message="开始下载")

        last_error: Optional[Exception] = None
        payload_meta: Dict[str, Any] = {}
        for url in source.urls:
            try:
                if spec.artifact_kind == "zip_entry":
                    payload_meta = self._download_zip_entry(spec, url, part_path)
                else:
                    payload_meta = self._download_file(spec, url, part_path)
                payload_meta["url"] = url
                break
            except Exception as exc:
                last_error = exc
                logger.warning("[OptionalEngines] %s 下载源失败 %s: %s", engine_id, url, exc)
        else:
            raise RuntimeError(f"所有下载源均失败：{last_error}")

        # 校验哈希（配置了才验；zip_entry 的 CRC32 在解压时已验）
        self._update_task(engine_id, state="verifying", percent=99.0, message="正在校验文件完整性…")
        hash_verified = bool(payload_meta.get("crc_verified"))
        if source.sha256_hex or source.sha512_b64:
            digest_ok = self._verify_hash(part_path, source)
            if not digest_ok:
                part_path.unlink(missing_ok=True)
                raise RuntimeError("下载文件哈希校验不通过，已删除残片，请重试")
            hash_verified = True

        # 解压/落位到 staging，校验后原子换入
        self._update_task(engine_id, state="installing", percent=99.5, message="正在安装…")
        staging = root / f".staging-{engine_id}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        try:
            staging.mkdir(parents=True)
            if spec.artifact_kind == "tgz":
                self._extract_tgz(part_path, staging)
            else:
                # part 里是 zip 条目的压缩字节，解压出 ollama.exe
                self._decompress_zip_entry(part_path, payload_meta, staging / spec.zip_entry_name)
            missing = [rel for rel in spec.required_files if not (staging / rel).is_file()]
            if missing:
                raise RuntimeError(f"安装包缺少必需文件：{', '.join(missing)}")
            if engine_id == ENGINE_OLLAMA:
                head = (staging / "ollama.exe").read_bytes()[:2]
                if head != b"MZ":
                    raise RuntimeError("下载的 ollama.exe 不是有效的 Windows 可执行文件")
            manifest = {
                "engine_id": engine_id,
                "version": spec.version,
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "source": source.source_label,
                "hash_verified": bool(hash_verified or payload_meta.get("crc_verified")),
            }
            (staging / "installed.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._atomic_swap_dir(staging, self.install_dir(engine_id))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        part_path.unlink(missing_ok=True)
        self._update_task(engine_id, state="idle", percent=100.0, error="",
                          message="已下载并安装，可直接使用（无需重启梨白）")
        self._record_center(engine_id, status="completed", percent=100.0,
                            message="可选引擎已安装")

    def _install_multi_file(self, spec: EngineSpec, source: SourceConfig, root: Path) -> None:
        """多文件模型补齐：本机已有的文件复用拷贝，只下载缺的（断点续传）。

        源前缀 = LIBAI_ENGINE_ASR_URL 或内置 HuggingFace 作者仓 resolve 前缀，
        实际文件 URL = 前缀 + "/" + 文件名。无官方哈希可验时如实 hash_verified=False，
        只做大小非零校验，不假装验过。
        """
        base_url = source.urls[0].rstrip("/")
        staging = root / f".staging-{spec.engine_id}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._record_center(spec.engine_id, status="downloading", percent=0, message="开始补齐")
        # 复用来源：已下载目录 + asr_engine 全部候选目录（随包/开发态）
        reuse_dirs: List[Path] = [self.install_dir(spec.engine_id) / ASR_MODEL_NAME]
        try:
            from app.services import asr_engine

            reuse_dirs.extend(asr_engine.model_dir_candidates())
        except Exception:
            pass
        downloaded_names: List[str] = []
        try:
            staging.mkdir(parents=True)
            total_files = len(spec.multi_files)
            for index, (rel, filename) in enumerate(spec.multi_files):
                dest = staging / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                reused = next(
                    (d / filename for d in reuse_dirs if (d / filename).is_file()
                     and (d / filename).stat().st_size > 0),
                    None,
                )
                if reused is not None:
                    shutil.copyfile(reused, dest)
                    self._update_task(
                        spec.engine_id, state="installing",
                        percent=round((index + 1) * 100.0 / total_files, 1),
                        message=f"复用本机已有文件 {filename}",
                    )
                    continue
                part_path = root / f".{spec.engine_id}-{filename}.part"
                self._update_task(
                    spec.engine_id, state="downloading",
                    percent=round(index * 100.0 / total_files, 1),
                    message=f"正在下载缺失文件 {filename}…",
                )
                self._download_file(spec, f"{base_url}/{filename}", part_path)
                if not part_path.is_file() or part_path.stat().st_size == 0:
                    raise RuntimeError(f"下载的 {filename} 为空，请重试")
                os.replace(part_path, dest)
                downloaded_names.append(filename)
            missing = [rel for rel in spec.required_files if not (staging / rel).is_file()]
            if missing:
                raise RuntimeError(f"补齐后仍缺必需文件：{', '.join(missing)}")
            manifest = {
                "engine_id": spec.engine_id,
                "version": spec.version,
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "source": source.source_label,
                "hash_verified": False,
                "downloaded_files": downloaded_names,
            }
            (staging / "installed.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._atomic_swap_dir(staging, self.install_dir(spec.engine_id))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self._update_task(
            spec.engine_id, state="idle", percent=100.0, error="",
            message=("已补齐语音模型，可直接使用（无需重启梨白）" if downloaded_names
                     else "语音模型文件已齐全，可直接使用"),
        )
        self._record_center(spec.engine_id, status="completed", percent=100.0,
                            message="语音模型已补齐")

    @staticmethod
    def _atomic_swap_dir(staging: Path, target: Path) -> None:
        backup = target.with_name(f".{target.name}.old-{uuid.uuid4().hex[:8]}")
        moved_old = False
        if target.exists():
            os.replace(target, backup)
            moved_old = True
        try:
            os.replace(staging, target)
        except Exception:
            if moved_old and backup.exists() and not target.exists():
                os.replace(backup, target)
            raise
        if moved_old:
            shutil.rmtree(backup, ignore_errors=True)

    @staticmethod
    def _verify_hash(path: Path, source: SourceConfig) -> bool:
        if source.sha256_hex:
            hasher: Any = hashlib.sha256()
            expected = source.sha256_hex
            encode = lambda d: d.hexdigest()  # noqa: E731
        else:
            hasher = hashlib.sha512()
            expected = source.sha512_b64
            encode = lambda d: base64.b64encode(d.digest()).decode("ascii")  # noqa: E731
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                hasher.update(chunk)
        return encode(hasher) == expected

    def _download_file(self, spec: EngineSpec, url: str, part_path: Path) -> Dict[str, Any]:
        """整文件下载（tgz），.part + Range 断点续传。"""
        existing = part_path.stat().st_size if part_path.is_file() else 0
        headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
        timeout = httpx.Timeout(connect=20.0, read=60.0, write=20.0, pool=20.0)
        with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 416 and existing > 0:
                    # 残片已完整（上次下完没来得及校验）：直接进入校验
                    return {"resumed_bytes": existing}
                if resp.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {resp.status_code}")
                resumed = existing if resp.status_code == 206 else 0
                total = 0
                content_range = resp.headers.get("content-range") or ""
                if "/" in content_range:
                    tail = content_range.rsplit("/", 1)[-1].strip()
                    total = int(tail) if tail.isdigit() else 0
                if not total:
                    length = resp.headers.get("content-length") or ""
                    total = resumed + int(length) if length.isdigit() else 0
                downloaded = resumed
                mode = "ab" if resumed else "wb"
                with part_path.open(mode) as out:
                    for chunk in resp.iter_bytes(chunk_size=262144):
                        if not chunk:
                            continue
                        out.write(chunk)
                        downloaded += len(chunk)
                        self._progress(spec.engine_id, downloaded, total)
        if total and downloaded < total:
            raise RuntimeError(f"下载中断（{downloaded}/{total} 字节），可重试断点续传")
        return {"downloaded_bytes": downloaded, "total_bytes": total}

    def _download_zip_entry(self, spec: EngineSpec, url: str, part_path: Path) -> Dict[str, Any]:
        """只 Range 拉取官方 zip 内单个条目的压缩字节到 .part（支持断点续传）。"""
        from app.services.ollama_gpu_runtime import _fetch_zip_central_directory

        entries = _fetch_zip_central_directory(url)
        entry = next((e for e in entries if e.name == spec.zip_entry_name), None)
        if entry is None:
            raise RuntimeError(f"官方压缩包内未找到 {spec.zip_entry_name}")
        timeout = httpx.Timeout(connect=20.0, read=60.0, write=20.0, pool=20.0)
        with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False) as client:
            lh = client.get(url, headers={
                "Range": f"bytes={entry.local_header_offset}-{entry.local_header_offset + 29}"
            })
            if lh.status_code not in (200, 206) or lh.content[:4] != b"PK\x03\x04":
                raise RuntimeError("读取 zip 条目头失败")
            fn_len = int.from_bytes(lh.content[26:28], "little")
            ex_len = int.from_bytes(lh.content[28:30], "little")
            data_start = entry.local_header_offset + 30 + fn_len + ex_len
            data_end = data_start + entry.comp_size - 1

            existing = part_path.stat().st_size if part_path.is_file() else 0
            if existing > entry.comp_size:
                existing = 0
                part_path.unlink(missing_ok=True)
            if existing == entry.comp_size and existing > 0:
                self._progress(spec.engine_id, existing, entry.comp_size)
                return {"entry": entry, "crc_verified": False}
            headers = {"Range": f"bytes={data_start + existing}-{data_end}"}
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {resp.status_code}")
                resumed = existing if resp.status_code == 206 else 0
                downloaded = resumed
                with part_path.open("ab" if resumed else "wb") as out:
                    for chunk in resp.iter_bytes(chunk_size=262144):
                        if not chunk:
                            continue
                        out.write(chunk)
                        downloaded += len(chunk)
                        self._progress(spec.engine_id, downloaded, entry.comp_size)
        if downloaded < entry.comp_size:
            raise RuntimeError(f"下载中断（{downloaded}/{entry.comp_size} 字节），可重试断点续传")
        return {"entry": entry, "crc_verified": False}

    @staticmethod
    def _decompress_zip_entry(part_path: Path, meta: Dict[str, Any], dest: Path) -> None:
        entry = meta["entry"]
        raw = part_path.read_bytes()
        if entry.compress_type == 8:
            data = zlib.decompress(raw, -zlib.MAX_WBITS)
        elif entry.compress_type == 0:
            data = raw
        else:
            raise RuntimeError(f"不支持的 zip 压缩方式 {entry.compress_type}")
        if (zlib.crc32(data) & 0xFFFFFFFF) != (entry.crc32 & 0xFFFFFFFF):
            part_path.unlink(missing_ok=True)
            raise RuntimeError("ollama.exe CRC32 校验不通过，已删除残片，请重试")
        if len(data) != entry.uncomp_size:
            part_path.unlink(missing_ok=True)
            raise RuntimeError("ollama.exe 解压大小不符，已删除残片，请重试")
        dest.write_bytes(data)
        meta["crc_verified"] = True

    @staticmethod
    def _extract_tgz(part_path: Path, staging: Path) -> None:
        with tarfile.open(part_path, "r:gz") as tf:
            members = tf.getmembers()
            for member in members:
                name = member.name.replace("\\", "/")
                # npm tgz 结构为 package/...；剥掉前缀，拒绝路径穿越
                rel = name[len("package/"):] if name.startswith("package/") else name
                if not rel or rel.endswith("/"):
                    continue
                dest = (staging / rel).resolve()
                if staging.resolve() not in dest.parents and dest != staging.resolve():
                    raise RuntimeError(f"安装包包含非法路径：{member.name}")
                if not member.isfile():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 1024)

    # ---------- 安装器勾选消费 ----------
    def consume_installer_selection(self) -> List[str]:
        """首次启动消费 NSIS 勾选：选中的未装引擎后台下载；失败不阻断。返回已启动列表。"""
        path = installer_selection_path(self.data_dir)
        if not path.is_file():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("[OptionalEngines] 安装器勾选文件损坏，忽略: %s", exc)
            return []
        if not isinstance(payload, dict) or payload.get("consumed"):
            return []
        selected = payload.get("selected") or []
        started: List[str] = []
        for engine_id in selected:
            if engine_id not in SPECS:
                continue
            current = self.status(engine_id)
            if current["state"] == "installed":
                continue
            try:
                self.start_install(engine_id)
                started.append(engine_id)
            except Exception as exc:
                logger.warning("[OptionalEngines] 按安装勾选启动 %s 下载失败: %s", engine_id, exc)
        payload["consumed"] = True
        payload["consumed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        try:
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            logger.warning("[OptionalEngines] 标记勾选已消费失败: %s", exc)
        if started:
            logger.info("[OptionalEngines] 已按安装时勾选后台下载: %s", started)
        return started


_service: Optional[OptionalEngineService] = None


def get_optional_engine_service() -> OptionalEngineService:
    global _service
    if _service is None:
        _service = OptionalEngineService()
    return _service


def schedule_installer_selection_consume() -> None:
    """后端启动时调用：挂载已下载的 LibreOffice + 消费安装勾选（均不阻断启动）。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    service = get_optional_engine_service()
    try:
        service.ensure_libreoffice_linked()
    except Exception as exc:
        logger.debug("[OptionalEngines] 启动挂载 LibreOffice 跳过: %s", exc)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.call_later(2.0, lambda: _consume_safely(service))


def _consume_safely(service: OptionalEngineService) -> None:
    try:
        service.consume_installer_selection()
    except Exception as exc:
        logger.warning("[OptionalEngines] 消费安装勾选失败（设置页可手动安装）: %s", exc)

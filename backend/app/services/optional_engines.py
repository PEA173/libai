"""optional_engines.py — 可选引擎按需下载/一键补齐服务（六项）。

- ollama 本地模型引擎 / libreoffice 文档预览 / asr 语音输入模型（既有三项）；
- vision 本地视觉模型：llama-server 二进制随包内置（release bin 门禁必带），
  缺的是模型两件套（主模型 GGUF + mmproj 视觉投影），一键补齐只下缺的；
- cloudflared 公网隧道二进制：官方 GitHub release 钉版本 + sha256 校验；
- browser 浏览器内核：Playwright Chromium + Headless Shell，按本机
  playwright 包 browsers.json 的 revision/browserVersion 从官方 CDN 拉 zip，
  解到软件目录 cache/ms-playwright（locality 的 PLAYWRIGHT_BROWSERS_PATH）。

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
import zipfile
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
ENGINE_VISION = "vision"
ENGINE_CLOUDFLARED = "cloudflared"
ENGINE_BROWSER = "browser"

# 本地视觉模型（Qwen2.5-VL-3B-Instruct，llama-server --mmproj 两件套）。
# 源：ggml-org（llama.cpp 维护方）HuggingFace 官方 GGUF 仓 resolve 前缀，
# 与 ASR 同口径（LIBAI_ENGINE_VISION_URL 可覆盖前缀）。
# 文件大小为仓内清单值（主模型 1,929,901,056 B / mmproj Q8_0 844,757,728 B，
# 2026-12-20 查仓文件清单）；官方未给可钉死的哈希清单，下载后只验 GGUF 魔数
# + 大小非零，manifest 如实 hash_verified=False 并记录实测 sha256，不假装验过。
VISION_MODEL_ID = "qwen2.5-vl-3b-instruct"
VISION_HF_BASE = (
    "https://huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF/resolve/main"
)
VISION_MODEL_FILES = (
    ("Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf", 1_929_901_056),
    ("mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf", 844_757_728),
)

# cloudflared 公网隧道：官方 GitHub release 钉版本，sha256 取官方 release
# 说明的校验清单（2026-12-20 核对）。LIBAI_ENGINE_CLOUDFLARED_URL/_SHA256 可覆盖。
CLOUDFLARED_VERSION = "2026.11.2"
CLOUDFLARED_URL = (
    "https://github.com/cloudflare/cloudflared/releases/download/"
    f"{CLOUDFLARED_VERSION}/cloudflared-windows-amd64.exe"
)
CLOUDFLARED_SHA256 = "555b46c85582461d189cac30d14ad05480d612613801be9f110b8ce08c5b2113"

# 浏览器内核：Playwright 官方 CDN。版本不写死——运行时读本机 playwright 包
# driver/package/browsers.json 的 chromium revision/browserVersion：
# 新版（Chrome for Testing）走 builds/cft/<browserVersion>/win64/*.zip，
# 旧版走 dbazure/.../builds/chromium/<revision>/*.zip。
# LIBAI_ENGINE_BROWSER_URL 可覆盖为源前缀（实际文件 = 前缀 + "/" + zip 名）。
BROWSER_CDN_CFT = "https://cdn.playwright.dev/builds/cft"
BROWSER_CDN_LEGACY = (
    "https://cdn.playwright.dev/dbazure/download/playwright/builds/chromium"
)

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
    artifact_kind: str  # "tgz" | "zip_entry" | "multi_file" | "single_file" | "browser_zip"
    required_files: Tuple[str, ...]  # 相对安装目录，校验用
    default_urls: Tuple[str, ...]
    default_sha512_b64: str = ""
    default_sha256_hex: str = ""
    zip_entry_name: str = ""
    # multi_file: (相对安装目录路径, 下载文件名)；default_urls[0] 为源前缀
    multi_files: Tuple[Tuple[str, str], ...] = ()
    # multi_file 各文件预期字节（进度加权 + 大小 sanity；0=未知等权）
    multi_file_sizes: Tuple[int, ...] = ()
    # single_file: 落位文件名
    single_file_name: str = ""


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
        multi_file_sizes=(173_500_000, 13_200_000, 3_100_000, 55_000),
    ),
    ENGINE_VISION: EngineSpec(
        engine_id=ENGINE_VISION,
        title="本地视觉模型（llama 视觉）",
        purpose="封面分析等图片理解用的本地视觉模型（Qwen2.5-VL-3B，主模型 + mmproj 两件套，"
                "由随包 llama-server 运行）。本机已有其一时只下载缺的那个；不装不影响云端视觉模型。",
        approx_size_mb=2650,
        version="Qwen2.5-VL-3B Q4_K_M + mmproj Q8_0",
        artifact_kind="multi_file",
        required_files=tuple(f"{VISION_MODEL_ID}/{name}" for name, _ in VISION_MODEL_FILES),
        default_urls=(VISION_HF_BASE,),
        multi_files=tuple((f"{VISION_MODEL_ID}/{name}", name) for name, _ in VISION_MODEL_FILES),
        multi_file_sizes=tuple(size for _, size in VISION_MODEL_FILES),
    ),
    ENGINE_CLOUDFLARED: EngineSpec(
        engine_id=ENGINE_CLOUDFLARED,
        title="公网隧道组件（cloudflared）",
        purpose="手机远程访问的公网隧道二进制（Cloudflare 官方）。不装只能局域网访问；"
                "本机已装 cloudflared 时会自动复用系统那份。",
        approx_size_mb=53,
        version=CLOUDFLARED_VERSION,
        artifact_kind="single_file",
        required_files=("cloudflared.exe",),
        default_urls=(CLOUDFLARED_URL,),
        default_sha256_hex=CLOUDFLARED_SHA256,
        single_file_name="cloudflared.exe",
    ),
    ENGINE_BROWSER: EngineSpec(
        engine_id=ENGINE_BROWSER,
        title="浏览器内核（Playwright Chromium）",
        purpose="扫榜兜底、站点登录、内置浏览器等功能用的 Chromium 内核（含无头壳，"
                "下载约 310 MB、解压后约 700 MB）。系统已装同版内核时会自动复用。",
        approx_size_mb=310,
        version="",  # 运行时按本机 playwright 包 browsers.json 显示
        artifact_kind="browser_zip",
        required_files=(),  # 落点在 cache/ms-playwright/chromium-<rev>，动态校验
        default_urls=(BROWSER_CDN_CFT,),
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


def downloaded_cloudflared_path(data_dir: Optional[Path] = None) -> Path:
    return engine_install_dir(ENGINE_CLOUDFLARED, data_dir) / "cloudflared.exe"


def downloaded_vision_model_dir(data_dir: Optional[Path] = None) -> Path:
    return engine_install_dir(ENGINE_VISION, data_dir) / VISION_MODEL_ID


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
        sha256_hex=env_sha256 or spec.default_sha256_hex,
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
        browsers_dir: Optional[Path] = None,
    ) -> None:
        self._data_dir = data_dir
        self._dsh_node_modules = dsh_node_modules
        self._browsers_dir = browsers_dir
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
        if spec.engine_id == ENGINE_BROWSER:
            found = self._browser_kernel_dirs(self.browsers_dir)
            return bool(found["chromium"] and found["headless_shell"])
        root = self.install_dir(spec.engine_id)
        return all((root / rel).is_file() for rel in spec.required_files)

    @property
    def browsers_dir(self) -> Path:
        """Playwright 内核落点：软件目录 cache/ms-playwright（locality 口径）。"""
        if self._browsers_dir is not None:
            return self._browsers_dir
        env = (os.environ.get("LIBAI_BROWSERS_DIR") or "").strip()
        if env:
            return Path(env)
        try:
            from app.core import paths as _paths

            return Path(_paths.PLAYWRIGHT_BROWSERS_DIR)
        except Exception:
            return self.data_dir.parent / "cache" / "ms-playwright"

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

    # ---------- 视觉模型可用性 ----------
    def _vision_dirs(self) -> List[Path]:
        """(随包/既有模型目录, 一键补齐落点) —— 与 vision_engine.model_files 同口径。"""
        dirs: List[Path] = []
        try:
            from app.services import vision_engine

            _exe, model_dir, _pid, _log = vision_engine.resolve_paths()
            dirs.append(Path(model_dir))
        except Exception:
            pass
        dirs.append(downloaded_vision_model_dir(self.data_dir))
        return dirs

    @staticmethod
    def _vision_pair_in(directory: Path) -> Tuple[Optional[Path], Optional[Path]]:
        gguf: Optional[Path] = None
        mmproj: Optional[Path] = None
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            return None, None
        for name in names:
            if not name.lower().endswith(".gguf"):
                continue
            path = directory / name
            if not path.is_file() or path.stat().st_size == 0:
                continue
            if name.lower().startswith("mmproj"):
                mmproj = mmproj or path
            elif gguf is None:
                gguf = path
        return gguf, mmproj

    def _vision_availability(self) -> Dict[str, Any]:
        binary = ""
        try:
            from app.services import vision_engine

            binary = vision_engine.resolve_paths()[0]
        except Exception:
            pass
        binary_ok = bool(binary) and os.path.isfile(binary)
        missing: List[str] = []
        pair_dir: Optional[Path] = None
        any_gguf = any_mmproj = False
        for directory in self._vision_dirs():
            gguf, mmproj = self._vision_pair_in(directory)
            any_gguf = any_gguf or gguf is not None
            any_mmproj = any_mmproj or mmproj is not None
            if gguf and mmproj and pair_dir is None:
                pair_dir = directory
        if not any_gguf:
            missing.append("视觉主模型 GGUF（Qwen2.5-VL-3B Q4_K_M，约 1.9 GB）")
        if not any_mmproj:
            missing.append("mmproj 视觉投影文件（约 0.8 GB）")
        if any_gguf and any_mmproj and pair_dir is None:
            missing.append("主模型与 mmproj 不在同一目录（点一键补齐会自动归到一起，不重下）")
        if not binary_ok:
            missing.append("llama-server 引擎二进制（随包内置，缺失请修复/重装梨白）")
        downloaded = self._is_installed_on_disk(SPECS[ENGINE_VISION])
        if pair_dir is not None and binary_ok:
            return {
                "available": True,
                "availability_source": "downloaded" if downloaded else "bundled",
                "runtime_path": str(pair_dir),
                "missing_files": [],
            }
        return {
            "available": False,
            "availability_source": "downloaded" if downloaded else "missing",
            "runtime_path": str(pair_dir or downloaded_vision_model_dir(self.data_dir)),
            "missing_files": missing,
        }

    # ---------- cloudflared 可用性 ----------
    def _cloudflared_availability(self) -> Dict[str, Any]:
        downloaded = downloaded_cloudflared_path(self.data_dir)
        if downloaded.is_file() and downloaded.stat().st_size > 0:
            return {"available": True, "availability_source": "downloaded",
                    "runtime_path": str(downloaded), "missing_files": []}
        # 系统/随包既有那份：与 mobile_sync.find_binary 同口径（不 import api 层）
        env_bin = (os.environ.get("CLOUDFLARED_BIN") or "").strip()
        exe_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
        candidates: List[Path] = []
        if env_bin:
            candidates.append(Path(env_bin))
        backend = Path(__file__).resolve().parents[2]
        repo = backend.parent
        candidates += [
            repo / "bin" / exe_name, repo / "runtime" / exe_name,
            backend / "bin" / exe_name, repo / "tools" / exe_name,
            repo / exe_name,
        ]
        for candidate in candidates:
            if candidate.is_file():
                return {"available": True, "availability_source": "bundled",
                        "runtime_path": str(candidate), "missing_files": []}
        found = shutil.which("cloudflared")
        if found and os.path.isfile(found):
            return {"available": True, "availability_source": "system",
                    "runtime_path": found, "missing_files": []}
        if os.name == "nt":
            for raw in (
                r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
                r"C:\Program Files\cloudflared\cloudflared.exe",
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "cloudflared", "cloudflared.exe"),
                os.path.join(os.path.expanduser("~"), ".cloudflared", "cloudflared.exe"),
            ):
                if raw and os.path.isfile(raw):
                    return {"available": True, "availability_source": "system",
                            "runtime_path": raw, "missing_files": []}
        return {"available": False, "availability_source": "missing",
                "runtime_path": str(downloaded),
                "missing_files": [f"cloudflared 隧道二进制（约 53 MB，官方 v{CLOUDFLARED_VERSION}）"]}

    # ---------- 浏览器内核可用性 ----------
    @staticmethod
    def _browser_kernel_dirs(browsers_dir: Path) -> Dict[str, Optional[Path]]:
        """目录里有没有 Chromium / Headless Shell 内核（认任意 revision 子目录）。"""
        found: Dict[str, Optional[Path]] = {"chromium": None, "headless_shell": None}
        try:
            names = sorted(os.listdir(browsers_dir))
        except OSError:
            return found
        for name in names:
            candidate = browsers_dir / name
            if not candidate.is_dir():
                continue
            if name.startswith("chromium_headless_shell-") or name.startswith("chromium-headless-shell-"):
                key, exes = "headless_shell", ("chrome-headless-shell.exe", "chrome-headless-shell")
            elif name.startswith("chromium-"):
                key, exes = "chromium", ("chrome.exe", "chrome")
            else:
                continue
            if found[key] is not None:
                continue
            for root, _dirs, files in os.walk(candidate):
                if any(f in files for f in exes):
                    found[key] = candidate
                    break
        return found

    @staticmethod
    def _system_browsers_dir() -> Path:
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            return Path(base) / "ms-playwright"
        return Path(os.path.expanduser("~/.cache/ms-playwright"))

    def _browser_availability(self) -> Dict[str, Any]:
        local = self._browser_kernel_dirs(self.browsers_dir)
        if local["chromium"] and local["headless_shell"]:
            return {"available": True, "availability_source": "downloaded",
                    "runtime_path": str(self.browsers_dir), "missing_files": []}
        system_dir = self._system_browsers_dir()
        if system_dir != self.browsers_dir:
            system = self._browser_kernel_dirs(system_dir)
            if system["chromium"] and system["headless_shell"]:
                return {"available": True, "availability_source": "system",
                        "runtime_path": str(system_dir), "missing_files": []}
        missing: List[str] = []
        if not local["chromium"]:
            missing.append("Chromium 内核（约 200 MB）")
        if not local["headless_shell"]:
            missing.append("Chromium 无头壳 Headless Shell（约 110 MB）")
        return {"available": False, "availability_source": "missing",
                "runtime_path": str(self.browsers_dir), "missing_files": missing}

    @staticmethod
    def _playwright_chromium_info() -> Dict[str, str]:
        """本机 playwright 包 browsers.json 里的 chromium revision/browserVersion。"""
        info = {"revision": "", "browser_version": "", "playwright_version": ""}
        try:
            import importlib.util

            spec = importlib.util.find_spec("playwright")
            if spec is None or not spec.submodule_search_locations:
                return info
            root = Path(list(spec.submodule_search_locations)[0])
            data = json.loads(
                (root / "driver" / "package" / "browsers.json").read_text(encoding="utf-8"))
            for entry in data.get("browsers", []):
                if entry.get("name") == "chromium":
                    info["revision"] = str(entry.get("revision") or "")
                    info["browser_version"] = str(entry.get("browserVersion") or "")
                    break
            try:
                from importlib.metadata import version as _pkg_version

                info["playwright_version"] = _pkg_version("playwright")
            except Exception:
                pass
        except Exception as exc:
            logger.debug("[OptionalEngines] playwright browsers.json 读取跳过: %s", exc)
        return info

    # ---------- 状态汇总 ----------
    def status(self, engine_id: str) -> Dict[str, Any]:
        spec = SPECS[engine_id]
        if engine_id == ENGINE_LIBREOFFICE:
            avail = self.ensure_libreoffice_linked()
        elif engine_id == ENGINE_ASR:
            avail = self._asr_availability()
        elif engine_id == ENGINE_VISION:
            avail = self._vision_availability()
        elif engine_id == ENGINE_CLOUDFLARED:
            avail = self._cloudflared_availability()
        elif engine_id == ENGINE_BROWSER:
            avail = self._browser_availability()
        else:
            avail = self._ollama_availability()
        missing_files = list(avail.get("missing_files") or [])
        if not missing_files and not avail["available"]:
            root = self.install_dir(engine_id)
            missing_files = [rel for rel in spec.required_files
                             if not (root / rel).is_file()]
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
            "version": manifest.get("version") or spec.version or (
                self._playwright_chromium_info()["browser_version"]
                if engine_id == ENGINE_BROWSER else ""),
            "state": state,
            "installed": installed,
            "available": bool(avail["available"]),
            "availability_source": avail["availability_source"],
            "install_path": str(self.browsers_dir if engine_id == ENGINE_BROWSER
                                 else self.install_dir(engine_id)),
            "missing_files": missing_files,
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
        return [self.status(eid) for eid in (
            ENGINE_OLLAMA, ENGINE_LIBREOFFICE, ENGINE_ASR,
            ENGINE_VISION, ENGINE_CLOUDFLARED, ENGINE_BROWSER)]

    # ---------- 安装入口 ----------
    def start_install(self, engine_id: str) -> Dict[str, Any]:
        """启动后台下载（幂等：已在下载返回当前进度；已安装且可用直接返回）。"""
        if engine_id not in SPECS:
            raise KeyError(engine_id)
        current = self.status(engine_id)
        if current["state"] in ("downloading", "verifying", "installing"):
            return current
        if current["state"] == "installed":
            # ASR/视觉例外：随包件兜底可用但下载落点未补齐时，允许一键补齐；
            # 已下载但仍不可用（如视觉缺 llama-server 二进制）也允许重试补齐
            if not (engine_id in (ENGINE_ASR, ENGINE_VISION)
                    and (not current["installed"] or not current["available"])):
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
            elif engine_id == ENGINE_BROWSER:
                # 内核就位后把 Playwright 指回软件目录那份（locality 同口径）
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(self.browsers_dir)
            elif engine_id in (ENGINE_VISION, ENGINE_CLOUDFLARED):
                # 视觉：下次启动引擎时自动认补齐目录；隧道：下次开启隧道时
                # find_binary 自动认下载落点。均无需重启梨白、无需预热。
                avail = (self._vision_availability() if engine_id == ENGINE_VISION
                         else self._cloudflared_availability())
                if not avail["available"] and avail.get("missing_files"):
                    self._update_task(
                        engine_id, state="idle",
                        message="已补齐下载文件；仍缺：" + "、".join(avail["missing_files"]))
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
                dest_path=str(self.browsers_dir if engine_id == ENGINE_BROWSER
                              else self.install_dir(engine_id)),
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
        if spec.artifact_kind == "browser_zip":
            self._install_browser(spec, source, root)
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
            elif spec.artifact_kind == "single_file":
                shutil.copyfile(part_path, staging / spec.single_file_name)
            else:
                # part 里是 zip 条目的压缩字节，解压出 ollama.exe
                self._decompress_zip_entry(part_path, payload_meta, staging / spec.zip_entry_name)
            missing = [rel for rel in spec.required_files if not (staging / rel).is_file()]
            if missing:
                raise RuntimeError(f"安装包缺少必需文件：{', '.join(missing)}")
            exe_name = ("ollama.exe" if engine_id == ENGINE_OLLAMA
                        else spec.single_file_name)
            if exe_name:
                head = (staging / exe_name).read_bytes()[:2]
                if head != b"MZ":
                    raise RuntimeError(f"下载的 {exe_name} 不是有效的 Windows 可执行文件")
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

    def _multi_reuse_dirs(self, spec: EngineSpec) -> List[Path]:
        """多文件补齐的复用来源（本机已有就不重下）。"""
        if spec.engine_id == ENGINE_ASR:
            dirs = [self.install_dir(spec.engine_id) / ASR_MODEL_NAME]
            try:
                from app.services import asr_engine

                dirs.extend(asr_engine.model_dir_candidates())
            except Exception:
                pass
            return dirs
        if spec.engine_id == ENGINE_VISION:
            return self._vision_dirs()
        return [self.install_dir(spec.engine_id)]

    def _find_reuse_file(self, spec: EngineSpec, filename: str,
                         reuse_dirs: List[Path]) -> Optional[Path]:
        for directory in reuse_dirs:
            exact = directory / filename
            if exact.is_file() and exact.stat().st_size > 0:
                return exact
        if spec.engine_id == ENGINE_VISION:
            # 既有模型文件名未必是官方名：主模型认任意非 mmproj GGUF，
            # mmproj 认任意 mmproj*.gguf（与 vision_engine.model_files 同口径）
            want_mmproj = filename.lower().startswith("mmproj")
            for directory in reuse_dirs:
                gguf, mmproj = self._vision_pair_in(directory)
                found = mmproj if want_mmproj else gguf
                if found is not None:
                    return found
        return None

    def _install_multi_file(self, spec: EngineSpec, source: SourceConfig, root: Path) -> None:
        """多文件模型补齐（语音/视觉）：本机已有的文件复用拷贝，只下载缺的（断点续传）。

        源前缀 = LIBAI_ENGINE_<ID>_URL 或内置 HuggingFace 仓 resolve 前缀，
        实际文件 URL = 前缀 + "/" + 文件名。无官方哈希可验时如实 hash_verified=False，
        只做大小非零 + 格式魔数（GGUF）校验并记录实测 sha256，不假装验过。
        """
        base_url = source.urls[0].rstrip("/")
        staging = root / f".staging-{spec.engine_id}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._record_center(spec.engine_id, status="downloading", percent=0, message="开始补齐")
        reuse_dirs = self._multi_reuse_dirs(spec)
        downloaded_names: List[str] = []
        # 进度按预期字节加权（视觉主模型 1.9GB vs mmproj 0.8GB，等权会严重失真）
        weights = [spec.multi_file_sizes[i] if i < len(spec.multi_file_sizes) else 0
                   for i in range(len(spec.multi_files))]
        if not any(weights):
            weights = [1] * len(spec.multi_files)
        total_weight = float(sum(weights)) or 1.0
        done_weight = 0.0
        try:
            staging.mkdir(parents=True)
            for index, (rel, filename) in enumerate(spec.multi_files):
                dest = staging / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                reused = self._find_reuse_file(spec, filename, reuse_dirs)
                if reused is not None:
                    shutil.copyfile(reused, dest)
                    done_weight += weights[index]
                    self._update_task(
                        spec.engine_id, state="installing",
                        percent=round(done_weight * 100.0 / total_weight, 1),
                        message=f"复用本机已有文件 {filename}",
                    )
                    continue
                part_path = root / f".{spec.engine_id}-{filename}.part"
                base_done = done_weight
                file_weight = float(weights[index])

                def _cb(downloaded: int, total: int, _base=base_done,
                        _w=file_weight, _name=filename) -> None:
                    fraction = (downloaded / total) if total > 0 else 0.0
                    percent = round((_base + _w * min(1.0, fraction)) * 100.0 / total_weight, 1)
                    self._update_task(
                        spec.engine_id, state="downloading",
                        percent=min(99.0, percent),
                        downloaded_bytes=downloaded, total_bytes=total,
                        message=f"正在下载缺失文件 {_name}… "
                                f"{downloaded // (1024 * 1024)} / "
                                f"{(total // (1024 * 1024)) if total else '?'} MB",
                    )
                    self._record_center(spec.engine_id, status="downloading",
                                        percent=percent, current=downloaded, total=total)

                self._update_task(
                    spec.engine_id, state="downloading",
                    percent=round(done_weight * 100.0 / total_weight, 1),
                    message=f"正在下载缺失文件 {filename}…",
                )
                self._download_file(spec, f"{base_url}/{filename}", part_path,
                                    progress_cb=_cb)
                if not part_path.is_file() or part_path.stat().st_size == 0:
                    raise RuntimeError(f"下载的 {filename} 为空，请重试")
                if filename.lower().endswith(".gguf"):
                    with part_path.open("rb") as fh:
                        if fh.read(4) != b"GGUF":
                            part_path.unlink(missing_ok=True)
                            raise RuntimeError(
                                f"下载的 {filename} 不是 GGUF 模型文件，已删除残片，请重试")
                os.replace(part_path, dest)
                downloaded_names.append(filename)
                done_weight += weights[index]
            missing = [rel for rel in spec.required_files if not (staging / rel).is_file()]
            if missing:
                raise RuntimeError(f"补齐后仍缺必需文件：{', '.join(missing)}")
            file_hashes = {}
            for rel, filename in spec.multi_files:
                if filename in downloaded_names:
                    hasher = hashlib.sha256()
                    with (staging / rel).open("rb") as fh:
                        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                            hasher.update(chunk)
                    file_hashes[filename] = hasher.hexdigest()
            manifest = {
                "engine_id": spec.engine_id,
                "version": spec.version,
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "source": source.source_label,
                "hash_verified": False,
                "downloaded_files": downloaded_names,
                "file_sha256": file_hashes,
            }
            (staging / "installed.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._atomic_swap_dir(staging, self.install_dir(spec.engine_id))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        label = "视觉模型" if spec.engine_id == ENGINE_VISION else "语音模型"
        self._update_task(
            spec.engine_id, state="idle", percent=100.0, error="",
            message=(f"已补齐{label}，可直接使用（无需重启梨白）" if downloaded_names
                     else f"{label}文件已齐全，可直接使用"),
        )
        self._record_center(spec.engine_id, status="completed", percent=100.0,
                            message=f"{label}已补齐")

    # ---------- 浏览器内核安装 ----------
    def _browser_download_plan(self, source: SourceConfig) -> List[Dict[str, str]]:
        """[(zip 名, URL, 目标子目录)]；版本以本机 playwright browsers.json 为准。

        env 源（LIBAI_ENGINE_BROWSER_URL）= 源前缀，文件 = 前缀 + "/" + zip 名，
        目标 revision 仍取 browsers.json（缺失时用 env LIBAI_BROWSER_REVISION，
        再缺失用 "custom"，仅供本地源模拟/私有镜像）。
        """
        info = self._playwright_chromium_info()
        revision = info["revision"] or (os.environ.get("LIBAI_BROWSER_REVISION") or "").strip() or "custom"
        if source.source_label == "env":
            base = source.urls[0].rstrip("/")
            return [
                {"zip": "chrome-win64.zip", "url": f"{base}/chrome-win64.zip",
                 "dir": f"chromium-{revision}", "label": "Chromium 内核"},
                {"zip": "chrome-headless-shell-win64.zip",
                 "url": f"{base}/chrome-headless-shell-win64.zip",
                 "dir": f"chromium_headless_shell-{revision}", "label": "无头壳"},
            ]
        if info["browser_version"]:
            base = f"{BROWSER_CDN_CFT}/{info['browser_version']}/win64"
            return [
                {"zip": "chrome-win64.zip", "url": f"{base}/chrome-win64.zip",
                 "dir": f"chromium-{revision}", "label": "Chromium 内核"},
                {"zip": "chrome-headless-shell-win64.zip",
                 "url": f"{base}/chrome-headless-shell-win64.zip",
                 "dir": f"chromium_headless_shell-{revision}", "label": "无头壳"},
            ]
        if info["revision"]:
            base = f"{BROWSER_CDN_LEGACY}/{info['revision']}"
            return [
                {"zip": "chromium-win64.zip", "url": f"{base}/chromium-win64.zip",
                 "dir": f"chromium-{info['revision']}", "label": "Chromium 内核"},
                {"zip": "chromium-headless-shell-win64.zip",
                 "url": f"{base}/chromium-headless-shell-win64.zip",
                 "dir": f"chromium_headless_shell-{info['revision']}", "label": "无头壳"},
            ]
        raise RuntimeError(
            "未检测到 Playwright 组件，无法确定浏览器内核版本；"
            "请先修复/重装梨白，或用 LIBAI_ENGINE_BROWSER_URL 指定镜像源")

    def _install_browser(self, spec: EngineSpec, source: SourceConfig, root: Path) -> None:
        """下载 Chromium + Headless Shell zip，解到 cache/ms-playwright/<rev> 目录。

        已装的那一半不重下；zip 用 CRC 校验（zipfile testzip），无官方哈希清单，
        manifest 如实 hash_verified=False。失败保留 .part 断点续传、可重试。
        """
        plan = self._browser_download_plan(source)
        browsers_dir = self.browsers_dir
        browsers_dir.mkdir(parents=True, exist_ok=True)
        self._record_center(spec.engine_id, status="downloading", percent=0,
                            message="开始下载浏览器内核")
        existing = self._browser_kernel_dirs(browsers_dir)
        todo = []
        for item in plan:
            key = "headless_shell" if "headless" in item["dir"] else "chromium"
            if existing.get(key) is not None:
                continue
            todo.append(item)
        weights = [200 if "headless" not in item["dir"] else 110 for item in todo]
        total_weight = float(sum(weights)) or 1.0
        done_weight = 0.0
        for index, item in enumerate(todo):
            part_path = root / f".browser-{item['zip']}.part"
            base_done, file_weight = done_weight, float(weights[index])

            def _cb(downloaded: int, total: int, _base=base_done,
                    _w=file_weight, _label=item["label"]) -> None:
                fraction = (downloaded / total) if total > 0 else 0.0
                percent = round((_base + _w * min(1.0, fraction)) * 100.0 / total_weight, 1)
                self._update_task(
                    spec.engine_id, state="downloading", percent=min(99.0, percent),
                    downloaded_bytes=downloaded, total_bytes=total,
                    message=f"正在下载{_label}… {downloaded // (1024 * 1024)} / "
                            f"{(total // (1024 * 1024)) if total else '?'} MB",
                )
                self._record_center(spec.engine_id, status="downloading",
                                    percent=percent, current=downloaded, total=total)

            self._download_file(spec, item["url"], part_path, progress_cb=_cb)
            self._update_task(spec.engine_id, state="installing", percent=99.0,
                              message=f"正在解压{item['label']}…")
            staging = browsers_dir / f".staging-{item['dir']}-{uuid.uuid4().hex[:8]}"
            try:
                staging.mkdir(parents=True)
                self._extract_zip(part_path, staging)
                target = browsers_dir / item["dir"]
                # Playwright 安装完成标记（与官方 installer 同口径）
                (staging / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
                self._atomic_swap_dir(staging, target)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
            part_path.unlink(missing_ok=True)
            done_weight += weights[index]
        found = self._browser_kernel_dirs(browsers_dir)
        if not (found["chromium"] and found["headless_shell"]):
            raise RuntimeError("浏览器内核解压后仍缺 Chromium/无头壳，请重试")
        info = self._playwright_chromium_info()
        manifest_dir = self.install_dir(spec.engine_id)
        manifest_dir.mkdir(parents=True, exist_ok=True)
        (manifest_dir / "installed.json").write_text(json.dumps({
            "engine_id": spec.engine_id,
            "version": info["browser_version"],
            "revision": info["revision"],
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": source.source_label,
            "hash_verified": False,
            "browsers_dir": str(browsers_dir),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        self._update_task(spec.engine_id, state="idle", percent=100.0, error="",
                          message="浏览器内核已补齐，可直接使用（无需重启梨白）")
        self._record_center(spec.engine_id, status="completed", percent=100.0,
                            message="浏览器内核已补齐")

    @staticmethod
    def _extract_zip(part_path: Path, staging: Path) -> None:
        with zipfile.ZipFile(part_path) as zf:
            bad = zf.testzip()
            if bad is not None:
                part_path.unlink(missing_ok=True)
                raise RuntimeError(f"下载的压缩包 CRC 校验不通过（{bad}），已删除残片，请重试")
            for member in zf.infolist():
                name = member.filename.replace("\\", "/")
                if not name or name.endswith("/"):
                    continue
                dest = (staging / name).resolve()
                if staging.resolve() not in dest.parents and dest != staging.resolve():
                    raise RuntimeError(f"安装包包含非法路径：{member.filename}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 1024)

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

    def _download_file(self, spec: EngineSpec, url: str, part_path: Path,
                       progress_cb: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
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
                        if progress_cb is not None:
                            progress_cb(downloaded, total)
                        else:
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

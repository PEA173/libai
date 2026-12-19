"""
Strata：可选的**本地**推理引擎（OpenAI 兼容的第三方运行时）。

产品口径（T-259）：
- 引擎本体与本地模型都放在**软件固定路径**里（引擎按 GPU 变体分目录，模型一模型一目录），
  解压即用、不等安装包；路径常量只在 app/core/paths.py 定义一处，本模块一律经 paths 取，
  绝不读用户任意路径。
- 启动由我们负责：检测显卡 → 选 variant → 起**一个**进程（已有就复用）→ 健康检查 → 退出时收掉。
  起不来只给中性一句话，绝不把上游报错抛给用户；进程没了就如实说「引擎已停止」，不假装在跑。
- 没有可用显卡 ⇒ 引擎与模型入口都不展示（能用的才展示），不是展示后再报错。
- 模型不由我们下载：只按目录列出实际存在的，一个都没有就让用户自己放进去。
- 不是默认引擎：runtimeConfig 里没有 strata 键时，默认引擎与接入前逐字节一致。
- 探测必须便宜：单次探测 ≤2s（PROBE_TIMEOUT_S），超时按失败返回，绝不拖慢设置页。
- 它自带 OpenAI 兼容端点（默认 http://127.0.0.1:8080/v1），走既有 OpenAI 兼容通路，
  不套 ollama 专属调参（num_ctx / num_keep / num_predict 在 OpenAI 兼容协议下无效）。
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from app.core import paths

logger = logging.getLogger(__name__)

ENGINE_NAME = "strata"
DEFAULT_BASE_URL = "http://127.0.0.1:8080/v1"

# 验收线是 2 秒：探测超时必须 ≤2s，否则没装引擎的机器打开设置页会被拖慢。
PROBE_TIMEOUT_S = 1.8
_PROBE_HARD_CAP_S = 2.0
# 显卡判定走 vram_detector 的缓存快照（本身可能跑一次 nvidia-smi），给它单独上限，
# 且与网络探测并发跑，合起来不突破 2s；启动流程也不等它（先查后启，不阻塞界面）。
# 实测本机 nvidia-smi 冷启 1.61s、热缓存 0.000s：预算给到 1.9s（仍在 2s 线内），
# 且与网络探测**并发**跑，所以整份状态 = max(显卡, 网络) ≈ ≤2s 而不是相加。
_GPU_CHECK_TIMEOUT_S = 1.9
_GPU_NAME_TIMEOUT_S = 1.9

STATE_NOT_DETECTED = "not_detected"
STATE_CONNECTED = "connected"
STATE_FAILED = "failed"
STATE_NO_GPU = "unavailable_no_gpu"
STATE_DRIVER_OUTDATED = "unavailable_driver"

# 四态文案（中性人话，彼此不同；界面文案在 design-system/copy/plainCopy.ts 用同一措辞）：
# 不回显上游 URL / HTTP 状态码 / 异常名 —— 那些只进日志。
MESSAGE_NOT_DETECTED = "没有检测到本地引擎在运行"
MESSAGE_CONNECTED = "已连接"
MESSAGE_FAILED = "连接失败，请稍后再试"
MESSAGE_NO_GPU = "这台机器没有可用的显卡，用不了这个引擎"
MESSAGE_DRIVER_OUTDATED = "更新显卡驱动后再试"

# 引擎进程相关（中性、面向用户）
MESSAGE_ENGINE_MISSING = "还没有安装这个引擎的文件"
MESSAGE_START_FAILED = "引擎没能启动，请稍后再试"
MESSAGE_ENGINE_STOPPED = "引擎已停止"
MESSAGE_NO_MODELS = "还没有可用的模型"

_STATE_MESSAGES = {
    STATE_NOT_DETECTED: MESSAGE_NOT_DETECTED,
    STATE_CONNECTED: MESSAGE_CONNECTED,
    STATE_FAILED: MESSAGE_FAILED,
    STATE_NO_GPU: MESSAGE_NO_GPU,
    STATE_DRIVER_OUTDATED: MESSAGE_DRIVER_OUTDATED,
}

# 随包/解压即用的默认落点；换端口改配置而不是改这里：
#   runtimeConfig.strata.baseUrl 或 runtimeConfig.strata.candidateBaseUrls
BUNDLED_BASE_URLS = (DEFAULT_BASE_URL,)

# 随包只带 cuda12 一个变体（覆盖 sm_60~89：GTX10/16 系与 RTX20/30/40）。
# AMD / RTX50 走以后补包 —— 这里不预留猜路径的分支：目录不存在就是没装。
GPU_VARIANTS = ("cuda12",)
_DEFAULT_RUN_PORT = 8080
_HEALTH_WAIT_S = 8.0
_PID_FILE_NAME = "strata.pid"

_proc: Optional[subprocess.Popen] = None
_proc_variant = ""
_last_exit: Dict[str, Any] = {}


class StrataCallError(RuntimeError):
    """调用本机引擎失败：只带中性人话，绝不带上游地址/状态码。"""


# ============================================================================
# 地址与配置（runtimeConfig 是单一真源）
# ============================================================================

def normalize_base_url(raw: str = "") -> str:
    """把用户填的地址规范化成 OpenAI 兼容根（必须带 /v1），空值回默认。"""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return DEFAULT_BASE_URL
    if not text.startswith(("http://", "https://")):
        text = "http://" + text
    if not text.endswith("/v1"):
        text = text + "/v1"
    return text


def _models_url(base_url: str) -> str:
    return normalize_base_url(base_url) + "/models"


def current_config() -> Dict[str, Any]:
    """runtimeConfig.strata（单一真源：llm_helper.get_runtime_config）。"""
    from app.core.llm_helper import get_runtime_config

    try:
        return dict(get_runtime_config(ENGINE_NAME) or {})
    except Exception as exc:  # 配置读不到也不能让状态页报错
        logger.warning(f"[Strata] 运行时配置读取失败: {type(exc).__name__}")
        return {
            "provider": ENGINE_NAME,
            "baseUrl": DEFAULT_BASE_URL,
            "host": "127.0.0.1",
            "port": _DEFAULT_RUN_PORT,
            "engineKind": "external",
        }


def configured_base_url() -> str:
    return normalize_base_url(str(current_config().get("baseUrl") or DEFAULT_BASE_URL))


def selected_model() -> str:
    return str(current_config().get("model") or "")


def configured_port() -> int:
    try:
        return int(current_config().get("port") or _DEFAULT_RUN_PORT)
    except (TypeError, ValueError):
        return _DEFAULT_RUN_PORT


def candidate_base_urls(configured: str = "") -> List[str]:
    """探测顺序：用户/默认地址优先，其次随包默认落点（可配置，便于将来改端口）。"""
    config = current_config()
    ordered: List[str] = [normalize_base_url(configured or str(config.get("baseUrl") or DEFAULT_BASE_URL))]
    extra = config.get("candidateBaseUrls")
    for raw in list(extra if isinstance(extra, list) else []) + list(BUNDLED_BASE_URLS):
        normalized = normalize_base_url(str(raw))
        if normalized not in ordered:
            ordered.append(normalized)
    return ordered


def save_config(base_url: Optional[str] = None, model: Optional[str] = None) -> Dict[str, Any]:
    """把用户填的地址/选中的模型写进 runtimeConfig（持久化，重启后仍是它）。

    只动 runtimeConfig.strata 这一个键：现有模型条目与默认引擎一律不碰。
    """
    from app.core.llm_helper import load_model_config, save_model_config

    config = load_model_config()
    runtime_map = dict(config.get("runtimeConfig") or {})
    entry = dict(runtime_map.get(ENGINE_NAME) or {})
    entry.setdefault("provider", ENGINE_NAME)
    entry.setdefault("host", "127.0.0.1")
    entry.setdefault("port", _DEFAULT_RUN_PORT)
    entry.setdefault("engineKind", "external")

    if base_url is not None:
        normalized = normalize_base_url(base_url)
        entry["baseUrl"] = normalized
        parsed = urlparse(normalized)
        if parsed.hostname:
            entry["host"] = parsed.hostname
        if parsed.port:
            entry["port"] = int(parsed.port)

    if model is not None:
        entry["model"] = str(model).strip()

    runtime_map[ENGINE_NAME] = entry
    config["runtimeConfig"] = runtime_map
    # 真注册：选了模型就进 providers 账本 + models[]，对话模型下拉才选得到；
    # 没选模型只存地址，不造空模型行。
    chosen = str(entry.get("model") or "").strip()
    if chosen:
        providers = config.get("providers")
        if not isinstance(providers, list):
            providers = []
            config["providers"] = providers
        prov = next((p for p in providers if isinstance(p, dict)
                     and str(p.get("id") or "") == ENGINE_NAME), None)
        if prov is None:
            prov = {"id": ENGINE_NAME, "name": "Strata 本地引擎",
                    "protocol": "openai", "apiKeys": [], "enabled": True}
            providers.append(prov)
        prov["baseUrl"] = normalize_base_url(str(entry.get("baseUrl") or DEFAULT_BASE_URL))
        prov["enabled"] = True
        models = config.get("models")
        if not isinstance(models, list):
            models = []
            config["models"] = models
        row_id = f"strata:{chosen}"
        row = next((m for m in models if isinstance(m, dict)
                    and str(m.get("id") or "") == row_id), None)
        if row is None:
            row = {"id": row_id}
            models.append(row)
        row.update({
            "name": chosen, "modelId": chosen, "provider": ENGINE_NAME,
            "providerId": ENGINE_NAME, "providerName": "Strata 本地引擎",
            "baseUrl": prov["baseUrl"], "enabled": True,
            "capabilities": ["chat"],
        })
        row.setdefault("maxTokens", 8192)
    save_model_config(config)
    logger.info(
        f"[Strata] 配置已保存: baseUrl={entry.get('baseUrl')} model={entry.get('model') or '-'}"
    )
    return current_config()


# ============================================================================
# 固定路径：引擎与模型只从这里取（paths.py 是唯一真源）
# ============================================================================

def engine_dir(variant: str = "") -> Path:
    return paths.strata_engine_dir(variant)


def models_dir() -> Path:
    return paths.strata_models_dir()


def models_dir_hint() -> str:
    """给用户看的落点（软件内相对路径，不暴露本机绝对路径）。"""
    return paths.STRATA_MODEL_SUBDIR.as_posix()


def _variant_binary(directory: Path) -> Optional[Path]:
    """某个 variant 目录里的可执行文件（Windows 认 .exe，其他认无后缀）。"""
    if not directory.is_dir():
        return None
    for name in ("strata.exe", "strata", "strata-server.exe", "strata-server"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def installed_variants() -> List[str]:
    root = paths.strata_engine_root()
    if not root.is_dir():
        return []
    found: List[str] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and _variant_binary(child) is not None:
            found.append(child.name)
    return found


def resolve_engine_binary(variant: str = "") -> str:
    """选定 variant 的可执行文件绝对路径；没有就返回空串（不猜路径）。"""
    if variant:
        binary = _variant_binary(engine_dir(variant))
        return str(binary) if binary else ""
    for name in installed_variants():
        binary = _variant_binary(engine_dir(name))
        if binary:
            return str(binary)
    return ""


def pick_variant(gpu_backend: str = "cuda", installed: Optional[List[str]] = None) -> str:
    """按显卡挑 variant：优先同名变体，其次任何已装变体（最终由 resolve 决定有没有）。"""
    variants = installed if installed is not None else installed_variants()
    preferred = gpu_backend if gpu_backend in GPU_VARIANTS else "cuda12"
    if preferred in variants:
        return preferred
    return variants[0] if variants else preferred


def list_local_models() -> List[Dict[str, Any]]:
    """只列**固定目录**里真实存在的模型目录：一个子目录里有文件才算。

    不读用户任意路径、不扫盘、不猜；一个都没有就返回空列表（界面据此说「还没有可用的模型」）。
    """
    root = paths.strata_models_dir()
    if not root.is_dir():
        return []
    found: List[Dict[str, Any]] = []
    try:
        children = sorted(root.iterdir())
    except OSError as exc:
        logger.warning(f"[Strata] 模型目录读取失败: {type(exc).__name__}")
        return []
    for child in children:
        if not child.is_dir():
            continue
        files: List[Path] = []
        try:
            for item in child.rglob("*"):
                if item.is_file():
                    files.append(item)
        except OSError:
            continue
        if not files:
            continue
        total_bytes = 0
        for item in files:
            try:
                total_bytes += item.stat().st_size
            except OSError:
                continue
        found.append(
            {
                "name": child.name,
                "file_count": len(files),
                "size_gb": round(total_bytes / (1024 ** 3), 2),
            }
        )
    return found


# ============================================================================
# 显卡判定（不阻塞：有时限，拿不到就返回 None，绝不据此拦死）
# ============================================================================

# ── 显卡判定：DXGI 枚举（实测 ~131ms）──
# 不用 WMI：本机实测 Get-CimInstance Win32_VideoController 要 2911/3397ms，
# 既超 2s 预算、又正是上游中文 Windows 首启的崩点。
# 必须过滤软件适配器（实测 "Microsoft Basic Render Driver" flags=2），
# 否则每台机器都会看到一个假显卡。
_DXGI_SOFTWARE_FLAG = 2
_MIN_COMPUTE_CAP = (6, 0)  # 随包 cuda12 变体覆盖 sm_60~89
_SOFTWARE_ADAPTER_NAMES = ("microsoft basic render", "microsoft basic display", "basic render driver")


def _dxgi_adapters() -> List[Dict[str, Any]]:
    """用 DXGI 枚举显卡（ctypes，无第三方依赖）。拿不到就返回空列表，不抛。"""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes as wt

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wt.DWORD),
            ("Data2", wt.WORD),
            ("Data3", wt.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

    class DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", wt.WCHAR * 128),
            ("VendorId", wt.UINT),
            ("DeviceId", wt.UINT),
            ("SubSysId", wt.UINT),
            ("Revision", wt.UINT),
            ("DedicatedVideoMemory", ctypes.c_size_t),
            ("DedicatedSystemMemory", ctypes.c_size_t),
            ("SharedSystemMemory", ctypes.c_size_t),
            ("AdapterLuid", LUID),
            ("Flags", wt.UINT),
        ]

    iid_factory1 = GUID(
        0x770AAE78,
        0xF26F,
        0x4DBA,
        (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
    )
    factory = ctypes.c_void_p()
    try:
        dxgi = ctypes.WinDLL("dxgi")
        create_factory1 = dxgi.CreateDXGIFactory1
    except OSError:
        return []
    try:
        if create_factory1(ctypes.byref(iid_factory1), ctypes.byref(factory)) != 0 or not factory:
            return []
        vtbl = ctypes.cast(factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        enum_adapters1 = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p)
        )(vtbl[12])  # IDXGIFactory1::EnumAdapters1
        release_factory = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])

        found: List[Dict[str, Any]] = []
        for index in range(8):
            adapter = ctypes.c_void_p()
            if enum_adapters1(factory, index, ctypes.byref(adapter)) != 0 or not adapter:
                break
            adapter_vtbl = ctypes.cast(
                adapter, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
            ).contents
            get_desc1 = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DXGI_ADAPTER_DESC1)
            )(adapter_vtbl[10])  # IDXGIAdapter1::GetDesc1
            release_adapter = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(adapter_vtbl[2])
            desc = DXGI_ADAPTER_DESC1()
            if get_desc1(adapter, ctypes.byref(desc)) == 0:
                name = str(desc.Description).replace("\x00", "").strip()
                lowered = name.lower()
                software = bool(int(desc.Flags) & _DXGI_SOFTWARE_FLAG) or any(
                    tag in lowered for tag in _SOFTWARE_ADAPTER_NAMES
                )
                found.append(
                    {
                        "name": name,
                        "vendor_id": int(desc.VendorId),
                        "dedicated_vram_gb": round(
                            int(desc.DedicatedVideoMemory) / (1024 ** 3), 1
                        ),
                        "software": software,
                    }
                )
            release_adapter(adapter)
        release_factory(factory)
        return found
    except Exception as exc:  # DXGI 不可用（老系统/权限）不算错误，交给后备判据
        logger.debug(f"[Strata] DXGI 枚举失败: {type(exc).__name__}")
        return []


def _compute_capability() -> Optional[tuple]:
    """补充判据：nvidia-smi 读到的 compute capability（可能拿不到，绝不当唯一判据）。"""
    try:
        from app.core.vram_detector import detect_compute_capability

        cap = detect_compute_capability()
        if not cap:
            return None
        return (int(cap[0]), int(cap[1]))
    except Exception:
        return None


def _gpu_backend_from_name(name: str) -> str:
    lowered = (name or "").lower()
    if any(tag in lowered for tag in ("amd", "radeon", "hip")):
        return "hip"
    if "apple" in lowered or "m1" in lowered or "m2" in lowered or "m3" in lowered or "m4" in lowered:
        return "metal"
    return "cuda"


_UNKNOWN_GPU: Dict[str, Any] = {
    "available": None,
    "present": None,
    "name": "",
    "backend": "cuda",
    "total_vram_gb": 0.0,
    "compute_cap": None,
    "driver_ok": None,
    "source": "unknown",
}


def _vram_fallback() -> Dict[str, Any]:
    """DXGI 没结论时的补充判据（nvidia-smi / torch 走既有探测器）。"""
    try:
        from app.core.vram_detector import get_vram_status_bar_cached

        info = get_vram_status_bar_cached() or {}
    except Exception:
        return dict(_UNKNOWN_GPU)
    if not isinstance(info, dict):
        return dict(_UNKNOWN_GPU)
    name = str(info.get("gpu_name") or "")
    try:
        total_gb = float(info.get("total_vram_gb") or 0)
    except (TypeError, ValueError):
        total_gb = 0.0
    present = bool(info.get("has_gpu")) and total_gb > 0
    cap = _compute_capability()
    driver_ok: Optional[bool] = None if cap is None else (cap >= _MIN_COMPUTE_CAP)
    return {
        "available": (present and driver_ok is not False),
        "present": present,
        "name": name,
        "backend": _gpu_backend_from_name(name),
        "total_vram_gb": round(total_gb, 1),
        "compute_cap": list(cap) if cap else None,
        "driver_ok": driver_ok,
        "source": "vram_detector",
    }


def _gpu_snapshot_sync() -> Dict[str, Any]:
    """显卡实况：DXGI 为主（131ms），过滤软件适配器；nvidia-smi 只补 compute capability。

    driver_ok 的判据：随包 cuda12 变体覆盖 sm_60~89，所以 compute capability < 6.0
    说明驱动/卡太老 —— 这种情况算「用不了」（不是「连接失败」），但没测出来时给 None，
    绝不据此拦人。
    """
    adapters = _dxgi_adapters()
    hardware = [item for item in adapters if not item.get("software")]
    if hardware:
        best = max(hardware, key=lambda item: item.get("dedicated_vram_gb") or 0)
        cap = _compute_capability()
        driver_ok: Optional[bool] = None if cap is None else (cap >= _MIN_COMPUTE_CAP)
        return {
            "available": driver_ok is not False,
            "present": True,
            "name": best.get("name") or "",
            "backend": _gpu_backend_from_name(best.get("name") or ""),
            "total_vram_gb": float(best.get("dedicated_vram_gb") or 0.0),
            "compute_cap": list(cap) if cap else None,
            "driver_ok": driver_ok,
            "source": "dxgi",
        }
    # 只有软件适配器（或 DXGI 拿不到）：交给补充判据，绝不把软件渲染器当显卡
    return _vram_fallback()


async def _gpu_snapshot(timeout_s: float = _GPU_CHECK_TIMEOUT_S) -> Dict[str, Any]:
    try:
        return await asyncio.wait_for(asyncio.to_thread(_gpu_snapshot_sync), timeout=timeout_s)
    except Exception as exc:
        logger.debug(f"[Strata] 显卡判定超时/失败: {type(exc).__name__}")
        return dict(_UNKNOWN_GPU)


async def _gpu_available(timeout_s: float = _GPU_CHECK_TIMEOUT_S) -> Optional[bool]:
    """True=有可用显卡；False=确认没有；None=这次没测出来（不据此拦人）。"""
    return (await _gpu_snapshot(timeout_s))["available"]


# ============================================================================
# 网络探测（三态 + 显卡态）
# ============================================================================

async def _fetch_models(base_url: str, timeout_s: float) -> List[str]:
    """GET /v1/models。

    trust_env=False：本机回环地址的探测绝不能走系统/环境代理（沿用 ollama 状态探测的既有教训，
    否则会被代理接管，表现为「端口通、接口一直超时」）。
    """
    async with httpx.AsyncClient(timeout=timeout_s, trust_env=False) as client:
        resp = await client.get(_models_url(base_url))
        resp.raise_for_status()
        payload = resp.json()

    items = payload.get("data") if isinstance(payload, dict) else None
    models: List[str] = []
    for item in items or []:
        model_id = item.get("id") if isinstance(item, dict) else item
        if model_id:
            models.append(str(model_id))
    return models


async def _port_state(base_url: str, timeout_s: float = 0.6) -> Optional[bool]:
    """TCP 是否有人监听：True/False，判定超时给 None（交给 HTTP 探测去定）。"""
    parsed = urlparse(normalize_base_url(base_url))
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        from app.core.ollama_manager import is_port_open

        return await asyncio.wait_for(
            asyncio.to_thread(is_port_open, host, port), timeout=timeout_s
        )
    except Exception:
        return None


async def _probe_one(base_url: str, timeout_s: float) -> Dict[str, Any]:
    """单地址探测：先看端口有没有人监听，再问 /v1/models。

    预算用 asyncio.wait_for 硬卡，且**两段共用同一个预算**：httpx 的 timeout 是按阶段的
    （连接/读各算一份），实测 httpx 0.28 下一次读超时能跑到 2.66s —— 单靠它守不住「≤2s」。
    """
    started = time.monotonic()

    def remaining() -> float:
        return max(timeout_s - (time.monotonic() - started), 0.05)

    # 先看端口有没有人监听。本机实测：端口没人听时 TCP connect 会被丢 SYN（不是拒绝），
    # socket 要跑满自己的超时才 return False —— 所以这一段必须给它 1.2s 的真预算，
    # 否则「没人监听」会被误判成「连接失败」，那是不诚实的。
    port_state = await _port_state(base_url, min(1.2, remaining()))
    if port_state is False:
        # 没有进程在听这个端口：这台机器上引擎没跑（正常结果，不是错误）
        return {"state": STATE_NOT_DETECTED, "models": []}
    try:
        models = await asyncio.wait_for(
            _fetch_models(base_url, remaining()), timeout=remaining()
        )
        return {"state": STATE_CONNECTED, "models": models}
    except httpx.ConnectTimeout:
        return {"state": STATE_NOT_DETECTED, "models": []}
    except httpx.ConnectError:
        return {"state": STATE_NOT_DETECTED, "models": []}
    except (asyncio.TimeoutError, httpx.TimeoutException):
        # 端口有人应答但迟迟不给接口响应：算连接失败，不能谎报已连接
        logger.debug(f"[Strata] {base_url} 探测超时（按连接失败处理）")
        return {"state": STATE_FAILED, "models": []}
    except httpx.HTTPStatusError as exc:
        logger.debug(f"[Strata] {base_url} 返回 HTTP {exc.response.status_code}（按连接失败处理）")
        return {"state": STATE_FAILED, "models": []}
    except (ValueError, OSError) as exc:
        logger.debug(f"[Strata] {base_url} 响应不可用: {type(exc).__name__}")
        return {"state": STATE_FAILED, "models": []}
    except Exception as exc:  # 探测本身绝不能把状态页带崩
        logger.warning(f"[Strata] {base_url} 探测异常: {type(exc).__name__}")
        return {"state": STATE_FAILED, "models": []}


async def _probe_candidates(
    candidates: List[str], timeout_s: float, deadline: float
) -> Dict[str, Any]:
    """按顺序试候选地址，总耗时受 deadline 约束。

    「有人应答但报错」就到此为止（这是连接失败，不是地址不对）；
    只有「这个地址压根没人应答」才继续试下一个候选。
    """
    state = STATE_FAILED
    for candidate in candidates:
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        attempt = await _probe_one(candidate, min(timeout_s, remaining))
        state = attempt["state"]
        if state == STATE_CONNECTED:
            return {"state": state, "models": attempt["models"], "answered": candidate}
        if state == STATE_FAILED:
            return {"state": state, "models": [], "answered": candidate}
    return {"state": state, "models": [], "answered": candidates[0] if candidates else DEFAULT_BASE_URL}


async def probe(
    base_url: str = "", timeout_s: float = PROBE_TIMEOUT_S, check_gpu: bool = True
) -> Dict[str, Any]:
    """探测：已连接 / 连接失败 / 未检测到 / 本机没有可用显卡。总耗时 ≤2s。"""
    started = time.monotonic()
    deadline = started + _PROBE_HARD_CAP_S
    candidates = candidate_base_urls(base_url)

    gpu_task = asyncio.create_task(_gpu_snapshot()) if check_gpu else None

    state = STATE_FAILED
    models: List[str] = []
    answered = ""
    try:
        outcome = await asyncio.wait_for(
            _probe_candidates(candidates, timeout_s, deadline),
            timeout=_PROBE_HARD_CAP_S + 0.1,
        )
        state = outcome["state"]
        models = outcome["models"]
        answered = outcome["answered"]
    except Exception as exc:  # 兜底：状态页不能因为探测挂掉
        logger.warning(f"[Strata] 探测失败: {type(exc).__name__}")
        state = STATE_FAILED

    gpu: Dict[str, Any] = dict(_UNKNOWN_GPU)
    if gpu_task is not None:
        try:
            gpu = await gpu_task
        except Exception:
            gpu = dict(_UNKNOWN_GPU)

    gpu_available = gpu.get("available")
    driver_ok = gpu.get("driver_ok")

    # 引擎真的答了就是已连接（不拿显卡推断去否定事实）；
    # 否则「本机没有可用显卡 / 驱动太老」优先于「没检测到」—— 这台机器上它根本起不来。
    if state != STATE_CONNECTED:
        if driver_ok is False and gpu.get("present") is not False:
            state = STATE_DRIVER_OUTDATED
        elif gpu_available is False:
            state = STATE_NO_GPU
    if not answered:
        answered = candidates[0] if candidates else DEFAULT_BASE_URL

    return {
        "state": state,
        "message": _STATE_MESSAGES[state],
        "models": models,
        "model_count": len(models),
        "base_url": answered,
        "candidates": candidates,
        "gpu_available": gpu_available,
        "gpu_present": gpu.get("present"),
        "driver_ok": driver_ok,
        "compute_cap": gpu.get("compute_cap"),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "timeout_s": PROBE_TIMEOUT_S,
    }


# ============================================================================
# 引擎进程：启动 / 复用 / 健康检查 / 回收（只起一个）
# ============================================================================

def _pid_file() -> Path:
    return paths.strata_engine_root() / _PID_FILE_NAME


def _write_pid(pid: int) -> None:
    try:
        _pid_file().parent.mkdir(parents=True, exist_ok=True)
        _pid_file().write_text(str(pid), encoding="utf-8")
    except OSError as exc:
        logger.warning(f"[Strata] PID 文件写入失败: {type(exc).__name__}")


def _read_pid() -> Optional[int]:
    try:
        text = _pid_file().read_text(encoding="utf-8").strip()
        return int(text) if text else None
    except (OSError, ValueError):
        return None


def _clear_pid() -> None:
    try:
        _pid_file().unlink()
    except OSError as exc:
        logger.debug(f"[Strata] PID 文件清理失败: {type(exc).__name__}")


def _process_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _launch_command(binary: str, port: int) -> List[str]:
    """启动参数（唯一入口）。

    - 只监听回环：这套引擎的对外 HTTP 面由它自带的 control 运行时提供（上游 serve 层），
      我们没有自己拼 HTTP 服务；
    - --ready-file：它自己写「我起来了」，比盲等端口更准；
    - --shutdown-timeout：退出时给它体面的收尾时间，超时我们再 kill；
    - 上游命令行变了就改 runtimeConfig.strata.launchArgs（列表，支持 {port}/{binary}/{ready_file}），
      不用改代码。
    """
    ready_file = str(paths.strata_ready_file())
    overrides = current_config().get("launchArgs")
    if isinstance(overrides, list) and overrides:
        command: List[str] = []
        for part in overrides:
            text = str(part)
            command.append(
                text.replace("{binary}", binary)
                .replace("{port}", str(port))
                .replace("{ready_file}", ready_file)
            )
        return command
    return [
        binary,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--ready-file",
        ready_file,
        "--shutdown-timeout",
        "10",
    ]


def engine_env() -> Dict[str, str]:
    """子进程环境：把上游的落点强制掰到软件目录内（上游默认写用户本地应用数据目录）。

    数据就地（D-25）：STRATA_COMPONENTS_DIR / STRATA_DATA_DIR 都指向 backend/data 下面，
    这样「装完不留系统目录残留」是可验证的。
    """
    env = dict(os.environ)
    env["STRATA_COMPONENTS_DIR"] = str(paths.strata_engine_root())
    env["STRATA_DATA_DIR"] = str(paths.strata_data_dir())
    return env


def engine_state() -> Dict[str, Any]:
    """引擎进程现在到底怎么样：running / crashed / stopped（不猜、不假装）。"""
    global _proc, _last_exit
    pid: Optional[int] = None
    running = False
    exit_code: Optional[int] = None

    if _proc is not None:
        code = _proc.poll()
        if code is None:
            running = True
            pid = _proc.pid
        else:
            exit_code = code
            _last_exit = {
                "exit_code": code,
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "variant": _proc_variant,
            }
            logger.warning(f"[Strata] 引擎进程已退出，退出码 {code}")
            _proc = None
            _clear_pid()

    if not running:
        saved_pid = _read_pid()
        if saved_pid and _process_alive(saved_pid) and configured_port():
            from app.core.ollama_manager import is_port_open

            if is_port_open("127.0.0.1", configured_port()):
                running = True
                pid = saved_pid

    if running:
        state, message = "running", MESSAGE_CONNECTED
    elif _last_exit.get("exit_code") not in (None, 0):
        state, message = "crashed", MESSAGE_ENGINE_STOPPED
    else:
        state, message = "stopped", MESSAGE_NOT_DETECTED

    return {
        "engine_state": state,
        "message": message,
        "pid": pid,
        "variant": _proc_variant,
        "last_exit": dict(_last_exit) if _last_exit else None,
    }


async def _wait_healthy(port: int, wait_s: float) -> bool:
    deadline = time.monotonic() + max(wait_s, 0.2)
    url = f"http://127.0.0.1:{port}/v1"
    while time.monotonic() < deadline:
        attempt = await _probe_one(url, min(1.0, max(deadline - time.monotonic(), 0.2)))
        if attempt["state"] == STATE_CONNECTED:
            return True
        await asyncio.sleep(0.2)
    return False


def _terminate(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    except Exception as exc:  # 收进程失败只记日志，不把异常抛给界面
        logger.warning(f"[Strata] 引擎进程回收失败: {type(exc).__name__}")


_start_lock = asyncio.Lock()


async def start_engine(variant: str = "", port: Optional[int] = None, wait_s: float = _HEALTH_WAIT_S) -> Dict[str, Any]:
    """起引擎（带启动锁）：并发点两次也只会有一个进程。"""
    async with _start_lock:
        return await _start_engine_locked(variant=variant, port=port, wait_s=wait_s)


async def _start_engine_locked(variant: str = "", port: Optional[int] = None, wait_s: float = _HEALTH_WAIT_S) -> Dict[str, Any]:
    """起引擎：已有一个就复用，绝不起第二个；起不来给中性一句话。"""
    global _proc, _proc_variant, _last_exit

    gpu = await _gpu_snapshot()
    if gpu.get("driver_ok") is False and gpu.get("present") is not False:
        return {
            "engine_state": "driver_outdated",
            "message": MESSAGE_DRIVER_OUTDATED,
            "pid": None,
            "reused": False,
        }
    if gpu.get("available") is False:
        return {"engine_state": "no_gpu", "message": MESSAGE_NO_GPU, "pid": None, "reused": False}

    chosen_variant = variant or pick_variant()
    binary = resolve_engine_binary(chosen_variant)
    if not binary:
        logger.info(f"[Strata] 引擎文件不存在: {paths.strata_engine_dir(chosen_variant)}")
        return {
            "engine_state": "not_installed",
            "message": MESSAGE_ENGINE_MISSING,
            "pid": None,
            "variant": chosen_variant,
            "reused": False,
        }

    current = engine_state()
    if current["engine_state"] == "running":
        return {**current, "reused": True}

    run_port = int(port or configured_port())
    log_path = paths.LOG_DIR / "strata-engine.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = open(log_path, "ab")
    except OSError:
        log_handle = subprocess.DEVNULL

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # 工作目录 = 引擎自己所在目录（它要按相对路径找同目录的库/权重）；目录不在就不给 cwd。
    binary_dir = Path(binary).parent
    run_cwd = str(binary_dir) if binary_dir.is_dir() else str(paths.strata_engine_dir(chosen_variant))
    try:
        proc = subprocess.Popen(
            _launch_command(binary, run_port),
            cwd=run_cwd,
            env=engine_env(),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
    except Exception as exc:
        logger.warning(f"[Strata] 引擎启动失败: {type(exc).__name__}")
        return {"engine_state": "failed", "message": MESSAGE_START_FAILED, "pid": None, "reused": False}

    if log_handle is not subprocess.DEVNULL:
        try:
            log_handle.close()  # 子进程各自持有自己的句柄，父进程不再需要
        except OSError as exc:
            logger.debug(f"[Strata] 日志句柄关闭失败: {type(exc).__name__}")

    _proc = proc
    _proc_variant = chosen_variant
    _write_pid(proc.pid)
    logger.info(f"[Strata] 引擎已启动 pid={proc.pid} variant={chosen_variant} port={run_port}")

    if await _wait_healthy(run_port, wait_s):
        return {
            "engine_state": "running",
            "message": MESSAGE_CONNECTED,
            "pid": proc.pid,
            "variant": chosen_variant,
            "port": run_port,
            "reused": False,
        }

    code = proc.poll()
    _terminate(proc)
    _proc = None
    _clear_pid()
    if code not in (None, 0):
        _last_exit = {
            "exit_code": code,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "variant": chosen_variant,
        }
        logger.warning(f"[Strata] 引擎启动后立即退出，退出码 {code}")
        return {
            "engine_state": "crashed",
            "message": MESSAGE_ENGINE_STOPPED,
            "pid": None,
            "variant": chosen_variant,
            "reused": False,
        }
    return {
        "engine_state": "failed",
        "message": MESSAGE_START_FAILED,
        "pid": None,
        "variant": chosen_variant,
        "reused": False,
    }


def stop_engine() -> Dict[str, Any]:
    """收掉引擎进程（退出软件时也走这里）。"""
    global _proc
    pid = _proc.pid if _proc is not None else _read_pid()
    _terminate(_proc)
    _proc = None
    _clear_pid()
    if pid:
        logger.info(f"[Strata] 引擎已停止 pid={pid}")
    return {
        "engine_state": "stopped",
        "message": MESSAGE_ENGINE_STOPPED,
        "pid": pid,
        "alive": _process_alive(pid),
    }


@atexit.register
def _cleanup_at_exit() -> None:
    """后端进程退出时把引擎一起收掉（不留孤儿进程）。"""
    try:
        stop_engine()
    except Exception as exc:  # 退出路径不许再抛
        logger.warning(f"[Strata] 退出时回收引擎失败: {type(exc).__name__}")


# ============================================================================
# 对外状态（设置页要的一份全量）
# ============================================================================

async def status(base_url: str = "", timeout_s: float = PROBE_TIMEOUT_S) -> Dict[str, Any]:
    """设置页要的一整份状态：三态探测 + 显卡/变体/安装情况 + 固定目录里的模型。"""
    config = current_config()
    started = time.monotonic()
    probe_task = asyncio.create_task(
        probe(base_url or str(config.get("baseUrl") or ""), timeout_s)
    )
    gpu_task = asyncio.create_task(_gpu_snapshot(_GPU_NAME_TIMEOUT_S))
    models_task = asyncio.create_task(asyncio.to_thread(list_local_models))

    result = await probe_task
    gpu = await gpu_task
    local_models = await models_task

    variants = installed_variants()
    variant = pick_variant(gpu.get("backend") or "cuda", variants)
    engine_installed = bool(variants)
    process = engine_state()

    result.update(
        {
            "engine": ENGINE_NAME,
            "configured_base_url": normalize_base_url(str(config.get("baseUrl") or DEFAULT_BASE_URL)),
            "selected_model": str(config.get("model") or ""),
            "local_models": local_models,
            "local_model_count": len(local_models),
            "models_dir": models_dir_hint(),
            "gpu_name": gpu.get("name") or "",
            "gpu_backend": gpu.get("backend") or "cuda",
            "engine_installed": engine_installed,
            "installed_variants": variants,
            "variant": variant,
            "engine_process": process,
            "engine_state": process["engine_state"],
            "gpu_present": gpu.get("present"),
            "driver_ok": gpu.get("driver_ok"),
            "compute_cap": gpu.get("compute_cap"),
            # 模型下载：接口与目录约定留好，下载能力另开单（本单绝不自作主张去下 20–40GB）
            "model_download_supported": False,
            "models_dir_relative": paths.STRATA_MODEL_SUBDIR.as_posix(),
            "data_dirs": {
                "engine": paths.strata_engine_root().as_posix(),
                "models": paths.strata_models_dir().as_posix(),
                "engine_data": paths.strata_data_dir().as_posix(),
            },
            # 能用的才展示：没有可用显卡、或固定路径里没有引擎文件 ⇒ 界面上整块不出现
            # 能用的才展示：没有可用显卡、驱动太老（sm<6.0）、或固定路径里没有引擎文件 ⇒ false
            "available": (
                gpu.get("available") is not False
                and gpu.get("driver_ok") is not False
                and engine_installed
            ),
            "paths": paths.strata_paths_report(),
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
    )
    return result


async def configure(
    base_url: Optional[str] = None, model: Optional[str] = None
) -> Dict[str, Any]:
    """保存地址/模型后立刻重新探测一次（界面不用再点一次刷新）。"""
    saved = save_config(base_url=base_url, model=model)
    result = await status(str(saved.get("baseUrl") or DEFAULT_BASE_URL))
    result["saved"] = {
        "base_url": str(saved.get("baseUrl") or ""),
        "model": str(saved.get("model") or ""),
    }
    return result


async def chat(
    messages: List[dict],
    model: str = "",
    temperature: float = 0.7,
    max_tokens: int = 2000,
    top_p: float = 0.9,
) -> str:
    """让本机引擎出一段文本：走既有 OpenAI 兼容通路（不套 ollama 专属调参）。

    失败一律抛 StrataCallError（中性人话）；上游地址/状态码只进日志，不回显给用户。
    no_fallback=True：连不上就说连不上，绝不偷偷换成云端模型返回一段「假成功」。
    """
    from app.core.llm_helper import call_llm

    target = (model or selected_model()).strip()
    try:
        return await call_llm(
            messages=messages,
            model=target,
            provider=ENGINE_NAME,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            base_url=configured_base_url(),
            no_fallback=True,
        )
    except StrataCallError:
        raise
    except Exception as exc:
        logger.warning(f"[Strata] 调用失败: {type(exc).__name__}: {exc}")
        raise StrataCallError(MESSAGE_FAILED) from exc

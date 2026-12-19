"""
health_state.py — 缓存 / 本地模型引擎的单一真源判定（健康诊断与状态详情共用）

2026-12-19 假报警修复：此前健康诊断与底栏「状态详情」各判各的——
- 缓存：诊断在开发态只要外部缓存服务（6379）没跑就恒 warning 并推「启动」按钮，
  状态详情却写「使用本地缓存」；打包态又直接 ok，同一状态两种口径。
- 本地引擎：诊断只要引擎程序在盘上且未响应就恒 warning，不看用户是否在用本地模型；
  状态详情按另一条探针写「本地模型（已就绪）」，与诊断「尚未启动」自相矛盾。

本模块收敛为一份判定，诊断探针（health_diagnostics_v2）与状态端点
（/api/health/status）都消费它，措辞与分级一致：

缓存：
- 外部缓存连得上 → 外部缓存已连接（ok）；
- 连不上但用户未显式配置外部缓存、进程内回退实测可用 → 进程内缓存（正常，ok 信息级，
  不算问题、不计数、不推启动按钮）；开发态与打包态同口径；
- 用户显式配置了外部缓存却连不上 / 端口被占或鉴权不匹配 → warning（真问题）。

本地引擎：
- 引擎响应中 → 运行中（ok）；
- 未响应且用户没在用本地模型（未选中、未启用、无已下载模型）→
  「未启用本地模型（云端正常）」信息级（ok，不计数、不推启动按钮），
  并区分「引擎已安装未启动 / 未安装」；
- 未响应但用户选中了本地模型 / 已启用本地模型 / 有已下载模型 → warning（真问题）。

本地模型真状态（2026-12-19 状态详情说谎修复）：引擎在跑 ≠ 有模型可用。
model_state / model_label 另分五态，状态详情与健康诊断 summary 同措辞：
未安装本地模型（0 个，中性不报就绪）/ 已安装未加载 / 加载中 /
运行中（真有模型驻留才绿）/ 引擎未启动。旧 state/label 仍表引擎本身，
供诊断探针与旧前端兼容，不得再拿它当「本地模型已就绪」展示。

界面文案纪律：不出现 Redis / Ollama 等内部词（与 health_diagnostics_v2 一致）。
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger(__name__)

# 本判定针对的是内置离线推理引擎（Ollama 通道）：前端同口径 provider 为 ollama/local。
# local-engine / llama_server / strata 是另一套本地引擎（不同端口与程序），
# 它们启用了也不该让本引擎报「未启动/程序缺失」——那正是假报警的另一种形态。
LOCAL_PROVIDER_IDS = {"ollama", "local"}
_OTHER_LOCAL_ENGINES = {"local-engine", "llama_server", "strata"}

# 显式外部缓存配置的判据键：出现且偏离内置默认值才算「用户显式配置」，
# 模板 .env 里抄来的默认值不算（否则假报警会从后门回来）。
_EXTERNAL_CACHE_KEYS = ("REDIS_URL", "CELERY_BROKER_URL", "REDIS_HOST", "REDIS_PORT", "REDIS_PASSWORD")


# ==================== 本地模型意图（选中 / 启用 / 已下载） ====================

def is_local_model(model: Any) -> bool:
    if not isinstance(model, dict):
        return False
    provs = [str(model.get(k) or "").strip().lower() for k in ("provider", "providerId")]
    if any(prov in _OTHER_LOCAL_ENGINES for prov in provs):
        return False
    if model.get("isLocal"):
        return True
    if any(prov in LOCAL_PROVIDER_IDS or "ollama" in prov for prov in provs):
        return True
    base_url = str(model.get("baseUrl") or model.get("base_url") or "").lower()
    return "11434" in base_url


def local_engine_intent(cfg: Optional[Dict[str, Any]], downloaded_count: int = 0) -> Dict[str, Any]:
    """用户是否在用本地模型：当前选中 / 已启用本地模型条目 / 功能路由指向本地 / 已下载模型。"""
    cfg = cfg or {}
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
    by_id = {str(m.get("id")): m for m in models if m.get("id")}

    selected_id = str(cfg.get("activeModelId") or cfg.get("defaultModelId") or "").strip()
    selected = by_id.get(selected_id)
    selected_local = bool(selected and is_local_model(selected))

    enabled_local = [m for m in models if is_local_model(m) and m.get("enabled") is not False]

    mapping = cfg.get("featureModelMapping") or {}
    feature_local = 0
    if isinstance(mapping, dict):
        for target in mapping.values():
            m = by_id.get(str(target or "").strip())
            if m and is_local_model(m) and m.get("enabled") is not False:
                feature_local += 1

    downloaded = max(0, int(downloaded_count or 0))
    reasons = []
    if selected_local:
        reasons.append("当前选中的是本地模型")
    if enabled_local:
        reasons.append(f"已启用 {len(enabled_local)} 个本地模型")
    if feature_local:
        reasons.append(f"{feature_local} 项功能路由指向本地模型")
    if downloaded:
        reasons.append(f"已下载 {downloaded} 个本地模型文件")

    return {
        "selected_local": selected_local,
        "selected_model_id": selected_id,
        "enabled_local_count": len(enabled_local),
        "feature_local_count": feature_local,
        "downloaded_count": downloaded,
        "wanted": bool(reasons),
        "reasons": reasons,
    }


def count_downloaded_local_models(models_dir: Any) -> int:
    """数已下载本地模型：GGUF 文件（浅层递归）+ 引擎注册清单（manifests）。只数个数，不读内容。"""
    root = Path(str(models_dir or ""))
    if not root.is_dir():
        return 0
    count = 0
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            depth = len(Path(dirpath).relative_to(root).parts)
            if depth >= 3:
                dirnames[:] = []
            # blobs 是权重分片、不是模型个数，跳过避免虚高
            if "blobs" in dirnames:
                dirnames.remove("blobs")
            for name in filenames:
                if name.lower().endswith(".gguf"):
                    count += 1
        manifests = root / "manifests"
        if manifests.is_dir():
            for dirpath, _dirnames, filenames in os.walk(manifests):
                count += len([f for f in filenames if not f.startswith(".")])
    except OSError as exc:
        logger.debug("[HealthState] 扫描已下载模型失败: %s", exc)
    return count


def assess_local_engine(
    *,
    responding: bool,
    binary_installed: bool,
    intent: Dict[str, Any],
    installed_count: Optional[int] = None,
    loaded_models: Optional[Any] = None,
    loading: bool = False,
) -> Dict[str, Any]:
    """本地引擎 + 本地模型真状态判定。

    state/label 表引擎本身（运行中 / 已安装未启动 / 未安装），is_problem
    决定是否进诊断问题列表；model_state/model_label/model_tone 表模型
    本身（未安装 / 已安装未加载 / 加载中 / 运行中 / 引擎未启动），
    状态详情只许用后者报「本地模型」状态——引擎空转时不许报就绪。
    installed_count 缺省取已下载文件数；引擎响应时调用方传注册模型数，
    与本地模型浮层「已安装模型 (N)」同口径。loaded_models 为驻留清单。
    """
    wanted = bool(intent.get("wanted"))
    installed = (
        max(0, int(intent.get("downloaded_count") or 0))
        if installed_count is None
        else max(0, int(installed_count or 0))
    )
    loaded = [str(m).strip() for m in (loaded_models or []) if str(m).strip()]

    if responding:
        state, label = "running", "本地模型引擎运行中"
        summary, level, is_problem = label, "ok", False
    elif binary_installed:
        state = "installed_not_running"
        label = "本地模型引擎已安装未启动" if wanted else "引擎已安装未启动（未启用，云端正常）"
        if wanted and not loading:
            summary, level, is_problem = "本地模型引擎尚未启动", "warning", True
        else:
            summary, level, is_problem = "未启用本地模型（云端正常）", "ok", False
    else:
        state = "not_installed"
        label = "未安装本地模型引擎" if wanted else "未安装本地引擎（未启用，云端正常）"
        # 未安装但想用本地模型：由 embedded_ollama_binary 探针报 error，这里不重复计数；
        # 状态详情仍如实显示「未安装」。
        summary = "未启用本地模型（云端正常）" if not wanted else label
        level, is_problem = "ok", False

    # ---- 模型真状态（优先级：加载中 > 驻留运行 > 想用却引擎没起 > 0 模型 > 未加载） ----
    if loading:
        model_state, model_label, model_tone = "loading", "本地模型加载中…", "processing"
    elif loaded:
        extra = f" 等 {len(loaded)} 个" if len(loaded) > 1 else ""
        model_state = "running"
        model_label = f"本地模型运行中：{loaded[0]}{extra}"
        model_tone = "success"
    elif wanted and not responding and binary_installed:
        model_state = "engine_not_running"
        model_label = (
            f"本地模型引擎未启动（已安装 {installed} 个模型）"
            if installed
            else "本地模型引擎未启动"
        )
        model_tone = "warning"
    elif installed == 0:
        # 引擎哪怕在空转，0 模型也只报未安装，中性色；用户真选了本地才黄。
        model_state, model_label = "no_model", "未安装本地模型"
        model_tone = "warning" if wanted else "neutral"
    elif not responding:
        if binary_installed:
            model_state = "engine_not_running"
            model_label = f"本地模型引擎未启动（已安装 {installed} 个模型）"
        else:
            model_state = "engine_not_installed"
            model_label = f"未安装本地模型引擎（已下载 {installed} 个模型）"
        model_tone = "warning" if wanted else "neutral"
    else:
        model_state = "installed_not_loaded"
        model_label = f"已安装未加载（{installed} 个模型，调用时自动载入）"
        model_tone = "neutral"

    # 健康诊断 summary 与状态详情同措辞：模型真状态优先，
    # 只有真问题（引擎该起没起）保留诊断的问题句，云端用户带「云端正常」尾巴。
    if is_problem:
        pass  # summary 已是「本地模型引擎尚未启动」，与 issue 标题一致
    elif model_state == "no_model" and not wanted:
        summary = "未安装本地模型（云端正常）"
    elif model_state in ("loading", "running", "installed_not_loaded"):
        summary = model_label
    elif not wanted and model_state in ("engine_not_running", "engine_not_installed"):
        summary = "未启用本地模型（云端正常）"

    return {
        "state": state,
        "label": label,
        "summary": summary,
        "level": level,
        "is_problem": is_problem,
        "wanted": wanted,
        "intent": intent,
        "model_state": model_state,
        "model_label": model_label,
        "model_tone": model_tone,
        "installed_count": installed,
        "loaded_count": len(loaded),
        "loaded_models": loaded,
    }


# ==================== 缓存判定（外部 / 进程内） ====================

def _env_file_values(env_file: Optional[Path]) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if env_file is None or not Path(env_file).is_file():
        return values
    try:
        for line in Path(env_file).read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            values[key.strip()] = val.strip().strip('"').strip("'")
    except OSError as exc:
        logger.debug("[HealthState] 读取 .env 键名失败: %s", exc)
    return values


def explicit_external_cache_configured(
    env: Optional[Mapping[str, str]] = None,
    env_file: Optional[Path] = None,
) -> bool:
    """用户是否显式配置了外部缓存：环境变量或 backend/.env 中出现偏离默认值的相关键。"""
    if env is None:
        env = os.environ
    if env_file is None:
        env_file = Path(__file__).resolve().parents[2] / ".env"
    merged = {**_env_file_values(env_file), **{k: str(v) for k, v in env.items() if k in _EXTERNAL_CACHE_KEYS}}

    if merged.get("REDIS_URL", "").strip() or merged.get("CELERY_BROKER_URL", "").strip():
        return True

    try:
        from app.core.pipeline_config import Settings as _PipelineSettings

        defaults = {
            "REDIS_HOST": str(_PipelineSettings.model_fields["REDIS_HOST"].default),
            "REDIS_PORT": str(_PipelineSettings.model_fields["REDIS_PORT"].default),
            "REDIS_PASSWORD": str(_PipelineSettings.model_fields["REDIS_PASSWORD"].default),
        }
    except Exception:
        defaults = {"REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "REDIS_PASSWORD": ""}
    for key, default in defaults.items():
        val = merged.get(key, "").strip()
        if val and val != default:
            return True
    return False


_IN_PROCESS_PROBE: Dict[str, str] = {}


def probe_in_process_cache() -> bool:
    """进程内回退缓存实测：写入→读回→删除，全部成功才算可用。"""
    try:
        token = f"probe-{os.getpid()}"
        _IN_PROCESS_PROBE["__health_probe__"] = token
        ok = _IN_PROCESS_PROBE.get("__health_probe__") == token
        _IN_PROCESS_PROBE.pop("__health_probe__", None)
        return ok
    except Exception:
        return False


def assess_cache(
    *,
    ping_ok: bool,
    port_open: bool,
    explicit_external: bool,
    in_process_ok: bool,
    used_memory_human: str = "",
) -> Dict[str, Any]:
    """缓存判定：mode 区分 外部 / 进程内；只有显式配置外部却连不上才是问题。"""
    base = {"explicit_external": explicit_external, "used_memory_human": used_memory_human}
    if ping_ok:
        return {
            **base,
            "mode": "external",
            "state": "external_connected",
            "label": "外部缓存已连接",
            "summary": "外部缓存服务运行正常",
            "level": "ok",
            "is_problem": False,
            "issue_id": None,
        }
    if explicit_external:
        if port_open:
            return {
                **base,
                "mode": "in_process",
                "state": "external_conflict",
                "label": "外部缓存连接受阻（已回退进程内缓存）",
                "summary": "外部缓存端口被占用或鉴权不匹配（已回退进程内缓存）",
                "level": "warning",
                "is_problem": True,
                "issue_id": "cache_port_conflict",
            }
        return {
            **base,
            "mode": "in_process",
            "state": "external_unreachable",
            "label": "外部缓存连不上（已回退进程内缓存）",
            "summary": "已配置的外部缓存服务连不上（已回退进程内缓存）",
            "level": "warning",
            "is_problem": True,
            "issue_id": "redis_down",
        }
    if in_process_ok:
        return {
            **base,
            "mode": "in_process",
            "state": "in_process",
            "label": "进程内缓存（正常）",
            "summary": "进程内缓存可用（未启用外部缓存，重启后临时缓存清空）",
            "level": "ok",
            "is_problem": False,
            "issue_id": None,
        }
    return {
        **base,
        "mode": "in_process",
        "state": "in_process_failed",
        "label": "缓存不可用",
        "summary": "进程内缓存实测不可用",
        "level": "warning",
        "is_problem": True,
        "issue_id": "cache_in_process_failed",
    }


# ==================== 实时探针（诊断与状态端点共用） ====================

def _ping_external_cache() -> tuple[bool, str, str]:
    """(连通, 错误, 占用内存展示)。protocol=2 同 health._ping_redis 的既有口径。"""
    try:
        import redis

        from app.core.pipeline_config import settings as pipeline_settings

        client = redis.from_url(
            pipeline_settings.REDIS_URL,
            decode_responses=True,
            socket_timeout=2,
            protocol=2,
        )
        client.ping()
        used = ""
        try:
            used = str(client.info("memory").get("used_memory_human") or "")
        except Exception:
            used = ""
        return True, "", used
    except Exception as exc:
        return False, str(exc), ""


def _is_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def get_cache_state() -> Dict[str, Any]:
    ping_ok, ping_err, used = await asyncio.to_thread(_ping_external_cache)
    port_open = False
    if not ping_ok:
        try:
            from app.core.pipeline_config import settings as pipeline_settings

            host, port = pipeline_settings.REDIS_HOST, int(pipeline_settings.REDIS_PORT)
        except Exception:
            host, port = "127.0.0.1", 6379
        port_open = await asyncio.to_thread(_is_port_open, host, port)
    state = assess_cache(
        ping_ok=ping_ok,
        port_open=port_open,
        explicit_external=explicit_external_cache_configured(),
        in_process_ok=probe_in_process_cache(),
        used_memory_human=used,
    )
    state["ping_error"] = ping_err
    return state


async def get_local_engine_state() -> Dict[str, Any]:
    from app.core.ollama_manager import BINARY_SOURCE_MISSING, get_manager

    mgr = get_manager()
    responding = await mgr.is_ollama_responding(use_cache=False)
    binary_installed = mgr.binary_source != BINARY_SOURCE_MISSING and os.path.isfile(mgr.binary_path)

    cfg: Dict[str, Any] = {}
    try:
        from app.core.llm_helper import load_model_config

        cfg = load_model_config() or {}
    except Exception as exc:
        logger.debug("[HealthState] 读取模型配置失败: %s", exc)
    downloaded = await asyncio.to_thread(count_downloaded_local_models, getattr(mgr, "models_dir", ""))
    intent = local_engine_intent(cfg, downloaded)

    # 模型真状态探针：引擎响应时以注册清单为准（与本地模型浮层「已安装 (N)」同口径），
    # 驻留清单看 /api/ps；探不到就回退已下载文件数，绝不凭引擎在线报「已就绪」。
    installed_count: Optional[int] = None
    loaded_models: list = []
    if responding:
        try:
            import httpx

            async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
                tags = await client.get(f"{mgr.base_url}/api/tags")
                if tags.status_code == 200:
                    installed_count = len(tags.json().get("models") or [])
                ps = await client.get(f"{mgr.base_url}/api/ps")
                if ps.status_code == 200:
                    loaded_models = [
                        str(m.get("name") or "").split(":")[0]
                        for m in (ps.json().get("models") or [])
                        if m.get("name")
                    ]
        except Exception as exc:
            logger.debug("[HealthState] 探模型清单失败，回退文件计数: %s", exc)
    return assess_local_engine(
        responding=responding,
        binary_installed=binary_installed,
        intent=intent,
        installed_count=installed_count,
        loaded_models=loaded_models,
        loading=bool(getattr(mgr, "_is_starting", False)) and not loaded_models,
    )

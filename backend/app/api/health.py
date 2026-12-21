"""
梨最好食小说创作软件 - 健康检查路由
提供系统诊断、FTS重建、缓存清理、LLM测试、硬件检测接口
"""

import asyncio
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import logging
from datetime import datetime
from typing import List, Optional

logger = logging.getLogger("health")

import aiosqlite
import httpx
import redis
from fastapi import APIRouter, Depends, HTTPException
from app.middleware.auth import require_destructive_auth
from pydantic import BaseModel

from app.core.config import settings
from app.core import startup_state
from app.core.pipeline_config import settings as pipeline_settings
from app.core.paths import CRAWLER_DB_PATH, DATABASE_PATH, is_test_environment
from app.core.llm_helper import call_llm

# torch 改为懒加载（在 _get_gpu_info 内按需 import）：
# torch 导入实测约 4s，且仅为 GPU 信息展示服务，放模块级会拖慢整个启动。

# 尝试导入 psutil 获取系统内存
try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

router = APIRouter(tags=["健康检查"])

# 硬件检测缓存（进程级，避免每次请求重复扫描）
_hw_cache: dict = {}
_hw_cache_time: float = 0
_HW_CACHE_TTL = 3600  # 1小时缓存

# 完整系统诊断会逐表统计两个 SQLite 数据库；对较大的本地库，这不是轻量心跳。
# 生产环境对完整诊断缓存 20 秒，避免多个界面每次刷新都扫描所有表；测试环境禁用缓存。
_health_status_cache: dict | None = None
_health_status_cache_time: float = 0.0
_HEALTH_STATUS_CACHE_TTL = 20.0


@router.get("/health")
@router.get("/api/health")
async def health_check():
    """基础健康检查接口（含服务端高精度计时，供前端延迟显示同步使用）"""
    import time as _time
    _start = _time.perf_counter()
    # 业务逻辑：无操作，纯 ping
    _elapsed_ms = int((_time.perf_counter() - _start) * 1000)
    return {
        "status": "ok",
        "message": "服务运行正常",
        "server_processing_ms": _elapsed_ms,
        # 启动就绪度：让前端/探针区分「正在后台加载功能」与「服务真的坏了」。
        # 这里只读内存标志，不碰数据库，保证健康检查始终是毫秒级。
        "warmup": startup_state.snapshot(compact=True),
    }




@router.get("/api/health/ready")
async def health_ready():
    """启动就绪度：degraded 或有路由挂载失败时返 503，body 保持快照结构。"""
    from fastapi.responses import JSONResponse

    snap = startup_state.snapshot()
    degraded = snap.get("phase") == "degraded" or bool(startup_state.routes_failed_required())
    return JSONResponse(
        status_code=503 if degraded else 200,
        content={"status": "degraded" if degraded else "ok", "warmup": snap},
    )


@router.get("/api/health/status")
async def health_status(include_row_counts: bool = False):
    """Return database/service health quickly; exact row counts are opt-in.

    Counting every table on app.db performs hundreds of scans across a large
    local database. The settings UI only needs existence, size and table names,
    so keep that default response cacheable and avoid blocking cold-cache loads.
    Use ?include_row_counts=true only for an explicit diagnostic that needs
    exact counts. Count-heavy responses are intentionally never cached.
    """
    global _health_status_cache, _health_status_cache_time
    if not include_row_counts and not is_test_environment() and _health_status_cache is not None:
        if time.monotonic() - _health_status_cache_time < _HEALTH_STATUS_CACHE_TTL:
            return _health_status_cache

    data: dict = {}

    # ---------- app.db ----------
    app_db_info: dict = {"exists": DATABASE_PATH.exists()}
    if DATABASE_PATH.exists():
        app_db_info["size_mb"] = round(DATABASE_PATH.stat().st_size / (1024 * 1024), 2)
        try:
            async with aiosqlite.connect(str(DATABASE_PATH)) as db:
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )
                tables = [row[0] for row in await cursor.fetchall()]
                app_db_info["tables"] = tables
                if include_row_counts:
                    table_counts: dict = {}
                    for table_name in tables:
                        cursor = await db.execute(f"SELECT COUNT(*) FROM [{table_name}]")
                        table_counts[table_name] = (await cursor.fetchone())[0]
                    app_db_info["row_counts"] = table_counts
        except Exception as exc:
            app_db_info["error"] = str(exc)
    data["app_db"] = app_db_info

    # ---------- crawler.db ----------
    crawler_db_info: dict = {"exists": CRAWLER_DB_PATH.exists()}
    if CRAWLER_DB_PATH.exists():
        crawler_db_info["size_mb"] = round(CRAWLER_DB_PATH.stat().st_size / (1024 * 1024), 2)
        try:
            async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )
                tables = [row[0] for row in await cursor.fetchall()]
                crawler_db_info["tables"] = tables
                if include_row_counts:
                    table_counts: dict = {}
                    for table_name in tables:
                        cursor = await db.execute(f"SELECT COUNT(*) FROM [{table_name}]")
                        table_counts[table_name] = (await cursor.fetchone())[0]
                    crawler_db_info["row_counts"] = table_counts
        except Exception as exc:
            crawler_db_info["error"] = str(exc)
    data["crawler_db"] = crawler_db_info

    # ---------- 缓存 / 本地模型引擎（与健康诊断同真源 health_state，措辞分级一致） ----------
    from app.services.health_state import get_cache_state, get_local_engine_state

    cache_state, local_engine_state = await asyncio.gather(
        get_cache_state(), get_local_engine_state()
    )
    data["cache"] = {
        k: cache_state.get(k)
        for k in ("mode", "state", "label", "summary", "level", "is_problem", "explicit_external", "used_memory_human")
    }
    data["local_engine"] = {
        k: local_engine_state.get(k)
        for k in (
            "state", "label", "summary", "level", "is_problem", "wanted",
            # 模型真状态五态：状态详情只许用 model_label 报本地模型，不拿引擎在线冒充就绪
            "model_state", "model_label", "model_tone",
            "installed_count", "loaded_count", "loaded_models",
        )
    }
    data["local_engine"]["downloaded_count"] = local_engine_state["intent"]["downloaded_count"]
    data["local_engine"]["selected_local"] = local_engine_state["intent"]["selected_local"]
    # 旧字段保留兼容：status 只表示外部缓存是否连通，不再单独作为「缓存是否正常」的判据
    redis_info: dict = {
        "status": "connected" if cache_state["state"] == "external_connected" else "disconnected",
    }
    if cache_state.get("used_memory_human"):
        redis_info["used_memory_human"] = cache_state["used_memory_human"]
    if cache_state.get("ping_error"):
        redis_info["error"] = cache_state["ping_error"]
    data["redis"] = redis_info

    # ---------- disk space ----------
    disk_info: dict = {}
    try:
        usage = shutil.disk_usage(str(settings.data_path))
        disk_info["total_gb"] = round(usage.total / (1024 ** 3), 2)
        disk_info["used_gb"] = round(usage.used / (1024 ** 3), 2)
        disk_info["free_gb"] = round(usage.free / (1024 ** 3), 2)
        disk_info["path"] = str(settings.data_path)
    except Exception as exc:
        disk_info["error"] = str(exc)
    data["disk"] = disk_info

    data["timestamp"] = datetime.now().isoformat()
    data["version"] = settings.APP_NAME
    result = {"success": True, "data": data}
    if not include_row_counts and not is_test_environment():
        _health_status_cache = result
        _health_status_cache_time = time.monotonic()
    return result


@router.post("/api/health/rebuild-fts")
async def rebuild_fts():
    """重建 FTS5 全文搜索索引"""
    if not DATABASE_PATH.exists():
        return {"success": False, "msg": "app.db 不存在，无法重建 FTS5 索引"}
    try:
        async with aiosqlite.connect(str(DATABASE_PATH)) as db:
            await db.execute("DELETE FROM chapters_fts;")
            await db.execute("""
                INSERT INTO chapters_fts(rowid, title, content)
                SELECT rowid, title, content FROM chapters;
            """)
            await db.commit()

        return {"success": True, "msg": "FTS5 索引重建完成"}
    except Exception as e:
        return {"success": False, "msg": f"FTS5 索引重建失败: {e}"}


@router.post("/api/health/clear-cache")
async def clear_cache():
    """清空 novel_analysis_cache 缓存表"""
    if not DATABASE_PATH.exists():
        return {"success": False, "msg": "app.db 不存在，无法清空缓存"}
    try:
        async with aiosqlite.connect(str(DATABASE_PATH)) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM novel_analysis_cache")
            count = (await cursor.fetchone())[0]
            await db.execute("DELETE FROM novel_analysis_cache")
            await db.commit()
        return {"success": True, "msg": "缓存已清空", "data": {"deleted_rows": count}}
    except Exception as e:
        return {"success": False, "msg": f"缓存清空失败: {e}"}


@router.post("/api/health/test-llm")
async def test_llm(payload: dict = None, force: bool = False):
    """
    高精度大模型活性检测与延迟测速接口
    请求体: { "model_name": "deepseek-chat" }
    查询参数: ?force=true 可绕过缓存强制重测
    返回: { success, latency_ms, model_name, error_msg }
    """
    import time as _time
    start = _time.perf_counter()

    model_name = ""
    if payload and isinstance(payload, dict):
        model_name = payload.get("model_name", "")

    # 本地模型自动唤醒 + 路由检测
    _lower = model_name.lower()
    _is_local_model = "ollama" in _lower or _lower.startswith("local") or _lower.startswith("gguf")

    # 检查是否为 Ollama 已注册的本地模型（即使名字不含 ollama 关键字）
    if not _is_local_model and model_name:
        try:
            from app.core.ollama_manager import get_ollama_models
            import re
            ollama_models = await get_ollama_models()
            # 归一化：统一小写 + 去掉 :latest + 去掉非字母数字字符
            _norm = re.sub(r'[^a-z0-9]', '', _lower.replace(':latest', ''))
            for om in ollama_models:
                om_norm = re.sub(r'[^a-z0-9]', '', om.split(":")[0].lower())
                if _norm == om_norm:
                    _is_local_model = True
                    break
        except Exception as _suppressed_err:
            logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    if _is_local_model:
        try:
            from app.core.ollama_manager import get_manager
            await get_manager().start_service()
        except Exception as _suppressed_err:
            logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    if _is_local_model:
        # ==================== 本地模型轻量探测 ====================
        # 不发送 Prompt，仅探测引擎端口 + 注册状态（~2ms），不惊扰显存休眠
        # 探测成功后后台异步预载入模型到显存
        import re as _re
        try:
            from app.core.ollama_manager import get_manager
            mgr = get_manager()
            await mgr.start_service()

            async with httpx.AsyncClient(timeout=3.0) as client:
                res = await client.get(f"{mgr.base_url}/api/tags")
                if res.status_code == 200:
                    registered = [m["name"].split(":")[0] for m in res.json().get("models", [])]
                    query_norm = _re.sub(r'[^a-z0-9]', '', model_name.lower().split(":")[0])
                    for r in registered:
                        if _re.sub(r'[^a-z0-9]', '', r.lower()) == query_norm:
                            latency_ms = int((_time.perf_counter() - start) * 1000)
                            # 后台异步预载入：不阻塞响应，Ollama 在后台静默读盘加载
                            async def _preload():
                                try:
                                    async with httpx.AsyncClient(timeout=10.0) as pc:
                                        await pc.post(f"{mgr.base_url}/api/chat", json={
                                            "model": model_name.split(":")[0],
                                            "messages": [{"role": "user", "content": ""}],
                                            "keep_alive": "5m",
                                        })
                                except Exception as _suppressed_err:
                                    logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)
                            import asyncio
                            asyncio.ensure_future(_preload())
                            return {
                                "success": True,
                                "latency_ms": latency_ms,
                                "model_name": model_name,
                                "error_msg": None,
                            }
                    return {
                        "success": False,
                        "latency_ms": 0,
                        "model_name": model_name,
                        "error_msg": f"模型 {model_name} 未在 Ollama 中注册",
                    }
                else:
                    return {
                        "success": False,
                        "latency_ms": 0,
                        "model_name": model_name,
                        "error_msg": "Ollama 引擎未响应",
                    }
        except Exception as e:
            from app.services.ai_helper import parse_llm_exception
            return {
                "success": False,
                "latency_ms": 0,
                "model_name": model_name,
                "error_msg": parse_llm_exception(e, provider="ollama"),
            }

    # ==================== 云端大模型测试 ====================
    provider = ""  # 预初始化，确保 except 块中可用
    try:
        # 刷新 .env 环境变量，确保最新 API Key 生效
        from app.core.llm_helper import refresh_credentials
        refresh_credentials()

        # 从配置文件中查找模型的 provider、api_key、base_url
        from app.core.llm_helper import load_model_config, get_model_credentials, PROVIDER_BASE_URLS

        # 云端模型测试结果缓存（5分钟内不重复调用 API，避免限流）
        import time as _time
        _cache_key = f"_cloud_test_cache_{model_name}"
        _cached = getattr(test_llm, _cache_key, None)
        if _cached and (_time.time() - _cached['ts']) < 300 and not force:
            # 缓存命中，直接返回
            return _cached['result']
        kwargs = dict(
            messages=[{"role": "user", "content": "."}],
            temperature=0.1,
            max_tokens=1,
            novel_id="system_health_check",
        )

        if model_name:
            config = load_model_config()
            matched_model = None
            for m in config.get("models", []):
                # 匹配 id（配置ID）、modelId（模型标识）、name（显示名）
                if m.get("id") == model_name or m.get("modelId") == model_name or m.get("name") == model_name:
                    matched_model = m
                    break

            if matched_model:
                provider = matched_model.get("provider", "deepseek")
                model_id = matched_model.get("modelId", model_name)
                api_key, base_url, actual_model = get_model_credentials(provider, model_id)
                kwargs["model"] = actual_model
                kwargs["provider"] = provider
                if api_key:
                    kwargs["api_key"] = api_key
                if base_url:
                    kwargs["base_url"] = base_url
            else:
                kwargs["model"] = model_name

        await call_llm(**kwargs)
        latency_ms = int((_time.perf_counter() - start) * 1000)
        _result = {
            "success": True,
            "latency_ms": latency_ms,
            "model_name": model_name,
            "error_msg": None,
        }
        # 缓存成功结果（5分钟内不重复测试云端模型）
        setattr(test_llm, _cache_key, {"result": _result, "ts": _time.time()})
        return _result
    except Exception as e:
        from app.services.ai_helper import parse_llm_exception
        clean_msg = parse_llm_exception(e, provider=provider)
        _result = {
            "success": False,
            "latency_ms": 0,
            "model_name": model_name,
            "error_msg": clean_msg,
        }
        # 失败仅缓存 30 秒（比成功缓存短，便于用户修复后快速重试）
        setattr(test_llm, _cache_key, {"result": _result, "ts": _time.time() - 270})
        return _result


# ============================================================
# 硬件检测与模型推荐
# ============================================================

def _get_ram_gb() -> float:
    """获取系统物理内存大小 (GB)"""
    if HAS_PSUTIL:
        return round(psutil.virtual_memory().total / (1024 ** 3), 2)
    # 兜底方案：尝试多种方式
    try:
        if platform.system() == "Windows":
            # PowerShell 获取内存（比 wmic 更可靠）
            out = subprocess.check_output(
                ["powershell", "-Command", "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"],
                timeout=5,
                stderr=subprocess.DEVNULL,
            )
            total = int(out.decode().strip())
            return round(total / (1024 ** 3), 2)
        elif platform.system() == "Darwin":
            out = subprocess.check_output(["sysctl", "hw.memsize"], timeout=5)
            total = int(out.decode().split()[1])
            return round(total / (1024 ** 3), 2)
        elif platform.system() == "Linux":
            with open("/proc/meminfo") as f:
                for line in f:
                    if "MemTotal" in line:
                        total_kb = int(line.split()[1])
                        return round(total_kb / (1024 ** 2), 2)
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)
    return 8.0  # 默认兜底


def _get_gpu_info() -> tuple[Optional[str], float]:
    """获取 GPU 名称和显存 (GB)"""
    gpu_name = None
    vram_gb = 0.0

    # 优先用 torch.cuda（首次调用时才导入 torch，Python 会缓存模块，后续调用无开销）
    try:
        import torch
        if torch.cuda.is_available():
            gpu_name = torch.cuda.get_device_name(0)
            total_vram = torch.cuda.get_device_properties(0).total_memory
            vram_gb = round(total_vram / (1024 ** 3), 2)
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    # 兜底：nvidia-smi
    if not gpu_name:
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                encoding="utf-8",
                timeout=5,
            )
            parts = out.strip().split(",")
            if len(parts) >= 2:
                gpu_name = parts[0].strip()
                vram_mb = float(parts[1].strip())
                vram_gb = round(vram_mb / 1024, 2)
        except Exception as _suppressed_err:
            logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    return gpu_name, vram_gb


@router.get("/api/health/disk-space")
async def get_disk_space():
    """获取当前磁盘可用空间（用于模型下载前的空间预检）"""
    try:
        usage = shutil.disk_usage(str(settings.data_path))
        free_gb = round(usage.free / (1024 ** 3), 2)
        total_gb = round(usage.total / (1024 ** 3), 2)
        used_gb = round(usage.used / (1024 ** 3), 2)
        used_percent = round((usage.used / usage.total) * 100, 1)
        return {
            "success": True,
            "data": {
                "free_gb": free_gb,
                "total_gb": total_gb,
                "used_gb": used_gb,
                "used_percent": used_percent,
                "path": str(settings.data_path),
            },
        }
    except Exception as e:
        return {"success": False, "data": None, "message": str(e)}


@router.get("/api/health/vram-status")
async def get_vram_status():
    """
    实时 GPU 显存状态（用于前端显存水位条展示）。

    底层要起 nvidia-smi 子进程 + 同步 HTTP 问 Ollama，全是阻塞调用。直接在事件
    循环里跑会把它堵住 —— 同一循环上的内置浏览器推帧 ack 跟着一起卡，实测帧率
    从 60 掉到 20 上下。所以丢线程池执行，并用 2s TTL 合并前端多组件的并发轮询。
    """
    from app.core.vram_detector import get_vram_status_bar_cached
    data = await asyncio.to_thread(get_vram_status_bar_cached)
    return {"code": 0, "data": data}


@router.get("/api/health/worker-pool")
async def get_worker_pool_status():
    """
    模型工作池状态：当前驻留模型、请求数、交换耗时
    """
    from app.core.model_worker_pool import get_worker_pool
    pool = get_worker_pool()
    return {"code": 0, "data": pool.stats}


@router.get("/api/health/hardware-diagnostic")
async def hardware_diagnostic(force_refresh: bool = False):
    """
    硬件检测 + 本地模型推荐
    复用 torch.cuda 获取 GPU 信息，复用已有 health 路由架构
    force_refresh=true 跳过缓存重新扫描
    """
    global _hw_cache, _hw_cache_time

    # 检查缓存（1小时内有效）
    if not force_refresh and _hw_cache and (time.time() - _hw_cache_time) < _HW_CACHE_TTL:
        return {"success": True, "data": _hw_cache}

    # 1. 采集系统信息
    os_name = f"{platform.system()} {platform.release()}"
    cpu_cores = os.cpu_count() or 1
    ram_gb = _get_ram_gb()
    gpu_name, vram_gb = _get_gpu_info()

    # 2. 获取模型清单（在线同步 + 本地兜底）
    from app.services.model_registry import get_latest_model_registry, match_models_to_hardware
    registry = await get_latest_model_registry()
    recommendations = match_models_to_hardware(registry, ram_gb, vram_gb)

    # 3. 检查 Ollama 状态
    ollama_status = "offline"
    try:
        subprocess.check_output(["ollama", "list"], timeout=3, stderr=subprocess.DEVNULL)
        ollama_status = "online"
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    result = {
        "os": os_name,
        "cpu_cores": cpu_cores,
        "ram_gb": ram_gb,
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "ollama_status": ollama_status,
        "registry_version": registry.get("version", "unknown"),
        "recommendations": recommendations,
    }

    _hw_cache = result
    _hw_cache_time = time.time()

    return {"success": True, "data": result}


@router.get("/api/health/local-model-recs")
async def get_local_model_recommendations(force_refresh: bool = False):
    """
    获取本地 GGUF 模型推荐列表（按显存分级）
    复用硬件检测缓存获取显存信息
    """
    global _hw_cache, _hw_cache_time

    if not force_refresh and _hw_cache and (time.time() - _hw_cache_time) < _HW_CACHE_TTL:
        vram_gb = _hw_cache.get("vram_gb", 6.0)
    else:
        _, vram_gb = _get_gpu_info()

    from app.services.model_recommend_engine import get_recommendations
    recs = get_recommendations(vram_gb or 6.0)
    return {"success": True, "data": recs}


@router.post("/api/ai/models/detect-gguf")
async def detect_gguf_model(payload: dict = None):
    """
    GGUF 文件 Header 元数据极速自检
    接收 { "file_path": "/path/to/model.gguf" }
    """
    file_path = ""
    if payload and isinstance(payload, dict):
        file_path = payload.get("file_path", "")

    if not file_path:
        return {"success": False, "error_msg": "未提供文件路径"}

    import os as _os
    if not _os.path.exists(file_path):
        return {"success": False, "error_msg": f"文件不存在: {file_path}"}

    if not file_path.lower().endswith(".gguf"):
        return {"success": False, "error_msg": "文件不是 .gguf 格式"}

    try:
        from gguf import GGUFReader
        reader = GGUFReader(file_path)
        metadata = reader.metadata

        model_name = ""
        architecture = ""
        context_length = 0

        for key, val in metadata.items():
            kl = key.lower()
            if kl == "general.name":
                model_name = str(val) if not hasattr(val, "parts") else str(val.parts[0])
            elif kl.endswith(".architecture"):
                architecture = str(val) if not hasattr(val, "parts") else str(val.parts[0])
            elif kl.endswith(".context_length"):
                context_length = int(val) if not hasattr(val, "parts") else int(val.parts[0])

        if not model_name:
            basename = _os.path.basename(file_path)
            model_name = basename.rsplit(".", 1)[0]

        file_size_gb = round(_os.path.getsize(file_path) / (1024 ** 3), 2)

        return {
            "success": True,
            "data": {
                "model_name": model_name,
                "architecture": architecture,
                "context_length": context_length,
                "file_size_gb": file_size_gb,
                "file_path": file_path,
            },
        }
    except ImportError:
        return {"success": False, "error_msg": "gguf 组件缺失，请在设置/健康页补齐或重装"}
    except Exception as e:
        return {"success": False, "error_msg": f"解析失败: {str(e)[:200]}"}


@router.post("/api/health/download-model")
async def download_model(payload: dict = None):
    """
    触发后台异步流式下载 GGUF 模型
    请求体: { "model_name": "Qwen2.5-1.5B-Instruct", "download_url": "https://..." }
    """
    from app.services.downloader import start_background_download
    model_name = ""
    download_url = ""
    if payload and isinstance(payload, dict):
        model_name = payload.get("model_name", "")
        download_url = payload.get("download_url", "")

    if not model_name or not download_url:
        return {"success": False, "msg": "缺少 model_name 或 download_url"}

    result = await start_background_download(model_name, download_url)
    return {"success": True, "data": result}


@router.get("/api/health/download-status")
async def download_status(model_name: str = ""):
    """
    轮询下载进度
    ?model_name=xxx 查单个，不传查全部
    """
    from app.services.downloader import get_download_status, get_all_download_statuses

    if model_name:
        status = get_download_status(model_name)
        if status is None:
            return {"success": True, "data": {"status": "not_found"}}
        return {"success": True, "data": status}
    else:
        return {"success": True, "data": get_all_download_statuses()}


@router.post("/api/health/download-pause")
async def download_pause(model_name: str = ""):
    from app.services.downloader import pause_download
    if not model_name:
        return {"success": False, "msg": "缺少 model_name"}
    ok = pause_download(model_name)
    return {"success": ok, "msg": "已暂停" if ok else "无法暂停"}


@router.post("/api/health/download-resume")
async def download_resume(payload: dict = None):
    from app.services.downloader import resume_download
    model_name = ""
    download_url = ""
    if payload and isinstance(payload, dict):
        model_name = payload.get("model_name", "")
        download_url = payload.get("download_url", "")
    if not model_name or not download_url:
        return {"success": False, "msg": "缺少 model_name 或 download_url"}
    ok = resume_download(model_name, download_url)
    return {"success": ok, "msg": "已恢复" if ok else "无法恢复"}


@router.post("/api/health/download-cancel")
async def download_cancel(model_name: str = ""):
    from app.services.downloader import cancel_download
    if not model_name:
        return {"success": False, "msg": "缺少 model_name"}
    ok = cancel_download(model_name)
    return {"success": ok, "msg": "已取消" if ok else "无法取消"}


# ============================================================
# 显存占用进程查询与安全强杀
# ============================================================

# Windows 系统核心资源进程黑名单（含内核进程与系统组件）：
# 这些进程属于操作系统本体，误杀会导致系统崩毁/黑屏/蓝屏，一律不显示、不可强杀。
# 前端显存净化中心只展示「系统后台/前台软件程序」，系统资源全部从列表过滤。
_SYSTEM_RESOURCE_PROCESSES = {
    # 内核级核心进程（无 exe 后缀）
    "system", "system idle process", "registry", "secure system",
    "memory compression", "interrupts", "dpc", "systemsettings",
    # 会话管理 / 登录
    "smss", "csrss", "wininit", "winlogon", "lsaiso", "lsass", "lsm",
    "services", "svchost", "fontdrvhost", "conhost", "dllhost",
    # 桌面 / 资源管理器（explorer 被强杀会导致桌面重启，禁止列入）
    "explorer", "dwm", "shellexperiencehost", "runtimebroker",
    "sihost", "taskhostw", "taskhostex", "startmenuexperiencehost",
    "searchhost", "textinputhost", "lockapp", "crossdevice",
    "crossdeviceresume", "ctfmon", "winstore", "winstore.app",
    "windowsholographics", "appresolver", "backgroundtaskhost",
    "systemsettingsadminflow", "immersivecontrolpanel",
    # Windows 桌面/UWP 宿主组件（ShellHost=Shell Experience Host 桌面层）
    "shellhost", "applicationframehost", "windowsworkflow", "securityhealthsystray",
    "widgets", "widgetservice", "peopleexperiencehost", "gamebar", "gamingservices",
    # 音频 / 网络 / 驱动守护（杀后显卡/网络可能异常）
    "audiodg", "spoolsv", "nvcontainer", "nissrv", "nvdisplay.container",
    "nvi2c", "nvtelemetry", "nvwb", "nvxdsync", "nvbackend",
    # 打印 / 安全
    "printisolationhost", "sppsvc", "msmpeng", "mpcmdrun",
}

def _is_system_resource_process(raw_path: str) -> bool:
    """判断 nvidia-smi 报告的进程原始名是否属于 Windows 系统核心资源。

    既匹配完整路径的 basename（如 svchost.exe），也匹配 WDDM 下 nvidia-smi
    直接输出的裸名（如 System / Registry）。
    """
    if not raw_path:
        return True  # 无名称一律视为受保护，宁缺毋滥
    name = os.path.basename(raw_path).strip().lower()
    name = name[:-4] if name.endswith(".exe") else name
    return name in _SYSTEM_RESOURCE_PROCESSES


def _summarize_vram_programs(data: List[dict]) -> dict:
    """聚合显存清理中心的可回收汇总，供前端「一键净化」按钮与预计回收徽标使用。

    只统计「可强杀（can_kill）且 OS 仍存活（os_alive）」的程序：
    - killable_programs：可释放的程序条数（显存数值未知的也计入，能杀就能回收）；
    - reclaimable_mb / reclaimable_known：其中显存数值已知的专用显存总和；
      WDDM 未知的条目无法预估，不虚报数字。
    """
    reclaimable_mb = 0.0
    reclaimable_known = False
    killable_programs = 0
    for entry in data:
        killable_now = bool(entry.get("can_kill")) and entry.get("os_alive", True) is not False
        if not killable_now:
            continue
        killable_programs += 1
        if entry.get("used_mem_known"):
            try:
                reclaimable_mb += max(0.0, float(entry.get("used_mem_mb") or 0))
                reclaimable_known = True
            except (TypeError, ValueError):
                continue
    return {
        "reclaimable_mb": round(reclaimable_mb, 1),
        "reclaimable_known": reclaimable_known,
        "killable_programs": killable_programs,
        "total_programs": len(data),
    }


def _translate_process_name(exe_path: str) -> str:
    """将冷冰冰的 exe 进程名转化为创作者看得懂的中文名"""
    exe_name = os.path.basename(exe_path).lower()

    if "chrome" in exe_name:
        return "谷歌浏览器 (Chrome)"
    if "msedge" in exe_name:
        return "微软 Edge 浏览器"
    if "wechat" in exe_name:
        return "微信 (WeChat)"
    if "weixin" in exe_name:
        return "微信桌面版 (Weixin)"
    if "steam" in exe_name:
        return "Steam 游戏客户端"
    if "ollama" in exe_name:
        return "Ollama 大模型本地引擎"
    if "llama-server" in exe_name or "llama_server" in exe_name:
        return "llama.cpp 本地推理服务"
    if "obsidian" in exe_name:
        return "Obsidian 笔记应用"
    if "zcode" in exe_name:
        return "ZCode 创作软件 (当前程序)"
    if "trae" in exe_name:
        return "Trae 编程助手"
    if "douyin" in exe_name:
        return "抖音桌面客户端"
    if "python" in exe_name or "uvicorn" in exe_name:
        return "梨最好食小说后端 (当前程序)"
    if "explorer" in exe_name or "dwm" in exe_name or "shell" in exe_name:
        return "Windows 桌面与系统核心组件"
    if "searchhost" in exe_name:
        return "Windows 搜索服务"
    if "startmenuexperiencehost" in exe_name:
        return "Windows 开始菜单"
    if "textinputhost" in exe_name:
        return "Windows 输入法服务"
    if "lockapp" in exe_name:
        return "Windows 锁屏界面"
    if "crossdeviceresume" in exe_name:
        return "Windows 跨设备同步"
    if "wps" in exe_name:
        return "WPS 办公套件"
    if "nvidia" in exe_name:
        return "NVIDIA 显卡控制台"
    return exe_name


# WMI GPUProcessMemory 查询缓存：该性能计数器冷启动首次访问可达 10-25s，
# 但数据是快照型且用户不会频繁开面板，TTL 内复用最近一次成功结果避免每次都阻塞。
_wmi_gpu_mem_cache = {"ts": 0.0, "data": {}}
_WMI_GPU_MEM_TTL = 8.0  # 秒


def _get_gpu_process_memory_map() -> dict:
    """查询每个 GPU 进程的专用显存占用（字节），返回 {pid: {"dedicated_bytes", "shared_bytes"}}。

    数据源与任务管理器「GPU 专用显存」列一致：WMI 性能计数器
    Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory。
    WDDM 模式下 nvidia-smi 报 N/A 时，这是唯一能拿到每进程精确显存的途径。
    """
    now = time.time()
    if now - _wmi_gpu_mem_cache["ts"] < _WMI_GPU_MEM_TTL:
        return _wmi_gpu_mem_cache["data"]

    result: dict = {}
    if sys.platform != "win32":
        return result
    try:
        ps_script = (
            "Get-CimInstance -ClassName "
            "Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory "
            "| Select-Object Name, DedicatedUsage, SharedUsage "
            "| ConvertTo-Json -Compress"
        )
        creationflags = subprocess.CREATE_NO_WINDOW
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            creationflags=creationflags,
            timeout=25,
        ).decode(errors="ignore").strip()
        if not out:
            return result
        import json
        payload = json.loads(out)
        if isinstance(payload, dict):
            payload = [payload]
        for item in payload:
            # Name 形如 pid_1234_luid_0x00000000_00000000_phys_0
            name = str(item.get("Name") or "")
            m = re.match(r"pid_(\d+)_", name)
            if not m:
                continue
            pid = int(m.group(1))

            def _to_int(v):
                try:
                    return int(v)
                except (TypeError, ValueError):
                    return 0

            result[pid] = {
                "dedicated_bytes": _to_int(item.get("DedicatedUsage")),
                "shared_bytes": _to_int(item.get("SharedUsage")),
            }
        _wmi_gpu_mem_cache["ts"] = time.time()
        _wmi_gpu_mem_cache["data"] = result
    except Exception as e:
        logger.warning("[vram] WMI GPUProcessMemory 查询失败，显存显示将退回 WDDM 未知: %s", e)
    return result


@router.get("/api/health/vram-processes")
async def get_vram_occupying_processes():
    """提取当前正在物理霸占显存的所有程序（按程序名聚合）、PID 列表及显存开销 (MB)

    WDDM 模式下 nvidia-smi 无法报告每个进程的精确显存占用（显示为 N/A），
    此时使用 WMI GPUProcessMemory 计数器获取每进程「专用显存」数值；
    同一程序的多个实例（如微信多个 PID）聚合为一条记录，释放时一次性全部强杀。
    """
    processes = []
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        current_pid = os.getpid()
        seen_pids = set()

        # 先取 WMI 每进程显存表（WDDM 下 nvidia-smi 数值不可用，此表为准）。
        # 冷启动首次查询可能耗时 10-25s，放进线程池避免阻塞事件循环；TTL 缓存使后续刷新几乎即时。
        mem_map = await asyncio.to_thread(_get_gpu_process_memory_map)

        # 策略1：尝试 --query-compute-apps（可能返回 [N/A] 显存）
        output = subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
             "--format=csv,noheader,nounits"],
            creationflags=creationflags,
            timeout=10,
        ).decode(errors="ignore").strip()

        for line in output.split("\n"):
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 2:
                continue

            # 跳过无权限的进程
            if "Insufficient Permissions" in parts[1]:
                continue

            try:
                pid = int(parts[0])
            except ValueError:
                continue

            if pid in seen_pids:
                continue
            seen_pids.add(pid)

            raw_path = parts[1]

            # 系统资源进程不显示：防止误杀 System/Registry/explorer 等导致系统崩毁
            if _is_system_resource_process(raw_path):
                continue
            # 本程序自身不显示、不强杀
            if pid == current_pid:
                continue

            # WDDM 模式下 used_memory 为 [N/A]，标记为 -1（下方用 WMI 表兜底）
            try:
                used_mem_mb = int(parts[2]) if len(parts) >= 3 else -1
            except (ValueError, TypeError):
                used_mem_mb = -1

            friendly_name = _translate_process_name(raw_path)
            processes.append({
                "pid": pid,
                "raw_name": os.path.basename(raw_path),
                "friendly_name": friendly_name,
                "used_mem_mb": used_mem_mb,
                "can_kill": True,
            })

        # 策略2：如果 --query-compute-apps 没返回结果，用 nvidia-smi 标准输出兜底
        if not processes:
            try:
                raw_output = subprocess.check_output(
                    ["nvidia-smi"],
                    creationflags=creationflags,
                    timeout=10,
                ).decode(errors="ignore")

                # 解析 Processes 表格区域
                in_process_section = False
                for line in raw_output.split("\n"):
                    if "Processes:" in line:
                        in_process_section = True
                        continue
                    if not in_process_section:
                        continue
                    if line.strip().startswith("|===") or line.strip().startswith("+--"):
                        continue
                    if not line.strip():
                        continue

                    # 匹配进程行: |    0   N/A  N/A           PID    C+G   ...name...      N/A      |
                    match = re.search(r'\|\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+(.+?)\s+\S+\s*\|$', line)
                    if not match:
                        continue
                    try:
                        pid = int(match.group(1))
                    except ValueError:
                        continue
                    if pid in seen_pids:
                        continue
                    seen_pids.add(pid)

                    process_name = match.group(2).strip()
                    # 策略2 兜底同样过滤系统资源进程
                    if _is_system_resource_process(process_name):
                        continue
                    if pid == current_pid:
                        continue
                    friendly_name = _translate_process_name(process_name)
                    processes.append({
                        "pid": pid,
                        "raw_name": os.path.basename(process_name),
                        "friendly_name": friendly_name,
                        "used_mem_mb": -1,  # WDDM 不报告每进程显存
                        "can_kill": True,
                    })
            except Exception as _suppressed_err:
                logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

        if not processes:
            return {
                "success": True,
                "data": [],
                "message": "当前显卡非常纯净，无外部程序抢占显存。",
                "summary": _summarize_vram_programs([]),
            }

        # WDDM 模式下 nvidia-smi 进程表滞后于 OS 实际进程退出（显存图形上下文回收需 2-10s），
        # 用一次 tasklist 全量快照校验每个 PID 是否真在 OS 进程表里，给每条进程标注 os_alive / os_status。
        alive_pids = _get_alive_pids([p["pid"] for p in processes])
        for p in processes:
            os_alive = p["pid"] in alive_pids
            p["os_alive"] = os_alive
            p["os_status"] = "alive" if os_alive else "terminating"
            if not os_alive:
                p["can_kill"] = False

        # ---- 按程序名聚合：同一程序的多个 PID 合并为一条记录 ----
        grouped: dict = {}
        for p in processes:
            key = p["raw_name"].lower()
            entry = grouped.get(key)
            if entry is None:
                entry = {
                    "name": p["raw_name"],
                    "friendly_name": p["friendly_name"],
                    "pids": [],
                    "process_count": 0,
                    "used_mem_mb": -1,
                    "used_mem_known": False,
                    "can_kill": False,
                    "os_alive": False,
                    "os_status": "terminating",
                }
                grouped[key] = entry
            entry["pids"].append(p["pid"])
            entry["process_count"] += 1
            # 标有「当前程序」的条目（ZCode 编辑器 / 本软件后端）不可强杀：
            # 强杀它们会连带终止正在使用的编辑器或后端，与误杀系统资源同等危险。
            entry["can_kill"] = entry["can_kill"] or (
                p["can_kill"] and "当前程序" not in p["friendly_name"]
            )
            entry["os_alive"] = entry["os_alive"] or p["os_alive"]
            # WMI 精确显存优先；全部 PID 的「专用显存」累加（共享显存不计，避免虚高）
            mem = mem_map.get(p["pid"])
            if mem:
                entry["used_mem_mb"] = max(entry["used_mem_mb"], 0) + round(mem["dedicated_bytes"] / 1024 / 1024, 1)
                entry["used_mem_known"] = True
            elif p["used_mem_mb"] is not None and p["used_mem_mb"] >= 0:
                entry["used_mem_mb"] = max(entry["used_mem_mb"], 0) + p["used_mem_mb"]
                entry["used_mem_known"] = True

        for entry in grouped.values():
            entry["os_status"] = "alive" if entry["os_alive"] else "terminating"

        data = list(grouped.values())
        # 排序：OS 仍存活的放前面，已终止（GPU 上下文回收中）的放后面；显存已知排前
        data.sort(key=lambda x: (
            not x["os_alive"],
            not x["used_mem_known"],
            -max(0, x["used_mem_mb"]),
        ))
        return {
            "success": True,
            "data": data,
            "summary": _summarize_vram_programs(data),
        }

    except FileNotFoundError:
        return {
            "success": False,
            "data": [],
            "message": "未检测到 NVIDIA 驱动（nvidia-smi 不可用）",
            "summary": _summarize_vram_programs([]),
        }
    except Exception as e:
        return {
            "success": False,
            "data": [],
            "message": f"显存进程查询失败: {str(e)}",
            "summary": _summarize_vram_programs([]),
        }


class _KillProcessRequest(BaseModel):
    """强杀请求：pids 为批量模式（同一程序的所有实例），pid 兼容旧调用。"""
    pids: Optional[List[int]] = None
    pid: Optional[int] = None

    def resolve_pids(self) -> List[int]:
        """归一化为待强杀的 PID 列表。"""
        if self.pids:
            return list(dict.fromkeys(self.pids))  # 去重保序
        if self.pid:
            return [self.pid]
        return []


def _get_alive_pids(pids: List[int]) -> set:
    """一次性探测指定 PID 集合中仍存活的部分。

    用单次 `tasklist /FO CSV` 全量快照 + 集合判定，避免对每个 PID 各起一个
    tasklist 子进程（8 个进程时能省下数秒）。跨平台：非 Windows 用 os.kill 逐探。
    """
    if not pids:
        return set()
    wanted = set(pids)
    alive = set()
    if sys.platform == "win32":
        try:
            creationflags = subprocess.CREATE_NO_WINDOW
            out = subprocess.check_output(
                ["tasklist", "/FO", "CSV", "/NH"],
                creationflags=creationflags,
                timeout=10,
            ).decode(errors="ignore")
            for line in out.splitlines():
                # CSV 行: "映像名","PID","会话名",... → 第二列是 PID
                try:
                    pid_str = line.split('","')[1].strip('"')
                except IndexError:
                    continue
                if pid_str.isdigit() and int(pid_str) in wanted:
                    alive.add(int(pid_str))
        except Exception:
            return set()  # 快照失败按全部已终止处理，避免前端误判
    else:
        for pid in wanted:
            try:
                os.kill(pid, 0)
                alive.add(pid)
            except (ProcessLookupError, PermissionError):
                continue
            except Exception:
                continue
    return alive


@router.post("/api/health/vram-kill")
async def kill_vram_process(payload: _KillProcessRequest):
    """强制终止指定抢占显存的程序（支持同一程序的多个 PID 一次性强杀）。

    直接调用系统强杀能力 `taskkill /F /T`（与任务管理器「结束任务」等效，/T 连同
    子进程一起终止，避免 ollama 等服务 fork 重启后重新占用显存），不弹出任何中间窗口。
    逐 PID 捕获输出、检查退出码，最后用 tasklist 校验是否真消失，按三态返回
    （全部成功 / 部分成功 / 全部失败）。
    """
    pids = payload.resolve_pids()
    if not pids:
        raise HTTPException(status_code=400, detail="未指定要强杀的进程 PID。")

    current_pid = os.getpid()
    denied_pids = [pid for pid in pids if pid == current_pid]
    target_pids = [pid for pid in pids if pid != current_pid]

    killed_pids: List[int] = []
    failed: List[dict] = []
    if denied_pids:
        failed.append({"pid": current_pid, "reason": "不能终止本小说创作程序自身"})

    for pid in target_pids:
        raw_err = ""
        try:
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW
                proc = subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                    timeout=10,
                )
                raw_err = (proc.stderr or "").strip()
                # taskkill 退出码 0 表示成功；其它（128/1）表示权限拒绝或不存在
                killed = proc.returncode == 0
            else:
                import signal
                try:
                    os.kill(pid, signal.SIGKILL)
                    killed = True
                except ProcessLookupError:
                    killed = True  # 进程本就不存在，视作已终止
                except PermissionError as e:
                    killed = False
                    raw_err = str(e)

            if killed:
                killed_pids.append(pid)
            else:
                if "拒绝访问" in raw_err or "Access is denied" in raw_err:
                    reason = "权限不足（请以管理员身份运行本软件后重试）"
                elif "not found" in raw_err.lower() or "没有找到" in raw_err or "找不到" in raw_err:
                    reason = "进程未找到，可能刚自行退出但系统进程对象尚未回收"
                elif raw_err:
                    reason = raw_err
                else:
                    reason = "进程未响应强杀指令（可能受系统保护）"
                failed.append({"pid": pid, "reason": reason})
        except subprocess.TimeoutExpired:
            failed.append({"pid": pid, "reason": "强杀指令超时，进程未响应"})
        except Exception as e:
            failed.append({"pid": pid, "reason": str(e)})

    # 给内核与 WDDM 图形上下文充足的回收时间（nvidia-smi 进程表通常滞后于 OS 进程退出 2-10s）
    import asyncio as _aio
    await _aio.sleep(1.5)

    # 分组语义：
    # terminated    —— taskkill 成功且 PID 已从 OS 进程表消失（真正释放）
    # still_alive   —— taskkill 成功后 PID 仍存活（罕见：被防杀/瞬间重启，需人工关注）
    # recovered     —— taskkill 报失败但此刻 PID 已不存在（进程自行退出/系统已回收），视作释放成功
    # failed        —— taskkill 报失败且 PID 仍存活（权限不足/受系统保护）
    verify_pids = killed_pids + [item["pid"] for item in failed]
    alive_now = _get_alive_pids(verify_pids)
    terminated = [pid for pid in killed_pids if pid not in alive_now]
    still_alive = [pid for pid in killed_pids if pid in alive_now]
    recovered: List[int] = []
    remaining_failed: List[dict] = []
    for item in failed:
        if item["pid"] in alive_now:
            remaining_failed.append(item)
        else:
            recovered.append(item["pid"])

    released_pids = terminated + recovered
    if not remaining_failed and not still_alive and released_pids:
        detail = []
        if terminated:
            detail.append(f"强制终止 {len(terminated)} 个进程（PID: {', '.join(map(str, terminated))}）")
        if recovered:
            detail.append(f"{len(recovered)} 个进程已不存在（PID: {', '.join(map(str, recovered))}，可能刚自行退出）")
        return {
            "success": True,
            "still_alive": False,
            "killed_pids": terminated,
            "recovered_pids": recovered,
            "failed": [],
            "message": "；".join(detail) + "，显存已释放。",
        }
    if released_pids:
        return {
            "success": True,
            "still_alive": bool(still_alive),
            "killed_pids": terminated,
            "recovered_pids": recovered,
            "still_alive_pids": still_alive,
            "failed": remaining_failed,
            "message": (
                f"已释放 {len(released_pids)} 个进程"
                + (f"，另有 {len(still_alive)} 个仍在运行" if still_alive else "")
                + (f"，{len(remaining_failed)} 个失败" if remaining_failed else "")
                + "。"
            ),
        }
    return {
        "success": False,
        "still_alive": True,
        "killed_pids": [],
        "recovered_pids": [],
        "still_alive_pids": still_alive,
        "failed": remaining_failed,
        "message": "强杀未生效" + (f"：{remaining_failed[0]['reason']}" if remaining_failed else "。"),
    }


@router.get("/api/health/token-usage")
async def get_token_usage():
    """
    获取今日 (北京时间 UTC+8) 所有模型的 Token 用量汇总
    """
    from app.services.token_tracker import TokenTrackerService
    from app.core.database import get_standalone_db
    
    db = await get_standalone_db()
    try:
        result = await TokenTrackerService.get_today_usage(db)
        return {
            "code": 0,
            "message": "success",
            "data": result["data"],
            "timestamp": result["timestamp"],
            "date": result["date"],
            "has_data": bool(result.get("has_data")),
            "request_count": int(result.get("request_count") or 0),
            "total_tokens": int(result.get("total_tokens") or 0),
        }
    finally:
        await db.close()


@router.get("/api/health/token-usage/history")
async def get_token_usage_history(days: int = 7, model_name: str = None):
    """
    获取近 N 天（默认7天）每日 Token 用量汇总，用于趋势柱状图。
    可选 model_name 参数筛选特定模型。
    """
    from app.services.token_tracker import TokenTrackerService
    from app.core.database import get_standalone_db

    days = max(1, min(days, 30))  # 限制 1~30 天
    db = await get_standalone_db()
    try:
        history = await TokenTrackerService.get_history_usage(db, days=days, model_name=model_name)
        return {
            "code": 0,
            "message": "success",
            "data": history,
        }
    finally:
        await db.close()


@router.get("/api/health/token-usage/history/details")
async def get_token_usage_history_details(days: int = 7, model_name: str = None):
    """
    获取近 N 天按日期+模型展开的明细，用于大盘「未点击单日」时展示全部模型。
    仅返回有记录（有用量）的行，已按日期升序、模型名升序。
    """
    from app.services.token_tracker import TokenTrackerService
    from app.core.database import get_standalone_db

    days = max(1, min(days, 30))
    db = await get_standalone_db()
    try:
        data = await TokenTrackerService.get_history_model_details(db, days=days, model_name=model_name)
        return {"code": 0, "message": "success", "data": data}
    finally:
        await db.close()


@router.get("/api/health/token-usage/date")
async def get_token_usage_by_date(date: str):
    """获取指定日期各模型的 Token 用量明细"""
    from app.services.token_tracker import TokenTrackerService
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        data = await TokenTrackerService.get_usage_by_date(db, target_date=date)
        return {"code": 0, "message": "success", "data": data}
    finally:
        await db.close()


# ============================================================
# V19.1 中文问题诊断 + 一键修复
# 只输出用户看得懂的中文问题描述，并提供可执行的修复动作
# ============================================================

import asyncio as _asyncio
import socket as _socket

# 软件核心业务表（缺失即视为数据库结构异常）
_CORE_TABLES = [
    "novels", "chapters", "characters", "settings", "outlines",
]

# 磁盘紧张阈值（与 serverless_hibernate.DISK_PRESSURE_MB 保持一致）
_DISK_PRESSURE_MB = 500


def _is_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    """检测端口是否已被程序监听"""
    try:
        with _socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _find_redis_server() -> Optional[str]:
    """
    搜索本地 Redis Server 可执行文件路径。
    相比 main.py 的版本，补上了项目根 'redis/ 子目录'（软件实际自带路径）。
    """
    redis_path = shutil.which("redis-server.exe") or shutil.which("redis-server")
    if redis_path:
        return redis_path
    from app.core.paths import ROOT_DIR
    candidates = [
        ROOT_DIR / "bin" / "redis-server.exe",
        ROOT_DIR / "redis-server.exe",
        ROOT_DIR.parent / "redis-server.exe",
        ROOT_DIR.parent / "bin" / "redis-server.exe",
        ROOT_DIR.parent / "redis" / "redis-server.exe",
        ROOT_DIR / "redis" / "redis-server.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def _ping_redis():
    """
    带密码连接测试 Redis（成功返回 True，失败返回 False + 错误描述）。
    注意：必须显式指定 protocol=2（RESP2）。软件自带的 Redis 5 不支持
    redis-py 8 默认的 RESP3/HELLO 握手命令，不指定会导致误报「未连接」。
    """
    try:
        r = redis.from_url(
            pipeline_settings.REDIS_URL,
            decode_responses=True,
            socket_timeout=3,
            protocol=2,
        )
        r.ping()
        return True, ""
    except Exception as e:
        return False, str(e)


async def _sqlite_quick_check(path) -> tuple[bool, str]:
    """SQLite 完整性快检（quick_check 比 integrity_check 快，足够发现问题）"""
    if not path.exists():
        return False, "文件不存在"
    try:
        async with aiosqlite.connect(f"file:{path}?mode=ro", uri=True) as db:
            cur = await db.execute("PRAGMA quick_check")
            row = await cur.fetchone()
            if row and row[0] == "ok":
                return True, ""
            return False, "完整性校验未通过"
    except Exception as e:
        return False, str(e)[:200]


async def _existing_tables(path) -> list[str]:
    """读取数据库中已存在的表名列表（只读，损坏时返回空列表）"""
    if not path.exists():
        return []
    try:
        async with aiosqlite.connect(f"file:{path}?mode=ro", uri=True) as db:
            cur = await db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            return [r[0] for r in await cur.fetchall()]
    except Exception:
        return []


def _find_port_pid(port: int) -> Optional[str]:
    """找出监听指定端口的进程 PID（Windows 用 netstat，其余平台用 lsof）"""
    try:
        if sys.platform == "win32":
            out = subprocess.check_output(
                ["netstat", "-ano", "-p", "tcp"],
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=5,
            ).decode(errors="ignore")
            for line in out.splitlines():
                if f":{port}" in line and "LISTENING" in line:
                    parts = [p for p in line.split() if p]
                    if parts:
                        return parts[-1]
        else:
            out = subprocess.check_output(["lsof", "-ti", f"tcp:{port}"], timeout=5)
            pid = out.decode().strip().splitlines()
            return pid[0] if pid else None
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)
    return None


# ---------- 各修复动作实现（幂等，返回中文结果） ----------

async def _repair_start_redis() -> dict:
    """启动 Redis（仅当端口空闲时拉起，带密码+仅本地绑定）"""
    if _is_port_open("127.0.0.1", 6379):
        ok, err = _ping_redis()
        if ok:
            return {"success": True, "message": "Redis 已在运行，无需重复启动"}
        return {"success": False, "message": "Redis 端口 6379 已被占用，但连接验证失败，请使用「重启 Redis」修复。"}
    server = _find_redis_server()
    if not server:
        return {"success": False, "message": "未找到 redis-server.exe，无法自动启动。请检查项目根目录 redis 文件夹中的 Redis 程序是否完整。"}
    try:
        createflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            [
                server,
                "--requirepass", pipeline_settings.REDIS_PASSWORD,
                "--bind", "127.0.0.1",
                "--protected-mode", "yes",
            ],
            creationflags=createflags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _asyncio.create_task(_monitor_redis_ready(proc))
        for _ in range(6):
            await _asyncio.sleep(0.5)
            if _is_port_open("127.0.0.1", 6379):
                ok, _err = _ping_redis()
                if ok:
                    return {"success": True, "message": "Redis 已成功启动"}
        return {"success": False, "message": "Redis 进程已拉起，但 3 秒内未能完成启动，请稍候片刻再重新检测。"}
    except Exception as e:
        return {"success": False, "message": f"启动 Redis 失败：{e}"}


async def _monitor_redis_ready(proc):
    """后台守护：Redis 子进程异常退出时记录日志（避免僵尸进程无人问津）"""
    try:
        await _asyncio.to_thread(proc.wait)
        if not _is_port_open("127.0.0.1", 6379):
            logger.error("[健康修复] Redis 进程意外退出，端口 6379 未在监听")
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)


async def _repair_restart_redis() -> dict:
    """重启 Redis：先结束占用 6379 的旧进程，再以密码模式重新拉起"""
    pid = _find_port_pid(6379)
    if pid:
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                )
            else:
                import signal
                os.kill(int(pid), signal.SIGKILL)
        except Exception as e:
            return {"success": False, "message": f"结束旧 Redis 进程失败：{e}"}
        for _ in range(10):
            await _asyncio.sleep(0.3)
            if not _is_port_open("127.0.0.1", 6379):
                break
    return await _repair_start_redis()


async def _repair_init_db() -> dict:
    """初始化/补齐数据库表结构（幂等，自动迁移旧数据）"""
    try:
        from app.core.database import init_db_tables, init_crawler_tables
        await init_db_tables()
        await init_crawler_tables()
        return {"success": True, "message": "数据库表结构已检查并补齐"}
    except Exception as e:
        return {"success": False, "message": f"数据库初始化失败：{e}"}


async def _repair_repair_db() -> dict:
    """
    修复损坏的数据库：先备份损坏文件（保留证据），再重建全部表结构。
    仅处理 app.db 与 crawler.db 两个核心库。
    """
    from app.core.database import init_db_tables, init_crawler_tables
    repaired: list[str] = []
    failed: list[str] = []
    for label, path in [("核心数据库", DATABASE_PATH), ("爬虫数据库", CRAWLER_DB_PATH)]:
        if not path.exists():
            continue
        ok, _ = await _sqlite_quick_check(path)
        if ok:
            continue
        try:
            backup = path.with_suffix(path.suffix + f".corrupt-{datetime.now().strftime('%Y%m%d%H%M%S')}")
            shutil.copy2(str(path), str(backup))
            os.remove(str(path))
            if label == "核心数据库":
                await init_db_tables()
            else:
                await init_crawler_tables()
            repaired.append(label)
        except Exception as e:
            failed.append(f"{label}: {e}")
    if repaired and not failed:
        return {"success": True, "message": "数据库已修复：" + "、".join(repaired)}
    if repaired:
        return {"success": True, "message": "数据库已修复：" + "、".join(repaired) + "；另有项目未能修复：" + "；".join(failed)}
    return {"success": False, "message": "数据库修复失败：" + "；".join(failed) if failed else "未检测到需要修复的数据库"}


async def _repair_rebuild_fts() -> dict:
    """重建全文搜索索引"""
    return await rebuild_fts()


async def _repair_cleanup_cache() -> dict:
    """清空分析缓存与临时文件，释放磁盘空间"""
    result = await clear_cache()
    freed_note = "缓存已清空"
    if result.get("success"):
        deleted = (result.get("data") or {}).get("deleted_rows", 0)
        freed_note = f"缓存已清空（释放 {deleted} 条缓存记录）"
    # 顺带清理后端 data 目录下的临时文件（*.tmp / *.temp）
    removed = 0
    try:
        for tmp in settings.data_path.glob("*.tmp"):
            tmp.unlink(missing_ok=True)
            removed += 1
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)
    return {"success": True, "message": f"{freed_note}，并清理了 {removed} 个临时文件"}


async def _repair_start_ollama() -> dict:
    """启动本地 Ollama 大模型引擎"""
    from app.core.ollama_manager import get_manager
    try:
        mgr = get_manager()
        # 若已经在响应，直接返回成功
        if await mgr.is_ollama_responding(use_cache=False):
            return {"success": True, "message": "Ollama 本地大模型引擎已在运行中"}

        if getattr(mgr, "binary_source", None) == "missing" or not os.path.exists(getattr(mgr, "binary_path", "")):
            missing_hint = getattr(mgr, "embedded_binary_path", "backend/bin/ollama.exe")
            return {
                "success": False,
                "message": f"未检测到 Ollama 引擎程序（内置路径 {missing_hint} 或系统 PATH 均未找到），请先安装 Ollama 或放置可执行文件。",
            }

        started = await mgr.start_service()
        # 等待引擎就绪（最多 8 秒）
        for _ in range(16):
            if await mgr.is_ollama_responding(use_cache=False):
                return {"success": True, "message": "Ollama 本地大模型引擎已成功拉起并就绪"}
            await _asyncio.sleep(0.5)
        if started:
            return {"success": False, "message": "Ollama 进程已拉起，但引擎响应超时（8秒），请稍候再重新检测。"}
        return {"success": False, "message": "Ollama 启动失败，请检查端口 11434 是否被占用或查看后台日志。"}
    except Exception as e:
        return {"success": False, "message": f"Ollama 启动失败：{e}"}


async def _repair_model_config() -> dict:
    """修复模型配置文件：备份旧文件，写入默认配置，刷新密钥"""
    from app.core.llm_helper import save_model_config, refresh_credentials, load_model_config
    from app.core.paths import model_config_path
    config_path = model_config_path()
    try:
        # 备份损坏的旧配置
        if os.path.exists(str(config_path)):
            backup = f"{config_path}.bak-{datetime.now().strftime('%Y%m%d%H%M%S')}"
            shutil.copy2(str(config_path), backup)
        current = load_model_config()
        default_cfg = {
            "models": [],
            "defaultModelId": "",
            "activeModelId": "",
            "runtimeConfig": {},
            "providers": {},
            "marketAnalysisPrompt": current.get("marketAnalysisPrompt", ""),
            "rankingAnalysisPrompt": current.get("rankingAnalysisPrompt", ""),
            "deconstructPrompt": current.get("deconstructPrompt", ""),
            "fusionPrompt": current.get("fusionPrompt", ""),
            "rankingScanPrompt": current.get("rankingScanPrompt", ""),
            "local_models": current.get("local_models", []),
            "featureModelMapping": current.get("featureModelMapping", {}),
        }
        # 若原本没有任何模型，写入一个可用的默认云端模型，保证软件立即可用
        if not default_cfg["models"]:
            default_cfg["models"] = [{
                "id": "deepseek-chat",
                "name": "DeepSeek-V3 对话",
                "provider": "deepseek",
                "modelId": "deepseek-chat",
            }]
            default_cfg["defaultModelId"] = "deepseek-chat"
        save_model_config(default_cfg)
        refresh_credentials()
        return {"success": True, "message": "模型配置文件已修复并刷新密钥（旧文件已备份）"}
    except Exception as e:
        return {"success": False, "message": f"模型配置修复失败：{e}"}


async def _repair_trigger_backup() -> dict:
    from app.services.backup_health_service import BackupHealthService
    res = BackupHealthService.trigger_backup()
    return {"success": res.get("success", False), "message": res.get("message", "")}


async def _repair_cleanup_database_logs() -> dict:
    from app.core.database import get_standalone_db
    from app.services.database_maintenance_service import DatabaseMaintenanceService
    db = await get_standalone_db()
    try:
        res = await DatabaseMaintenanceService.run_full_maintenance(db, retention_days=30, vacuum=True)
        if not res.get("success"):
            return {"success": False, "message": "日志清理未完全成功（部分表或收缩失败），请到健康诊断「数据库维护」查看明细"}
        return {"success": True, "message": f"日志清理完成，共清理 {res['rotate_stats']['total_deleted']} 条历史日志"}
    finally:
        await db.close()


_REPAIR_ACTIONS = {
    "start_redis": _repair_start_redis,
    "restart_redis": _repair_restart_redis,
    "init_db": _repair_init_db,
    "repair_db": _repair_repair_db,
    "rebuild_fts": _repair_rebuild_fts,
    "cleanup_cache": _repair_cleanup_cache,
    "start_ollama": _repair_start_ollama,
    "repair_model_config": _repair_model_config,
    "trigger_backup": _repair_trigger_backup,
    "cleanup_database_logs": _repair_cleanup_database_logs,
}


@router.get("/api/health/diagnose")
async def health_diagnose(mode: str = "fast"):
    """
    系统健康诊断 2.0（四态诚实模型 + L0 秒级快检 / L1 深度探针）：
    - mode=fast：并发运行 L0 8 项秒级快检（默认，打开页面秒出结果）
    - mode=deep：并发运行 L0 + L1 12 项全量深度探针（密钥池/近24h错误/备份校验/更新通道/技能体检）
    """
    from app.services.health_diagnostics_v2 import run_health_diagnostics_v2
    return await run_health_diagnostics_v2(mode=mode)


async def _health_diagnose_legacy_unused():
    """旧版 7 项诊断已下线（不再注册为 HTTP 端点）。"""
    issues: list[dict] = []
    summary = {"error": 0, "warning": 0, "ok": 0}

    # ---------- 1. Redis ----------
    is_packaged = os.environ.get("LIZUI_PACKAGED") == "1" or getattr(sys, "frozen", False)
    redis_ok, redis_err = _ping_redis()
    if redis_ok or is_packaged:
        summary["ok"] += 1
    else:
        port_open = _is_port_open("127.0.0.1", 6379)
        err_lower = (redis_err or "").lower()
        auth_problem = any(k in err_lower for k in
                           ("auth", "noauth", "wrongpass", "denied", "authentication required"))
        if auth_problem and port_open:
            issues.append({
                "id": "redis_auth_fail",
                "level": "error",
                "title": "Redis 密码不匹配",
                "detail": "Redis 服务虽然已启动，但访问密码与软件设定不一致，缓存与队列功能无法正常使用。",
                "cause": "Redis 很可能是被手动启动或由旧脚本启动的，没有使用软件要求的密码。",
                "fixable": True,
                "fix_action": "restart_redis",
                "needs_input": False,
                "goto": None,
            })
            summary["error"] += 1
        elif port_open:
            issues.append({
                "id": "redis_port_conflict",
                "level": "error",
                "title": "Redis 端口被占用",
                "detail": "6379 端口被其他程序占用，且该程序无法通过 Redis 密码认证，Redis 服务不可用。",
                "cause": "可能有别的程序占用了 6379 端口，或 Redis 进程异常。",
                "fixable": True,
                "fix_action": "restart_redis",
                "needs_input": False,
                "goto": None,
            })
            summary["error"] += 1
        else:
            server = _find_redis_server()
            if server:
                issues.append({
                    "id": "redis_down",
                    "level": "error",
                    "title": "Redis 服务未启动",
                    "detail": "Redis 是软件的缓存与后台任务队列，当前 6379 端口没有服务在运行，搜索缓存与异步任务会受影响。",
                    "cause": "多为上次关机时服务被自动关闭，或尚未配置开机自启。",
                    "fixable": True,
                    "fix_action": "start_redis",
                    "needs_input": False,
                    "goto": None,
                })
            else:
                issues.append({
                    "id": "redis_binary_missing",
                    "level": "error",
                    "title": "找不到 Redis 安装文件",
                    "detail": "软件需要 Redis 提供缓存与队列能力，但未在常见位置找到 redis-server.exe。",
                    "cause": "软件自带的 Redis 程序被移动、删除，或从未放置到默认目录。",
                    "fixable": False,
                    "fix_action": None,
                    "needs_input": True,
                    "goto": None,
                    "guide": "请检查项目根目录 redis 文件夹下的 redis-server.exe 是否存在；若缺失，请从 Redis 官网重新下载 Windows 版本并解压到该文件夹后重启软件。",
                })
            summary["error"] += 1

    # ---------- 2. 核心数据库 app.db ----------
    if not DATABASE_PATH.exists():
        issues.append({
            "id": "app_db_missing",
            "level": "error",
            "title": "核心数据库缺失",
            "detail": "存放小说、章节、人物等全部创作数据的数据文件不存在，软件功能将无法正常使用。",
            "cause": "数据文件被删除、移动，或软件尚未完成首次初始化。",
            "fixable": True,
            "fix_action": "init_db",
            "needs_input": False,
            "goto": None,
        })
        summary["error"] += 1
    else:
        ok, err = await _sqlite_quick_check(DATABASE_PATH)
        if not ok:
            issues.append({
                "id": "app_db_corrupt",
                "level": "error",
                "title": "核心数据库文件损坏",
                "detail": f"核心数据文件的完整性校验未通过（{err}），可能出现章节丢失或打不开的情况。",
                "cause": "多为异常断电、磁盘故障或软件非正常关闭导致。",
                "fixable": True,
                "fix_action": "repair_db",
                "needs_input": False,
                "goto": None,
            })
            summary["error"] += 1
        else:
            summary["ok"] += 1
            tables = await _existing_tables(DATABASE_PATH)
            missing = [t for t in _CORE_TABLES if t not in tables]
            if missing:
                issues.append({
                    "id": "db_tables_missing",
                    "level": "warning",
                    "title": "核心数据库缺少必要的数据表",
                    "detail": "数据库中缺少一些必要的表，部分功能可能无法使用。",
                    "cause": "数据库升级不完整，或旧版本残留数据。",
                    "fixable": True,
                    "fix_action": "init_db",
                    "needs_input": False,
                    "goto": None,
                })
                summary["warning"] += 1

    # ---------- 3. 爬虫数据库 crawler.db ----------
    if not CRAWLER_DB_PATH.exists():
        issues.append({
            "id": "crawler_db_missing",
            "level": "warning",
            "title": "爬虫数据库缺失",
            "detail": "存放扫榜与素材数据的数据库文件不存在，扫榜功能可能无法使用。",
            "cause": "数据文件被删除、移动，或尚未完成初始化。",
            "fixable": True,
            "fix_action": "init_db",
            "needs_input": False,
            "goto": None,
        })
        summary["warning"] += 1
    else:
        ok, err = await _sqlite_quick_check(CRAWLER_DB_PATH)
        if ok:
            summary["ok"] += 1
        else:
            issues.append({
                "id": "crawler_db_corrupt",
                "level": "warning",
                "title": "爬虫数据库文件损坏",
                "detail": f"爬虫数据库完整性校验未通过（{err}），扫榜与素材数据可能无法读取。",
                "cause": "多为异常断电、磁盘故障或软件非正常关闭导致。",
                "fixable": True,
                "fix_action": "repair_db",
                "needs_input": False,
                "goto": None,
            })
            summary["warning"] += 1

    # ---------- 4. 全文搜索索引 ----------
    try:
        if DATABASE_PATH.exists():
            async with aiosqlite.connect(str(DATABASE_PATH)) as db:
                cur = await db.execute("SELECT COUNT(*) FROM chapters")
                chapter_count = (await cur.fetchone())[0]
                try:
                    cur = await db.execute("SELECT COUNT(*) FROM chapters_fts")
                    fts_count = (await cur.fetchone())[0]
                except Exception:
                    fts_count = -1
            if chapter_count > 0 and fts_count == 0:
                issues.append({
                    "id": "fts_index_empty",
                    "level": "warning",
                    "title": "全文搜索索引为空",
                    "detail": "章节内容搜索的索引没有数据，搜索功能可能查不到内容。",
                    "cause": "索引从未建立，或曾被打断/清空。",
                    "fixable": True,
                    "fix_action": "rebuild_fts",
                    "needs_input": False,
                    "goto": None,
                })
                summary["warning"] += 1
            elif fts_count < 0:
                summary["warning"] += 1
            else:
                summary["ok"] += 1
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    # ---------- 5. 磁盘空间 ----------
    try:
        usage = shutil.disk_usage(str(settings.data_path))
        free_mb = usage.free / (1024 ** 2)
        if free_mb < _DISK_PRESSURE_MB:
            issues.append({
                "id": "disk_low",
                "level": "warning",
                "title": "磁盘剩余空间不足",
                "detail": f"当前剩余可用空间仅 {free_mb:.0f} MB，可能影响模型缓存、自动保存与系统运行。",
                "cause": "磁盘被大量文件占满，或下载的模型文件占用过多空间。",
                "fixable": True,
                "fix_action": "cleanup_cache",
                "needs_input": False,
                "goto": None,
            })
            summary["warning"] += 1
        else:
            summary["ok"] += 1
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    # ---------- 6. Ollama 本地引擎 ----------
    try:
        from app.core.ollama_manager import get_manager
        mgr = get_manager()
        ollama_ok = await mgr.is_ollama_responding(use_cache=False)
        if ollama_ok:
            summary["ok"] += 1
        else:
            if os.path.exists(mgr.binary_path):
                issues.append({
                    "id": "ollama_down",
                    "level": "warning",
                    "title": "本地大模型引擎未启动",
                    "detail": "本地 Ollama 大模型引擎当前没有运行，本地写作与续写功能将不可用。",
                    "cause": "多为软件启动时引擎未跟随拉起，或进程被手动关闭。",
                    "fixable": True,
                    "fix_action": "start_ollama",
                    "needs_input": False,
                    "goto": None,
                })
            else:
                issues.append({
                    "id": "ollama_binary_missing",
                    "level": "warning",
                    "title": "找不到本地大模型引擎程序",
                    "detail": "软件自带的 Ollama 引擎程序不存在，本地模型功能将无法使用。",
                    "cause": "backend/bin 目录下的 ollama.exe 被移动、删除或从不完整。",
                    "fixable": False,
                    "fix_action": None,
                    "needs_input": True,
                    "goto": None,
                    "guide": "请将 Ollama 程序重新放置到 backend/bin 目录（或从 start-all.ps1 一键修复依赖），然后重启软件。",
                })
            summary["warning"] += 1
    except Exception as _suppressed_err:
        logger.debug('[Health] Suppressed Exception: %s', _suppressed_err)

    # ---------- 7. 模型配置与密钥 ----------
    try:
        from app.core.llm_helper import load_model_config, refresh_credentials, get_model_credentials
        cfg = load_model_config()
        models = cfg.get("models") or []
        if not models:
            issues.append({
                "id": "model_config_empty",
                "level": "warning",
                "title": "模型配置为空",
                "detail": "当前没有配置任何可用的大模型，AI 写作、分析等能力将不可用。",
                "cause": "模型配置被清空，或配置文件损坏。",
                "fixable": True,
                "fix_action": "repair_model_config",
                "needs_input": False,
                "goto": None,
            })
            summary["warning"] += 1
        else:
            # 检查是否为本地模型（无需密钥）
            local_providers = {"ollama", "local", "gguf"}
            cloud_models = [m for m in models if (m.get("provider") or "").lower() not in local_providers]
            if cloud_models:
                refresh_credentials()
                missing_providers: list[str] = []
                for m in cloud_models[:10]:
                    provider = m.get("provider") or ""
                    try:
                        api_key, _base, _actual = get_model_credentials(
                            provider, m.get("modelId") or m.get("id") or ""
                        )
                        if not api_key:
                            missing_providers.append(provider or "未知服务商")
                    except Exception:
                        missing_providers.append(provider or "未知服务商")
                if missing_providers:
                    provider_names = "、".join(sorted(set(missing_providers))[:3])
                    issues.append({
                        "id": "api_key_missing",
                        "level": "warning",
                        "title": "API 密钥缺失",
                        "detail": f"以下服务商的 API 密钥尚未配置：{provider_names}。相关云端模型将无法调用。",
                        "cause": "密钥尚未填写，或填写的密钥格式不正确。",
                        "fixable": False,
                        "fix_action": None,
                        "needs_input": True,
                        "goto": "/ai/models",
                        "guide": "请进入「模型配置」页面，为对应服务商填写有效的 API 密钥。",
                    })
                    summary["warning"] += 1
                else:
                    summary["ok"] += 1
            else:
                summary["ok"] += 1
    except Exception:
        summary["ok"] += 1

    healthy = summary["error"] == 0 and summary["warning"] == 0
    return {
        "success": True,
        "healthy": healthy,
        "checked_at": datetime.now().isoformat(),
        "summary": summary,
        "issues": issues,
    }


class _RepairRequest(BaseModel):
    action: str


@router.post("/api/health/repair")
async def health_repair(payload: _RepairRequest):
    """
    执行安全分层修复 + 按目标问题精准复核（不轻信处理函数自报成功，也不被同组无关历史告警误伤）。
    已下线高危破坏性旧动作（repair_db / repair_model_config / restart_redis），防止误删用户数据或误杀进程。
    """
    from app.services.health_diagnostics_v2 import (
        V2_REPAIR_HANDLERS,
        REPAIR_VERIFY_CHECK,
        _run_probe,
    )

    _BLOCKED_UNSAFE_ACTIONS = {"repair_db", "repair_model_config", "restart_redis"}
    action = (payload.action or "").strip()
    if action in _BLOCKED_UNSAFE_ACTIONS:
        return {
            "success": False,
            "verified": False,
            "message": "为保护您的创作数据与系统进程，该高风险操作已下线，请按诊断指引手动确认处理",
        }
    handler = V2_REPAIR_HANDLERS.get(action) or _REPAIR_ACTIONS.get(action)
    if not handler:
        return {"success": False, "verified": False, "message": "无法识别的修复动作，请刷新页面后重试"}
    try:
        result = await handler()
        action_ok = bool(result.get("success", False))
        verified = action_ok
        after_status = None
        verify_summary = ""
        if action_ok and action in REPAIR_VERIFY_CHECK:
            check_id, verify_fn, target_issue_ids = REPAIR_VERIFY_CHECK[action]
            check_rec, remaining_issues = await _run_probe(check_id, check_id, "L0", verify_fn, 4.0)
            after_status = check_rec.get("status")
            verify_summary = str(check_rec.get("summary") or "")
            remaining_ids = {str(i.get("id") or "") for i in remaining_issues}
            verified = (after_status != "incomplete") and len(target_issue_ids & remaining_ids) == 0
        msg = result.get("message", "修复已完成")
        if action_ok and after_status and not verified:
            msg = f"{msg}（复查仍未完全消除：{verify_summary or after_status}）"
        return {
            "success": bool(action_ok and verified),
            "verified": verified,
            "after_status": after_status,
            "message": msg,
            "action": action,
        }
    except Exception as e:
        logger.error(f"[健康修复] 动作 {action} 执行异常: {e}")
        return {"success": False, "verified": False, "message": "修复过程中出现异常，请稍后重试"}


@router.get("/api/health/backup")
async def get_backup_health():
    """获取本地双盘备份健康状态与衰减报告"""
    try:
        from app.services.backup_health_service import BackupHealthService
        report = BackupHealthService.check_backup_health()
        return {"code": 0, "message": "success", "data": report}
    except Exception as e:
        logger.error(f"[备份健康检查失败] {e}")
        return {"code": 500, "message": str(e), "data": None}


class BackupTriggerRequest(BaseModel):
    dest_path: Optional[str] = None
    light: Optional[bool] = True


@router.post("/api/health/backup/trigger")
async def trigger_backup_now(payload: Optional[BackupTriggerRequest] = None):
    """一键触发数据在线安全热备份"""
    from app.services.backup_health_service import BackupHealthService
    dest = payload.dest_path if payload else None
    light = payload.light if payload is not None and payload.light is not None else True
    res = BackupHealthService.trigger_backup(dest_root=dest, light=light)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("message", "备份失败"))
    return {"code": 0, "message": "success", "data": res}


class DbMaintenanceRequest(BaseModel):
    retention_days: Optional[int] = 30
    vacuum: Optional[bool] = True
    # dry_run=True 只预演统计将清多少行；真执行必须 confirm=True（前端确认框）
    dry_run: Optional[bool] = False
    confirm: Optional[bool] = False


@router.post("/api/health/db/maintenance",
             dependencies=[Depends(require_destructive_auth)])
async def trigger_db_maintenance(payload: Optional[DbMaintenanceRequest] = None):
    """数据库维护：清旧日志 + 收缩。危险操作挂设备密钥鉴权；
    真执行须 confirm=True；只清四张日志表的过期行，不删正文/作品数据。"""
    retention_days = payload.retention_days if payload and payload.retention_days else 30
    retention_days = max(7, min(365, int(retention_days)))
    vacuum = payload.vacuum if payload and payload.vacuum is not None else True
    dry_run = bool(payload and payload.dry_run)
    if not dry_run and not (payload and payload.confirm):
        raise HTTPException(
            status_code=400,
            detail="未确认：请先预演将清理的日志行数，确认后再执行")
    from app.core.database import get_standalone_db
    from app.services.database_maintenance_service import DatabaseMaintenanceService
    db = await get_standalone_db()
    try:
        res = await DatabaseMaintenanceService.run_full_maintenance(
            db, retention_days=retention_days, vacuum=vacuum, dry_run=dry_run
        )
        return {"code": 0 if res.get("success") else 500,
                "message": "success" if res.get("success") else "维护未完全成功，见 data.table_errors / vacuum_stats",
                "data": res}
    finally:
        await db.close()



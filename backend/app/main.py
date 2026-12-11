"""

全量梗库系统 - 并行处理流水线后端

FastAPI 应用入口

"""

import sys

# T-472：标准流编码硬化 —— 本进程最早的一次与输出相关的动作，必须排在所有日志之前。
# 重定向到 GBK 控制台/文件时 sys.stdout 的编码取自代码页（cp936），含 emoji 的
# 日志会在 emit 里抛 UnicodeEncodeError（详见 docs/T-472-日志编码健壮性.md）。
from app.core.stream_encoding import harden_standard_streams as _harden_standard_streams

_harden_standard_streams()

if sys.platform == "win32":

    import asyncio

    try:

        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    except Exception as _pe:

        import logging as _l

        _l.getLogger("app.main").debug("设置 WindowsProactorEventLoopPolicy 失败: %s", _pe)

    try:

        import uvicorn.loops.asyncio

        uvicorn.loops.asyncio.asyncio_loop_factory = lambda use_subprocess=False: asyncio.ProactorEventLoop

    except Exception as _fe:

        import logging as _l

        _l.getLogger("app.main").debug("重载 uvicorn asyncio_loop_factory 失败: %s", _fe)

    try:

        import uvicorn.loops.auto

        uvicorn.loops.auto.auto_loop_factory = lambda use_subprocess=False: asyncio.ProactorEventLoop

    except Exception as _ae:

        import logging as _l

        _l.getLogger("app.main").debug("重载 uvicorn auto_loop_factory 失败: %s", _ae)



# 数据本地性改道（T-183 / 规矩 D-25）：导入即把第三方库的默认落点与子进程 TMP/TEMP
# 指回软件目录内。必须放在其它 app.* 导入之前，否则某些库会在导入期就把默认落点定死。
from app.core import locality as _locality  # noqa: F401


from fastapi import FastAPI, HTTPException, Request

from fastapi.middleware.cors import CORSMiddleware

from fastapi.staticfiles import StaticFiles

from fastapi.exceptions import RequestValidationError

from fastapi.responses import JSONResponse

import logging

import traceback

import subprocess

import sys

import os

import shutil

import socket

import asyncio

import threading

import concurrent.futures

import time as _time

from datetime import datetime



from app.core.pipeline_config import settings

from app.core import startup_state



# 核心高频路由（同步导入，保证冷启动首包时间控制在毫秒级）

from app.api.health import router as health_router

from app.api.logs import router as logs_router
# 语音输入：本地流式 ASR（sherpa-onnx）。模块本身只 import fastapi/starlette，
# sherpa_onnx 在 asr_engine 内延迟 import，所以不拖慢启动。
from app.api.asr import router as asr_router

from app.api.v1.pipeline import router as pipeline_router

from app.api.novel import router as novel_router

from app.api.ai import router as ai_router

from app.api.chat import router as chat_router
# T-217：三个入口（全局/孵化/创作面板）统一对话线程落库
from app.api.chat_threads import router as chat_threads_router
from app.api.assistant_hub import router as assistant_hub_router


from app.api.settings import router as settings_router

# 首屏高频路由：书架/孵化首页会立刻请求，必须与其他核心路由同步就绪，

# 不能等后台延迟挂载——否则用户打开就是 404/转圈。

from app.api.incubate import router as incubate_router

# T-365：下载器路由（模块级 311ms，含 novel_downloader 全家桶）改为延迟挂载。
#
# 只被「下载管理」这一个功能用到，首屏（书架/编辑器/孵化）一次都不碰；
# 放进 _mount_deferred_routers() 与其它重型路由一起后台挂载，首包不再为它付钱。
# 行为不变：挂载完成前后端点语义一致，只是极早期请求会短暂 404（与其它延迟路由同款）。



# 配置日志

# 配置日志（T-351：文件 + stdout 双落点；写盘前统一脱敏；目录不可写自动降级为仅 stdout）

from app.core.app_logging import setup_logging

setup_logging()

logger = logging.getLogger(__name__)



# ============================================================

# V10.4 后台进程自愈挂载（Celery Worker + Redis 静默跟随自启）

# ============================================================

# Windows 独占：阻止拉起子进程时弹出黑色 CMD 命令行窗口

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0



# 保留子进程的全局引用，以便在 shutdown 时统一安全销毁

_redis_process: subprocess.Popen | None = None

_celery_process: subprocess.Popen | None = None



# M2.5-T5 世界模型事件链路：FileWatcher worker 引用（shutdown 时统一 stop）

_file_watchers: list = []  # list[FileWatcher]





def _is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:

    """检测指定端口是否已被占用（如 Redis 已在运行）"""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:

        s.settimeout(0.05)

        return s.connect_ex((host, port)) == 0





def _find_redis_server() -> str | None:

    """

    搜索本地 Redis Server 可执行文件路径。

    优先级：系统 PATH → backend/bin/ → backend/ → 项目根目录

    """

    # 1. 系统 PATH

    redis_path = shutil.which("redis-server.exe") or shutil.which("redis-server")

    if redis_path:

        return redis_path



    # 2. 项目内常见位置

    from app.core.paths import ROOT_DIR

    candidates = [

        ROOT_DIR / "bin" / "redis-server.exe",

        ROOT_DIR / "redis-server.exe",
        ROOT_DIR.parent / "redis" / "redis-server.exe",

        ROOT_DIR.parent / "redis-server.exe",

        ROOT_DIR.parent / "bin" / "redis-server.exe",

    ]

    for c in candidates:

        if c.exists():

            return str(c)



    return None





async def _start_background_services_silently():

    """

    V10.4 进程自愈：在后台完全静默、无窗口地自动拉起 Redis 和 Celery Worker。

    - Redis：仅在 6379 端口未占用且本地存在 redis-server 时拉起

    - Celery：始终尝试拉起（依赖 Redis 作为 Broker）

    """

    global _redis_process, _celery_process

    from app.core.paths import ROOT_DIR



    python_exe = sys.executable



    # 1. 静默拉起 Redis（仅当端口未占用且可执行文件存在）

    if not _is_port_in_use(6379):

        redis_server_path = _find_redis_server()

        if redis_server_path:

            try:

                # V13.0 安全加固：强制密码认证 + 仅本地绑定，阻断局域网未授权访问

                _redis_process = subprocess.Popen(

                    [redis_server_path,

                     "--requirepass", settings.REDIS_PASSWORD,

                     "--bind", "127.0.0.1",

                     "--protected-mode", "yes"],

                    creationflags=CREATE_NO_WINDOW,

                    stdout=subprocess.DEVNULL,

                    stderr=subprocess.DEVNULL,

                )

                logger.info(f"✅ Redis 消息代理已静默自启 (pid={_redis_process.pid}, path={redis_server_path})")

                # 等待 Redis 就绪（最多 3 秒）

                import asyncio

                for _ in range(6):

                    await asyncio.sleep(0.5)

                    if _is_port_in_use(6379):

                        break

            except Exception as e:

                logger.warning(f"⚠️ 静默启动 Redis 失败: {e}（Celery 可能无法连接 Broker）")

        else:

            logger.warning("⚠️ 未找到本地 redis-server，请确保 Redis 已在系统服务中运行（端口 6379）")

    else:

        logger.info("✅ Redis 已在运行（端口 6379 已占用），跳过拉起")



    # 2. 静默拉起 Celery Worker（仅非打包开发态且 Redis 可用时启动；
    #    冻结 exe 中 sys.executable 指向后端 exe 本身，绝不能拉起 -m celery 否则会递归自启动）

    if _is_port_in_use(6379) and not getattr(sys, "frozen", False) and os.getenv("LIZUI_PACKAGED") != "1":

        try:

            celery_cmd = [

                python_exe, "-m", "celery",

                "-A", "app.core.celery_app", "worker",

                "--loglevel=info",

                "--concurrency=4",

                "--pool=solo",  # Windows 兼容：使用 solo 池避免 prefork 问题

            ]

            _celery_process = subprocess.Popen(

                celery_cmd,

                cwd=str(ROOT_DIR),

                creationflags=CREATE_NO_WINDOW,

                stdout=subprocess.DEVNULL,

                stderr=subprocess.DEVNULL,

            )

            logger.info(f"✅ Celery 异步任务植物神经系统已静默跟随启动 (pid={_celery_process.pid})")

        except Exception as e:

            logger.error(f"⚠️ 静默启动 Celery Worker 失败: {e}")

    else:

        logger.info("ℹ️ Redis 端口 6379 未就绪，跳过拉起 Celery Worker（按需轻量模式，大幅加快启动速度）")





async def _stop_background_services():

    """

    V10.4 进程清理：在应用关闭时安全销毁后台跟随的 Celery 和 Redis 子进程，

    杜绝残留任何后台死进程。

    """

    global _redis_process, _celery_process



    # 1. 先终止 Celery Worker（它依赖 Redis，需先于 Redis 关闭）

    if _celery_process is not None:

        try:

            _celery_process.terminate()

            _celery_process.wait(timeout=10)

            logger.info("✅ Celery Worker 进程已安全销毁")

        except subprocess.TimeoutExpired:

            _celery_process.kill()

            logger.warning("⚠️ Celery Worker 超时未退出，已强制终止")

        except Exception as e:

            logger.error(f"⚠️ Celery Worker 销毁失败: {e}")

        finally:

            _celery_process = None



    # 2. 终止 Redis（仅当我们启动的实例）

    if _redis_process is not None:

        try:

            _redis_process.terminate()

            _redis_process.wait(timeout=5)

            logger.info("✅ Redis 进程已安全销毁")

        except subprocess.TimeoutExpired:

            _redis_process.kill()

            logger.warning("⚠️ Redis 超时未退出，已强制终止")

        except Exception as e:

            logger.error(f"⚠️ Redis 销毁失败: {e}")

        finally:

            _redis_process = None





# ============================================================

# M2.5-T5 世界模型事件链路生产接线

# EventBus singleton + FileWatcher worker + change_processor pipeline

# ============================================================





def _discover_novels_with_vaults() -> list[str]:

    """扫描 VAULTS_DIR，发现有 world_model.db 的 novel_id 列表。



    每个 vaults/{novel_id}/world_model.db 代表一个已初始化的 per-novel 世界模型。

    仅对这些 novel 启动 FileWatcher（无 db 的 novel 无文件可监听）。

    """

    from app.core.paths import VAULTS_DIR



    if not VAULTS_DIR.exists():

        return []



    novel_ids: list[str] = []

    for d in VAULTS_DIR.iterdir():

        if d.is_dir() and (d / "world_model.db").exists():

            novel_ids.append(d.name)

    return novel_ids





def _on_world_change_event(event) -> None:

    """WorldChangeEvent 订阅者：FileWatcher → change_processor 桥接。



    硬约束 9：handler 异常不中断 EventBus 分发（EventBus 已 try-catch）。

    change_processor.process_event 异常会记录日志并抛出，EventBus 捕获后继续。

    """

    try:

        from app.world_model.change_processor import process_event

        from app.world_model.watcher import get_event_bus



        event_bus = get_event_bus()

        process_event(event, event_bus=event_bus)

    except Exception as e:

        logger.error(

            f"[M2.5-T5] change_processor 处理 WorldChangeEvent 失败: {e}",

            exc_info=True,

        )





async def _start_world_model_event_pipeline():

    """M2.5-T5 生产接线：启动世界模型事件链路。



    链路：

    FileWatcher → WorldChangeEvent → change_processor → EntityVersionCreatedEvent

                                                                  ↓

                                              ContextHashFreezer.invalidate (T4 subscriber)



    步骤：

    1. 获取 EventBus singleton

    2. ContextHashFreezer 订阅 EntityVersionCreatedEvent（T4 已实现 subscribe_to_event_bus）

    3. change_processor 订阅 WorldChangeEvent（_on_world_change_event 桥接）

    4. 为每个有 vault 的 novel 启动 FileWatcher worker



    幂等：重复调用不会重复订阅或启动多个 worker。

    """

    global _file_watchers



    try:

        from app.world_model.watcher import (

            EventBus,

            FileWatcher,

            WorldChangeEvent,

            get_event_bus,

        )

        from app.core.context_hash_freezer import get_context_hash_freezer

        from app.core.paths import get_vault_dir



        # 1. EventBus singleton

        event_bus = get_event_bus()

        logger.info("✅ [M2.5-T5] EventBus singleton 已初始化")



        # 2. ContextHashFreezer 订阅 EntityVersionCreatedEvent（T4 自动失效 Layer 2 缓存）

        freezer = get_context_hash_freezer()

        freezer.subscribe_to_event_bus(event_bus)



        # 2.5 WorldSnapshotInvalidator 订阅 EventCreatedEvent（M2.8 Phase 4 自动失效快照）

        from app.core.ai_context.world_snapshot_invalidator import get_world_snapshot_invalidator

        invalidator = get_world_snapshot_invalidator()

        invalidator.subscribe(event_bus)

        logger.info("✅ [M2.8] WorldSnapshotInvalidator 已订阅 EventCreatedEvent")



        # 3. change_processor 订阅 WorldChangeEvent（FileWatcher → change_processor 桥接）

        event_bus.subscribe(WorldChangeEvent, _on_world_change_event)

        logger.info("✅ [M2.5-T5] change_processor 已订阅 WorldChangeEvent")



        # 4. 为每个有 vault 的 novel 启动 FileWatcher worker

        novel_ids = _discover_novels_with_vaults()

        if not novel_ids:

            logger.info("[M2.5-T5] 暂无已初始化的 novel vault，跳过 FileWatcher 启动")

            return



        for novel_id in novel_ids:

            try:

                vault_path = get_vault_dir(novel_id)

                watcher = FileWatcher(

                    novel_id=novel_id,

                    vault_path=vault_path,

                    event_bus=event_bus,

                    interval=2.0,  # 2 秒轮询（防抖窗口）

                )

                watcher.start()

                _file_watchers.append(watcher)

                logger.info(

                    f"✅ [M2.5-T5] FileWatcher 已启动 novel={novel_id} vault={vault_path}"

                )

            except Exception as e:

                logger.warning(

                    f"⚠️ [M2.5-T5] FileWatcher 启动失败 novel={novel_id}: {e}"

                )



        logger.info(

            f"✅ [M2.5-T5] 世界模型事件链路已就绪 "

            f"({len(_file_watchers)} 个 FileWatcher worker)"

        )

    except Exception as e:

        logger.error(f"⚠️ [M2.5-T5] 世界模型事件链路启动失败: {e}", exc_info=True)





async def _stop_world_model_event_pipeline():

    """M2.5-T5 生产接线清理：停止所有 FileWatcher worker。



    EventBus singleton 不需要显式销毁（进程退出时自然回收）。

    FileWatcher 后台线程为 daemon，stop() 等待最多 2 秒退出。

    """

    global _file_watchers



    for watcher in _file_watchers:

        try:

            watcher.stop()

        except Exception as e:

            logger.warning(f"⚠️ [M2.5-T5] FileWatcher 停止失败: {e}")



    if _file_watchers:

        logger.info(f"✅ [M2.5-T5] 已停止 {len(_file_watchers)} 个 FileWatcher worker")

    _file_watchers = []





# 创建 FastAPI 应用

app = FastAPI(

    title=settings.APP_NAME,

    version=settings.APP_VERSION,

    description="""

# 全量梗库系统 - 并行处理流水线



支持海量小说文档的并行解析与多粒度梗识别。



## 核心功能



- **并行处理流水线**: 异步批处理，支持海量上传

- **智能文本切块**: 语义感知分块，按自然段/场景切割

- **双轨梗识别**: 规则轨(快速) + 语义轨(深度)

- **长线伏笔追踪**: 跨章节线索关联与回收

- **创作辅助**: 张力评估、智能推荐、反套路控制



## 技术栈



- FastAPI + Celery + Redis

- 本地 LLM (Ollama) / OpenAI

- Neo4j 图数据库 (可选)

- ChromaDB 向量检索

    """,

    docs_url=None if os.environ.get("LIZUI_PACKAGED") == "1" else "/docs",

    redoc_url=None if os.environ.get("LIZUI_PACKAGED") == "1" else "/redoc",

    openapi_url=None if os.environ.get("LIZUI_PACKAGED") == "1" else "/openapi.json",

)



@app.get("/dsh-whale/{asset_path:path}")
async def proxy_dsh_whale_asset(asset_path: str):
    """生产构建下把挂件资源转发到 sidecar，避免 /dsh-whale/image.png 404。"""
    import httpx
    from fastapi import Response

    whale_port = int(os.environ.get("DSH_WHALE_PORT", "18472"))
    target = f"http://127.0.0.1:{whale_port}/dsh-whale/{asset_path}"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(target)
        return Response(
            content=resp.content,
            status_code=resp.status_code,
            media_type=resp.headers.get("content-type", "application/octet-stream"),
            headers={"Cache-Control": "public, max-age=86400"},
        )
    except Exception:
        return Response(status_code=404)


import ipaddress
from typing import Optional
from urllib.parse import urlsplit

# CORS 配置 — 放开回环地址与局域网私有网段/Cloudflare 隧道域名。
#
# 端口来自 LZH_CORS_ORIGIN_PORTS（逗号分隔，默认 "5200,3080"）：
#   5200 = Web 前端开发端口；3080 = 内核 Web UI 端口（内核端口可变，所以做成可配）。
# 追加 origin 走 LZH_CORS_ORIGINS（逗号分隔）。

LOOPBACK_HOSTS = ("localhost", "127.0.0.1")

CORS_DEFAULT_ORIGIN_PORTS = "5200,3080"


def _is_allowed_cors_host(hostname: str) -> bool:
    if not hostname:
        return False
    if hostname in LOOPBACK_HOSTS or hostname.endswith(".trycloudflare.com"):
        return True
    try:
        ip = ipaddress.ip_address(hostname)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def _cors_normalize_origin(raw: str) -> Optional[str]:
    """把一条 origin 字符串规范化；非白名单 host 返回 None。

    :param raw: 候选 origin，例如 "http://127.0.0.1:3080" 或 "http://192.168.1.10:5200"。
    :return: 去掉末尾斜杠的 origin，或 None（表示丢弃）。
    """
    candidate = (raw or "").strip().rstrip("/")
    if not candidate or "*" in candidate:
        return None
    parts = urlsplit(candidate)
    if parts.scheme not in ("http", "https"):
        return None
    if not _is_allowed_cors_host(parts.hostname or ""):
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _cors_allow_origins() -> list[str]:
    """拼出 CORS 白名单：回环主机 x 配置端口 + 显式追加的合法 origin。

    :return: 去重后的 origin 列表（顺序稳定，便于测试与排错）。
    """
    raw_ports = os.getenv("LZH_CORS_ORIGIN_PORTS", CORS_DEFAULT_ORIGIN_PORTS)
    ports: list[str] = []
    for piece in raw_ports.split(","):
        port = piece.strip()
        if port.isdigit() and port not in ports:
            ports.append(port)

    origins: list[str] = []
    for port in ports:
        for host in LOOPBACK_HOSTS:
            origins.append(f"http://{host}:{port}")

    for piece in os.getenv("LZH_CORS_ORIGINS", "").split(","):
        origin = _cors_normalize_origin(piece)
        if origin is None:
            if piece.strip():
                logger.warning("[CORS] 丢弃非法 origin（只允许回环、私有网段与 Cloudflare 隧道）: %s", piece.strip())
            continue
        origins.append(origin)

    unique: list[str] = []
    for origin in origins:
        if origin not in unique:
            unique.append(origin)
    return unique


# GZip 压缩 — 远程访问提速（局域网 / cloudflare 隧道 / 手机 5G）。
# JSON 列表/章节等文本负载压缩 5-10 倍；Starlette 1.3 的 GZipMiddleware 默认排除
# text/event-stream（SSE 屏幕流不受影响），已带 Content-Encoding 的响应也不会二次压缩。
from fastapi.middleware.gzip import GZipMiddleware

app.add_middleware(GZipMiddleware, minimum_size=1024)



# 鉴权中间件 — 默认关闭，局域网暴露时建议开启

from app.middleware.auth import AuthMiddleware



app.add_middleware(

    AuthMiddleware,

    skip_paths=settings.AUTH_SKIP_PATHS,

)



# ============ API 限流中间件（防滥用/Token 消耗控制） ============

import time as _time_mod



_RATE_LIMIT_WINDOW = 60       # 滑动窗口 60 秒

_RATE_LIMIT_MAX_REQ = 300     # 每窗口最多 300 次请求

_RATE_LIMIT_EXEMPT = {"/health", "/api/health"}  # 豁免路径

_rate_limit_store: dict = {}   # {client_ip: [timestamp, ...]}



@app.middleware("http")

async def rate_limit_middleware(request: Request, call_next):

    """轻量级滑动窗口限流：300 次/分钟/客户端 IP。

    仅保护 API 路径，静态资源和健康检查豁免。

    """

    path = request.url.path

    # 豁免：健康检查、静态文件、docs

    if any(path.startswith(p) for p in _RATE_LIMIT_EXEMPT) or path in ("/docs", "/redoc", "/openapi.json"):

        return await call_next(request)



    client_ip = request.client.host if request.client else "unknown"

    # 本地单机开发/端到端自动化测试环回地址豁免限流

    if client_ip in ("127.0.0.1", "localhost", "::1", "testclient"):

        return await call_next(request)



    now = _time_mod.time()



    # 清理过期记录 + 计数

    timestamps = _rate_limit_store.get(client_ip, [])

    timestamps[:] = [t for t in timestamps if now - t < _RATE_LIMIT_WINDOW]

    if len(timestamps) >= _RATE_LIMIT_MAX_REQ:

        logger.warning(f"[限流] {client_ip} 在 {_RATE_LIMIT_WINDOW}s 内请求 {len(timestamps)} 次，已拒绝")

        return JSONResponse(

            status_code=429,

            content={"success": False, "msg": "请求过于频繁，请稍后重试"},

        )

    timestamps.append(now)

    _rate_limit_store[client_ip] = timestamps



    return await call_next(request)



# 启动窗口内的「未挂载 404」→ 503 warming_up：延迟路由还在后台线程挂载时，

# 用户点进对应页面不应看到「功能不存在」。前端拦截器认这个 503 自动重试。

@app.middleware("http")

async def startup_warming_guard(request: Request, call_next):

    response = await call_next(request)

    if (

        response.status_code == 404

        and request.url.path.startswith("/api/")

        and not startup_state.routes_ready()

    ):

        _snap = startup_state.snapshot()
        _is_degraded = _snap.get("phase") == "degraded" or float(_snap.get("elapsed_seconds") or 0) > 120.0
        if _is_degraded:
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "route_mount_degraded",
                    "message": "部分功能模块启动异常，请前往「系统健康诊断」查看详情",
                    "retry_after": 0,
                },
            )

        return JSONResponse(

            status_code=503,

            content={

                "detail": "warming_up",

                "message": "服务正在启动，功能路由加载中，请稍候",

                "retry_after": 1,

            },

            headers={"Retry-After": "1"},

        )

    return response


# 三车道流量隔离与本地观测中间件（Control / Data / Best-effort / Stream）
from app.core.traffic_lanes import TrafficLaneMiddleware, obs_store as _traffic_obs_store
app.add_middleware(TrafficLaneMiddleware)


@app.get("/api/health/metrics", tags=["系统观测"])
async def get_traffic_observability_metrics():
    """返回最近请求的四车道分布、5xx 错误样本与 Top10 慢接口，用于本地诊断与巡检。"""
    return {"code": 0, "data": _traffic_obs_store.snapshot()}


# CORSMiddleware 必须最后注册（位于 Starlette 中间件栈最外层），
# 确保 503 warming_up / 401 / 429 等提前返回的响应同样携带 CORS 头；
# 同时移除宽泛的 *.trycloudflare.com 通配，杜绝跨站调用本地接口风险。
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allow_origins(),
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# 挂载静态文件

import os

from app.core.paths import DATA_DIR as _DATA_DIR

os.makedirs(_DATA_DIR / "uploads", exist_ok=True)

os.makedirs(_DATA_DIR / "chromadb", exist_ok=True)

os.makedirs("data/models", exist_ok=True)



# ============ 上传文件静态服务（小说封面 / 封面创作生成图） ============

# 目录：backend/data/uploads（与 novel.py 的 UPLOAD_DIR 保持一致）

_uploads_dir = _DATA_DIR / "uploads"

_uploads_dir.mkdir(parents=True, exist_ok=True)

app.mount("/api/uploads", StaticFiles(directory=str(_uploads_dir)), name="uploads")
app.mount("/uploads", StaticFiles(directory=str(_uploads_dir)), name="uploads_direct")


# ============ 前端生产静态托管 + SSE 不缓冲（T-445 远程访问优化） ============
# 位置有意放在全部 add_middleware 之后：静态托管要包在最外层，「接口优先」才成立
# （/api、/ws、/docs 一律原样透传给既有路由）；也不再需要经过鉴权/限流/压缩。
# 未构建前端（ui-frontend/dist 不存在）或 LZH_WEB_STATIC=off 时，这里什么都不做，
# 开发模式照旧走 Vite http://127.0.0.1:5200。
try:

    from app.core.remote_web import install_remote_web

    # LZH_REMOTE_WEB=0 可整体关掉本次装配（排障/隔离用）
    _remote_web_summary = install_remote_web(app) if os.getenv("LZH_REMOTE_WEB", "1") != "0" else {"skipped": True}

    logger.info("[RemoteWeb] 装配结果: %s", _remote_web_summary)

except Exception as _remote_web_err:

    logger.warning("[RemoteWeb] 静态托管装配失败（继续按开发模式运行）: %s", _remote_web_err)




# ============ 全局异常安全网 ============



# ============ HTTPException 拦截器 ============

@app.exception_handler(HTTPException)

async def http_exception_handler(request: Request, exc: HTTPException):

    """

    HTTPException 拦截器 — 保留真实 HTTP 状态码

    前端 Axios 拦截器可通过 response.status 正确区分 401/403/404 等错误类型

    安全修复：不再向客户端泄露 error_type 等内部信息

    中文化：detail 经 to_chinese_error 统一翻译，保证用户看到清晰直白的中文报错

    """

    from app.core.zh_error_translator import to_chinese_error



    zh_detail = to_chinese_error(exc.detail)

    logger.warning(f"[HTTP异常] [{request.method} {request.url.path}]: {exc.status_code} - {exc.detail}")

    # T-465：把 exc.headers 原样转交。

    # 这里重建响应体却漏了 exc.headers，于是 raise HTTPException(..., headers={...})

    # 的标记在浏览器里根本看不到 —— T-451 的 X-Cover-Failure-Kind 就是这么丢的，

    # T-463 只能用 APIRoute 子类绕开。根因修在这一行，路由层不必再自建响应。

    return JSONResponse(

        status_code=exc.status_code,

        headers=dict(getattr(exc, "headers", None) or {}) or None,

        content={

            "success": False,

            "msg": zh_detail,

            "message": zh_detail,

            "detail": zh_detail,

            "data": [],

            "status_code": exc.status_code,

        },

    )



# ============ Pydantic 验证错误拦截器 ============

@app.exception_handler(RequestValidationError)

async def validation_exception_handler(request: Request, exc: RequestValidationError):

    """

    Pydantic 验证错误拦截器 — 返回 422 Unprocessable Entity

    安全修复：不向客户端暴露完整验证错误详情，仅给出字段名 + 中文原因

    """

    logger.warning(f"[验证错误] [{request.method} {request.url.path}]: {exc.errors()}")



    def _zh_reason(msg: str) -> str:

        """把 pydantic 英文校验消息转成中文短语（穷举常见校验类型）。"""

        if not msg:

            return "格式不正确"

        if "field required" in msg or "missing" in msg:

            return "缺少该字段"

        if "extra fields" in msg or "extra" in msg:

            return "包含不允许的字段"

        if "invalid" in msg:

            return "格式无效"

        if "not a valid" in msg:

            return "格式无效"

        if "string too long" in msg or "too long" in msg:

            return "长度超出限制"

        if "string too short" in msg or "too short" in msg:

            return "长度不足"

        if "not a valid integer" in msg:

            return "必须是整数"

        if "not a valid number" in msg or "value is not a valid float" in msg:

            return "必须是数字"

        if "not a valid email" in msg:

            return "邮箱格式无效"

        if "not a valid url" in msg:

            return "链接格式无效"

        if "not a valid enum" in msg or "not one of" in msg or "unexpected value" in msg:

            return "取值不在允许范围内"

        if "not greater than" in msg:

            return "数值过小"

        if "not less than" in msg:

            return "数值过大"

        if "not greater than or equal" in msg:

            return "数值小于允许的最小值"

        if "not less than or equal" in msg:

            return "数值大于允许的最大值"

        if "must be at least" in msg:

            return "长度/数值不足"

        if "must be at most" in msg:

            return "长度/数值超出限制"

        return "格式不正确"



    try:

        first = exc.errors()[0]

        loc = first.get("loc", ())

        field = ".".join(str(x) for x in loc if x not in ("body", "query", "path", "header"))

        field_cn = field if field else "请求体"

        reason = _zh_reason(str(first.get("msg", "")))

        zh_msg = f"参数校验失败：{field_cn} {reason}"

    except Exception:

        zh_msg = "参数校验失败：请求数据格式不符合要求"



    return JSONResponse(

        status_code=422,

        content={

            "success": False,

            "msg": zh_msg,

            "data": [],

        },

    )



# ============ 全局异常安全网 ============

@app.exception_handler(Exception)

async def global_exception_handler(request: Request, exc: Exception):

    """

    全局未处理异常拦截器 — 返回 500 Internal Server Error

    将完整堆栈写入 crash_report.log（根目录持久化）

    安全修复：不向客户端泄露异常类型和堆栈信息

    """

    logger.error(f"[安全网] 未处理异常 [{request.method} {request.url.path}]: {type(exc).__name__}: {exc}")



    # 写入崩溃日志到根目录 crash_report.log

    try:

        from app.core.paths import CRASH_LOG_PATH

        crash_entry = (

            f"\n{'='*80}\n"

            f"[{datetime.now().isoformat()}] {request.method} {request.url.path}\n"

            f"Exception: {type(exc).__name__}: {exc}\n"

            f"Traceback:\n{traceback.format_exc()}\n"

        )

        with open(CRASH_LOG_PATH, 'a', encoding='utf-8') as f:

            f.write(crash_entry)

    except Exception:

        pass  # 崩溃日志写入失败不应影响正常响应



    return JSONResponse(

        status_code=500,

        content={

            "success": False,

            "msg": "服务器内部错误，请检查日志。",

            "data": [],

        },

    )



# 注册路由（v1 前缀 - 给 rankingApi 等使用）

# 核心高频路由（同步挂载，保证冷启动立即响应主页与基础创作）

app.include_router(health_router)

# T-351：日志入口（设置页「打开日志目录」）随首屏就绪，跟着延迟挂载会先 404
app.include_router(logs_router, prefix="/api")

# 语音输入：/api/asr/status + /api/asr/stream（WebSocket 流式识别）
app.include_router(asr_router, prefix="/api")

app.include_router(pipeline_router, prefix="/api/v1", include_in_schema=False)

app.include_router(novel_router, prefix="/api")

app.include_router(ai_router, prefix="/api")

app.include_router(chat_router, prefix="/api")
app.include_router(chat_threads_router, prefix="/api")

# T-181：历史对话（自带会话库 + 内核会话只读导入）与助手模式
app.include_router(assistant_hub_router, prefix="/api")


app.include_router(settings_router)

app.include_router(incubate_router, prefix="/api")

# downloader_router 已改为延迟挂载（T-365），见 _mount_deferred_routers()





# 延迟挂载的路由模块清单：后台线程先把模块 import 完，主循环只做 include_router。

# 新增延迟路由时把模块名补进这里；漏补只会让那一个 import 落回主循环，不会出错。

_DEFERRED_ROUTER_MODULES = (

    "app.api.creative",

    "app.api.ranking",

    "app.api.billing",

    "app.api.book",

    "app.api.tasks",

    "app.api.discovery",

    "app.api.guard",

    "app.api.presets",

    "app.api.search",

    "app.api.agent",

    "app.api.v1.memory_engine",

    "app.api.v1.meme_export",

    "app.api.v1.ranking_search",

    "app.api.v1.ranking_fanqie_search",

    "app.api.v1.inspiration",

    "app.api.v1.fusion",

    "app.api.enhancement",

    "app.api.drama",

    "app.api.thesis",

    "app.world_model.api",

    "app.api.meme",

    "app.api.meme3",

    "app.api.melt",

    "app.api.policy",

    "app.api.narrative",

    "app.api.ollama",

    "app.api.cover",

    "app.api.group_chat",

    "app.api.v13_features",


    "app.api.domain_api",

    "app.api.canonical",

    "app.api.creation",

    "app.api.market",

    "app.api.sync",

    "app.api.skill_api",

    "app.api.prompt_ops",

    "app.api.learning_sources",

    "app.api.learning_methods",

    "app.api.m2_17",

    "app.services.m2_18.api.routes",

    "app.m2_19.api.routes",

    "app.world_model.m2_15.simulation_api",

    "app.world_model.m2_10.causality_api",

    "app.world_model.m2_11.narrative_api",

    "app.world_model.m2_16.intervention_api",

    "app.m2_20.api.routes",

    "app.api.obsidian",

    "app.api.v1.downloader",

    "app.api.context_budget",

    "app.api.beauty_fonts",

    "app.api.web_browser",

    "app.api.mcp",

    "app.api.plugins",

    "app.api.terminal",

    "app.api.mobile_sync",

    "app.reader_v2.api.router",

    "app.reader_v2.api.websocket",

)



def _preimport_deferred_router_modules() -> None:

    """在后台线程预导入延迟路由模块（同步、可阻塞，不占主循环）。"""

    import importlib

    started = _time.perf_counter()

    failures = []

    for module_name in _DEFERRED_ROUTER_MODULES:

        m_start = _time.perf_counter()

        try:

            importlib.import_module(module_name)

            m_cost = _time.perf_counter() - m_start
            if m_cost > 0.1:
                logger.info(f"[Startup] 延迟路由导入 {module_name} 耗时 {m_cost:.2f}s")

        except Exception as exc:  # 单个模块坏了不拖累其它功能

            failures.append(f"{module_name}: {exc}")

    cost = _time.perf_counter() - started

    startup_state.mark_stage("deferred_router_imports", cost)

    if failures:

        logger.warning(f"[Startup] 延迟路由预导入有 {len(failures)} 个失败（其余照常挂载）: {failures}")

    logger.info(f"[Startup] 延迟路由预导入完成：{len(_DEFERRED_ROUTER_MODULES)} 个模块，用时 {cost:.2f}s（后台线程）")



def _creation_pipeline_enabled() -> bool:
    """创作流水线开关：默认关闭（不注册 99 条路由、不跑 1129 行启动建表迁移）。

    历史上它是给开发者用的调试控制台（手填 draft_id、暴露 CAS/fencing_token），前端 2026-09-30 已整体移除；
    代码留着，需要重启这条流水线时设环境变量 CREATION_PIPELINE=1。
    """
    return os.environ.get("CREATION_PIPELINE", "").strip().lower() in {"1", "true", "yes", "on"}


async def _apply_creation_pipeline_migration() -> None:

    """Creation Pipeline 幂等迁移（aiosqlite，主循环执行不阻塞）。"""

    from app.core.migration_creation_pipeline import migrate_creation_pipeline

    from app.core.config import settings as _settings_mp

    import aiosqlite as _aiosqlite_mp

    async with _aiosqlite_mp.connect(str(_settings_mp.data_path / "app.db"), timeout=30.0) as _mp_db:

        await _mp_db.execute("PRAGMA busy_timeout=30000;")

        try:

            await _mp_db.execute("PRAGMA journal_mode=WAL;")

        except Exception as _wal_err:

            logger.warning(f"CreationPipeline migration WAL mode delayed: {_wal_err}")

        await migrate_creation_pipeline(_mp_db)

        await _mp_db.commit()



async def _add_llm_learn_skills_generated_column() -> None:

    """P2-C：为 llm_learn_tasks 补 skills_generated 列（幂等）。"""

    import aiosqlite as _aiosqlite_p2c

    from app.core.config import settings as _settings_p2c

    async with _aiosqlite_p2c.connect(str(_settings_p2c.data_path / "app.db")) as db:

        await db.execute("ALTER TABLE llm_learn_tasks ADD COLUMN skills_generated TEXT")

        await db.commit()



# 幂等 guard：测试里每个 `with TestClient(app)` 都会重跑 lifespan，而 include_router
# 每跑一次就往 app.routes 追加一份；不设防会让路由表成倍膨胀。
_deferred_routers_mounted = False


async def _mount_deferred_routers() -> None:
    global _deferred_routers_mounted
    if _deferred_routers_mounted:
        return

    from app.api.creative import router as creative_router
    app.include_router(creative_router, prefix="/api")
    await asyncio.sleep(0)

    """后台异步流式挂载重型辅助路由，将应用冷启动首包时间压缩至极限"""

    from app.api.ranking import router as ranking_router

    from app.api.billing import router as billing_router

    from app.api.book import router as book_router

    from app.api.tasks import router as tasks_router

    from app.api.discovery import router as discovery_router

    from app.api.guard import router as guard_router

    from app.api.presets import router as presets_router

    from app.api.search import router as search_router

    from app.api.agent import agent_router



    # 榜单服务标准主路由（规则 A：统一收敛于 /api/ranking/*；保留 /api/v1/ranking 作为 clientV1 向后兼容通道）
    # 路由顺序红线：ranking_router 含通配 /ranking/{platform}，具体子路径（search / search-author /
    # fanqie 搜索）必须先于它挂载，否则会被通配吞掉并报「不支持的平台: search-author」。
    from app.api.v1.ranking_search import router as _early_ranking_search_router
    from app.api.v1.ranking_fanqie_search import router as _early_ranking_fanqie_search_router
    app.include_router(_early_ranking_search_router, prefix="/api/v1", include_in_schema=False)
    app.include_router(_early_ranking_fanqie_search_router, prefix="/api/v1", include_in_schema=False)
    app.include_router(ranking_router, prefix="/api")
    app.include_router(ranking_router, prefix="/api/v1", include_in_schema=False)

    # 本地 Token 计量与用量指标路由（供内部云模型调用计量与健康诊断，无外部在线计费）
    app.include_router(billing_router, prefix="/api")

    app.include_router(book_router, prefix="/api")

    app.include_router(tasks_router, prefix="/api")

    app.include_router(discovery_router, prefix="/api")

    app.include_router(guard_router, prefix="/api")

    app.include_router(presets_router, prefix="/api")

    app.include_router(search_router, prefix="/api")

    app.include_router(agent_router, prefix="/api")
    await asyncio.sleep(0)

    from app.api.v1.memory_engine import router as memory_router

    from app.api.v1.meme_export import router as meme_export_router

    from app.api.v1.ranking_search import router as ranking_search_router

    from app.api.v1.ranking_fanqie_search import router as ranking_fanqie_search_router

    from app.api.v1.inspiration import router as inspiration_router

    from app.api.v1.fusion import router as fusion_router

    from app.api.enhancement import router as enhancement_strategy_router

    from app.api.drama import router as drama_router

    from app.api.thesis import router as thesis_router

    from app.world_model.api import router as world_model_router

    from app.api.book import exports_download_router

    from app.api.meme import router as meme_router

    from app.api.meme3 import router as meme3_router

    from app.api.melt import router as melt_router

    from app.api.policy import router as policy_router

    from app.api.narrative import router as narrative_router

    from app.api.ollama import router as ollama_router

    from app.api.cover import router as cover_router
    try:
        from app.api.sd_engine import router as sd_engine_router
    except Exception as _sd_err:
        sd_engine_router = None
        logger.warning(f"⚠️ sd_engine 路由跳过（不影响主业务与其余路由挂载）: {_sd_err}")

    from app.api.group_chat import router as group_chat_router

    from app.api.v13_features import router as v13_features_router


    from app.api.domain_api import router as domain_router

    from app.api.canonical import router as canonical_router

    # 创作流水线（/api/creation/*，99 条路由）默认**不注册**：前端零引用、30 张表历史上全为 0 行、
    # 启动迁移纯属白干活。代码保留，需要时设 CREATION_PIPELINE=1 重新启用（届时要做的是作者能用的界面，
    # 不是当年那个手填 draft_id/fencing_token 的调试控制台）。
    if _creation_pipeline_enabled():
        from app.api.creation import router as creation_pipeline_router

    from app.api.market import market_router

    from app.api.sync import router as sync_router

    from app.api.skill_api import router as skill_api_router

    from app.api.prompt_ops import router as prompt_ops_router

    from app.api.learning_sources import router as learning_sources_router

    from app.api.learning_methods import router as learning_methods_router

    try:
        from app.api.m2_17 import enhancement_router, summary_router
    except Exception as _m217_err:
        enhancement_router = None
        summary_router = None
        logger.warning(f"⚠️ m2_17 路由跳过（不影响主业务与数据库初始化）: {_m217_err}")

    try:
        from app.services.m2_18.api.routes import router as m2_18_router
    except Exception as _m218_err:
        m2_18_router = None
        logger.warning(f"⚠️ m2_18 路由跳过（不影响主业务与数据库初始化）: {_m218_err}")

    def _safe_import_router(mod_path: str, attr: str = "router", label: str = ""):
        try:
            import importlib
            mod = importlib.import_module(mod_path)
            return getattr(mod, attr, None)
        except Exception as _mod_err:
            logger.warning(f"⚠️ {label or mod_path} 路由跳过（不影响主业务与数据库初始化）: {_mod_err}")
            return None

    m2_19_router = _safe_import_router("app.m2_19.api.routes", "router", "m2_19")
    m2_15_router = _safe_import_router("app.world_model.m2_15.simulation_api", "router", "m2_15")
    m2_10_router = _safe_import_router("app.world_model.m2_10.causality_api", "router", "m2_10")
    m2_11_router = _safe_import_router("app.world_model.m2_11.narrative_api", "router", "m2_11")
    m2_16_router = _safe_import_router("app.world_model.m2_16.intervention_api", "router", "m2_16")
    m2_20_router = _safe_import_router("app.m2_20.api.routes", "router", "m2_20")

    from app.api.obsidian import router as obsidian_router

    from app.api.context_budget import router as context_budget_router

    from app.api.beauty_fonts import router as beauty_fonts_router

    from app.api.web_browser import router as web_browser_router

    from app.api.mcp import mcp_router

    from app.api.plugins import plugins_router

    from app.api.terminal import terminal_router

    from app.api.mobile_sync import router as mobile_sync_router

    from app.reader_v2.api.router import reader_router

    from app.reader_v2.api.websocket import analysis_ws as reader_analysis_ws

    from app.reader_v2.api.websocket import chat_ws as reader_chat_ws



    app.include_router(memory_router, prefix="/api/v1", include_in_schema=False)

    app.include_router(meme_export_router, prefix="/api/v1", include_in_schema=False)

    app.include_router(inspiration_router, prefix="/api/v1", include_in_schema=False)

    app.include_router(fusion_router, prefix="/api/v1", include_in_schema=False)

    app.include_router(enhancement_strategy_router, prefix="/api")

    app.include_router(drama_router, prefix="/api")

    app.include_router(thesis_router, prefix="/api")

    app.include_router(world_model_router, prefix="/api")

    app.include_router(exports_download_router, prefix="/api")

    app.include_router(meme_router, prefix="/api")

    app.include_router(meme3_router, prefix="/api")

    app.include_router(melt_router, prefix="/api")

    app.include_router(policy_router, prefix="/api")

    app.include_router(narrative_router, prefix="/api")

    app.include_router(ollama_router, prefix="/api")

    app.include_router(cover_router, prefix="/api")
    if sd_engine_router is not None:
        app.include_router(sd_engine_router, prefix="/api")

    app.include_router(group_chat_router, prefix="/api")

    from app.api.platform_auth import router as platform_auth_router

    app.include_router(platform_auth_router, prefix="/api")

    app.include_router(v13_features_router)

    app.include_router(market_router)

    app.include_router(sync_router, prefix="/api")

    app.include_router(skill_api_router)

    app.include_router(prompt_ops_router)

    app.include_router(learning_sources_router)

    app.include_router(learning_methods_router)

    app.include_router(context_budget_router)

    app.include_router(beauty_fonts_router, prefix="/api")

    app.include_router(web_browser_router, prefix="/api")

    app.include_router(mcp_router, prefix="/api")

    app.include_router(plugins_router, prefix="/api")

    app.include_router(terminal_router, prefix="/api")

    app.include_router(mobile_sync_router, prefix="/api/settings/mobile")
    await asyncio.sleep(0)

    if enhancement_router is not None:
        app.include_router(enhancement_router)

    if summary_router is not None:
        app.include_router(summary_router)


    app.include_router(domain_router)

    app.include_router(canonical_router, prefix="/api")

    if _creation_pipeline_enabled():
        app.include_router(creation_pipeline_router, prefix="/api/creation")

    for _opt_router in (m2_18_router, m2_19_router, m2_15_router, m2_10_router, m2_11_router, m2_16_router, m2_20_router):
        if _opt_router is not None:
            app.include_router(_opt_router)

    app.include_router(obsidian_router)

    app.include_router(reader_router, prefix="/api/reader", include_in_schema=False)

    app.include_router(reader_analysis_ws.router)

    app.include_router(reader_chat_ws.router)

    # T-365：下载器路由原本在模块级导入（311ms），这里后台挂载；

    # 首次访问下载管理可能比主界面晚几百毫秒，行为与其它延迟路由一致。

    try:
        from app.api.v1.downloader import router as downloader_router

        app.include_router(downloader_router, prefix="/api/v1", include_in_schema=False)
    except Exception as _dl_err:
        logger.error(f"⚠️ 下载器路由挂载失败（跳过以保障工具总线与其余服务就绪）: {_dl_err}", exc_info=True)

    logger.info("✅ 深度领域与扩展 API 路由已全部流式就绪")
    _deferred_routers_mounted = True





# 启动阶段「发射后不管」的后台任务强引用容器。

# asyncio 只对 task 持弱引用，不存引用的话任务可能在跑完前被 GC 掉——

# 表现就是「代码明明写了，却什么都没发生」。

_bg_startup_tasks: set = set()



# 主事件循环引用：startup_event 里捕获，供后台初始化线程回投协程。

_main_loop: asyncio.AbstractEventLoop | None = None



def _run_on_main_loop(factory, *, what: str, timeout: float | None = None):

    """把协程投回主事件循环执行，并等待结果。

    后台启动线程负责 import / 工具注册等阻塞工作；只有「必须绑定主循环」的

    异步组件（HTTP 连接池、Reader 引擎、MCP、调度器）才回投主循环。回投本身

    只占几百毫秒，循环其余时间继续服务请求，不会被几十秒的 import 堵死。

    """

    loop = _main_loop

    if loop is None or loop.is_closed():

        raise RuntimeError(f"主事件循环不可用，无法执行：{what}")

    coro = factory() if callable(factory) else factory

    future = asyncio.run_coroutine_threadsafe(coro, loop)

    try:

        return future.result(timeout)

    except concurrent.futures.TimeoutError:

        future.cancel()

        raise TimeoutError(f"{what} 等待超时") from None



def _spawn_on_main_loop(coro, *, what: str = "后台任务") -> None:

    """在主事件循环上新建常驻任务（不等待完成）。"""

    loop = _main_loop

    if loop is None or loop.is_closed():

        raise RuntimeError(f"主事件循环不可用，无法调度：{what}")

    future = asyncio.run_coroutine_threadsafe(coro, loop)

    def _log_failure(done):

        try:

            done.result()

        except Exception as exc:

            logger.warning(f"[Startup] {what} 异常: {exc}")

    future.add_done_callback(_log_failure)





@app.on_event("startup")

async def startup_event():

    """应用启动"""

    global _main_loop

    # T-453/D1：启动自检 —— 打印并断言 DATA_DIR / DSH_HOME / model_config 的**实际生效值**。
    # 声明了隔离（LIZUI_ISOLATION=strict）却落在用户真实目录 ⇒ 立刻起不来（不许带病运行）。
    # 放在最前面：任何目录创建/迁移动作之前，污染才没有发生的机会。
    from app.core.paths import IsolationViolation, selfcheck_isolation

    try:
        selfcheck_isolation("backend-startup")
    except IsolationViolation as exc:
        logger.error(f"[隔离自检] {exc}")
        raise

    _main_loop = asyncio.get_running_loop()

    startup_state.reset()

    logger.info(f"启动 {settings.APP_NAME} v{settings.APP_VERSION}")

    logger.info(f"调试模式: {settings.DEBUG}")

    logger.info(f"Celery Broker: {settings.CELERY_BROKER_URL}")



    # ===== 内置浏览器预热（后台并发，不阻塞启动） =====

    # ===== V10.4 后台进程自愈挂载（Redis + Celery 静默跟随自启） =====

    # 转入后台异步并发，彻底释放 startup 启动锁，避免网络/文件检测阻塞进程

    _bg_services_task = asyncio.create_task(_start_background_services_silently())

    _bg_startup_tasks.add(_bg_services_task)

    _bg_services_task.add_done_callback(_bg_startup_tasks.discard)

    # ===== T-430 常驻内核预热（后台，不阻塞启动）=====
    # 用户要求「从打开软件那一刻内核就应该启动」：启动阶段就把内核挂载好（约 8~13s CPU），
    # 之后每轮对话复用同一个进程，不再付冷启动。启不来只留中性日志，绝不影响启动。
    _resident_task = asyncio.create_task(_prewarm_resident_kernel_silently())
    _resident_watchdog_task = asyncio.create_task(_watch_resident_kernels_loop())

    _bg_startup_tasks.add(_resident_task)
    _bg_startup_tasks.add(_resident_watchdog_task)

    _resident_task.add_done_callback(_bg_startup_tasks.discard)
    _resident_watchdog_task.add_done_callback(_bg_startup_tasks.discard)

    # ===== 7 平台榜单低频后台定时自动同步（延迟 45s 启动，每 6 小时增量刷新，不阻塞冷启动）=====
    if not (os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("TESTING") == "1" or os.environ.get("DISABLE_RANKING_AUTO_SYNC") == "1"):
        _ranking_sync_task = asyncio.create_task(_auto_sync_all_rankings_silently())
        _bg_startup_tasks.add(_ranking_sync_task)
        _ranking_sync_task.add_done_callback(_bg_startup_tasks.discard)



    # ===== 核心数据库表与 HTTP 连接池（极速同步初始化，耗时 < 0.03s） =====

    from app.core.database import init_core_db_tables

    await init_core_db_tables()



    # 初始化全局 HTTP 连接池

    from app.core.llm_helper import init_http_client

    await init_http_client()

    logger.info("✅ 核心数据表与 HTTP 连接池已就绪（用时 <0.03s，服务立即可用）")

    startup_state.set_phase("core_ready")

    # ===== 测试环境极速特化：同步挂载全量路由与自愈迁移，避免后台线程异步延迟导致单测 404 =====
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("TESTING") == "1":
        logger.info("[测试环境] 检测到自动化测试运行，同步挂载全量 API 路由与数据库自愈迁移")
        from app.core.database import init_secondary_db_tables, init_crawler_tables, run_v10_cognitive_migrations
        try:
            await init_secondary_db_tables()
            await init_crawler_tables()
            await run_v10_cognitive_migrations()
        except Exception as _mig_e:
            logger.debug(f"[测试环境] 数据库自愈迁移跳过/已存在: {_mig_e}")
        await _mount_deferred_routers()
        startup_state.set_flag("routes_ready", True)
        return



    # ===== 深度组件后台线程初始化（不阻塞 FastAPI 端口监听与业务请求） =====

    # 2026-10-21 复盘：旧实现把 15~60 秒的 import/工具注册直接跑在事件循环里，

    # 端口 2 秒就 listen，但随后所有业务请求被堵住——前端作品列表一直转圈、

    # 心跳 5s 超时后写「响应超时（可能正在忙）」。现在重组件全部移入后台线程：

    # 同步 import/注册在线程里做（GIL 每 5ms 让出，请求照常响应），

    # 必须绑定主循环的异步组件通过 _run_on_main_loop 回投，只占几百毫秒。

    def _bg_complete_startup():

        try:

            startup_state.set_phase("warmup")

            # 后台线程不用让出事件循环，留 0.2s 让 uvicorn 先完成首包

            _time.sleep(0.2)

            try:

                from app.core.llm_helper import init_cloud_http_client

                _run_on_main_loop(init_cloud_http_client, what="云端 HTTP 连接池")

            except Exception as _ce:

                logger.warning(f"[LLMHelper] 云端连接池升级失败: {_ce}")

            # 路由：线程里预导入全部模块，主循环只做 include_router（毫秒级）

            _routes_started = _time.perf_counter()

            _preimport_deferred_router_modules()

            _run_on_main_loop(_mount_deferred_routers, what="延迟路由挂载")

            startup_state.set_flag("routes_ready", True)

            startup_state.mark_stage("routes_mounted", _time.perf_counter() - _routes_started)

            logger.info(f"✅ 全量 API 路由已就绪（含延迟路由，耗时 {_time.perf_counter() - _routes_started:.2f}s）")

            from app.core.database import init_secondary_db_tables, init_crawler_tables, run_v10_cognitive_migrations, run_v13_cognitive_migrations

            _db_started = _time.perf_counter()

            _run_on_main_loop(init_secondary_db_tables, what="扩展数据表")

            _run_on_main_loop(init_crawler_tables, what="爬虫数据表")

            # V10.5-V10.8 级联自愈迁移（幂等安全层：确保唯一索引和所有新增表物理存在）

            _run_on_main_loop(run_v10_cognitive_migrations, what="V10 迁移")

            # V13.0 时空图谱 + 作者干预协议迁移（幂等安全层）

            _run_on_main_loop(run_v13_cognitive_migrations, what="V13 迁移")

            # Creation Pipeline 迁移（幂等安全层）

            if _creation_pipeline_enabled():
                _run_on_main_loop(_apply_creation_pipeline_migration, what="CreationPipeline 迁移")

            startup_state.mark_stage("db_schema", _time.perf_counter() - _db_started)

            logger.info(f"✅ 数据库自愈初始化完成（含 V10 + V13 + CreationPipeline，耗时 {_time.perf_counter() - _db_started:.2f}s）")



            # ===== V13.1 内置浏览器预热（Playwright 后台静默启动） =====

            # 在数据库自愈初始化完成后调度，避免独占文件锁竞争

            try:

                from app.services.web_browser_service import get_web_browser_service



                async def _warm_builtin_browser() -> None:

                    try:

                        await get_web_browser_service().warmup()

                    except Exception as exc:

                        logger.warning(f"[WebBrowser] 预热任务异常（首次打开时会再试）: {exc}")



                _spawn_on_main_loop(_warm_builtin_browser(), what="内置浏览器预热")

                logger.info("[WebBrowser] 内置浏览器预热已在后台调度")

            except Exception as _wb_warm_e:

                logger.warning(f"[WebBrowser] 预热调度失败（忽略，首次打开时会再试）: {_wb_warm_e}")



            # ===== 内置本地推理引擎（Ollama Sidecar）静默自启 =====

            # 软件启动后 1 秒内无感拉起 backend/bin/ollama.exe，

            # 消除"必须先手动启动 Ollama"的外部依赖感知，真正做到开箱即用。

            try:

                async def _warm_ollama_sidecar() -> None:

                    await asyncio.sleep(1.0)  # 等待 DB 初始化稳定后再拉起，避免竞争

                    try:

                        from app.core.ollama_manager import get_manager

                        mgr = get_manager()

                        ok = await mgr.start_service()

                        if ok:

                            logger.info("✅ [LocalEngine] 内置本地推理引擎已静默就绪")

                        else:

                            logger.info("[LocalEngine] 内置引擎未就绪（二进制缺失或端口冲突），将在用户请求时按需启动")

                    except Exception as _mgr_e:

                        logger.warning(f"[LocalEngine] 边车预热异常（不影响软件启动）: {_mgr_e}")



                _spawn_on_main_loop(_warm_ollama_sidecar(), what="本地推理引擎预热")

                logger.info("[LocalEngine] 内置本地推理引擎已在后台静默调度启动")

            except Exception as _ollama_e:

                logger.warning(f"[LocalEngine] 边车调度失败（忽略）: {_ollama_e}")



            # ===== 本地 TXT 按书归档迁移（幂等：历史平铺文件 → novels/<书名>/） =====

            try:

                from app.services.novel_downloader import migrate_novels_to_book_dirs

                migrate_novels_to_book_dirs()

            except Exception as _mv_e:

                logger.warning(f"novels 目录按书归档迁移失败（不影响启动）: {_mv_e}")



            # ===== VPet MOD 磁盘自动加载：已随桌宠/AI 伙伴功能一并移除 =====

            # （app/vpet 模块、/api/vpet/* 路由、前端 CompanionSelector 与 41MB 资产同批删除；

            #   本地 backend/data/vpet 下的 MOD 与 data/vpet 状态文件也已一并清除，

            #   工坊 ID 记录在 AGENTS.md 的移除清单里，需要时可重新下载）



            # ===== AI-Reader-V2 引擎初始化（reader.db + LLM 设置恢复 + 任务自愈） =====

            _time.sleep(0.05)
            from app.reader_v2.startup import init_reader_engine
            _run_on_main_loop(init_reader_engine, what="AI-Reader 引擎")
            _time.sleep(0.05)



            # P2-C: 为 llm_learn_tasks 表新增 skills_generated 列

            try:

                _run_on_main_loop(_add_llm_learn_skills_generated_column, what="llm_learn_tasks 列迁移")

                logger.info("[数据库自愈] ✅ llm_learn_tasks.skills_generated 列已添加")

            except Exception as e:

                logger.debug(f"[数据库自愈] skills_generated 列可能已存在: {e}")





            # ===== Cookie 启动校验（后台异步，2秒后真实网络验证） =====

            from app.services.cookie_manager import cookie_manager

            cookie_manager.schedule_startup_validation()



            # ===== 跨书检索语义栈预热（后台线程，不阻塞启动；失败则按需加载） =====

            try:

                import threading as _th_warm



                def _warm_crossbook_semantic():

                    try:

                        from app.services.crossbook_search import warmup_semantic

                        warmup_semantic()

                    except Exception as e:

                        logger.debug(f"[跨书检索] 语义预热线程异常（忽略）: {e}")



                _th_warm.Thread(target=_warm_crossbook_semantic, daemon=True).start()

            except Exception as e:

                logger.debug(f"[跨书检索] 语义预热启动失败（忽略）: {e}")





            # ===== V10.3 代理工具总线初始化（全功能打通） =====

            from app.core.agent_tool_registry import initialize_v10_tools, AgentToolRegistry

            _time.sleep(0.05)
            initialize_v10_tools()
            _time.sleep(0.05)
            tool_stats = AgentToolRegistry.get_stats()

            logger.info(f"✅ 代理工具总线已初始化: {tool_stats['total_tools']} 个工具, 分类: {tool_stats['categories']}")



            # ===== V15.0 前端操作工具注册（7 个新工具让 Agent 操控前端界面） =====

            from app.core.frontend_action_tools import initialize_frontend_action_tools

            initialize_frontend_action_tools()

            tool_stats_v2 = AgentToolRegistry.get_stats()

            logger.info(f"✅ V15.0 前端操作工具已注册: 总计 {tool_stats_v2['total_tools']} 个工具, 分类: {tool_stats_v2['categories']}")



            # ===== 插件管理工具（自然语言安装/启停/卸载插件，5 个工具） =====

            try:

                from app.api.plugins import register_plugin_agent_tools

                register_plugin_agent_tools()

            except Exception as e:

                logger.warning(f"⚠️ 插件管理工具注册失败（插件页仍可用）: {e}")



            # ===== 主动提问工具（对齐 DSH 的 ask_user_question） =====

            # 信息不足时助手先澄清再动手；只读工具，无副作用

            try:

                from app.core.ask_user_tool import register_ask_user_tool

                register_ask_user_tool()

            except Exception as e:

                logger.warning(f"⚠️ ask_user_question 工具注册失败（助手将不会主动提问）: {e}")

            # ===== 子 Agent 工具（audit 修复：代码早已存在但从未注册） =====

            # 只注册工具；agent_spawn 默认 READ，不直接进对话白名单，避免静默派生后台 Agent。

            try:

                from app.core.sub_agent import initialize_subagent_tools

                initialize_subagent_tools()

                logger.info("✅ 子 Agent 工具已注册（agent_spawn/agent_list/agent_status/...）")

            except Exception as e:

                logger.warning(f"⚠️ 子 Agent 工具注册失败（不影响主对话）: {e}")

            # ===== 会话待办工具（audit P0-4：todo 能力暴露给全局助手） =====

            try:

                from app.core.todo_tools import register_todo_tools

                register_todo_tools()

                logger.info("✅ 会话待办工具已注册（todo_write/todo_read）")

            except Exception as e:

                logger.warning(f"⚠️ 待办工具注册失败（不影响主对话）: {e}")

            # ===== 定时提醒工具（P0-7 闭环：内核没有 schedule_*，由产品侧补位） =====

            try:

                from app.core.schedule_tools import register_schedule_tools

                register_schedule_tools()

            except Exception as e:

                logger.warning(f"⚠️ 定时提醒工具注册失败（不影响主对话）: {e}")



            # ===== M2.5-T5 世界模型事件链路生产接线 =====

            # EventBus + FileWatcher worker + change_processor pipeline

            # 实体版本创建 → 自动失效 Layer 2 缓存（ContextHashFreezer T4 subscriber）

            _run_on_main_loop(_start_world_model_event_pipeline, what="世界模型事件链路")



            # ===== V16.0 创作 CRUD 工具注册（28 个新工具 100% 功能打通） =====

            from app.core.creative_crud_tools import initialize_creative_crud_tools

            _time.sleep(0.05)
            initialize_creative_crud_tools()
            _time.sleep(0.05)
            tool_stats_v3 = AgentToolRegistry.get_stats()

            logger.info(f"✅ V16.0 创作 CRUD 工具已注册: 总计 {tool_stats_v3['total_tools']} 个工具, 分类: {tool_stats_v3['categories']}")



            # ===== SWE Agent 核心底层能力工具注册（爆炸半径分析 + 影子执行 Diff + 自愈反思） =====

            try:

                from app.services.swe_agent_engine import initialize_swe_agent_tools

                initialize_swe_agent_tools()

                logger.info("✅ SWE Agent 核心底层能力工具已注册")

            except Exception as _swe_init_err:

                logger.warning(f"SWE Agent 工具初始化异常: {_swe_init_err}")



            # ===== AI 能力管理：Prompt Registry 磁盘同步 + 接入清单注册 + Agent 工具 =====

            # 提速：sync_from_disk + register_adopted_prompts 实测约 5.5s（台账注册为主），

            # 与工具注册无依赖（后者仅挂载函数），改到后台任务执行，不阻塞启动。

            try:

                from app.services.ai_capability_tools import initialize_ai_capability_tools

                initialize_ai_capability_tools()

                tool_stats_v4 = AgentToolRegistry.get_stats()

                logger.info(f"✅ AI 能力管理工具已注册: 工具总数 {tool_stats_v4['total_tools']}（Prompt 同步/台账注册转后台执行）")



                async def _sync_prompts_bg():

                    try:

                        from app.services.prompt_versioning import sync_from_disk

                        sync_result = await sync_from_disk()

                        # 接入清单（单一真源 prompt_adoption.py）：已接 get_prompt 的硬编码 Prompt

                        # → 注册（activation=prompt_file，幂等）+ 播种种子评测用例（幂等）

                        from app.services.prompt_adoption import register_adopted_prompts

                        adopt_result = await register_adopted_prompts(actor="startup")

                        logger.info(

                            f"✅ AI 能力管理后台初始化完成: Prompt 同步 {sync_result}, "

                            f"接入清单 {len(adopt_result['registered'])} 条"

                            f"（+待接入 {len(adopt_result['pending'])} 条）"

                        )

                    except Exception as e:

                        logger.error(f"⚠️ AI 能力管理后台初始化失败（不阻断启动）: {e}")



                _spawn_on_main_loop(_sync_prompts_bg(), what="Prompt 能力同步")

            except Exception as e:

                logger.error(f"⚠️ AI 能力管理初始化失败（不阻断启动）: {e}")



            # ===== P3 跨会话记忆：情节记忆工具注册（服务此前完备但零注册零调用） =====

            from app.core.episodic_memory import initialize_episodic_memory_tools

            initialize_episodic_memory_tools()

            tool_stats_mem = AgentToolRegistry.get_stats()

            logger.info(f"✅ 情节记忆工具已注册: 总计 {tool_stats_mem['total_tools']} 个工具, 分类: {tool_stats_mem['categories']}")



            # ===== P1B MCP Resources 只读资源层（2 个只读工具，Agent 无需写 SQL 即可获取创作数据） =====

            from app.core.mcp_resources import initialize_mcp_resources_tools

            initialize_mcp_resources_tools()

            tool_stats_mcp = AgentToolRegistry.get_stats()

            logger.info(f"✅ P1B MCP Resources 工具已注册: 总计 {tool_stats_mcp['total_tools']} 个工具, 分类: {tool_stats_mcp['categories']}")



            # ===== MCP 协议客户端管理器与外部工具总线 =====

            try:

                from app.core.mcp_tools import initialize_mcp_tools

                initialize_mcp_tools()

                from app.core.mcp_storage import init_mcp_from_storage

                _run_on_main_loop(init_mcp_from_storage, what="MCP 外部工具加载")

                tool_stats_mcp_full = AgentToolRegistry.get_stats()

                logger.info(f"✅ MCP 协议管理工具已就绪: 总计 {tool_stats_mcp_full['total_tools']} 个工具")

            except Exception as e:

                logger.warning(f"⚠️ MCP 初始化异常（不阻断启动）: {e}")



            # ===== 内置浏览器 AI 交互工具注册（自主开标签、阅览正文） =====

            try:

                from app.core.browser_action_tools import initialize_browser_action_tools

                initialize_browser_action_tools()

                tool_stats_browser = AgentToolRegistry.get_stats()

                logger.info(f"✅ 内置浏览器 AI 交互工具已就绪: 总计 {tool_stats_browser['total_tools']} 个工具")

            except Exception as e:

                logger.warning(f"⚠️ 浏览器 AI 工具初始化异常（不阻断启动）: {e}")

            # ===== 宿主机外部操控工具注册（调用电脑软件 / 启动第三方软件 / 系统浏览器） =====
            try:
                from app.core.host_control_tools import initialize_host_control_tools
                initialize_host_control_tools()
                logger.info("✅ 宿主机外部操控工具已就绪 (computer_use / app_launch / browser_control)")
            except Exception as e:
                logger.warning(f"⚠️ 宿主机外部操控工具初始化异常（不阻断启动）: {e}")



            # ===== Agent-Reach 互联网能力工具注册（9 个渠道: 网页/YouTube/B站/V2EX/雪球/RSS/搜索/GitHub/Doctor） =====

            from app.services.agent_reach_bridge import REACH_TOOLS, check_and_update as _reach_check_update

            for _tool_def in REACH_TOOLS:

                AgentToolRegistry.register_tool(

                    name=_tool_def["name"],

                    description=_tool_def["description"],

                    func=_tool_def["func"],

                    schema=_tool_def["schema"],

                    category=_tool_def["category"],

                    permission_level=_tool_def["permission_level"],

                )

            tool_stats_reach = AgentToolRegistry.get_stats()

            logger.info(f"✅ Agent-Reach 互联网能力工具已注册: 总计 {tool_stats_reach['total_tools']} 个工具, 分类: {tool_stats_reach['categories']}")



            async def _reach_auto_update_loop():

                """Agent-Reach 自动无感更新：每 6 小时检查并 git pull。"""

                await asyncio.sleep(60)

                while True:

                    result = await _reach_check_update()

                    if result.get("status") == "updated":

                        logger.info(f"[AgentReach] 自动更新完成: {result.get('new_commits', 0)} 个新提交")

                    await asyncio.sleep(6 * 3600)



            _spawn_on_main_loop(_reach_auto_update_loop(), what="Agent-Reach 自动更新")



            # ===== P2A Writing Swarm 写作军团预设（3 种预设角色: 考据/润色/审查） =====

            from app.core.writing_swarm import swarm_delegate as _swarm_delegate_func

            AgentToolRegistry.register_tool(

                name="swarm.delegate",

                description=(

                    "派发写作军团执行复杂创作任务。将任务分解为考据/润色/审查子任务，"

                    "由专门的子 Agent 并行处理后汇总。"

                    "参数：task（任务描述）、novel_id、task_type"

                    "（optimize_chapter/check_consistency/polish_text/review_quality/create_character/plot_analysis）"

                ),

                func=_swarm_delegate_func,

                schema={

                    "type": "object",

                    "properties": {

                        "task": {"type": "string", "description": "任务描述，如'优化第15章打斗场景的爽感'"},

                        "novel_id": {"type": "integer", "description": "小说 ID"},

                        "task_type": {

                            "type": "string",

                            "description": "任务类型",

                            "enum": [

                                "optimize_chapter",

                                "check_consistency",

                                "polish_text",

                                "review_quality",

                                "create_character",

                                "plot_analysis",

                            ],

                        },

                    },

                    "required": ["task", "novel_id"],

                },

                category="swarm",

                permission_level="READ",  # 军团本身是只读分析，修改操作通过 TrustDialog

            )

            tool_stats_swarm = AgentToolRegistry.get_stats()

            logger.info(f"✅ P2A Writing Swarm 工具已注册: 总计 {tool_stats_swarm['total_tools']} 个工具, 分类: {tool_stats_swarm['categories']}")



            # ===== P2-B 市场兼容指数工具 =====

            from app.core.market_compat_calculator import market_check_compatibility as _market_check_func

            AgentToolRegistry.register_tool(

                name="market.check_compatibility",

                description=(

                    "检查当前小说大纲与市场热门趋势的兼容度。"

                    "对比大纲 genre/tags 与榜单热门 tags，计算 Jaccard 兼容指数。"

                    "参数：novel_id（小说 ID）"

                ),

                func=_market_check_func,

                schema={

                    "type": "object",

                    "properties": {

                        "novel_id": {"type": "integer", "description": "小说 ID"},

                    },

                    "required": ["novel_id"],

                },

                category="market",

                permission_level="READ",

            )

            tool_stats_market = AgentToolRegistry.get_stats()

            logger.info(f"✅ P2-B 市场兼容指数工具已注册: 总计 {tool_stats_market['total_tools']} 个工具")



            # ===== P3-1 A2UI 命令系统（Live Canvas 视觉随动：Agent 驱动前端 UI 状态） =====

            from app.core.a2ui_commands import a2ui_emit as _a2ui_emit_func

            AgentToolRegistry.register_tool(

                name="a2ui.emit",

                description=(

                    "驱动前端 UI（A2UI 命令）。可以高亮画布节点、绘制因果连线、"

                    "展开面板、导航视图、显示通知。纯视觉反馈，不修改数据。"

                    "参数：a2ui_type（highlight_nodes/draw_connection/expand_panel/navigate_view/show_notification）、"

                    "node_ids（逗号分隔）、panel_name、view_path、notification_type、notification_message、color、duration_ms"

                ),

                func=_a2ui_emit_func,

                schema={

                    "type": "object",

                    "properties": {

                        "a2ui_type": {

                            "type": "string",

                            "enum": [

                                "highlight_nodes",

                                "draw_connection",

                                "expand_panel",

                                "navigate_view",

                                "show_notification",

                            ],

                            "description": "A2UI 命令类型",

                        },

                        "node_ids": {"type": "string", "description": "节点 ID 列表，逗号分隔（如 '1,3,5'）"},

                        "panel_name": {"type": "string", "description": "面板名称: priority_task / agent_status / draft_preview"},

                        "view_path": {"type": "string", "description": "导航路径: /canvas /chapters /characters"},

                        "notification_type": {"type": "string", "enum": ["info", "warning", "error", "success"]},

                        "notification_message": {"type": "string", "description": "通知内容"},

                        "color": {"type": "string", "description": "高亮颜色（十六进制），默认 #f85149"},

                        "duration_ms": {"type": "integer", "description": "高亮持续时间（毫秒），默认 3000"},

                    },

                    "required": ["a2ui_type"],

                },

                category="a2ui",

                permission_level="READ",  # A2UI 是纯视觉反馈，AUTO 级别，不修改数据

            )

            tool_stats_a2ui = AgentToolRegistry.get_stats()

            logger.info(f"✅ P3-1 A2UI 工具已注册: 总计 {tool_stats_a2ui['total_tools']} 个工具, 分类: {tool_stats_a2ui['categories']}")



            # ===== P2B 技能策展系统（Skills Curating：成功的 Prompt 模式沉淀为可复用 .md 技能） =====

            from app.core.skill_curator import (

                skill_save as _skill_save_func,

                skill_list as _skill_list_func,

                skill_load as _skill_load_func,

            )

            AgentToolRegistry.register_tool(

                name="skill.save",

                description=(

                    "保存一个创作技能（将成功的 Prompt 模式保存为可复用技能文件）。"

                    "当一次创作协作非常成功时，调用此工具将经验沉淀下来，下次类似场景可复用，实现'越用越聪明'。"

                    "参数：name（技能名称，英文 snake_case）、prompt（Prompt 内容）、description（技能描述）、when_to_use（使用场景）"

                ),

                func=_skill_save_func,

                schema={

                    "type": "object",

                    "properties": {

                        "name": {"type": "string", "description": "技能名称（英文 snake_case，如 'custom_character_builder'）"},

                        "prompt": {"type": "string", "description": "Prompt 内容（核心创作指令）"},

                        "description": {"type": "string", "description": "技能描述"},

                        "when_to_use": {"type": "string", "description": "使用场景描述"},

                    },

                    "required": ["name", "prompt"],

                },

                category="skill",

                permission_level="WRITE",  # 写文件操作，需通过 TrustDialog 审批

            )

            AgentToolRegistry.register_tool(

                name="skill.list",

                description="列出所有已保存的创作技能（名称、描述、使用场景），用于发现可复用的 Prompt 模式",

                func=_skill_list_func,

                schema={"type": "object", "properties": {}, "required": []},

                category="skill",

                permission_level="READ",

            )

            AgentToolRegistry.register_tool(

                name="skill.load",

                description="加载指定技能的完整 Prompt 内容，用于在类似创作场景中复用已沉淀的经验",

                func=_skill_load_func,

                schema={

                    "type": "object",

                    "properties": {

                        "name": {"type": "string", "description": "技能名称"},

                    },

                    "required": ["name"],

                },

                category="skill",

                permission_level="READ",

            )



            # ===== skill.lookup: 技能三级加载 Level 2 按需加载（修复设计缺口） =====

            from app.core.prompt_layer_assembler import SkillContextLoader

            _skill_context_loader = SkillContextLoader()



            async def _skill_lookup(skill_id: str) -> dict:

                """

                按需加载指定技能的完整文档（Level 2）。



                Agent 在 Layer 1 仅看到技能的元数据（name + description），

                当需要完整内容时调用此工具获取 SKILL.md 正文。

                统一支持 skill_curator 和 GEPA 两个数据源。

                """

                content = _skill_context_loader.load_level2_full_doc(skill_id)

                if content.startswith("（未找到") or content.startswith("（加载失败"):

                    return {"success": False, "error": content}

                return {"success": True, "skill_id": skill_id, "content": content}



            AgentToolRegistry.register_tool(

                name="skill.lookup",

                description=(

                    "按需加载指定技能的完整文档（技能三级加载 Level 2）。"

                    "当你在 Layer 1 看到某个技能的元数据并需要其完整内容时，调用此工具。"

                    "统一支持 skill_curator 人工沉淀技能和 GEPA 自动学习技能。"

                    "参数：skill_id（技能 ID，即技能名称）"

                ),

                func=_skill_lookup,

                schema={

                    "type": "object",

                    "properties": {

                        "skill_id": {"type": "string", "description": "技能 ID（技能名称）"},

                    },

                    "required": ["skill_id"],

                },

                category="skill",

                permission_level="READ",

            )

            tool_stats_skill = AgentToolRegistry.get_stats()

            logger.info(f"✅ P2B 技能策展工具已注册: 总计 {tool_stats_skill['total_tools']} 个工具, 分类: {tool_stats_skill['categories']}")



            # ===== V16.0 Agent 权限分级系统初始化（对标 Claude Code 4 级权限） =====

            from app.core.agent_permission import initialize_permissions

            initialize_permissions()

            logger.info("✅ V16.0 Agent 权限分级系统已就绪（READ/WRITE/DELETE/SYSTEM）")



            # ===== V16.0 工具调用审计日志表初始化 =====

            try:

                from app.core.tool_audit import tool_audit

                _run_on_main_loop(tool_audit.ensure_table, what="工具审计日志表")

                logger.info("✅ V16.0 工具调用审计日志表已就绪")

            except Exception as e:

                logger.warning(f"⚠️ 工具审计日志表初始化失败: {e}")



            # ===== V17/V18 对标模块已移除（P0 净化） =====

            # 原 18 个 Claude Code/Hermes/OpenClaw 对标模块（MCP, Shadow Git, 子 Agent,

            # 7模权限, 6层压缩, Token预算, 18种错误分类, 19态状态机, 80斜杠命令,

            # GEPA自进化, Dreaming反思, FTS5情节记忆, Agent Teams, Serverless冬眠等）

            # 与桌面小说创作工具核心场景无关，已统一移除以降低启动延迟和上下文污染。

            # 如需恢复特定模块，可从 git 历史中检索对应 try-except 块。



            # ===== V10.3 RSI 进化安全沙箱初始化 =====

            from app.evolution.sandbox_enforcer import V10EvolutionSandbox

            V10EvolutionSandbox.ensure_mutation_zone()

            logger.info("✅ RSI 进化安全沙箱已就绪（变异区 Zone 1 已创建）")



            # ===== V15.0 统一 Agent Loop 初始化（单一 Agent 内核，多形态出口） =====

            from app.core.creative_agent_loop import get_agent_loop, AgentLoopConfig

            from app.core.context_compressor import get_compressor

            from app.core.tool_policy import get_tool_policy_pipeline, get_tool_guardrails

            from app.core.error_recovery import get_error_recovery

            from app.services.goal_manager import get_goal_manager

            from app.services.kanban_service import get_kanban_service

            from app.core.page_capability_registry import get_capability_registry



            # 1. 创建 Agent Loop 引擎（单一内核，通过 SessionType 区分创作/聊天模式）

            agent_loop_config = AgentLoopConfig(

                max_iterations=5,

                max_react_steps=10,

                nudge_interval=5,

                enable_goal_manager=True,

                enable_context_compression=True,

                enable_tool_policy=True,

                enable_error_recovery=True,

                enable_hooks=True,

            )

            agent_loop = get_agent_loop(agent_loop_config)



            # 2. 注入子系统

            agent_loop.set_context_compressor(get_compressor())

            agent_loop.set_tool_policy(get_tool_policy_pipeline())

            agent_loop.set_error_recovery(get_error_recovery())

            agent_loop.set_goal_manager(get_goal_manager())



            # 3. 初始化页面能力注册表

            cap_registry = get_capability_registry()

            cap_stats = cap_registry.get_stats()



            # 4. 初始化看板服务

            kanban = get_kanban_service()



            logger.info(

                f"✅ 统一 Agent Loop 已启动（单一内核，多形态出口） "

                f"(max_iter=5, 页面能力={cap_stats['total_pages']}页/{cap_stats['total_capabilities']}能力)"

            )



            # ===== V16.0 插件钩子系统初始化（对标 OpenClaw/Hermes/Claude Code） =====

            try:

                from app.services.hook_system import hook_system

                from app.services.builtin_hooks import register_builtin_hooks



                hook_system.initialize()

                register_builtin_hooks()



                stats = hook_system.get_stats()

                logger.info(

                    f"✅ V16.0 插件钩子系统已就绪 "

                    f"(钩子={stats['total_hooks']}, 插件={stats['total_plugins']})"

                )

            except Exception as e:

                logger.warning(f"⚠ 插件钩子系统初始化失败: {e}")



            # ===== V10.3 生命周期感知：时间断层检测 + 苏醒对话 =====

            from app.services.lifecycle_manager import lifecycle_manager

            from app.services.proactive_conversation import proactive_system



            lifecycle_result = _run_on_main_loop(lifecycle_manager.perceive_temporal_gap, what="生命周期感知")

            if lifecycle_result.get("wakeup_triggered"):

                # 延迟推送苏醒对话（等前端 WebSocket 连接建立）

                async def _delayed_wakeup():

                    await asyncio.sleep(5)  # 等待前端建立连接

                    await proactive_system.trigger_wake_up(

                        gap_hours=lifecycle_result["gap_hours"],

                        was_clean=lifecycle_result["was_clean"],

                    )

                _spawn_on_main_loop(_delayed_wakeup(), what="苏醒对话")

                logger.info(

                    f"✅ 生命周期感知完成: 断层 {lifecycle_result['gap_hours']}h, "

                    f"{'优雅长眠' if lifecycle_result['was_clean'] else '猝死'}, "

                    f"苏醒对话已调度"

                )

            elif not lifecycle_result.get("first_boot"):

                logger.info(

                    f"✅ 生命周期感知完成: 断层 {lifecycle_result['gap_hours']}h, "

                    f"未达苏醒阈值"

                )



            # ===== V22.0 字体映射自愈调度器启动 =====

            # 既往 start_scheduler() 定义在 app/core/scheduler.py 但全仓无调用方，导致

            # APScheduler 从未启动：font_health_check_job（5 分钟 PUA 字体巡检）与

            # sync_ranking_job（按 sync_frequency 榜单同步）全部失活，番茄字体轮换后无自动重建。

            # 在 startup_event 末尾激活，使既有自愈任务真正周期运行。

            try:

                from app.core.scheduler import start_scheduler

                _run_on_main_loop(start_scheduler, what="APScheduler 调度器")

                logger.info("✅ APScheduler 字体映射自愈调度器已就绪（5 分钟字体巡检 + 按配置频率榜单同步）")

            except Exception as e:

                logger.warning(f"⚠️ APScheduler 启动失败（自愈任务不会周期触发）: {e}")





            startup_state.set_flag("warmup_done", True)

            startup_state.set_phase("ready")

            logger.info(f"✅ 后台扩展初始化全部完成（{startup_state.snapshot().get('elapsed_seconds', 0)}s），服务全功能就绪")

        except Exception as _bg_err:

            startup_state.set_phase("degraded")

            logger.error(f"后台启动编排异常: {_bg_err}", exc_info=True)



    _warmup_thread = threading.Thread(target=_bg_complete_startup, name="startup-warmup", daemon=True)

    _warmup_thread.start()

    logger.info("[Startup] 核心服务已就绪；重组件转入后台线程初始化，业务请求立即可用")



async def _auto_sync_all_rankings_silently() -> None:
    """后台低频定时自动同步全部 7 个榜单平台（启动后延迟 45s 跑首轮，此后每 6 小时静默刷新）。"""
    await asyncio.sleep(45)
    while True:
        try:
            from app.services.ranking_sources.registry import PLATFORM_SOURCES
            from app.services.ranking_sources import sync_source_list

            sem = asyncio.Semaphore(2)

            async def _sync_one(src: dict) -> None:
                pid = src.get("id", "")
                lists = src.get("lists") or []
                if not pid or pid == "fanqie" or not lists or src.get("declared_status") == "planned":
                    return
                default_list = lists[0].get("list_key", "")
                default_gender = "female" if pid == "jjwxc" else "male"
                if not default_list:
                    return
                async with sem:
                    try:
                        await asyncio.wait_for(
                            sync_source_list(platform=pid, list_key=default_list, gender=default_gender),
                            timeout=35.0,
                        )
                    except Exception as _sync_err:
                        logger.debug("[RankingAutoSync] 平台 %s 静默同步跳过: %s", pid, _sync_err)

            await asyncio.gather(*(_sync_one(s) for s in PLATFORM_SOURCES), return_exceptions=True)
            logger.info("[RankingAutoSync] 多平台榜单后台定时同步一轮完成")
        except asyncio.CancelledError:
            raise
        except Exception as _loop_err:
            logger.debug("[RankingAutoSync] 定时同步循环异常（下轮重试）: %s", _loop_err)
        await asyncio.sleep(6 * 3600)


async def _watch_resident_kernels_loop() -> None:
    """后台看门狗（任务一）：每 30 秒巡检常驻内核存活态，运行期崩溃 1 分钟内发现并尝试重启。"""
    interval = max(10.0, float(os.environ.get("LZH_KERNEL_WATCHDOG_INTERVAL_S", "30") or "30"))
    await asyncio.sleep(interval)
    while True:
        try:
            from app.core import dsh_resident
            if dsh_resident.resident_supported() and dsh_resident.running_kernels():
                res = await dsh_resident.check_and_heal_all()
                if any(not ok for ok in res.values()):
                    logger.warning("[dsh-watchdog] 巡检发现常驻内核异常，自愈结果=%s", res)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[dsh-watchdog] 巡检异常：%s", exc)
        await asyncio.sleep(interval)


async def _prewarm_resident_kernel_silently() -> None:
    """预热常驻内核（T-430）。启动阶段后端自己可能还没开始监听 ⇒ 小幅重试几次。

    全部失败也不报错：下一轮提问会自然触发启动（走同一条 ensure/restart 路径）。
    """
    await asyncio.sleep(1.5)
    last_reason = ""
    for attempt in range(1, 7):
        try:
            from app.core.dsh_bridge import prewarm_resident_kernel

            result = await prewarm_resident_kernel()
            if result.get("ok"):
                logger.info(f"✅ 常驻内核已就绪（第 {attempt} 次尝试）：{result.get('stats')}")
                return
            last_reason = str(result.get("reason") or "")
            logger.info(f"常驻内核暂未就绪（第 {attempt} 次）：{last_reason}")
            if any(tok in last_reason for tok in ("启动即退出", "不存在", "未启用", "不支持")):
                break
            from app.core import dsh_resident as _resident_state
            if not _resident_state.resident_supported():
                break
        except Exception as exc:  # noqa: BLE001 - 预热失败不许影响启动
            last_reason = f"{type(exc).__name__}: {exc}"
            logger.warning(f"常驻内核预热异常（第 {attempt} 次）：{last_reason}")
        await asyncio.sleep(min(30, 3 * attempt))
    try:
        from app.core import dsh_resident
        dsh_resident.mark_degraded(last_reason or "预热达到上限")
        logger.warning("[dsh] 常驻内核不可用、已降级为每轮 spawn：%s", last_reason or "预热达到上限")
    except Exception as exc:
        logger.debug("[dsh] 记录降级状态失败：%s", exc)


@app.on_event("shutdown")

async def shutdown_event():

    """应用关闭"""

    # 内置浏览器：先关预热页池与各标签页，再收内核，避免留孤儿 Chromium 进程

    try:

        from app.services.web_browser_service import get_web_browser_service

        await get_web_browser_service().shutdown()

    except Exception as e:

        logger.warning(f"⚠ 内置浏览器关停异常: {e}")



    # T-430：先取消看门狗，避免停机过程中又把内核拉起来；再关常驻进程。
    for _task in list(_bg_startup_tasks):
        if _task.get_coro().__qualname__ == "_watch_resident_kernels_loop":
            _task.cancel()
            try:
                await _task
            except asyncio.CancelledError:
                logger.debug("[dsh-watchdog] 看门狗已随 shutdown 取消")
            except Exception as exc:
                logger.warning("[dsh-watchdog] 停止看门狗异常: %s", exc)
    try:
        from app.core import dsh_resident

        await dsh_resident.stop_all()
    except Exception as e:
        logger.warning(f"⚠ 常驻内核关停异常: {e}")

    # 安全关闭内嵌 Ollama 边车进程

    from app.core.ollama_manager import get_manager

    await get_manager().stop_service()



    from app.core.llm_helper import close_http_client

    await close_http_client()

    

    # 关闭热点采集的共享 HTTP 客户端

    from app.services.meme_collector import close_shared_client

    await close_shared_client()



    # 关闭番茄API无头浏览器代理

    from app.services.fanqie_browser_proxy import fanqie_browser_proxy

    await fanqie_browser_proxy.shutdown()

    # 关闭通用无头浏览器沙箱池（不足 B 闭环：释放主进程与回收内存）
    try:
        from app.services.browser_sandbox_pool import browser_sandbox_pool
        await browser_sandbox_pool.shutdown()
        logger.info("✅ 浏览器沙箱池已安全销毁")
    except Exception as e:
        logger.warning(f"⚠ 浏览器沙箱池关停异常: {e}")



    # ===== V10.3 记录优雅长眠状态（供下次启动时感知时间断层） =====

    from app.services.lifecycle_manager import lifecycle_manager

    await lifecycle_manager.record_clean_shutdown()

    logger.info("✅ 优雅长眠状态已存档")



    # ===== V15.0 统一 Agent Loop 优雅停机 =====

    try:

        from app.core.creative_agent_loop import get_agent_loop

        loop = get_agent_loop()

        if loop.is_running:

            loop.cancel()

            logger.info("✅ V15.0 Agent Loop 已发送取消信号")

        logger.info("✅ V15.0 Agent Loop 已停机")

    except Exception as e:

        logger.warning(f"⚠ V15.0 Agent Loop 停机异常: {e}")



    # ===== V10.4 安全销毁后台跟随的 Celery 和 Redis 子进程 =====

    await _stop_background_services()



    # ===== M2.5-T5 世界模型事件链路清理（FileWatcher workers） =====

    await _stop_world_model_event_pipeline()



    logger.info("HTTP 连接池已关闭")

    logger.info("番茄API浏览器代理已关闭")

    logger.info("关闭应用")





@app.get("/")

async def root():

    """根路径"""

    return {

        "name": settings.APP_NAME,

        "version": settings.APP_VERSION,

        "docs": "/docs",

        "redoc": "/redoc"

    }





@app.get("/api/health")

async def api_health_check():

    """

    API 健康检查端点

    返回服务状态和时间戳，供前端和监控系统探测使用

    """

    from datetime import datetime

    return {

        "status": "ok",

        "timestamp": datetime.now().isoformat(),

        "version": settings.APP_VERSION,

    }





# ===== V10.3 主动对话 WebSocket 端点 =====

from fastapi import WebSocket, WebSocketDisconnect

from app.services.proactive_conversation import proactive_system


@app.get("/api/auth/local-bootstrap", tags=["安全鉴权"])
async def auth_local_bootstrap(request: Request):
    """仅限本机直连回环（127.0.0.1 / ::1）前端自动获取设备鉴权凭据，严禁公网隧道或代理来源。"""
    client_host = (request.client.host if request.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="仅允许本机前端获取鉴权凭据")
    # 阻断 Cloudflare Quick Tunnel / 反向代理经 127.0.0.1 转发来的远程请求
    for hdr in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            first_ip = val.split(",")[0].strip()
            if first_ip not in ("127.0.0.1", "::1", "localhost"):
                raise HTTPException(status_code=403, detail="拒绝通过隧道或代理获取本机鉴权凭据")
    # 即使全局 AUTH_ENABLED=False，破坏性 REST 端点仍使用同一把设备密钥，
    # 因此本机引导始终返回它；全局开关只决定其余 API 是否也要 Bearer。
    if not settings.AUTH_SECRET_KEY:
        import secrets

        settings.AUTH_SECRET_KEY = secrets.token_urlsafe(32)
    return {
        "auth_enabled": bool(settings.AUTH_ENABLED),
        "token": settings.AUTH_SECRET_KEY,
    }


@app.get("/api/health/ws-connections")
async def ws_connections_health():
    """诊断用：前端动作通道当前注册的客户端数。"""
    return {
        "count": len(getattr(proactive_system, "_connections", []) or []),
        "clients": len(getattr(proactive_system, "_clients", []) or []),
    }


@app.get("/api/health/frontend-action-selftest")
async def frontend_action_selftest():
    """诊断用：在服务进程内派发一次只读 page_query，验证前端动作链。"""
    from app.core.frontend_action_tools import read_page_state
    return await read_page_state(timeout=8.0)


@app.websocket("/ws/notifications")

async def notification_websocket(websocket: WebSocket):

    """

    V13.0 主动对话 WebSocket 通道（安全加固版）。



    双向通信：

    - 下行（推送）：苏醒对话、异常警报、市场机遇、情绪反应

    - 上行（接收）：前端路由感知同步、工具执行请求、用户反馈



    V13.0 安全加固：

    - 单消息大小上限 64KB（防缓冲区溢出）

    - 频率限制 10 条/秒（防 DoS）

    - tool_execute 白名单校验（防工具滥用）

    - 空闲超时 5 分钟自动断开



    消息格式（上行）：

    - {"event": "user_sensory_sync", "data": {"active_page": "...", "active_novel_id": ...}}

    - {"event": "tool_execute", "data": {"tool": "...", "args": {...}}}

    - {"event": "draft_feedback", "data": {"accepted": true/false}}

    """

    await proactive_system.connect(websocket)

    # V12.0 感觉上行保序：记录本连接已处理的最大 sequence_id，

    # 丢弃迟到的过时载荷（sequence_id <= last_seq），解决 WebSocket 竞态乱序

    last_sensory_seq = 0



    # V13.0 安全加固：连接级限流器

    import time as _time_mod

    _msg_timestamps: list = []

    _MAX_MSG_SIZE = 64 * 1024       # 64KB 单消息上限

    _MAX_MSGS_PER_SEC = 10          # 每秒最多 10 条消息

    _IDLE_TIMEOUT = 300.0           # 5 分钟空闲超时



    # V13.0 安全加固：tool_execute 权限校验（仅允许 READ 权限工具通过 WebSocket 执行）

    # S2/S4: 使用注册表 permission_level 作为唯一真源，不再维护硬编码白名单

    _SAFE_WS_PERMISSION_LEVEL = "READ"



    try:

        while True:

            # V13.0 安全加固：带超时的消息接收

            try:

                import asyncio

                raw = await asyncio.wait_for(

                    websocket.receive_text(),

                    timeout=_IDLE_TIMEOUT,

                )

            except asyncio.TimeoutError:
                try:
                    await websocket.send_text(json.dumps({"type": "ping", "keepalive": True}))
                    continue
                except Exception as e_idle:
                    logger.debug(f"[Notifications] 心跳保活探测失败，关闭闲置连接: {e_idle}")
                    await websocket.close(code=1000, reason="idle timeout")
                    return



            # V13.0 安全加固：消息大小检查

            if len(raw) > _MAX_MSG_SIZE:

                await websocket.send_text(json.dumps({

                    "error": f"消息过大: {len(raw)} > {_MAX_MSG_SIZE}"

                }, ensure_ascii=False))

                continue



            # 心跳

            if raw == "ping":

                await websocket.send_text("pong")

                continue



            # V13.0 安全加固：频率限制

            now = _time_mod.time()

            _msg_timestamps[:] = [t for t in _msg_timestamps if now - t < 1.0]

            if len(_msg_timestamps) >= _MAX_MSGS_PER_SEC:

                await websocket.send_text(json.dumps({

                    "error": "发送频率超限，请稍后重试"

                }, ensure_ascii=False))

                await asyncio.sleep(1)

                continue

            _msg_timestamps.append(now)



            # 解析 JSON 消息

            try:

                import json

                msg = json.loads(raw)

                event = msg.get("event", "")

                data = msg.get("data", {})



                if event == "user_sensory_sync":

                    # V12.0 保序过滤：丢弃迟到的过时载荷（sequence_id 非递增）

                    seq = data.get("sequence_id")

                    if isinstance(seq, (int, float)):

                        if seq <= last_sensory_seq:

                            logger.debug(

                                f"[WebSocket] 丢弃过时感觉载荷 seq={seq} <= last={last_sensory_seq}"

                            )

                            continue

                        last_sensory_seq = seq

                    # 感觉上行：前端路由/小说变化 → 更新前端状态缓存

                    novel_id_str = data.get("active_novel_id")

                    novel_id = int(novel_id_str) if novel_id_str else 0

                    active_page = data.get("active_page", "")

                    # T-105：来源④「前端上报的当前作品」必须真的活起来——这里此前只更新
                    # page_state 而不更新 active_novel_id，围栏的这条来源等于从未有过。
                    # 与来源③（会话事实）互为兜底：任一可得，低档就定位得到当前项目。

                    try:

                        from app.core.frontend_state_cache import frontend_state_cache as _fsc

                        _fsc.update_active_context(active_page=active_page, novel_id=novel_id)

                        bridge_status = data.get("webview_bridge")
                        if isinstance(bridge_status, dict) and bridge_status.get("available") is True:
                            from app.core import webview_bridge
                            webview_bridge.mark_online(bridge_status)

                    except (TypeError, ValueError) as e:

                        logger.warning(f"[WebSocket] 活跃上下文更新失败: {e}")



                    # P2-A: 接收心流数据并更新前端状态缓存

                    # I-2: 所有 float/int 转换集中在 try 块内完成，转换后的值存入

                    # _f / _i 变量供后续阻碍态检测复用，避免 line 1029 的

                    # float(blocker_index) 逃出 try-except 导致 WebSocket 崩溃

                    flow_index_f = 0.0

                    blocker_index_f = 0.0

                    typing_speed_f = 0.0

                    pause_duration_i = 0

                    try:

                        flow_index = data.get("flow_index", 0.0)

                        blocker_index = data.get("blocker_index", 0.0)

                        typing_speed = data.get("typing_speed", 0.0)

                        pause_duration = data.get("pause_duration", 0)



                        flow_index_f = float(flow_index) if flow_index is not None else 0.0

                        blocker_index_f = float(blocker_index) if blocker_index is not None else 0.0

                        typing_speed_f = float(typing_speed) if typing_speed is not None else 0.0

                        pause_duration_i = int(pause_duration) if pause_duration is not None else 0



                        from app.core.frontend_state_cache import frontend_state_cache

                        frontend_state_cache.update_flow_state(

                            flow_index=flow_index_f,

                            blocker_index=blocker_index_f,

                            typing_speed=typing_speed_f,

                            pause_duration=pause_duration_i,

                        )

                    except (ValueError, TypeError) as e:

                        logger.warning(f"[WebSocket] 心流数据格式异常: {e}")



                    # P2-A: 阻碍态检测 — 触发静默辅助意图

                    if blocker_index_f >= 0.7:

                        try:

                            from app.core.flow_state_detector import (

                                FlowStateInput,

                                FlowStateDetector,

                            )

                            assessment = FlowStateDetector.detect(

                                FlowStateInput(

                                    flow_index=flow_index_f,

                                    blocker_index=blocker_index_f,

                                    typing_speed=typing_speed_f,

                                    pause_duration=pause_duration_i,

                                )

                            )

                            if assessment.should_assist:

                                # 直接通过 WebSocket 广播辅助意图（不弹窗，仅侧栏气泡）

                                await websocket.send_text(json.dumps({

                                    "action": "assist_intention",

                                    "data": {

                                        "active_intention": assessment.intention,

                                    },

                                }, ensure_ascii=False))

                        except Exception as e:

                            logger.warning(f"[WebSocket] 心流检测失败: {e}")



                    # 回送 Pong 心跳，维持感觉-运动双向连接高活性

                    import time as _time

                    await websocket.send_text(json.dumps({

                        "action": "pong",

                        "timestamp": _time.time(),

                    }, ensure_ascii=False))



                elif event == "tool_execute":

                    # V13.0 安全加固：工具执行请求（权限校验：仅 READ 权限）

                    # S2/S4: 使用注册表 permission_level 作为唯一真源

                    tool_name = data.get("tool", "")

                    tool_args = data.get("args", {})



                    from app.core.agent_tool_registry import AgentToolRegistry

                    tool_info = AgentToolRegistry._registry.get(tool_name, {})

                    reg_level = tool_info.get("permission_level", "")

                    if reg_level != _SAFE_WS_PERMISSION_LEVEL:

                        await websocket.send_text(json.dumps({

                            "error": f"工具 {tool_name!r} 不允许通过 WebSocket 执行（需要 {_SAFE_WS_PERMISSION_LEVEL} 权限，当前: {reg_level or '未注册'}）",

                            "allowed_permission_level": _SAFE_WS_PERMISSION_LEVEL,

                        }, ensure_ascii=False))

                        continue



                    result = await AgentToolRegistry.execute_tool(tool_name, tool_args)

                    await websocket.send_text(json.dumps({

                        "action": "tool_result",

                        "tool": tool_name,

                        "result": result,

                    }, ensure_ascii=False))



                elif event == "draft_feedback":

                    # 用户草稿反馈：采纳/拒绝（仅记录日志）

                    logger.debug(f"[WebSocket] 草稿反馈: accepted={data.get('accepted', False)}")



                elif event == "action_result":

                    # V15.0: 前端命令执行结果回传 → 唤醒等待中的 Future
                    # 前端 ActionResultEvent 是 {event, commandId, success, data, error} 顶层字段，
                    # 不能只从 payload["data"] 里取（2026-10-24 修复：此前 commandId 恒空导致 8s 超时）。

                    from app.core.frontend_action_tools import resolve_command

                    command_id = msg.get("commandId") or data.get("commandId") or msg.get("command_id", "")

                    if command_id:

                        result_payload = msg.get("data") if "data" in msg else data.get("data")

                        resolve_command(command_id, {

                            "success": msg.get("success", data.get("success", False)),

                            "data": result_payload,

                            "error": msg.get("error", data.get("error")),

                            "elapsed": msg.get("elapsed", data.get("elapsed", 0)),

                        })

                        # Phase 5: 审计记录

                        from app.core.agent_audit import agent_audit

                        agent_audit.record_result(

                            command_id=command_id,

                            success=data.get("success", False),

                            error=data.get("error"),

                            elapsed_ms=data.get("elapsed", 0) * 1000,

                        )

                        logger.debug(f"[WebSocket] action_result 已路由: {command_id}")



                elif event == "confirm_response":

                    # V15.0: 用户确认结果回传

                    command_id = data.get("commandId", "")

                    if command_id:

                        from app.core.frontend_action_tools import resolve_command

                        resolve_command(command_id, {

                            "success": data.get("confirmed", False),

                            "data": {"confirmed": data.get("confirmed", False), "userNote": data.get("userNote")},

                            "error": None if data.get("confirmed") else "用户拒绝执行",

                            "elapsed": 0,

                        })

                        # Phase 5: 审计记录

                        from app.core.agent_audit import agent_audit

                        agent_audit.record_confirm(

                            command_id=command_id,

                            confirmed=data.get("confirmed", False),

                            user_note=data.get("userNote", ""),

                        )

                        logger.debug(f"[WebSocket] confirm_response 已路由: {command_id}")



                elif event == "trust_dialog_response":

                    # V17: TrustDialog 审批结果回传（用户采纳/拒绝/局部应用）

                    dialog_id = data.get("dialog_id", "")

                    action = data.get("action", "")  # accept / reject / partial

                    user_note = data.get("user_note", "")

                    applied_hunks = data.get("applied_hunks", None)



                    if dialog_id:

                        from app.core.trust_dialog import (

                            trust_dialog_manager,

                            DialogState,

                        )



                        # 映射前端动作到 DialogState

                        state_map = {

                            "accept": DialogState.ACCEPTED,

                            "reject": DialogState.REJECTED,

                            "partial": DialogState.PARTIAL,

                        }

                        state = state_map.get(action, DialogState.REJECTED)



                        trust_dialog_manager.resolve(

                            dialog_id=dialog_id,

                            state=state,

                            user_note=user_note,

                            applied_hunks=applied_hunks

                            if state == DialogState.PARTIAL

                            else None,

                        )

                        logger.info(

                            f"[WebSocket] trust_dialog_response 已路由: "

                            f"dialog={dialog_id} action={action}"

                        )



                elif event == "registry_data":

                    # V15.0 Phase 4: 前端注册表快照上报 → 缓存到 FrontendStateCache

                    from app.core.frontend_state_cache import frontend_state_cache

                    pages = data.get("pages", [])

                    if pages:

                        frontend_state_cache.update_registry(pages)

                        logger.debug(f"[WebSocket] registry_data 已缓存: {len(pages)} 页面")



                elif event == "page_state":

                    # V15.0 Phase 4: 前端页面状态上报 → 缓存到 FrontendStateCache

                    from app.core.frontend_state_cache import frontend_state_cache

                    fields = data.get("fields", [])

                    current_page = data.get("currentPage", "")

                    if fields:

                        frontend_state_cache.update_page_state(fields, current_page)

                        logger.debug(f"[WebSocket] page_state 已缓存: page={current_page}, fields={len(fields)}")



            except json.JSONDecodeError:

                pass  # 非 JSON 消息忽略

            except Exception as e:

                logger.warning(f"[WebSocket] 消息处理异常: {e}")



    except WebSocketDisconnect:

        proactive_system.disconnect(websocket)

    except Exception as e:

        logger.warning(f"[WebSocket] 通知通道异常: {e}")

        proactive_system.disconnect(websocket)





@app.on_event("startup")

async def startup_auth_check():

    if not settings.AUTH_SECRET_KEY:

        import secrets

        settings.AUTH_SECRET_KEY = secrets.token_urlsafe(32)

        logger.info(f"[安全] 已自动生成设备密钥: {settings.AUTH_SECRET_KEY[:8]}...（请妥善保管）")

    if settings.AUTH_ENABLED:

        logger.info("[安全] 鉴权已启用 — 所有非白名单接口需要 Bearer token")

    else:

        logger.info("[安全] 鉴权未启用 — 如需启用请设置 AUTH_ENABLED=true")





if __name__ == "__main__":

    import uvicorn

    # 安全策略：默认仅监听本地回环，禁止局域网暴露

    _host = settings.HOST if settings.DEBUG else "127.0.0.1"

    if settings.DEBUG:

        logger.warning("[安全警告] DEBUG 模式已启用 — 仅限开发环境使用，生产部署前务必设置 DEBUG=false")

    if _host == "0.0.0.0":

        logger.warning("[安全警告] HOST 绑定为 0.0.0.0 — 服务将对局域网所有设备可见，请确保已配置鉴权")

    logger.info(f"[启动] 绑定地址: {_host}:{settings.PORT}")

    uvicorn.run(

        "app.main:app",

        host=_host,

        port=settings.PORT,

        reload=settings.DEBUG,

        log_level="info"

    )


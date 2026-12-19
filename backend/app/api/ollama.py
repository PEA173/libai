"""
Ollama 集成 API 路由
- /status: 主动检测并按需启动内置 Ollama（含温控就绪等待）
- /scan: 一键扫描 GGUF 并注册（CWD 相对路径，绕过中文路径 Bug）
- /register: 单文件注册
- /test: 模型连通性测试
- /engines: 两套本地运行时的只读状态快照（含 gpu_layers / flash_attn / last_benchmark）
- /benchmark: 对**已在运行**的引擎实测 tokens/s（不会为测速启动引擎）
"""

from fastapi import APIRouter, Depends

from app.middleware.auth import require_destructive_auth
from pydantic import BaseModel
from typing import Dict, Optional
import os
import sys
import hashlib
import logging
import asyncio
import threading
import time
import subprocess
import httpx
import json
import shutil

from app.core import locality

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Ollama 集成"])


def normalize_model_name(name: str) -> str:
    """标准化模型名称用于比较：去除特殊字符、转小写"""
    import re
    return re.sub(r'[^a-z0-9]', '', name.lower().replace(':latest', ''))


def _ollama_base_url() -> str:
    """从统一 Runtime 配置读取 Ollama endpoint（PHASE 5-F：禁止业务层硬编码）"""
    try:
        from app.core.llm_helper import get_runtime_base_url
        return get_runtime_base_url("ollama").rstrip("/")
    except Exception:
        return "http://127.0.0.1:11434"


def _ollama_host_port() -> str:
    """从统一 Runtime 配置读取 Ollama host:port（用于 OLLAMA_HOST 环境变量）"""
    try:
        from app.core.llm_helper import get_runtime_config
        cfg = get_runtime_config("ollama")
        host = cfg.get("host", "127.0.0.1")
        port = cfg.get("port", 11434)
        return f"{host}:{port}"
    except Exception:
        return "127.0.0.1:11434"


def cleanup_orphaned_model_config(
    gguf_source_dir: str,
    installed_ollama_models: Optional[list] = None,
) -> int:
    """
    清理 model_config.json 中所有「文件已不存在 / Ollama 引擎中未安装」的本地模型条目。
    当用户手动删除 GGUF 文件、或切换内置 Ollama 后残留旧模型卡片（如 qwen2.5:latest）时，自动修复不一致。
    仅在 installed_ollama_models 非 None（引擎确认在线）时才清理带冒号的 Ollama 服务模型，离线不误删。
    返回清理的条目数。
    """
    try:
        from app.core.llm_helper import load_model_config, save_model_config
        config = load_model_config()
        models = list(config.get("models", []))
        local_models = list(config.get("local_models", []))

        # 收集所有存在的 GGUF 文件路径（递归最多 4 层）
        existing_paths = set()
        existing_norms = set()
        if os.path.isdir(gguf_source_dir):
            base_depth = gguf_source_dir.rstrip(os.sep).count(os.sep)
            for root, dirs, files in os.walk(gguf_source_dir):
                depth = root.rstrip(os.sep).count(os.sep) - base_depth
                dirs[:] = [d for d in dirs if d.lower() not in ("blobs", "manifests", ".git", "__pycache__")]
                if depth >= 4:
                    dirs[:] = []
                for f in files:
                    if f.lower().endswith(".gguf"):
                        fpath = os.path.normpath(os.path.join(root, f))
                        existing_paths.add(fpath)
                        existing_norms.add(normalize_model_name(f.replace(".gguf", "")))

        installed_norms = (
            {normalize_model_name(str(x)) for x in installed_ollama_models if x}
            if installed_ollama_models is not None
            else None
        )

        # 清理 models 列表：移除 provider 为 local/ollama 且无对应 GGUF / 未在运行引擎中安装的幽灵条目
        cleaned_models = []
        removed_model_ids = set()
        for m in models:
            provider = m.get("provider", "")
            if provider in ("local", "ollama"):
                mid = normalize_model_name(m.get("id", ""))
                m_model_norm = normalize_model_name(str(m.get("modelId") or m.get("name") or ""))
                raw_id = str(m.get("id", ""))
                is_service_model = provider == "ollama" and (
                    ":" in raw_id or raw_id.startswith("ollama-")
                )
                if is_service_model:
                    if installed_norms is not None:
                        in_engine = (mid in installed_norms) or (bool(m_model_norm) and m_model_norm in installed_norms)
                        in_disk = (mid in existing_norms) or (bool(m_model_norm) and m_model_norm in existing_norms)
                        if not in_engine and not in_disk:
                            removed_model_ids.add(m.get("id", ""))
                            continue
                elif mid not in existing_norms:
                    removed_model_ids.add(m.get("id", ""))
                    continue
            cleaned_models.append(m)

        # 清理 local_models 列表：移除 path 不存在的条目
        cleaned_local = []
        for lm in local_models:
            lm_path = lm.get("path", "")
            if lm_path and os.path.normpath(lm_path) not in existing_paths:
                continue
            cleaned_local.append(lm)

        removed = (len(models) - len(cleaned_models)) + (len(local_models) - len(cleaned_local))
        if removed > 0:
            config["models"] = cleaned_models
            config["local_models"] = cleaned_local
            # 防幽灵默认：被清理的模型若仍被 defaultModelId/activeModelId 引用，同步重置
            for key in ("defaultModelId", "activeModelId"):
                cur = config.get(key, "")
                if cur and cur in removed_model_ids:
                    config[key] = ""
                    logger.info(f"[Config自愈] 默认模型 {cur} 已被清理，{key} 重置为空")
            save_model_config(config)
            if removed_model_ids:
                logger.info(f"[Config自愈] 清理了 {len(removed_model_ids)} 个孤立模型卡片: {removed_model_ids}")
            logger.info(f"[Config自愈] 共清理 {removed} 个孤立条目")
        return removed
    except Exception as e:
        logger.warning(f"[Config自愈] 清理失败: {e}")
        return 0


class RegisterRequest(BaseModel):
    gguf_path: str
    model_name: Optional[str] = None


class TestModelRequest(BaseModel):
    model_name: Optional[str] = None
    gguf_path: Optional[str] = None


class ScanRequest(BaseModel):
    models_dir: Optional[str] = None


async def _detect_system_ollama_models_dir() -> Optional[str]:
    """
    检测系统安装的 Ollama 的 models 目录。
    当系统 Ollama 占用端口 11434 时，扫描注册需要写入其目录。
    """
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # 获取所有 ollama.exe 进程的路径
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq ollama.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=5, creationflags=creationflags,
        )
        if result.returncode != 0:
            return None

        # 系统安装路径特征
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        system_ollama_dir = os.path.join(local_app_data, "Programs", "Ollama")
        # 系统 Ollama 的默认 models 目录
        system_models_dir = os.path.join(os.path.expanduser("~"), ".ollama", "models")

        for line in result.stdout.strip().split("\n"):
            line = line.strip()
            if not line or "ollama.exe" not in line.lower():
                continue
            parts = line.replace('"', "").split(",")
            if len(parts) < 2:
                continue
            try:
                pid = int(parts[1])
            except ValueError:
                continue
            # 获取进程路径
            try:
                path_result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     f"(Get-Process -Id {pid}).Path"],
                    capture_output=True, text=True, timeout=3, creationflags=creationflags,
                )
                exe_path = path_result.stdout.strip()
            except Exception:
                exe_path = ""
            # 系统 Ollama 路径匹配
            if exe_path and system_ollama_dir.lower() in exe_path.lower():
                if os.path.isdir(system_models_dir):
                    return system_models_dir
    except Exception as e:
        logger.debug(f"[Ollama] 检测系统 Ollama 目录异常: {e}")
    return None


class UnloadModelRequest(BaseModel):
    model_name: str
    base_url: str = ""  # 为空时使用统一 Runtime 配置的 Ollama endpoint


@router.post("/ollama/unload")
async def unload_ollama_model_endpoint(req: UnloadModelRequest):
    """
    卸载 Ollama 模型，释放显存。
    通过发送 keep_alive=0 的空请求实现。
    """
    import httpx
    try:
        base = req.base_url or _ollama_base_url()
        async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
            resp = await client.post(
                f"{base}/api/generate",
                json={"model": req.model_name, "prompt": "", "stream": False, "keep_alive": 0},
            )
            logger.info(f"[Ollama] 卸载模型 {req.model_name}: HTTP {resp.status_code}")
            if resp.status_code == 200:
                return {"success": True, "msg": f"模型 {req.model_name} 已卸载，显存已释放"}
            else:
                return {"success": False, "msg": f"Ollama 返回 HTTP {resp.status_code}: {resp.text[:200]}"}
    except httpx.ConnectError:
        return {"success": False, "msg": "无法连接 Ollama 引擎，请确认 Ollama 正在运行"}
    except Exception as e:
        logger.warning(f"[Ollama] 卸载模型 {req.model_name} 时出错: {e}")
        return {"success": False, "msg": f"卸载失败: {str(e)}"}


@router.post("/ollama/start")
async def start_ollama_service():
    """手动拉起本地 Ollama 服务"""
    import os
    from app.core.ollama_manager import BINARY_SOURCE_MISSING, get_manager
    mgr = get_manager()
    if await mgr.is_ollama_responding(use_cache=False):
        return {
            "code": 0,
            "success": True,
            "binary_source": mgr.binary_source,
            "message": "本地模型引擎已就绪",
        }
    if mgr.binary_source == BINARY_SOURCE_MISSING or not os.path.isfile(mgr.binary_path):
        return {
            "code": 0,
            "success": False,
            "binary_source": BINARY_SOURCE_MISSING,
            "message": "未检测到本地 Ollama 引擎，请先安装 Ollama 后再启动",
        }
    started = await mgr.start_service()
    is_up = False
    if started:
        for _ in range(8):
            if await mgr.is_ollama_responding(use_cache=False):
                is_up = True
                break
            await asyncio.sleep(0.8)
    return {
        "code": 0,
        "success": is_up,
        "binary_source": mgr.binary_source,
        "message": "本地模型引擎已就绪" if is_up else "拉起超时：本地引擎未就绪，请稍后再试",
    }


@router.get("/ollama/status")
async def get_ollama_status():
    """
    获取 Ollama 状态：主动确保内置引擎已启动，再返回诊断信息。
    带状态缓存 + 模型列表缓存，秒级响应。
    """
    from app.core.ollama_manager import get_manager

    mgr = get_manager()

    # 快速路径：已确认运行中（5 秒缓存），直接返回
    already_running = await mgr.is_ollama_responding(use_cache=True)

    if not already_running:
        # 仅在未运行时才尝试拉起
        await mgr.start_service()
        # 短暂等待（最多 3 秒），仅在进程刚拉起时
        elapsed = time.monotonic() - mgr._started_at if mgr._started_at else 999
        if elapsed < 10:
            for _ in range(3):
                if await mgr.is_ollama_responding(use_cache=False):
                    break
                await asyncio.sleep(1.0)

    # 收集诊断
    diagnostic = await mgr.health_check()

    # 拉取已注册模型列表（带 30 秒缓存）
    models = []
    running_models = []
    if diagnostic["is_running"]:
        models = await mgr.get_models_cached()
        # 正式打包版完全与系统/开发版隔离：models/ 为空时不回落去读系统 Ollama 列表
        is_packaged_env = os.environ.get("LIZUI_PACKAGED") == "1" or getattr(sys, "frozen", False)
        if not models and not is_packaged_env:
            try:
                system_ollama = os.path.join(
                    os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"
                )
                if not os.path.isfile(system_ollama):
                    system_ollama = "ollama"
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                env = os.environ.copy()
                env["OLLAMA_HOST"] = _ollama_host_port()
                result = subprocess.run(
                    [system_ollama, "list"],
                    capture_output=True, text=True, timeout=10,
                    creationflags=creationflags, env=env,
                )
                if result.returncode == 0:
                    # 解析 "NAME    ID    SIZE    MODIFIED" 格式的输出
                    for line in result.stdout.strip().split("\n"):
                        line = line.strip()
                        if not line or line.startswith("NAME"):
                            continue
                        parts = line.split()
                        if parts:
                            model_name = parts[0]
                            if model_name and ":" not in model_name:
                                model_name = model_name + ":latest"
                            models.append(model_name)
            except Exception as exc:
                logger.debug("[Ollama] Suppressed: %s", exc)
        # 探测当前物理驻留显存/内存的活跃模型
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                res_ps = await client.get(f"{mgr.base_url}/api/ps")
                if res_ps.status_code == 200:
                    running_models = [m["name"].split(":")[0] for m in res_ps.json().get("models", [])]
        except Exception as exc:
            logger.debug("[Ollama] Suppressed: %s", exc)

    return {
        "code": 0,
        "success": True,
        "is_running": diagnostic["is_running"],
        "data": {
            "is_running": diagnostic["is_running"],
            "is_embedded": diagnostic["is_embedded"],
            "pid": diagnostic["pid"],
            "url": mgr.base_url,
            "port": mgr.port,
            "models": models,
            "running_models": running_models,
            "model_count": len(models),
            "models_dir": diagnostic["models_dir"],
            "models_dir_in_app_dir": diagnostic.get("models_dir_in_app_dir", False),
            "app_dir": diagnostic.get("app_dir", ""),
        },
    }


# 注册任务看板（内存中维护，前端轮询用）
_register_tasks: Dict[str, Dict] = {}


@router.post("/ollama/register")
async def register_to_ollama(request: RegisterRequest):
    """将单个 GGUF 文件注册到 Ollama（后台执行，立即返回）"""
    from pathlib import Path

    gguf_path = request.gguf_path

    # 如果传入的只是文件名（不含路径），自动拼接 models 目录的完整路径
    if gguf_path and not os.path.sep in gguf_path and "/" not in gguf_path:
        from app.core.ollama_manager import get_manager as _get_mgr
        full_path = os.path.join(_get_mgr().models_dir, gguf_path)
        if os.path.exists(full_path):
            gguf_path = full_path

    gguf_path = os.path.abspath(gguf_path)
    if not os.path.exists(gguf_path):
        return {"code": 404, "success": False, "message": f"文件不存在: {gguf_path}", "data": {}}

    model_name = request.model_name
    if not model_name:
        model_name = Path(gguf_path).stem
    # 规范化模型名：仅替换下划线/空格为连字符，保留斜杠（Ollama 命名空间分隔符）
    model_name = model_name.replace(" ", "-").replace("_", "-").replace("(", "").replace(")", "")

    # 如果已有任务在运行，直接返回
    if model_name in _register_tasks and _register_tasks[model_name]["status"] == "running":
        return {"code": 200, "success": True, "message": f"模型 {model_name} 正在注册中...", "data": {"model_name": model_name, "status": "running"}}

    # 启动后台注册任务（独立线程，不阻塞事件循环）
    _register_tasks[model_name] = {"status": "running", "message": "正在注册...", "progress": 0, "stage": "初始化"}
    thread = threading.Thread(target=_do_register_sync, args=(model_name, gguf_path), daemon=True)
    thread.start()

    return {"code": 200, "success": True, "message": f"模型 {model_name} 注册任务已启动", "data": {"model_name": model_name, "status": "running"}}


def _do_register_sync(model_name: str, gguf_path: str):
    """后台执行注册（独立线程运行）：手动构建 Ollama 模型目录，绕过 llama-quantize 兼容性问题"""
    logger.info(f"[Ollama] _do_register_sync 启动: {model_name} <- {gguf_path}")
    try:
        # 1. 检查 Ollama 是否在运行（同步 HTTP 请求）
        try:
            import urllib.request
            req = urllib.request.Request(f"{_ollama_base_url()}/api/tags")
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status != 200:
                    raise Exception("Ollama not responding")
        except Exception as e:
            _register_tasks[model_name] = {"status": "failed", "message": f"Ollama 服务未运行: {str(e)[:100]}", "progress": 0, "stage": "失败"}
            logger.error(f"[Ollama] _do_register_sync 失败: Ollama 未运行 - {e}")
            return

        # 2. 检查文件是否存在
        if not os.path.isfile(gguf_path):
            _register_tasks[model_name] = {"status": "failed", "message": f"GGUF 文件不存在: {gguf_path}", "progress": 0, "stage": "失败"}
            logger.error(f"[Ollama] _do_register_sync 失败: 文件不存在 - {gguf_path}")
            return

        # 3. 合并哈希 + 首次复制：一次读取同时做 SHA256 和写入 local_gguf blobs
        # 优化前：3 次全文件读取（哈希 1 次 + 复制 2 次），约 40GB I/O
        # 优化后：1 次读取即完成哈希 + 首次复制，第二次复制用硬链接（瞬时）
        ollama_base = os.path.join(os.path.expanduser("~"), ".ollama", "models")
        ollama_models = os.path.join(ollama_base, "local_gguf")
        blobs_dir = os.path.join(ollama_models, "blobs")
        std_blobs_dir = os.path.join(ollama_base, "blobs")
        os.makedirs(blobs_dir, exist_ok=True)

        file_size = os.path.getsize(gguf_path)
        logger.info(f"[Ollama] 注册 GGUF (边哈希边写入): {gguf_path} ({file_size / 1e9:.2f} GB)")
        _register_tasks[model_name].update({"progress": 2, "stage": "计算哈希并复制文件", "message": "正在复制模型文件..."})

        sha256 = hashlib.sha256()
        blob_path = os.path.join(blobs_dir, "_temp_blob")
        copied = 0
        last_report = 0
        with open(gguf_path, "rb") as src, open(blob_path, "wb") as dst:
            while True:
                chunk = src.read(8 * 1024 * 1024)
                if not chunk:
                    break
                sha256.update(chunk)
                dst.write(chunk)
                copied += len(chunk)
                # 进度映射：2% → 65%（文件复制占大头）
                pct = 2 + int(copied / file_size * 63) if file_size > 0 else 65
                if pct - last_report >= 3:  # 每 3% 上报一次，减少锁竞争
                    _register_tasks[model_name].update({"progress": pct})
                    last_report = pct
        gguf_hash = sha256.hexdigest()
        logger.info(f"[Ollama] GGUF SHA256: {gguf_hash} (已写入 {copied / 1e9:.2f} GB)")
        _register_tasks[model_name].update({"progress": 65, "stage": "建立文件链接", "message": "正在建立文件链接..."})

        # 重命名临时文件为正式 blob 名
        final_blob_path = os.path.join(blobs_dir, f"sha256-{gguf_hash}")
        if os.path.exists(final_blob_path):
            os.remove(blob_path)  # 删除多余的临时文件
            logger.info(f"[Ollama] GGUF blob 已存在: {gguf_hash}")
        else:
            os.rename(blob_path, final_blob_path)
            logger.info(f"[Ollama] 写入完成: {final_blob_path}")

        # 标准 blobs 目录：优先硬链接（瞬时），失败则回退到复制
        os.makedirs(std_blobs_dir, exist_ok=True)
        std_blob_path = os.path.join(std_blobs_dir, f"sha256-{gguf_hash}")
        if not os.path.exists(std_blob_path):
            try:
                os.link(final_blob_path, std_blob_path)
                logger.info(f"[Ollama] 硬链接到标准 blobs: {std_blob_path}")
            except OSError:
                logger.info(f"[Ollama] 硬链接失败，回退到复制: {std_blob_path}")
                shutil.copy2(final_blob_path, std_blob_path)
                logger.info(f"[Ollama] 复制完成: {std_blob_path}")
        else:
            logger.info(f"[Ollama] 标准 blobs 已存在: {gguf_hash}")

        # 4. 创建 config / template / system / params 元数据
        _register_tasks[model_name].update({"progress": 75, "stage": "创建模型元数据", "message": "正在创建模型元数据..."})
        config = {
            "model_format": "gguf",
            "model_family": "llama",
            "model_families": ["llama"],
            "model_type": "GGUF",
            "file_type": "Q4_K_M",
            "architecture": "amd64",
            "os": "windows",
        }
        config_json = json.dumps(config)
        config_hash = hashlib.sha256(config_json.encode()).hexdigest()

        template = "{{ .Prompt }}"
        template_hash = hashlib.sha256(template.encode()).hexdigest()

        system = ""
        system_hash = hashlib.sha256(system.encode()).hexdigest()

        params = json.dumps({"num_gpu": 999})  # 强制所有层加载到 GPU
        params_hash = hashlib.sha256(params.encode()).hexdigest()

        for content, h in [
            (config_json, config_hash),
            (template, template_hash),
            (system, system_hash),
            (params, params_hash),
        ]:
            # 写入 local_gguf blobs
            p = os.path.join(blobs_dir, f"sha256-{h}")
            if not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as fp:
                    fp.write(content)
            # 同时写入标准 blobs
            sp = os.path.join(std_blobs_dir, f"sha256-{h}")
            if not os.path.exists(sp):
                os.makedirs(std_blobs_dir, exist_ok=True)
                with open(sp, "w", encoding="utf-8") as fp:
                    fp.write(content)

        # 5. 创建 manifest（同时在 local_gguf 和标准目录）
        _register_tasks[model_name].update({"progress": 85, "stage": "创建模型清单", "message": "正在创建模型清单..."})
        # 解析命名空间与标签：支持 "namespace/model:tag" 或 "model:tag" 格式（Ollama 标准命名规则）
        raw_name = model_name
        tag = "latest"
        if ":" in raw_name:
            raw_name, tag = raw_name.split(":", 1)

        if "/" in raw_name:
            ns, name_part = raw_name.split("/", 1)
        else:
            ns, name_part = "library", raw_name

        for base_dir in [ollama_models, ollama_base]:
            manifests_dir = os.path.join(base_dir, "manifests", "registry.ollama.ai", ns, name_part)
            os.makedirs(manifests_dir, exist_ok=True)

            manifest = {
                "schemaVersion": 2,
                "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
                "config": {
                    "mediaType": "application/vnd.docker.container.image.v1+json",
                    "digest": f"sha256:{config_hash}",
                    "size": len(config_json),
                },
                "layers": [
                    {"mediaType": "application/vnd.ollama.image.model", "digest": f"sha256:{gguf_hash}", "size": file_size},
                    {"mediaType": "application/vnd.ollama.image.template", "digest": f"sha256:{template_hash}", "size": len(template)},
                    {"mediaType": "application/vnd.ollama.image.system", "digest": f"sha256:{system_hash}", "size": len(system)},
                    {"mediaType": "application/vnd.ollama.image.params", "digest": f"sha256:{params_hash}", "size": len(params)},
                ],
            }

            # 写入指定 tag 和 latest（兼容默认查找）
            for t in set([tag, "latest"]):
                manifest_path = os.path.join(manifests_dir, t)
                with open(manifest_path, "w", encoding="utf-8") as f:
                    json.dump(manifest, f)

        _register_tasks[model_name] = {"status": "done", "message": "注册成功", "progress": 100, "stage": "完成"}
        logger.info(f"[Ollama] 手动注册成功: {model_name} (hash={gguf_hash[:12]}...)")

        # 失效缓存，让 Ollama 重新加载模型列表
        from app.core.ollama_manager import get_manager
        get_manager().invalidate_cache()

        # 6. 自动同步 model_config.json：确保模型卡片立即可用
        try:
            from app.core.llm_helper import load_model_config, save_model_config
            config = load_model_config()
            models = config.get("models", [])
            # 标准化 model_name（去掉 :latest 后缀）
            clean_name = model_name.replace(":latest", "") if model_name.endswith(":latest") else model_name
            existing_ids = {m.get("id", "") for m in models}
            if clean_name not in existing_ids:
                from app.core.llm_helper import _is_vision_model_name
                caps = ["chat", "image"] if _is_vision_model_name(clean_name) else ["chat"]
                models.append({
                    "id": clean_name,
                    "name": clean_name,
                    "provider": "ollama",
                    "modelId": clean_name,
                    "baseUrl": _ollama_base_url(),
                    "apiKey": "ollama",
                    "maxTokens": 1024,
                    "temperature": 0.7,
                    "capabilities": caps,
                })
                config["models"] = models
                save_model_config(config)
                logger.info(f"[Ollama] 已同步模型卡片到 model_config.json: {clean_name} (capabilities={caps})")
        except Exception as sync_err:
            logger.warning(f"[Ollama] 同步 model_config.json 失败（非致命）: {sync_err}")

    except Exception as e:
        import traceback
        error_detail = f"{traceback.format_exc()}"
        _register_tasks[model_name] = {"status": "failed", "message": f"注册失败: {str(e)[:200]}", "progress": 0, "stage": "失败"}
        logger.error(f"[Ollama] 注册异常: {model_name} - {error_detail}")


@router.get("/ollama/register-status")
async def get_register_status(model_name: str = ""):
    """查询模型注册状态"""
    if model_name:
        task = _register_tasks.get(model_name)
        if task:
            return {"success": True, "data": {"model_name": model_name, **task}}
        return {"success": True, "data": {"model_name": model_name, "status": "idle"}}
    return {"success": True, "data": _register_tasks}


async def _register_via_cli(model_name: str, gguf_path: str) -> bool:
    """回退方案：用系统 ollama CLI + Modelfile 注册 GGUF 模型。"""
    import tempfile
    ollama_cli = os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"
    )
    if not os.path.isfile(ollama_cli):
        ollama_cli = "ollama"

    safe_path = gguf_path.replace("\\", "/")
    modelfile_content = f"FROM {safe_path}\n"
    try:
        # Modelfile 落点固定在软件目录内（审计 A9）
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".Modelfile", delete=False, encoding="utf-8",
            dir=str(locality.tmp_dir()),
        ) as f:
            f.write(modelfile_content)
            modelfile_path = f.name
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        # 确保 CLI 连接到正确的 Ollama 实例
        env = locality.child_env()  # C9：子进程 TMP/TEMP 也改道到软件目录内
        env["OLLAMA_HOST"] = _ollama_host_port()
        # 使用系统 Ollama 默认的 models 目录
        system_models_dir = os.path.join(os.path.expanduser("~"), ".ollama", "models")
        if os.path.isdir(system_models_dir):
            env["OLLAMA_MODELS"] = system_models_dir

        proc = subprocess.run(
            [ollama_cli, "create", model_name, "-f", modelfile_path],
            capture_output=True, text=True, timeout=600, creationflags=creationflags, env=env,
        )
        os.unlink(modelfile_path)
        if proc.returncode == 0:
            logger.info(f"[Ollama] CLI 注册成功: {model_name}")
            return True
        else:
            logger.warning(f"[Ollama] CLI 注册失败: {proc.stderr[:200]}")
            return False
    except Exception as e:
        logger.warning(f"[Ollama] CLI 注册异常: {e}")
        return False


@router.post("/ollama/scan")
async def scan_and_register(request: ScanRequest = None):
    """
    一键扫描 data/models 目录并注册所有 GGUF 文件到内置 Ollama。
    支持幂等：已注册的模型自动跳过。
    """
    from app.core.ollama_manager import get_manager

    mgr = get_manager()

    # 确保引擎已启动
    await mgr.start_service()

    diagnostic = await mgr.health_check()
    if not diagnostic["is_running"]:
        return {
            "code": 500,
            "success": False,
            "message": "无法启动 Ollama 引擎，无法进行扫描注册",
        }

    # 检测当前运行的 ollama 是否为系统 ollama（非内嵌）
    # 如果是，则用系统 CLI 注册，确保注册写入系统 ollama 的目录
    _is_system_ollama = not diagnostic.get("is_embedded", False)

    # 确定扫描目录（GGUF 源文件目录）
    models_dir = mgr.models_dir
    if request and request.models_dir:
        models_dir = request.models_dir

    if not os.path.exists(models_dir):
        os.makedirs(models_dir, exist_ok=True)
        return {
            "code": 0,
            "success": True,
            "message": "模型目录已创建，目前为空。请将 .gguf 文件放至该目录后重新扫描。",
            "data": {"success_count": 0, "fail_count": 0, "results": []},
        }

    # 预取已注册模型（按名字 + digest 双重去重）
    existing_models = set()
    existing_digests = set()
    try:
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            res = await client.get(f"{mgr.base_url}/api/tags")
            if res.status_code == 200:
                for m in res.json().get("models", []):
                    existing_models.add(m["name"].split(":")[0])
                    if m.get("digest"):
                        existing_digests.add(m["digest"])
    except Exception as exc:
        logger.debug("[Ollama] Suppressed: %s", exc)

    results = []
    success_count = 0
    fail_count = 0

    for file in os.listdir(models_dir):
        if not file.lower().endswith(".gguf"):
            continue

        gguf_path = os.path.join(models_dir, file)
        model_name = (
            os.path.splitext(file)[0]
            .lower()
            .replace(" ", "-")
            .replace("_", "-")
        )
        # Ollama 模型名只允许字母数字横线，去除括号等特殊字符
        safe_model_name = model_name.replace("(", "").replace(")", "")

        # 幂等跳过（按名字）
        if safe_model_name in existing_models:
            results.append({
                "file": file,
                "model_name": model_name,
                "status": "skipped",
                "reason": "已注册",
            })
            success_count += 1
            continue

        try:
            abs_path = os.path.abspath(gguf_path)

            # 系统 ollama 场景：直接用 CLI 注册（确保写入系统 ollama 的目录）
            if _is_system_ollama:
                cli_ok = await _register_via_cli(safe_model_name, abs_path)
                if cli_ok:
                    results.append({
                        "file": file,
                        "model_name": safe_model_name,
                        "status": "success",
                    })
                    success_count += 1
                    mgr.invalidate_cache()
                else:
                    results.append({
                        "file": file,
                        "model_name": safe_model_name,
                        "status": "failed",
                        "reason": "CLI 注册失败",
                    })
                    fail_count += 1
                continue

            # 内嵌 ollama 场景：用 API + blob 硬链接
            sha = hashlib.sha256()
            with open(abs_path, "rb") as f:
                while True:
                    chunk = f.read(8 * 1024 * 1024)
                    if not chunk:
                        break
                    sha.update(chunk)
            digest = sha.hexdigest()
            blob_name = f"sha256-{digest}"

            if digest in existing_digests:
                results.append({
                    "file": file,
                    "model_name": safe_model_name,
                    "status": "skipped",
                    "reason": "digest 已存在",
                })
                success_count += 1
                continue

            blobs_dir = os.path.join(str(mgr.models_dir), "blobs")
            os.makedirs(blobs_dir, exist_ok=True)
            blob_path = os.path.join(blobs_dir, blob_name)

            if not os.path.exists(blob_path):
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                result = subprocess.run(
                    ["cmd", "/c", "mklink", "/H", blob_path, abs_path],
                    capture_output=True, creationflags=creationflags,
                )
                if not os.path.exists(blob_path):
                    subprocess.run(
                        ["cmd", "/c", "mklink", blob_path, abs_path],
                        capture_output=True, creationflags=creationflags,
                    )

            async with httpx.AsyncClient(timeout=600.0, trust_env=False) as client:
                payload = {
                    "model": safe_model_name,
                    "files": {"model.gguf": blob_name},
                    "stream": False,
                }
                res = await client.post(
                    f"{mgr.base_url}/api/create", json=payload
                )

                if res.status_code == 200:
                    results.append({
                        "file": file,
                        "model_name": safe_model_name,
                        "status": "success",
                    })
                    success_count += 1
                    mgr.invalidate_cache()
                else:
                    error_msg = res.json().get("error", "未知错误")
                    if "llama-quantize" in error_msg or "validate GGUF" in error_msg:
                        cli_ok = await _register_via_cli(safe_model_name, abs_path)
                        if cli_ok:
                            results.append({
                                "file": file,
                                "model_name": safe_model_name,
                                "status": "success",
                                "note": "via CLI fallback",
                            })
                            success_count += 1
                            mgr.invalidate_cache()
                            continue
                    results.append({
                        "file": file,
                        "model_name": safe_model_name,
                        "status": "failed",
                        "reason": f"Ollama 拒绝: {error_msg}",
                    })
                    fail_count += 1
        except Exception as e:
            results.append({
                "file": file,
                "model_name": safe_model_name,
                "status": "failed",
                "reason": str(e)[:200],
            })
            fail_count += 1

    return {
        "code": 0,
        "success": True,
        "message": f"扫描完成：成功 {success_count} 个, 失败 {fail_count} 个",
        "data": {
            "results": results,
            "success_count": success_count,
            "fail_count": fail_count,
        },
    }


@router.post("/ollama/test")
async def test_ollama_model(request: TestModelRequest):
    """测试 Ollama 中的模型是否可用"""
    import time
    from app.core.ollama_manager import get_manager

    mgr = get_manager()
    await mgr.start_service()

    model_name = (request.model_name or "").strip()
    if not model_name and request.gguf_path:
        model_name = os.path.splitext(os.path.basename(request.gguf_path))[0]
    if not model_name:
        return {
            "code": 400,
            "success": False,
            "message": "请提供需要测试的模型名称",
            "data": {},
        }

    try:
        start_time = time.perf_counter()

        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
            resp = await client.post(
                f"{_ollama_base_url()}/v1/chat/completions",
                json={
                    "model": model_name,
                    "messages": [{"role": "user", "content": "."}],
                    "max_tokens": 1,
                    "temperature": 0.1,
                },
            )

            latency_ms = int((time.perf_counter() - start_time) * 1000)

            if resp.status_code == 200:
                return {
                    "code": 0,
                    "success": True,
                    "message": "连接正常",
                    "data": {"latency_ms": latency_ms},
                }
            else:
                return {
                    "code": 500,
                    "success": False,
                    "message": f"HTTP {resp.status_code}",
                    "data": {"latency_ms": latency_ms},
                }

    except httpx.TimeoutException:
        return {"code": 500, "success": False, "message": "连接超时", "data": {"latency_ms": 0}}
    except Exception as e:
        return {"code": 500, "success": False, "message": str(e)[:200], "data": {"latency_ms": 0}}


# ============================================================
# 本地模型深度诊断 /ollama/diagnose
# ============================================================

class LocalDiagnoseRequest(BaseModel):
    model_name: str


@router.post("/ollama/diagnose")
async def diagnose_local_model(payload: LocalDiagnoseRequest):
    """
    本地模型专属深度诊断：引擎状态、文件注册、显存驻留、GPU/CPU 推理核心。
    利用 /api/tags + /api/ps 探测硬件物理状态。
    """
    from app.core.ollama_manager import get_manager
    from app.services.ai_helper import parse_llm_exception

    import re as _re

    mgr = get_manager()
    url = mgr.base_url
    model_name = payload.model_name

    # 归一化模型名用于匹配
    def _norm(name: str) -> str:
        _m = name.lower().split(":")[0].replace("_", "-").rstrip("-")
        _m = _re.sub(r'[^a-z0-9.-]', '', _m)
        return _re.sub(r'-{2,}', '-', _m).rstrip('-')

    query_norm = _norm(model_name)

    diagnostics = {
        "engine_status": "offline",
        "model_registered": "unregistered",
        "vram_status": "未载入 (冷启动)",
        "processor": "Unknown",
        "size_on_disk": "0 GB",
        "error_msg": "",
    }

    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        # 1. 探测引擎端口
        try:
            res_tags = await client.get(f"{url}/api/tags")
            if res_tags.status_code == 200:
                diagnostics["engine_status"] = "online"
                models = res_tags.json().get("models", [])
                for m in models:
                    if _norm(m["name"]) == query_norm:
                        diagnostics["model_registered"] = "registered"
                        diagnostics["size_on_disk"] = f"{round(m['size'] / (1024**3), 2)} GB"
                        break
        except Exception as e:
            diagnostics["error_msg"] = parse_llm_exception(e, provider="ollama")

        # 2. 探测显存驻留与处理器核心
        try:
            res_ps = await client.get(f"{url}/api/ps")
            if res_ps.status_code == 200:
                running = res_ps.json().get("models", [])
                for m in running:
                    if _norm(m["name"]) == query_norm:
                        diagnostics["vram_status"] = "已驻留显存 (热启动)"
                        size = m.get("size", 0)
                        vram = m.get("size_vram", 0)
                        if vram == 0:
                            diagnostics["processor"] = "100% CPU (显存不足)"
                        elif vram >= size:
                            diagnostics["processor"] = "100% GPU (完全显卡加速)"
                        else:
                            cpu_pct = round((size - vram) / size * 100)
                            diagnostics["processor"] = f"混合: {100 - cpu_pct}% GPU / {cpu_pct}% CPU"
                        break
        except Exception as exc:
            logger.debug("[Ollama] Suppressed: %s", exc)

    ok = diagnostics["engine_status"] == "online" and diagnostics["model_registered"] == "registered"
    msg = "本地模型诊断通过" if ok else (diagnostics["error_msg"] or "模型未注册或引擎离线")

    return {
        "code": 0 if ok else 1,
        "success": ok,
        "message": msg,
        "diagnostics": diagnostics,
    }


# ============================================================
# 全网 GGUF 模型远程检索
# ============================================================

class ModelSearchRequest(BaseModel):
    query: str
    limit: int = 5


@router.post("/ollama/remote-search")
async def remote_gguf_model_search(payload: ModelSearchRequest):
    """
    [Ollama 远程模型自适应检索]
    自动在 HuggingFace 和 ModelScope 检索 GGUF，并与用户当前硬件执行匹配评估。
    """
    from app.services.model_recommend_engine import ModelSearchEngine

    if not payload.query.strip():
        return {"code": 0, "success": True, "data": [], "relaxed": False, "terms": []}

    limit = max(1, min(int(payload.limit or 5), 20))
    ranked = await ModelSearchEngine.search_gguf_models(payload.query, limit)
    # data 仍是列表（老前端照旧能读）；relaxed/terms/matches/match_score 同层带出，
    # 前端据此提示「已放宽匹配」并把命中词高亮。
    return {
        "code": 0,
        "success": True,
        "data": ranked["results"],
        "relaxed": ranked["relaxed"],
        "terms": ranked["terms"],
        "query": ranked["query"],
    }


# ============================================================
# 本地模型文件管理
# ============================================================

class DeleteLocalModelRequest(BaseModel):
    filename: str


def _is_gguf_magic(fpath: str) -> bool:
    """检查文件前 4 字节是否为 GGUF 魔数 (47 47 55 46 = b'GGUF')，识别无 .gguf 后缀的 Ollama blob。"""
    try:
        with open(fpath, "rb") as f:
            return f.read(4) == b"GGUF"
    except OSError:
        return False


def _scan_ollama_store_models(models_dir: str) -> list:
    """
    识别 Ollama 原生存储目录（manifests/ + blobs/sha256-*）以及单独存放的 GGUF 魔数 blob：
    1. 优先解析 manifests/ 下的 JSON 清单，还原模型名（如 qwen3.5:9b）并统计主权重 + mmproj 体积；
    2. 对未在 manifest 中引用、但体积 >= 50MB 且文件头为 b'GGUF' 的 blobs/sha256-* 文件一并列出。
    """
    from pathlib import Path

    found = []
    referenced_blobs = set()
    root_path = Path(models_dir)
    manifests_root = root_path / "manifests"
    blobs_root = root_path / "blobs"

    if manifests_root.is_dir():
        try:
            for mfile in sorted(manifests_root.rglob("*")):
                if not mfile.is_file():
                    continue
                parts = mfile.relative_to(manifests_root).parts
                if len(parts) < 2:
                    continue
                # registry.ollama.ai/library/qwen3.5/9b -> qwen3.5:9b
                # registry.ollama.ai/user/model/tag -> user/model:tag
                model_name = parts[-2]
                tag = parts[-1]
                namespace = parts[-3] if len(parts) >= 3 else "library"
                display_name = f"{model_name}:{tag}" if namespace == "library" else f"{namespace}/{model_name}:{tag}"

                total_layer_size = 0
                try:
                    manifest_data = json.loads(mfile.read_text(encoding="utf-8"))
                    layers = manifest_data.get("layers") or []
                    cfg_layer = manifest_data.get("config")
                    if isinstance(cfg_layer, dict) and cfg_layer.get("digest"):
                        referenced_blobs.add(str(cfg_layer["digest"]).replace(":", "-"))
                    for layer in layers:
                        if not isinstance(layer, dict):
                            continue
                        digest = str(layer.get("digest") or "")
                        blob_name = digest.replace(":", "-") if digest else ""
                        if blob_name:
                            referenced_blobs.add(blob_name)
                        mt = str(layer.get("mediaType") or "").lower()
                        if "model" in mt or "projector" in mt or (layer.get("size") or 0) >= 50 * 1024 * 1024:
                            blob_path = blobs_root / blob_name if blob_name else None
                            if blob_path and blob_path.is_file():
                                total_layer_size += blob_path.stat().st_size
                            else:
                                total_layer_size += int(layer.get("size") or 0)
                except Exception as exc:
                    logger.debug("[Ollama] 解析 manifest 跳过 (%s): %s", mfile, exc)

                found.append({
                    "filename": display_name,
                    "size": total_layer_size,
                    "source_kind": "ollama_manifest",
                })
        except OSError as exc:
            logger.debug("[Ollama] 遍历 manifests 失败: %s", exc)

    # 扫描未被引用的裸 GGUF blob（如用户仅复制了 blobs/sha256-* 文件，或直接选了 blobs 目录，通过 b'GGUF' 文件头识别）
    blob_scan_dirs = [blobs_root] if blobs_root.is_dir() else []
    if root_path.is_dir() and root_path != blobs_root:
        blob_scan_dirs.append(root_path)

    for scan_dir in blob_scan_dirs:
        try:
            for bfile in sorted(scan_dir.iterdir()):
                if not bfile.is_file() or bfile.name in referenced_blobs:
                    continue
                if scan_dir == root_path and not bfile.name.lower().startswith("sha256-"):
                    continue
                if bfile.name.lower().endswith(".gguf"):
                    continue
                try:
                    bsize = bfile.stat().st_size
                except OSError:
                    continue
                if bsize >= 50 * 1024 * 1024 and _is_gguf_magic(str(bfile)):
                    rel = os.path.relpath(str(bfile), models_dir)
                    found.append({
                        "filename": rel,
                        "size": bsize,
                        "source_kind": "gguf_blob",
                    })
        except OSError as exc:
            logger.debug("[Ollama] 遍历 blobs 失败: %s", exc)

    return found


@router.get("/ollama/local-models")
async def list_local_models():
    """列出 GGUF 源文件及注册状态，同时自动清理孤立模型卡片"""
    from pathlib import Path
    from app.core.ollama_manager import get_manager

    mgr = get_manager()
    gguf_source_dir = mgr.models_dir
    os.makedirs(gguf_source_dir, exist_ok=True)

    # 先获取已注册模型列表（仅当内置引擎在线时用于自愈清理残留的幽灵 Ollama 卡片）
    registered_models = []
    live_installed_raw: Optional[list] = None
    try:
        status = await mgr.get_models_cached()
        if isinstance(status, list):
            live_installed_raw = list(status)
            registered_models = [normalize_model_name(m) for m in status]
    except Exception as exc:
        logger.debug("[Ollama] Suppressed: %s", exc)

    # 自动清理：移除所有对应文件已不存在且引擎中未安装的本地模型卡片（含残留的 qwen2.5:latest）
    cleanup_orphaned_model_config(gguf_source_dir, installed_ollama_models=live_installed_raw)

    # 递归扫描目标目录（最多 4 层，跳过 blobs / manifests / .git），支持 LM Studio / HF / 魔搭等按子文件夹存放的 GGUF 模型
    gguf_files = []
    base_depth = gguf_source_dir.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(gguf_source_dir):
        depth = root.rstrip(os.sep).count(os.sep) - base_depth
        dirs[:] = [d for d in dirs if d.lower() not in ("blobs", "manifests", ".git", "__pycache__")]
        if depth >= 4:
            dirs[:] = []
        for fname in files:
            if fname.lower().endswith(".gguf"):
                rel = os.path.relpath(os.path.join(root, fname), gguf_source_dir)
                gguf_files.append(rel)

    # 如果内嵌 Ollama 没有模型，尝试查询系统 Ollama 的模型列表
    if not registered_models:
        try:
            system_ollama = os.path.join(
                os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"
            )
            if not os.path.isfile(system_ollama):
                system_ollama = "ollama"
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            env = os.environ.copy()
            env["OLLAMA_HOST"] = _ollama_host_port()
            result = subprocess.run(
                [system_ollama, "list"],
                capture_output=True, text=True, timeout=10,
                creationflags=creationflags, env=env,
            )
            if result.returncode == 0:
                system_models = []
                for line in result.stdout.strip().split("\n"):
                    line = line.strip()
                    if not line or line.startswith("NAME"):
                        continue
                    parts = line.split()
                    if parts:
                        mn = parts[0]
                        if mn and ":" not in mn:
                            mn = mn + ":latest"
                        system_models.append(mn)
                registered_models = [normalize_model_name(m) for m in system_models]
        except Exception as exc:
            logger.debug("[Ollama] Suppressed: %s", exc)

    local_models = []
    total_size = 0
    seen_names = set()
    for f in sorted(gguf_files):
        fpath = os.path.join(gguf_source_dir, f)
        size = os.path.getsize(fpath)
        total_size += size
        normalized = normalize_model_name(os.path.basename(f).replace(".gguf", ""))
        is_registered = normalized in registered_models
        seen_names.add(f)
        local_models.append({
            "filename": f,
            "size": size,
            "size_human": f"{size / (1024*1024):.1f} MB" if size < 1024*1024*1024 else f"{size / (1024*1024*1024):.2f} GB",
            "registered": is_registered,
        })

    # 同时识别 Ollama 原生存储格式（manifests/ + blobs/sha256-*）以及通过 GGUF 魔数识别的裸 blob
    for item in _scan_ollama_store_models(gguf_source_dir):
        fname = item["filename"]
        if fname in seen_names:
            continue
        seen_names.add(fname)
        size = int(item["size"] or 0)
        total_size += size
        normalized = normalize_model_name(os.path.basename(fname).replace(".gguf", ""))
        is_registered = (
            item["source_kind"] == "ollama_manifest" and (normalized in registered_models or len(registered_models) > 0 and any(normalize_model_name(fname) == rm for rm in registered_models))
        ) or (normalized in registered_models)
        local_models.append({
            "filename": fname,
            "size": size,
            "size_human": f"{size / (1024*1024):.1f} MB" if size < 1024*1024*1024 else f"{size / (1024*1024*1024):.2f} GB",
            "registered": is_registered,
        })

    # 检查孤立 blobs（manifests 目录为空但 blobs 存在的情况）
    blobs_dir = os.path.join(gguf_source_dir, "blobs")
    orphan_blobs = 0
    orphan_size = 0
    manifests_dir = os.path.join(gguf_source_dir, "manifests")
    has_manifests = False
    if os.path.isdir(manifests_dir):
        for _, _, files in os.walk(manifests_dir):
            if files:  # 任何文件（包括 latest、.json 等）都算有 manifest
                has_manifests = True
                break
    if not has_manifests and os.path.isdir(blobs_dir):
        for f in os.listdir(blobs_dir):
            fpath = os.path.join(blobs_dir, f)
            if os.path.isfile(fpath):
                orphan_blobs += 1
                orphan_size += os.path.getsize(fpath)

    return {
        "code": 0,
        "success": True,
        "data": {
            "models": local_models,
            "total_size": total_size,
            "total_size_human": f"{total_size / (1024*1024*1024):.2f} GB" if total_size >= 1024*1024*1024 else f"{total_size / (1024*1024):.1f} MB",
            "orphan_blobs": orphan_blobs,
            "orphan_size": orphan_size,
            "orphan_size_human": f"{orphan_size / (1024*1024*1024):.2f} GB" if orphan_size >= 1024*1024*1024 else f"{orphan_size / (1024*1024):.1f} MB" if orphan_size > 0 else "0 B",
            "models_dir": gguf_source_dir,
            "default_models_dir": mgr.default_models_dir,
            "is_custom_dir": mgr.is_custom_models_dir,
        },
    }


class UpdateModelsDirRequest(BaseModel):
    models_dir: Optional[str] = None
    reset: bool = False


@router.put("/ollama/models-dir")
async def update_models_dir(request: UpdateModelsDirRequest):
    """更改或恢复本地模型（GGUF / Ollama 原生目录）存储路径，自动重启内置引擎加载新目录模型。"""
    from app.core.ollama_manager import get_manager
    mgr = get_manager()
    try:
        if request.reset or not (request.models_dir or "").strip():
            new_dir = mgr.reset_models_dir()
            action_label = f"已恢复默认模型目录: {new_dir}"
        else:
            raw_dir = (request.models_dir or "").strip()
            # 智能归一化 Ollama 存储目录：
            # 1) 用户选了 D:\Qwen（下有 models\manifests 或 models\blobs）→ 自动定位到 D:\Qwen\models
            # 2) 用户选了 D:\Qwen\models\blobs（上层有 manifests）→ 自动回退到 D:\Qwen\models
            norm_dir = os.path.abspath(os.path.expanduser(raw_dir))
            if os.path.isdir(norm_dir):
                has_direct_ollama = os.path.isdir(os.path.join(norm_dir, "manifests")) or os.path.isdir(os.path.join(norm_dir, "blobs"))
                nested_models = os.path.join(norm_dir, "models")
                if not has_direct_ollama and (
                    os.path.isdir(os.path.join(nested_models, "manifests"))
                    or os.path.isdir(os.path.join(nested_models, "blobs"))
                ):
                    raw_dir = nested_models
                elif os.path.basename(norm_dir).lower() == "blobs":
                    parent_dir = os.path.dirname(norm_dir)
                    if os.path.isdir(os.path.join(parent_dir, "manifests")):
                        raw_dir = parent_dir
            new_dir = mgr.set_models_dir(raw_dir)
            action_label = f"已切换本地模型目录: {new_dir}"

        mgr.invalidate_cache()
        restarted = False
        # 若内置 Ollama 正在运行，自动重启以让 OLLAMA_MODELS 环境变量指向新目录（原生态识别 manifests/blobs）
        if getattr(mgr, "process", None) is not None or getattr(mgr, "is_embedded", False):
            try:
                await mgr.stop_service()
                restarted = bool(await mgr.start_service())
                mgr.invalidate_cache()
            except Exception as restart_err:
                logger.warning(f"[Ollama] 切换目录后重启内置引擎异常（非致命）: {restart_err}")

        msg = f"{action_label}（已重启内置引擎加载新目录）" if restarted else action_label
        return {
            "code": 0,
            "success": True,
            "message": msg,
            "data": {
                "models_dir": new_dir,
                "default_models_dir": mgr.default_models_dir,
                "is_custom_dir": mgr.is_custom_models_dir,
                "restarted_engine": restarted,
            },
        }
    except ValueError as e:
        return {"code": 400, "success": False, "message": str(e)}
    except Exception as e:
        logger.warning(f"[Ollama] 更改本地模型目录失败: {e}")
        return {"code": 500, "success": False, "message": f"无法使用该目录，请检查路径权限: {e}"}


def _cleanup_ollama_storage(model_name: str, name_variants: list) -> dict:
    """
    清理 Ollama 内部 blob 存储（~/.ollama/models/）。
    读取 manifest 获取 blob 摘要，删除 local_gguf/ 和标准 blobs/ 中的文件。
    返回 {"deleted_blobs": int, "freed_size": int (bytes)}。
    """
    from pathlib import Path as _Path
    ollama_models = _Path.home() / ".ollama" / "models"
    deleted_blobs = 0
    freed_size = 0

    if not ollama_models.exists():
        return {"deleted_blobs": 0, "freed_size": 0}

    # 收集 blob 摘要（从 manifest 中提取）
    digests = set()
    for manifest_base in ["manifests", os.path.join("local_gguf", "manifests")]:
        manifest_dir = ollama_models / manifest_base
        if not manifest_dir.exists():
            continue
        for variant in name_variants:
            clean_name = variant.replace(":latest", "")
            for ns in ["registry.ollama.ai", "library"]:
                manifest_path = manifest_dir / ns / clean_name / "latest"
                if manifest_path.exists():
                    try:
                        with open(manifest_path, 'r', encoding='utf-8') as f:
                            data = json.load(f)
                        if 'config' in data and 'digest' in data['config']:
                            digests.add(data['config']['digest'].replace('sha256:', 'sha256-'))
                        for layer in data.get('layers', []):
                            if 'digest' in layer:
                                digests.add(layer['digest'].replace('sha256:', 'sha256-'))
                        logger.debug(f"[Ollama] 从 manifest 提取 {len(digests)} 个摘要: {manifest_path}")
                    except Exception as e:
                        logger.debug(f"[Ollama] 读取 manifest 失败 {manifest_path}: {e}")
                    # 删除 manifest 文件
                    try:
                        manifest_path.unlink()
                        logger.debug(f"[Ollama] 已删除 manifest: {manifest_path}")
                    except Exception as exc:
                        logger.debug("[Ollama] Suppressed: %s", exc)

    # 删除 blob 文件
    for blob_base in ["blobs", os.path.join("local_gguf", "blobs")]:
        blob_dir = ollama_models / blob_base
        if not blob_dir.exists():
            continue
        for digest_name in digests:
            blob_path = blob_dir / digest_name
            if blob_path.exists():
                try:
                    size = blob_path.stat().st_size
                    blob_path.unlink()
                    deleted_blobs += 1
                    freed_size += size
                    logger.debug(f"[Ollama] 已删除 blob: {blob_path}")
                except Exception as e:
                    logger.debug(f"[Ollama] 删除 blob 失败 {blob_path}: {e}")

    return {"deleted_blobs": deleted_blobs, "freed_size": freed_size}


@router.post("/ollama/local-models/delete", dependencies=[Depends(require_destructive_auth)])
async def delete_local_model(payload: DeleteLocalModelRequest):
    """删除指定本地 GGUF 文件（含 Ollama 注销 + 文件清理 + blob 清理 + 重试）

    优化 v2：跳过 SHA256 全文哈希（瓶颈），改为从 model_config.json 直接查模型名。
    对于 5GB GGUF 文件，原方案需要 20-30s 哈希，现降至 <1s。
    v3：新增 Ollama 内部 blob 存储清理，防止 ~/.ollama/models/ 残留。
    """
    from app.core.ollama_manager import get_manager

    mgr = get_manager()
    gguf_source_dir = mgr.models_dir
    os.makedirs(gguf_source_dir, exist_ok=True)
    filename = payload.filename

    if not filename.endswith(".gguf"):
        return {"code": 1, "success": False, "message": "只能删除 .gguf 文件"}

    fpath = os.path.join(gguf_source_dir, filename)
    if not os.path.isfile(fpath):
        return {"code": 1, "success": False, "message": f"文件不存在: {filename}"}

    # 0. 从 model_config.json 查找模型名（无需 SHA256 哈希）
    model_name = None
    alt_name = None
    try:
        from app.core.llm_helper import load_model_config
        config = load_model_config()
        local_models = config.get("local_models", [])
        for lm in local_models:
            lm_path = lm.get("path", "")
            if lm_path and os.path.normpath(lm_path) == os.path.normpath(fpath):
                model_name = lm.get("name", "")
                break
            # 备选：通过文件名匹配
            if "filename" in lm and lm["filename"] == filename:
                model_name = lm.get("name", "")
                break
        # 回退：从文件名推导模型名（移除扩展名和量化后缀）
        if not model_name:
            base = filename.replace(".gguf", "")
            # 移除常见量化后缀: -Q4_0, -Q5_K_M, -Q8_0, -F16 等
            import re as _re
            alt_name = _re.sub(r'[-_]Q\d+[AKM_\d]*$|[-_]F\d+$|[-_]I\d+[AKM_\d]*$', '', base)
            alt_name = alt_name.replace("_", "-")
            model_name = alt_name
    except Exception as exc:
        logger.debug("[Ollama] Suppressed: %s", exc)

    if not model_name:
        return {"code": 1, "success": False, "message": f"无法确定模型名: {filename}"}

    # 1. 从 Ollama 注销（尝试多种模型名变体，斜杠/横杠/带后缀）
    # 同时收集所有变体名称，用于后续 blob 清理
    name_variants = []
    base_name = model_name.replace(":latest", "").strip()
    name_variants.append(base_name)
    name_variants.append(f"{base_name}:latest")
    if "/" in base_name:
        dash_name = base_name.replace("/", "-")
        name_variants.append(dash_name)
        name_variants.append(f"{dash_name}:latest")
    if "-" in base_name:
        slash_name = base_name.replace("-", "/", 1)
        name_variants.append(slash_name)
        name_variants.append(f"{slash_name}:latest")
    name_variants = list(dict.fromkeys(name_variants))

    unregistered = False
    try:
        unregister_url = f"http://127.0.0.1:{mgr.port}/api/delete"
        async with httpx.AsyncClient(timeout=30, trust_env=False) as c:
            for variant in name_variants:
                resp = await c.request("DELETE", unregister_url, json={"name": variant})
                if resp.status_code == 200:
                    logger.info(f"[Ollama] 已注销: {variant}")
                    unregistered = True
                    break
                logger.debug(f"[Ollama] 注销 {variant} 返回 {resp.status_code}")
    except Exception as e:
        logger.warning(f"[Ollama] 注销 API 调用失败: {e}")

    if unregistered:
        await asyncio.sleep(0.3)

    # 2. 带重试删除文件（Windows 文件锁）
    last_err = None
    for attempt in range(5):
        try:
            os.remove(fpath)
            mgr.invalidate_cache()

            # 3. 清理 model_config.json：移除所有本地模型条目（"local" 或 "ollama" provider）
            try:
                from app.core.llm_helper import load_model_config, save_model_config
                config = load_model_config()
                models = config.get("models", [])
                existing_files = set()
                if os.path.isdir(gguf_source_dir):
                    for f in os.listdir(gguf_source_dir):
                        if f.endswith(".gguf"):
                            existing_files.add(normalize_model_name(f.replace(".gguf", "")))
                # 保留非本地模型，以及仍有对应 GGUF 文件的本地模型
                config["models"] = [
                    m for m in models
                    if (m.get("provider") not in ("ollama", "local")) or (
                        normalize_model_name(m.get("id", "")) in existing_files
                    )
                ]
                # 同时清理 local_models 列表
                if "local_models" in config:
                    config["local_models"] = [
                        lm for lm in config["local_models"]
                        if os.path.normpath(lm.get("path", "")) != os.path.normpath(fpath)
                    ]
                save_model_config(config)
                removed = len(models) - len(config["models"])
                if removed > 0:
                    logger.info(f"[Ollama] 已清理 model_config.json，移除 {removed} 个孤立卡片")
            except Exception as sync_err:
                logger.warning(f"[Ollama] 清理 model_config.json 失败（非致命）: {sync_err}")

            # 4. 清理 Ollama 内部 blob 存储（~/.ollama/models/）
            try:
                cleanup_result = _cleanup_ollama_storage(model_name, name_variants)
                if cleanup_result["deleted_blobs"] > 0:
                    size_mb = cleanup_result["freed_size"] / (1024 * 1024)
                    logger.info(
                        f"[Ollama] 已清理 Ollama blob 存储: "
                        f"{cleanup_result['deleted_blobs']} 个文件, "
                        f"释放 {size_mb:.1f} MB"
                    )
            except Exception as blob_err:
                logger.warning(f"[Ollama] 清理 blob 存储失败（非致命）: {blob_err}")

            return {"code": 0, "success": True, "message": f"已删除: {filename}"}
        except PermissionError as e:
            last_err = e
            await asyncio.sleep(1)
        except Exception as e:
            return {"code": 1, "success": False, "message": f"删除失败: {str(e)[:200]}"}

    return {"code": 1, "success": False, "message": f"文件被占用，请关闭相关程序后重试: {str(last_err)[:100]}"}


@router.post("/ollama/local-models/cleanup", dependencies=[Depends(require_destructive_auth)])
async def cleanup_local_models():
    """清理未注册的 GGUF 文件和孤立 blobs"""
    from app.core.ollama_manager import get_manager

    mgr = get_manager()
    gguf_source_dir = mgr.models_dir
    os.makedirs(gguf_source_dir, exist_ok=True)
    deleted_files = 0
    freed_size = 0
    deleted_blobs = 0
    freed_blob_size = 0

    # 1. 获取已注册模型列表
    registered_models = []
    try:
        status = await mgr.get_models_cached()
        registered_models = [normalize_model_name(m) for m in (status or [])]
    except Exception as exc:
        logger.debug("[Ollama] Suppressed: %s", exc)

    # 2. 删除未注册的 GGUF 文件
    # 递归扫描目标目录（最多 4 层，跳过 blobs / manifests / .git），支持 LM Studio / HF / 魔搭等按子文件夹存放的 GGUF 模型
    gguf_files = []
    base_depth = gguf_source_dir.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(gguf_source_dir):
        depth = root.rstrip(os.sep).count(os.sep) - base_depth
        dirs[:] = [d for d in dirs if d.lower() not in ("blobs", "manifests", ".git", "__pycache__")]
        if depth >= 4:
            dirs[:] = []
        for fname in files:
            if fname.lower().endswith(".gguf"):
                rel = os.path.relpath(os.path.join(root, fname), gguf_source_dir)
                gguf_files.append(rel)
    for f in gguf_files:
        normalized = normalize_model_name(os.path.basename(f).replace(".gguf", ""))
        if normalized not in registered_models:
            fpath = os.path.join(gguf_source_dir, f)
            try:
                size = os.path.getsize(fpath)
                os.remove(fpath)
                deleted_files += 1
                freed_size += size
                logger.info(f"[Ollama] 清理未注册模型: {f}")
            except Exception as e:
                logger.warning(f"[Ollama] 清理文件失败 {f}: {e}")

    # 3. 清理孤立 blobs（如果 manifests 目录为空）
    blobs_dir = os.path.join(gguf_source_dir, "blobs")
    manifests_dir = os.path.join(gguf_source_dir, "manifests")
    has_manifests = False
    if os.path.isdir(manifests_dir):
        for _, _, files in os.walk(manifests_dir):
            if files:  # 任何文件都算有 manifest
                has_manifests = True
                break
    if not has_manifests and os.path.isdir(blobs_dir):
        for f in os.listdir(blobs_dir):
            fpath = os.path.join(blobs_dir, f)
            if os.path.isfile(fpath):
                try:
                    size = os.path.getsize(fpath)
                    os.remove(fpath)
                    deleted_blobs += 1
                    freed_blob_size += size
                except Exception as exc:
                    logger.debug("[Ollama] Suppressed: %s", exc)

    mgr.invalidate_cache()
    total_freed = freed_size + freed_blob_size
    return {
        "code": 0,
        "success": True,
        "data": {
            "deleted_files": deleted_files,
            "freed_size": total_freed,
            "freed_size_human": f"{total_freed / (1024*1024*1024):.2f} GB" if total_freed >= 1024*1024*1024 else f"{total_freed / (1024*1024):.1f} MB" if total_freed > 0 else "0 B",
            "deleted_blobs": deleted_blobs,
        },
        "message": f"已清理 {deleted_files} 个未注册文件 + {deleted_blobs} 个孤立 blobs，释放 {total_freed / (1024*1024*1024):.2f} GB" if total_freed > 0 else "无需清理",
    }



@router.post("/ollama/open-folder")
async def open_models_folder():
    """打开本地 GGUF 模型存放文件夹 (Windows 资源管理器 / macOS Finder / Linux)"""
    from pathlib import Path
    import sys
    from app.core.ollama_manager import get_manager
    models_dir = Path(get_manager().models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    folder_str = str(models_dir)
    try:
        if sys.platform == "win32":
            os.startfile(folder_str)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder_str])
        else:
            subprocess.Popen(["xdg-open", folder_str])
        return {"code": 0, "success": True, "path": folder_str, "message": "已打开本地模型目录"}
    except Exception as e:
        return {"code": 1, "success": False, "path": folder_str, "message": f"打开文件夹失败: {str(e)}"}


# ============================================================================
# 本地推理引擎状态（只读快照）
# ============================================================================
# 端点选型说明：/ollama/status 是「确保可用」的**写语义**端点——引擎没起来时它会
# await start_service() 主动拉起，而且只覆盖 ollama 一套运行时。状态页需要的是
# 可反复安全轮询、同时覆盖 llama_server / ollama 两套独立运行时的快照，因此在同一
# 模块（本地运行时域，规则 A 禁止为同质功能另造前缀）新增只读端点 /ollama/engines。
# 状态源全部复用既有实现，不另建：
#   ollama_manager.get_manager()                  进程句柄 / PID 文件 / 二进制路径
#   vram_detector.get_vram_status_bar_cached()     显存（2s TTL，供 to_thread 调用）
#   model_recommend_engine.get_recommendations()   按显存档位推荐 GGUF（含下载 URL）
# 该端点**不启动、不停止、不加载**任何引擎与模型。

_ENGINE_LABELS = {"llama_server": "llama-server", "ollama": "Ollama"}
# 8K 上下文的 KV cache 粗估开销（GB）：用于「预计显存」而不是只报模型体积
_KV_OVERHEAD_GB = 1.0


def _parse_gb(value) -> float:
    """把 '4.8GB' 这类字符串解析为浮点 GB；解析不出返回 0.0，不做臆测。"""
    try:
        return float(str(value).replace("GB", "").strip())
    except (TypeError, ValueError) as e:
        logger.debug(f"[EngineStatus] 显存数值解析失败 value={value!r}: {e}")
        return 0.0


def _resolve_engine_binary(binary_path: str) -> str:
    """把配置里的相对二进制路径（相对仓库根）解析为绝对路径，便于前端展示与存在性判定。"""
    import sys
    from pathlib import Path

    if not binary_path:
        return ""
    path = Path(binary_path)
    if path.is_absolute():
        return str(path)
    candidates = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([exe_dir / "bin" / path.name, exe_dir / path])
    backend_dir = Path(__file__).resolve().parent.parent.parent
    candidates.extend([backend_dir.parent / path, backend_dir / path, backend_dir / "bin" / path.name])
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return str(candidates[0])


def _port_listener_pid(port: int) -> Optional[int]:
    """端口占用者 PID：优先 psutil，回退 netstat（Windows）。取不到返回 None。"""
    try:
        import psutil

        for conn in psutil.net_connections(kind="inet"):
            if not conn.laddr or conn.laddr.port != port:
                continue
            if conn.pid and conn.status == psutil.CONN_LISTEN:
                return int(conn.pid)
    except Exception as e:
        logger.debug(f"[EngineStatus] psutil 端口探测不可用，回退 netstat: {e}")

    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        output = subprocess.check_output(
            ["netstat", "-ano", "-p", "TCP"],
            text=True, errors="ignore", creationflags=creationflags, timeout=5,
        )
        for line in output.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            if parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
                return int(parts[4])
    except Exception as e:
        logger.debug(f"[EngineStatus] netstat 端口探测失败 port={port}: {e}")
    return None


def _process_snapshot(pid: Optional[int]) -> Dict:
    """进程名 + 已运行秒数。拿不到就留空（不猜运行时长）。"""
    if not pid:
        return {"process_name": "", "uptime_seconds": None}
    try:
        import psutil

        proc = psutil.Process(pid)
        return {
            "process_name": proc.name(),
            "uptime_seconds": int(round(time.time() - proc.create_time())),
        }
    except Exception as e:
        logger.debug(f"[EngineStatus] PID {pid} 进程信息读取失败: {e}")
        return {"process_name": "", "uptime_seconds": None}


async def _probe_json(url: str, timeout_s: float = 2.0):
    """GET 一个引擎端点，返回 (ok, payload)。失败不抛异常——状态页不能因为一次探测挂掉。

    trust_env=False：本机回环地址的探测**绝不能走系统/环境代理**。本机开着代理（如 127.0.0.1:7892）
    而 httpx 走了 trust_env 时，请求会被代理接管，表现为「端口通、接口一直超时」，
    正好又会被误判成引擎预热或端口冲突。
    """
    try:
        async with httpx.AsyncClient(timeout=timeout_s, trust_env=False) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                return True, resp.json()
            logger.debug(f"[EngineStatus] {url} 返回 HTTP {resp.status_code}")
            return False, None
    except Exception as e:
        logger.debug(f"[EngineStatus] 探测 {url} 失败: {e}")
        return False, None


# ─── 引擎三态判定：未启动 / 预热中 / 端口被别的程序占用 ───
# 首次探测 2s 超时就断言「端口被占用」是错的：ollama 冷启动先开监听端口、再加载模型，
# 这期间 TCP 通但 /api/tags 还没准备好，第二次探测立刻就好了。所以：
#   1) 先做 TCP 连通探测（不花等待预算）；
#   2) 端口有监听时用带重试的 HTTP 探测，总预算 8s、间隔 0.4s；
#   3) 只有「TCP 通 + HTTP 持续失败 + 监听者不是本引擎」才报真冲突。
_PORT_PROBE_BUDGET_S = 8.0
_PORT_PROBE_TRY_TIMEOUT_S = 2.0
_PORT_PROBE_INTERVAL_S = 0.4

ENGINE_STATE_NOT_LISTENING = "not_listening"  # 端口没监听：引擎未启动
ENGINE_STATE_WARMING_UP = "warming_up"        # 端口有监听、接口未就绪：正在预热
ENGINE_STATE_READY = "ready"                  # 接口已就绪
ENGINE_STATE_CONFLICT = "conflict"            # 端口被其他程序占用（真冲突）

# 进程名关键字：用来判断端口监听者是不是本引擎
_ENGINE_PROCESS_KEYWORDS = {"ollama": ("ollama",), "llama_server": ("llama",)}


async def _probe_json_retry(
    url: str,
    budget_s: float = _PORT_PROBE_BUDGET_S,
    try_timeout_s: float = _PORT_PROBE_TRY_TIMEOUT_S,
    interval_s: float = _PORT_PROBE_INTERVAL_S,
):
    """端口有监听时的带重试探测，返回 (ok, payload, attempts)。

    每轮开始前都按「本轮还要花 try_timeout_s + interval_s」检查剩余预算，
    因此总耗时不会越过 budget_s（默认 8s），不会把状态页拖成假死。
    """
    deadline = time.monotonic() + max(budget_s, try_timeout_s)
    attempts = 0
    while True:
        attempts += 1
        ok, payload = await _probe_json(url, timeout_s=try_timeout_s)
        if ok:
            return True, payload, attempts
        if time.monotonic() + try_timeout_s + interval_s > deadline:
            return False, None, attempts
        await asyncio.sleep(interval_s)


def _classify_engine_state(port_open: bool, http_ok: bool, listener_is_engine: Optional[bool]) -> str:
    """三态判定（listener_is_engine 为 None 表示无法确认占用者身份，按预热中处理并继续重试）。"""
    if not port_open:
        return ENGINE_STATE_NOT_LISTENING
    if http_ok:
        return ENGINE_STATE_READY
    return ENGINE_STATE_WARMING_UP if listener_is_engine is not False else ENGINE_STATE_CONFLICT


def _listener_identity(engine_name: str, pid: Optional[int], process_name: str,
                       confirmed_engine: bool = False) -> Optional[bool]:
    """端口监听者是不是本引擎：True=是，False=确认是别的程序，None=确认不了。"""
    if confirmed_engine:
        return True
    keywords = _ENGINE_PROCESS_KEYWORDS.get(engine_name, ())
    lowered = (process_name or "").lower()
    if lowered:
        return any(keyword in lowered for keyword in keywords)
    if pid is None:
        return None
    # 有 PID 但读不到进程名：不能据此指认别人占了端口，留 None 让前端继续重试
    return None


def _failed_engine(name: str, reason: str) -> Dict:
    """探测本身抛异常时的占位条目：页面要显示「这套引擎读不到」，而不是整页报错。"""
    return {
        "name": name,
        "label": _ENGINE_LABELS.get(name, name),
        "running": False,
        "port": 0,
        "host": "",
        "base_url": "",
        "pid": None,
        "process_name": "",
        "uptime_seconds": None,
        "binary_present": False,
        "binary_path": "",
        "binary_source": "missing",
        "model": None,
        "loaded_models": [],
        "installed_models": [],
        "port_open": False,
        "engine_state": "unknown",
        "listener_is_engine": None,
        "probe_attempts": 0,
        "error": reason,
        "error_code": "probe_failed",
        "diagnostic": reason,
    }


async def _probe_llama_server(runtime_cfg: Dict) -> Dict:
    """探测 llama-server（OpenAI 兼容 /v1）。只读：端口 + /v1/models。"""
    from app.core.ollama_manager import is_port_open

    base_url = str(runtime_cfg.get("baseUrl") or "http://127.0.0.1:8080").rstrip("/")
    host = str(runtime_cfg.get("host") or "127.0.0.1")
    port = int(runtime_cfg.get("port") or 8080)
    binary_path = _resolve_engine_binary(str(runtime_cfg.get("binaryPath") or ""))

    port_open = await asyncio.to_thread(is_port_open, host, port)
    http_ok, payload, attempts = (False, None, 0)
    if port_open:
        # 端口有监听才值得等：冷启动预热期间 /v1/models 会持续超时，重试到预算耗尽再判定
        http_ok, payload, attempts = await _probe_json_retry(f"{base_url}/v1/models")

    loaded_models = []
    if http_ok and isinstance(payload, dict):
        for item in payload.get("data") or []:
            model_id = item.get("id") if isinstance(item, dict) else None
            if model_id:
                loaded_models.append(str(model_id))

    pid = await asyncio.to_thread(_port_listener_pid, port) if port_open else None
    snapshot = await asyncio.to_thread(_process_snapshot, pid)
    listener_is_engine = _listener_identity("llama_server", pid, snapshot["process_name"])
    engine_state = _classify_engine_state(port_open, http_ok, listener_is_engine)

    error = None
    if engine_state == ENGINE_STATE_CONFLICT:
        occupant = f"（被 {snapshot['process_name']} PID {pid} 占用）" if pid else ""
        error = (
            f"端口 {port} 已被其他程序占用{occupant}，"
            f"{base_url}/v1/models 连续 {attempts} 次无响应"
        )

    return {
        "name": "llama_server",
        "label": _ENGINE_LABELS["llama_server"],
        "running": bool(http_ok),
        "port": port,
        "host": host,
        "base_url": base_url,
        "pid": pid,
        "process_name": snapshot["process_name"],
        "uptime_seconds": snapshot["uptime_seconds"],
        "binary_present": bool(binary_path) and os.path.isfile(binary_path),
        "binary_path": binary_path,
        "model": loaded_models[0] if loaded_models else None,
        "loaded_models": loaded_models,
        "installed_models": [],
        "port_open": bool(port_open),
        "engine_state": engine_state,
        "listener_is_engine": listener_is_engine,
        "probe_attempts": attempts,
        "error": error,
    }


async def _probe_ollama() -> Dict:
    """探测 ollama（内置/已下载可选引擎优先，系统安装兜底）。只读：端口 + /api/tags + /api/ps。"""
    from app.core.ollama_manager import (
        BINARY_SOURCE_DOWNLOADED,
        BINARY_SOURCE_EMBEDDED,
        BINARY_SOURCE_MISSING,
        BINARY_SOURCE_SYSTEM,
        get_manager,
        is_pid_running_as_ollama,
        is_port_open,
        resolve_engine_binary,
    )

    mgr = get_manager()
    base_url = mgr.base_url.rstrip("/")
    host = getattr(mgr, "host", "127.0.0.1")
    port = int(getattr(mgr, "port", 11434))
    binary_path = getattr(mgr, "binary_path", "")
    binary_present = bool(binary_path) and os.path.isfile(binary_path)
    binary_source = getattr(mgr, "binary_source", "") or ""
    if binary_source not in (BINARY_SOURCE_EMBEDDED, BINARY_SOURCE_DOWNLOADED, BINARY_SOURCE_SYSTEM, BINARY_SOURCE_MISSING):
        # 管理器没给来源（旧版本 / 测试桩）：按同一个解析函数实时判定，不猜、不美化
        binary_path, binary_source = resolve_engine_binary(binary_path)
        binary_present = bool(binary_path) and os.path.isfile(binary_path)

    port_open = await asyncio.to_thread(is_port_open, host, port)
    http_ok, tags, attempts = (False, None, 0)
    version_ok = False
    if port_open:
        # 冷启动：端口先开、模型后加载，2s 单次探测必然超时 —— 必须带重试
        http_ok, tags, attempts = await _probe_json_retry(f"{base_url}/api/tags")
        if not http_ok:
            # /api/version 不依赖模型加载，能答就说明监听者确实是 ollama，而不是别人占了端口
            version_ok, _version = await _probe_json(f"{base_url}/api/version", timeout_s=1.5)

    installed_models = []
    if http_ok and isinstance(tags, dict):
        for item in tags.get("models") or []:
            model_name = item.get("name") if isinstance(item, dict) else None
            if model_name:
                installed_models.append(str(model_name))

    loaded_models = []
    if http_ok:
        ps_ok, ps_payload = await _probe_json(f"{base_url}/api/ps")
        if ps_ok and isinstance(ps_payload, dict):
            for item in ps_payload.get("models") or []:
                model_name = item.get("name") if isinstance(item, dict) else None
                if model_name:
                    loaded_models.append(str(model_name))

    # PID：进程句柄 → PID 文件兜底 → 端口占用者
    pid = None
    proc = getattr(mgr, "process", None)
    if proc is not None:
        try:
            pid = int(proc.pid)
        except Exception as e:
            logger.debug(f"[EngineStatus] Ollama 进程句柄 PID 读取失败: {e}")
    pid_file = getattr(mgr, "pid_file_path", "")
    if pid is None and pid_file and os.path.exists(pid_file):
        try:
            with open(pid_file, "r") as f:
                saved_pid = int(f.read().strip())
            if is_pid_running_as_ollama(saved_pid) and http_ok:
                pid = saved_pid
        except Exception as e:
            logger.debug(f"[EngineStatus] Ollama PID 文件读取失败: {e}")
    if pid is None and port_open:
        pid = await asyncio.to_thread(_port_listener_pid, port)

    snapshot = await asyncio.to_thread(_process_snapshot, pid)

    # 监听者身份：接口能答（tags/version）→ 就是 ollama；否则看进程名
    listener_is_engine = _listener_identity("ollama", pid, snapshot["process_name"], confirmed_engine=version_ok)
    engine_state = _classify_engine_state(port_open, http_ok, listener_is_engine)

    error = None
    error_code = None
    diagnostic = None
    if engine_state == ENGINE_STATE_CONFLICT:
        error_code = "port_conflict"
        occupant = f"（被 {snapshot['process_name']} PID {pid} 占用）" if pid else ""
        error = (
            f"端口 {port} 已被其他程序占用{occupant}，"
            f"{base_url}/api/tags 与 /api/version 连续 {attempts} 次无响应"
        )
    elif not binary_present:
        # 中性文案：不回显路径/端口/异常名（界面文案纪律）。技术细节只进日志与 diagnostic 字段，
        # 页面需要它时从「诊断」里读，绝不把内部路径写进失败提示。
        error_code = "engine_missing"
        error = "本地推理引擎未就绪，请稍后再试"
        diagnostic = (
            f"binary_source={binary_source} "
            f"expected_embedded={getattr(mgr, 'embedded_binary_path', binary_path) or 'backend/bin/ollama*'}"
        )
        logger.warning(f"[EngineStatus] {diagnostic}")

    return {
        "name": "ollama",
        "label": _ENGINE_LABELS["ollama"],
        "running": bool(http_ok),
        "port": port,
        "host": host,
        "base_url": base_url,
        "pid": pid,
        "process_name": snapshot["process_name"],
        "uptime_seconds": snapshot["uptime_seconds"],
        "binary_present": binary_present,
        "binary_path": binary_path,
        # 用的是哪一份可执行文件：embedded（随软件走）/ system（用户机器上装的）/ missing
        "binary_source": binary_source,
        "model": loaded_models[0] if loaded_models else None,
        "loaded_models": loaded_models,
        "installed_models": installed_models,
        "port_open": bool(port_open),
        "engine_state": engine_state,
        "listener_is_engine": listener_is_engine,
        "probe_attempts": attempts,
        "error": error,
        "error_code": error_code,
        "diagnostic": diagnostic,
    }


def _downloaded_ggufs() -> list:
    """本地模型目录下已下载的 GGUF 源文件（空态判定依据之一）。"""
    from pathlib import Path
    from app.core.ollama_manager import get_manager

    models_dir = Path(get_manager().models_dir)
    items = []
    if not models_dir.is_dir():
        return items
    try:
        for filename in sorted(os.listdir(models_dir)):
            if not filename.lower().endswith(".gguf"):
                continue
            try:
                size_bytes = (models_dir / filename).stat().st_size
            except OSError as e:
                logger.warning(f"[EngineStatus] GGUF 体积读取失败 {filename}: {e}")
                continue
            items.append({
                "filename": filename,
                "size_gb": round(size_bytes / (1024 ** 3), 2),
                "source": "gguf_file",
            })
    except OSError as e:
        logger.warning(f"[EngineStatus] 扫描 GGUF 目录失败: {e}")
    return items


def _ollama_manifest_models(models_dir: str) -> list:
    """从 ollama manifests 目录反查已下载模型（引擎离线也能给出清单）。

    目录结构：manifests/<registry>/<namespace>/<name>/<tag>，tag 是文件名。
    """
    from pathlib import Path

    if not models_dir:
        return []
    manifests_root = Path(models_dir) / "manifests"
    if not manifests_root.is_dir():
        return []
    names = []
    try:
        for tag_file in sorted(manifests_root.rglob("*")):
            if not tag_file.is_file() or tag_file.name.startswith("."):
                continue
            parts = tag_file.relative_to(manifests_root).parts
            if len(parts) < 2:
                continue
            names.append(f"{parts[-2]}:{tag_file.name}")
    except OSError as e:
        logger.warning(f"[EngineStatus] ollama manifests 解析失败: {e}")
    return sorted(set(names))


def _engine_recommendations(total_vram_gb: float, free_vram_gb: Optional[float]) -> list:
    """按显存档位推荐 GGUF（复用 model_recommend_engine，不另造推荐表）。"""
    from app.services import vram_estimate as _vram
    from app.services.model_recommend_engine import entry_vram_requirement_gb, get_recommendations

    zone_map = (("writing", "写作"), ("analysis", "分析"), ("learning", "学习"))
    try:
        rec = get_recommendations(vram_gb=max(total_vram_gb, 1.0))
    except Exception as e:
        logger.warning(f"[EngineStatus] 模型推荐失败: {e}")
        return []

    items, seen = [], set()
    for zone_key, zone_label in zone_map:
        for entry in rec.get(f"{zone_key}_zone") or []:
            name = entry.get("name")
            if not name or name in seen:
                continue
            seen.add(name)
            # 体积 = 条目声明的约文件体积；显存需求走真源（文件+KV+固定开销），
            # 不再对已含余量的 vram_required 二次 ×1.15
            model_size_gb = float(entry.get("file_size_gb") or entry.get("size_gb") or _parse_gb(entry.get("vram_required")))
            vram_estimate_gb = float(entry.get("vram_estimate_gb") or entry_vram_requirement_gb(entry))
            files = []
            for item in entry.get("files") or []:
                filename = str(item.get("filename") or "")
                download_url = str(item.get("download_url") or "")
                if not filename or not download_url:
                    continue
                files.append({
                    "filename": filename,
                    "download_url": download_url,
                    "shard_index": item.get("shard_index"),
                    "shard_count": int(item.get("shard_count") or 1),
                })
            if not files and entry.get("download_url"):
                # 兜底：老条目没有 files 时按单文件透传，前端仍能渲染一个下载按钮
                files = [{
                    "filename": "",
                    "download_url": str(entry.get("download_url")),
                    "shard_index": None,
                    "shard_count": 1,
                }]
            items.append({
                "name": name,
                "zone": zone_key,
                "zone_label": zone_label,
                "use_cases": entry.get("use_cases") or [{"key": zone_key, "label": zone_label}],
                "tag": entry.get("tag", ""),
                "params": entry.get("size", ""),
                "size_gb": round(model_size_gb, 1),
                "vram_estimate_gb": vram_estimate_gb,
                "fits_free_vram": None if free_vram_gb is None else (free_vram_gb > 0 and _vram.fits_free(vram_estimate_gb, free_vram_gb)),
                "download_url": entry.get("download_url", ""),
                "repo_path": entry.get("repo_path", ""),
                # 分片模型（modelscope 上按 -0000N-of-0000M 发布）必须逐片下发，
                # 前端据此渲染「分片下载」而不是一个点了就 404 的按钮
                "is_sharded": bool(entry.get("is_sharded")) or len(files) > 1,
                "shard_count": int(entry.get("shard_count") or len(files) or 1),
                "files": files,
                "release_date": str(entry.get("release_date") or "2024-09"),
                "description": entry.get("desc", ""),
            })

    # 按「当前可用显存装得下 → 最新发布时间降序 → 同代模型大规格优先」排序，
    # 确保最新一代模型（Gemma-4 / Qwen3.5 / Qwen3 / DeepSeek-R1）始终排在旧版前面。
    def _release_rank(it: dict) -> int:
        raw = str(it.get("release_date") or "2024-09").replace("-", "")
        try:
            return int(raw[:6])
        except ValueError:
            return 202409

    items.sort(key=lambda it: (it["fits_free_vram"] is False, -_release_rank(it), -it["size_gb"]))

    if total_vram_gb >= 12.0:
        min_size_gb = 2.5
    elif total_vram_gb >= 6.0:
        min_size_gb = 1.0
    else:
        min_size_gb = 0.0

    if min_size_gb > 0:
        pruned = [it for it in items if it["size_gb"] >= min_size_gb]
        if len(pruned) >= 2:
            items = pruned

    return items


@router.get("/ollama/recommendations/more")
async def get_more_recommendations(
    query: str = "",
    zone: str = "all",
    page: int = 1,
    limit: int = 8,
    fit_only: bool = False,
    exclude: str = "",
):
    """点击「换一批」时实时从 ModelScope 拉取更多最新 GGUF 模型并按显存过滤。"""
    from app.services.model_recommend_engine import fetch_live_gguf_recommendations
    from app.core.vram_detector import get_vram_status_bar_cached

    free_vram_gb: Optional[float] = None
    try:
        vram = await asyncio.to_thread(get_vram_status_bar_cached)
        total_vram_gb = float(vram.get("total_vram_gb") or 0)
        raw_free = vram.get("effective_free_vram_gb")
        if raw_free is not None and (float(raw_free) > 0 or total_vram_gb > 0):
            free_vram_gb = float(raw_free)
    except Exception as e:
        logger.debug(f"[RecommendationsMore] 显存探测跳过: {e}")

    exclude_repos = [r.strip() for r in (exclude or "").split(",") if r.strip()]
    items = await fetch_live_gguf_recommendations(
        query=query,
        zone=zone,
        page=max(1, page),
        limit=min(max(1, limit), 16),
        free_vram_gb=free_vram_gb,
        fit_only=fit_only,
        exclude_repos=exclude_repos,
    )
    return {"code": 0, "data": {"items": items}}


def _active_runtime() -> Dict:
    """当前 activeModel 落在哪套运行时上（决定页面「正在使用」角标）。"""
    try:
        from app.core.llm_helper import load_model_config

        cfg = load_model_config()
        active_id = str(cfg.get("activeModelId") or "")
        for model in cfg.get("models") or []:
            if str(model.get("id")) == active_id:
                provider = str(model.get("provider") or "")
                return {
                    "active_model": model.get("name") or model.get("modelId"),
                    "provider": provider,
                    "engine": provider if provider in _ENGINE_LABELS else None,
                }
    except Exception as e:
        logger.warning(f"[EngineStatus] activeModel 读取失败: {e}")
    return {"active_model": None, "provider": None, "engine": None}


def _ollama_perf_flags() -> Dict:
    """Ollama 启动时注入的引擎性能开关（只读：镜像 ollama_manager 的注入规则）。"""
    from app.core.vram_detector import supports_flash_attention

    flash_supported = False
    try:
        flash_supported = supports_flash_attention()
    except Exception as e:
        logger.warning(f"[EngineStatus] Flash Attention 能力探测失败: {e}")

    env_flash = os.environ.get("OLLAMA_FLASH_ATTENTION", "")
    return {
        "kv_cache_type": os.environ.get("OLLAMA_KV_CACHE_TYPE") or "q8_0",
        "flash_attention_enabled": env_flash == "1" or (env_flash == "" and flash_supported),
        "flash_attention_supported": flash_supported,
    }


@router.get("/ollama/engines")
async def get_local_engines(with_recommendations: bool = True):
    """
    本地推理引擎状态快照（**只读**：不启动/停止引擎，不加载/卸载模型）。

    返回两套独立运行时（llama_server / ollama）各自的状态 + 显存 + 推荐模型，
    供设置页「本地推理引擎」状态页做六态渲染（加载/空/正常/错误/未就绪/超时）。
    """
    from app.core.llm_helper import get_runtime_config

    warnings: list = []
    engines: list = []

    # 两套运行时并发探测：单套预热期的重试预算就有 8s，串行会把前端 20s 超时顶穿，
    # 页面上就变成「读取引擎状态超时」（T-017c 的同类陷阱）。
    llama_cfg: Dict = {}
    try:
        llama_cfg = get_runtime_config("llama_server")
    except Exception as e:
        logger.warning(f"[EngineStatus] llama_server 运行配置读取失败: {e}")
        warnings.append(f"llama-server 配置读取失败：{e}")

    probes = await asyncio.gather(
        _probe_llama_server(llama_cfg),
        _probe_ollama(),
        return_exceptions=True,
    )
    for name, label, result in (
        ("llama_server", "llama-server", probes[0]),
        ("ollama", "Ollama", probes[1]),
    ):
        if isinstance(result, BaseException):
            logger.warning(f"[EngineStatus] {name} 状态探测失败: {result}")
            warnings.append(f"{label} 状态读取失败：{result}")
            engines.append(_failed_engine(name, f"状态读取失败：{result}"))
        else:
            engines.append(result)

    # 统一 Runtime 管理核心的进程内生命周期状态（只读取值，不触发探测/启动）
    runtime_states: dict = {}
    try:
        from app.core.runtime_manager import get_runtime_manager

        runtime_states["llama_server"] = get_runtime_manager().llama_server.state.value
    except Exception as e:
        logger.debug(f"[EngineStatus] RuntimeManager 状态读取失败: {e}")

    for engine in engines:
        engine["runtime_state"] = runtime_states.get(engine["name"])

    try:
        from app.core.vram_detector import get_vram_status_bar_cached

        vram = await asyncio.to_thread(get_vram_status_bar_cached)
    except Exception as e:
        logger.warning(f"[EngineStatus] 显存探测失败: {e}")
        warnings.append("显存探测失败：显卡信息与显存水位暂不可用")
        vram = {
            "gpu_name": "",
            "total_vram_gb": 0,
            "used_vram_gb": 0,
            "free_vram_gb": 0,
            "effective_free_vram_gb": None,
            "level": "unknown",
            "text": "显存探测失败",
            "has_gpu": False,
            "model_name": "",
            "model_size_gb": 0,
            "model_vram_gb": 0,
            "inference_mode": "idle",
        }

    total_vram_gb = float(vram.get("total_vram_gb") or 0)
    raw_free = vram.get("effective_free_vram_gb")
    # 区分「未知/无独立显卡（None）」与「已识别显卡但可用显存 <= 0（真满了）」
    free_vram_gb: Optional[float] = (
        float(raw_free)
        if raw_free is not None and (float(raw_free) > 0 or total_vram_gb > 0)
        else None
    )

    # 新增遥测字段（只增字段，不改既有字段语义）：
    #   gpu_layers / flash_attn / last_benchmark
    # 两个都要探 nvidia-smi（FA 门控）或读 GGUF 头（层数），丢进线程池并发算，
    # 避免把状态页阻塞在子进程上。
    telemetry = await asyncio.gather(*(
        asyncio.to_thread(
            _engine_telemetry,
            engine["name"],
            engine.get("binary_path") or "",
            float(free_vram_gb or 0),
            llama_cfg,
            bool(engine.get("running")),
        )
        for engine in engines
    ))
    for engine, (gpu_layers, flash_attn, accel) in zip(engines, telemetry):
        engine["gpu_layers"] = gpu_layers
        engine["flash_attn"] = flash_attn
        # 加速决策：kind / gpu_layers / reason / verified_by（T-188，只增字段）
        engine["accel"] = accel
        engine["last_benchmark"] = _last_benchmarks.get(engine["name"])

    recommendations = _engine_recommendations(total_vram_gb, free_vram_gb) if with_recommendations else []

    gguf_models = _downloaded_ggufs()
    ollama_engine = next((e for e in engines if e["name"] == "ollama"), {})

    models_dir = ""
    models_dir_in_app_dir = False
    try:
        from app.core.ollama_manager import get_manager

        _mgr = get_manager()
        models_dir = str(_mgr.models_dir)
        models_dir_in_app_dir = bool(_mgr.models_dir_in_app_dir)
    except Exception as e:
        logger.debug(f"[EngineStatus] Ollama 模型目录读取失败: {e}")

    installed_from_tags = list(ollama_engine.get("installed_models") or [])
    installed_from_files = _ollama_manifest_models(models_dir)
    tags_ok = bool(ollama_engine.get("running"))

    installed = list(installed_from_tags)
    for name in installed_from_files:
        if name not in installed:
            installed.append(name)
    installed.sort()

    downloaded = [
        {"filename": item["filename"], "size_gb": item["size_gb"], "source": "gguf_file"}
        for item in gguf_models
    ]
    downloaded += [{"filename": name, "size_gb": None, "source": "ollama"} for name in installed]

    gpu_runtime = None
    try:
        from app.services.ollama_gpu_runtime import get_gpu_runtime_installer, schedule_auto_gpu_runtime
        from app.core.ollama_manager import get_manager
        _mgr_rt = get_manager()
        schedule_auto_gpu_runtime(_mgr_rt)
        gpu_runtime = get_gpu_runtime_installer().get_status(_mgr_rt.data_dir)
    except Exception as exc:
        logger.debug("[EngineStatus] 读取 GPU 加速库补齐状态跳过: %s", exc)

    return {
        "code": 0,
        "success": True,
        "data": {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "engines": engines,
            "active": _active_runtime(),
            "vram": vram,
            "recommendations": recommendations,
            "downloaded_models": downloaded,
            "has_downloaded_models": bool(downloaded),
            "models_scan": {
                "gguf_count": len(gguf_models),
                "ollama_models_dir": models_dir,
                "ollama_models_dir_in_app_dir": models_dir_in_app_dir,
                "ollama_models_from_tags": len(installed_from_tags),
                "ollama_models_from_files": len(installed_from_files),
                "ollama_tags_ok": tags_ok,
                # 清单可信：引擎在线（/api/tags）或磁盘 manifests 可读 —— 否则「空」不可信
                "list_authoritative": tags_ok or bool(installed_from_files),
            },
            "ollama_perf": _ollama_perf_flags(),
            "gpu_runtime": gpu_runtime,
            "warnings": warnings,
        },
    }


class GpuRuntimeInstallRequest(BaseModel):
    mode: str = "auto"  # auto | vulkan | cuda


@router.get("/ollama/gpu-runtime/status")
async def get_ollama_gpu_runtime_status():
    """查询两阶段 GPU 运行库（Vulkan → CUDA）的后台补齐进度与已安装层级。"""
    from app.core.ollama_manager import get_manager
    from app.services.ollama_gpu_runtime import get_gpu_runtime_installer

    mgr = get_manager()
    return {
        "code": 0,
        "success": True,
        "data": get_gpu_runtime_installer().get_status(mgr.data_dir),
    }


@router.post("/ollama/gpu-runtime/install")
async def trigger_ollama_gpu_runtime_install(payload: Optional[GpuRuntimeInstallRequest] = None):
    """手动触发或重试两阶段 GPU 加速库补齐（保存在软件数据目录内，更新不重下）。"""
    from app.core.ollama_manager import get_manager
    from app.services.ollama_gpu_runtime import get_gpu_runtime_installer

    mode = (payload.mode if payload else "auto") or "auto"
    if mode not in ("auto", "vulkan", "cuda"):
        return {"code": 400, "success": False, "message": "无效的加速库模式", "data": None}

    mgr = get_manager()
    installer = get_gpu_runtime_installer()
    asyncio.create_task(installer.ensure_background(mgr, mode=mode))
    return {
        "code": 0,
        "success": True,
        "message": "已启动 GPU 加速库后台补齐任务",
        "data": installer.get_status(mgr.data_dir),
    }


# ============================================================================
# 引擎遥测补充字段：gpu_layers / flash_attn / last_benchmark（T-026）
# ============================================================================
# 这三个字段是「面板要能看见真数字」的最小闭环：
#   gpu_layers   —— 实际/将要下发的 -ngl 与总层数（llama_server 由本项目决定；
#                   ollama 自己按 num_gpu 分派，我们读不到层数 → null，不编造）
#   flash_attn   —— 实际生效状态（on/off/unsupported），门控优先于配置
#   last_benchmark —— 本进程最近一次 POST /api/ollama/benchmark 的结果

_last_benchmarks: Dict[str, Dict] = {}


def _engine_gpu_layers(engine_name: str, available_vram_gb: float) -> Optional[Dict]:
    """llama_server 的 -ngl 决策快照；ollama 不由本项目控制 → None。"""
    if engine_name != "llama_server":
        return None
    try:
        from app.core.runtime_manager import get_runtime_manager

        info = get_runtime_manager().llama_server.resolved_gpu_layers(available_vram_gb)
    except Exception as e:
        logger.warning(f"[EngineStatus] -ngl 决策读取失败: {e}")
        return None
    if not info:
        return None
    return {
        "offloaded": int(info.get("offloaded") or 0),
        "total": int(info.get("total") or 0),
        "estimated": bool(info.get("estimated")),
    }


def _engine_telemetry(
    engine_name: str,
    binary_path: str,
    available_vram_gb: float,
    llama_cfg: Dict,
    running: bool,
) -> tuple:
    """单套引擎的遥测三件套（gpu_layers / flash_attn / accel）。

    一次线程里算完：每个都要摸 nvidia-smi 或读配置，串行会把状态页拖到 20s 超时。
    """
    gpu_layers = _engine_gpu_layers(engine_name, available_vram_gb)
    return (
        gpu_layers,
        _engine_flash_attn(engine_name, llama_cfg),
        _engine_accel(engine_name, binary_path, gpu_layers, running),
    )


def _engine_accel(engine_name: str, binary_path: str, gpu_layers: Optional[Dict], running: bool) -> Dict:
    """引擎的加速决策：{kind, gpu_layers, reason, verified_by}。

    字段语义（前端按这个渲染，不许再解释一遍）：
    - kind：这次真正用的后端（cpu / cuda / vulkan），由探测决定，不由配置口号决定；
    - gpu_layers：卸载到显存的层数；-1 = 层由引擎自己分派，本项目读不到（不许写 0 假装没卸载）；
    - reason：为什么这么选（含显卡型号 / 显存 / 驱动 / 缺哪个库，说人话）；
    - verified_by：runtime 只在引擎真的起来并真跑过一次推理后出现，否则一律 probe。
    """
    from app.core.ollama_manager import (
        ACCEL_CPU,
        ACCEL_GPU_LAYERS_DISPATCHED,
        ACCEL_VERIFIED_PROBE,
        accel_state,
    )

    try:
        plan = dict(accel_state(engine_name, binary_path=binary_path))
    except Exception as e:
        logger.warning(f"[EngineStatus] {engine_name} 加速探测失败: {e}")
        return {
            "kind": ACCEL_CPU,
            "gpu_layers": 0,
            "reason": f"只能用 CPU：加速探测失败（{str(e)[:80]}）",
            "verified_by": ACCEL_VERIFIED_PROBE,
        }
    if engine_name == "llama_server" and plan.get("kind") != ACCEL_CPU:
        # llama-server 的 -ngl 由本项目决定，能给出确切层数
        if isinstance(gpu_layers, dict):
            plan["gpu_layers"] = int(gpu_layers.get("offloaded") or 0)
        else:
            plan["gpu_layers"] = ACCEL_GPU_LAYERS_DISPATCHED
    if not running:
        # 引擎没起来 → 不可能有"真跑过一次推理"的证据，绝不显示 runtime
        plan["verified_by"] = ACCEL_VERIFIED_PROBE
    return plan


def _engine_flash_attn(engine_name: str, llama_cfg: Dict) -> str:
    """Flash Attention 生效状态：on / off / unsupported。"""
    if engine_name == "ollama":
        flags = _ollama_perf_flags()
        if not flags.get("flash_attention_enabled"):
            return "off"
        return "on" if flags.get("flash_attention_supported") else "unsupported"
    try:
        from app.core.runtime_manager import get_runtime_manager, resolve_flash_attn_state

        recorded = get_runtime_manager().llama_server.flash_attn
        if recorded:
            return recorded
        startup = (llama_cfg.get("startupArgs") or {}) if isinstance(llama_cfg, dict) else {}
        return resolve_flash_attn_state(startup.get("flashAttn", "auto"))
    except Exception as e:
        logger.warning(f"[EngineStatus] Flash Attention 状态判定失败: {e}")
        return "off"


# ============================================================================
# 真实吞吐实测（POST /api/ollama/benchmark）
# ============================================================================
# 语义红线：**只测已经在跑的引擎**。引擎没起来就返回明确错误 —— 绝不为测速去
# await start_service() / LlamaServerRuntime.start()，否则「点一下测速」会变成
# 「拉起一个 7B 模型」，吃掉几分钟和几 GB 显存。
# 这里也是**故意不走 llm_helper.call_llm** 的一次直连：测量对象是引擎裸吞吐，
# 网关的重试/路由/计量会把观测值污染成「网关耗时」。
BENCHMARK_PROMPT = "用一句话介绍你自己。"
BENCHMARK_DEFAULT_MAX_TOKENS = 32
BENCHMARK_MAX_TOKENS_LIMIT = 512
BENCHMARK_TIMEOUT_S = 60.0


class BenchmarkRequest(BaseModel):
    engine: str = "llama_server"
    model: Optional[str] = None
    max_tokens: int = BENCHMARK_DEFAULT_MAX_TOKENS


def _benchmark_base_url(engine: str) -> str:
    from app.core.llm_helper import get_runtime_base_url

    return get_runtime_base_url(engine).rstrip("/")


async def _benchmark_probe_engine(engine: str):
    """**只读**探测引擎是否已在运行，返回 (running, base_url, 探测到的模型名)。

    只打 GET /v1/models 与 GET /api/tags|/api/ps，没有任何启动/加载动作。
    """
    base = _benchmark_base_url(engine)
    if engine == "ollama":
        ok, tags = await _probe_json(f"{base}/api/tags", timeout_s=2.0)
        model = ""
        if ok:
            ps_ok, ps = await _probe_json(f"{base}/api/ps", timeout_s=2.0)
            if ps_ok and isinstance(ps, dict):
                for item in ps.get("models") or []:
                    if isinstance(item, dict) and item.get("name"):
                        model = str(item["name"])
                        break
            if not model and isinstance(tags, dict):
                for item in tags.get("models") or []:
                    if isinstance(item, dict) and item.get("name"):
                        model = str(item["name"])
                        break
        return bool(ok), base, model

    ok, payload = await _probe_json(f"{base}/v1/models", timeout_s=2.0)
    model = ""
    if ok and isinstance(payload, dict):
        for item in payload.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                model = str(item["id"])
                break
    return bool(ok), base, model


def _rough_token_count(text: str) -> int:
    """应用层拿不到 usage 时的粗略分词：CJK 每字 1 token，拉丁/数字按词。"""
    import re

    if not text:
        return 0
    cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", text))
    latin = len(re.findall(r"[A-Za-z0-9_]+", text))
    return cjk + latin


@router.post("/ollama/benchmark")
async def benchmark_engine(payload: Optional[BenchmarkRequest] = None):
    """对**已在运行**的引擎做一次非流式 chat/completions，实测 tokens/s。

    返回 {success, data: {engine, model, tokens, seconds, tokens_per_second,
    tokens_estimated}}；引擎未运行 / 超时（60s，可取消）/ 空返回都返回明确错误。
    """
    req = payload or BenchmarkRequest()
    engine = (req.engine or "llama_server").strip()
    if engine not in _ENGINE_LABELS:
        return {
            "success": False,
            "message": f"未知引擎: {engine}（可选 llama_server / ollama）",
            "data": None,
        }
    max_tokens = max(1, min(int(req.max_tokens or BENCHMARK_DEFAULT_MAX_TOKENS), BENCHMARK_MAX_TOKENS_LIMIT))

    running, base, detected_model = await _benchmark_probe_engine(engine)
    if not running:
        return {
            "success": False,
            "message": f"{_ENGINE_LABELS[engine]} 未在运行；测速不会启动引擎，请先启动后重试",
            "data": None,
        }

    model = (req.model or detected_model or "").strip()
    if not model:
        return {
            "success": False,
            "message": f"{_ENGINE_LABELS[engine]} 未加载任何模型，无法测速",
            "data": None,
        }

    body = {
        "model": model,
        "messages": [{"role": "user", "content": BENCHMARK_PROMPT}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=BENCHMARK_TIMEOUT_S, trust_env=False) as client:
            # Ollama 首次冷加载模型可能耗时 10~20s，先做 1-token 预热确保测到的是纯生成速度
            if engine == "ollama":
                warmup_body = {
                    "model": model,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                    "temperature": 0.0,
                    "stream": False,
                }
                await asyncio.wait_for(
                    client.post(f"{base}/v1/chat/completions", json=warmup_body),
                    timeout=BENCHMARK_TIMEOUT_S,
                )
            started = time.perf_counter()
            resp = await asyncio.wait_for(
                client.post(f"{base}/v1/chat/completions", json=body),
                timeout=BENCHMARK_TIMEOUT_S,
            )
    except asyncio.TimeoutError:
        logger.warning(f"[Benchmark] {engine} 测速超过 {BENCHMARK_TIMEOUT_S:.0f}s，已取消")
        return {
            "success": False,
            "message": f"测速超时（{BENCHMARK_TIMEOUT_S:.0f}s）已取消：引擎可能仍在加载模型",
            "data": None,
        }
    except Exception as e:
        logger.warning(f"[Benchmark] {engine} 测速请求失败: {e}")
        return {"success": False, "message": f"测速请求失败: {e}", "data": None}
    seconds = time.perf_counter() - started

    if resp.status_code != 200:
        return {
            "success": False,
            "message": f"引擎返回 HTTP {resp.status_code}: {resp.text[:200]}",
            "data": None,
        }
    try:
        data = resp.json()
    except Exception as e:
        logger.warning(f"[Benchmark] {engine} 响应不是 JSON: {e}")
        return {"success": False, "message": f"引擎响应不是 JSON: {e}", "data": None}

    choices = data.get("choices") or []
    content = ""
    if choices and isinstance(choices[0], dict):
        message = choices[0].get("message") or {}
        content = str(message.get("content") or choices[0].get("text") or "")
    usage = data.get("usage") or {}
    try:
        tokens = int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        tokens = 0
    tokens_estimated = False
    if tokens <= 0:
        tokens = _rough_token_count(content)
        tokens_estimated = True
    if tokens <= 0:
        return {"success": False, "message": "引擎返回空内容（0 token），无法计算吞吐", "data": None}

    tokens_per_second = tokens / seconds if seconds > 0 else 0.0
    result = {
        "engine": engine,
        "model": model,
        "tokens": tokens,
        "seconds": round(seconds, 3),
        "tokens_per_second": round(tokens_per_second, 2),
        "tokens_estimated": tokens_estimated,
    }
    _last_benchmarks[engine] = {
        "tokens_per_second": result["tokens_per_second"],
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": model,
    }
    # 这是本项目里唯一「引擎真跑过一次推理」的实测点：
    # 从这一刻起该引擎的 accel.verified_by 才可以变成 runtime（T-188）。
    try:
        from app.core.ollama_manager import record_inference_verified

        record_inference_verified(engine, f"测速 {result['tokens_per_second']} tok/s（{model}）")
    except Exception as e:
        logger.warning(f"[Benchmark] 运行时加速确认记录失败: {e}")
    logger.info(
        f"[Benchmark] {engine} {model}: {tokens} tokens / {result['seconds']}s "
        f"= {result['tokens_per_second']} tok/s (estimated={tokens_estimated})"
    )
    return {"success": True, "data": result}


class VRAMBudgetCalculateRequest(BaseModel):
    model_size_b: float = 7.0
    quantization: str = "Q4_K_M"
    context_length: int = 4096


@router.get("/hardware-wizard")
@router.get("/ollama/hardware-wizard")
async def get_hardware_wizard():
    """获取硬件体检与私有化模型开箱配置推荐（不足 3 闭环）"""
    try:
        from app.services.vram_budgeter_service import VRAMBudgeterService
        data = VRAMBudgeterService.get_hardware_wizard_recommendations()
        return {"code": 0, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[HardwareWizard] 硬件向导获取失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/vram-budget")
@router.post("/ollama/vram-budget")
async def calculate_vram_budget(req: VRAMBudgetCalculateRequest):
    """计算显存预算与OOM防爆评估（不足 3 闭环）"""
    try:
        from app.services.vram_budgeter_service import VRAMBudgeterService
        data = VRAMBudgeterService.calculate_budget(
            model_size_b=req.model_size_b,
            quantization=req.quantization,
            context_length=req.context_length
        )
        return {"code": 0, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[VRAMBudget] 显存预算精算失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


"""
异步流式 GGUF 模型下载器
支持 ModelScope / HuggingFace 直达链接的分块流式下载，
内存中维护下载任务看板供前端轮询。
"""

import os
import re
import asyncio
import logging
import httpx
from urllib.parse import urlparse, parse_qs, quote
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

from pathlib import Path
_app_root = Path(__file__).resolve().parent.parent.parent
MODELS_DIR = str(_app_root / "data" / "models")
os.makedirs(MODELS_DIR, exist_ok=True)

download_tasks: Dict[str, Dict] = {}
_download_events: Dict[str, asyncio.Event] = {}

_HF_RESOLVE_RE = re.compile(
    r"^https?://(?:huggingface\.co|hf-mirror\.com)/([^/]+/[^/]+)/resolve/([^/]+)/(.+)$",
    re.IGNORECASE,
)
_MS_REPO_RE = re.compile(
    r"^https?://modelscope\.cn/api/v1/models/([^/]+/[^/]+)/repo(?:\?|$)",
    re.IGNORECASE,
)


def _active_models_dir() -> str:
    """动态读取当前生效的本地模型目录（兼容桌面打包路径与用户自定义路径）。"""
    try:
        from app.core.ollama_manager import get_manager
        d = get_manager().models_dir
        if d:
            os.makedirs(d, exist_ok=True)
            return d
    except Exception as exc:
        logger.debug("[Downloader] 读取动态模型目录失败，回退默认目录: %s", exc)
    os.makedirs(MODELS_DIR, exist_ok=True)
    return MODELS_DIR


def _expand_download_candidates(direct_url: str) -> List[str]:
    """
    为 HuggingFace / ModelScope 下载链接生成国内免代理优先的候选通道列表：
    - HF 链接优先走 hf-mirror.com 国内镜像 → 魔搭同仓库直链 → huggingface.co 官方兜底；
    - 魔搭链接保持魔搭优先 → hf-mirror.com 镜像 → huggingface.co 官方兜底。
    """
    url = str(direct_url or "").strip()
    if not url:
        return []
    candidates: List[str] = []

    def _add(u: str) -> None:
        if u and u not in candidates:
            candidates.append(u)

    m_hf = _HF_RESOLVE_RE.match(url)
    if m_hf:
        repo_path, rev, filepath = m_hf.group(1), m_hf.group(2), m_hf.group(3)
        _add(f"https://hf-mirror.com/{repo_path}/resolve/{rev}/{filepath}")
        _add(f"https://modelscope.cn/api/v1/models/{repo_path}/repo?Revision=master&FilePath={quote(filepath, safe='/')}")
        _add(f"https://huggingface.co/{repo_path}/resolve/{rev}/{filepath}")
        return candidates

    m_ms = _MS_REPO_RE.match(url)
    if m_ms:
        repo_path = m_ms.group(1)
        qs = parse_qs(urlparse(url).query)
        filepath = (qs.get("FilePath") or [""])[0]
        _add(url)
        if filepath:
            _add(f"https://hf-mirror.com/{repo_path}/resolve/main/{filepath}")
            _add(f"https://huggingface.co/{repo_path}/resolve/main/{filepath}")
        return candidates

    _add(url)
    return candidates


def _get_dest_path(model_name: str, url: str) -> str:
    clean_name = model_name.replace(' ', '_').replace('/', '_')
    filename = clean_name if clean_name.lower().endswith('.gguf') else f"{clean_name}.gguf"
    return os.path.join(_active_models_dir(), filename)


async def start_background_download(model_name: str, direct_url: str) -> Dict:
    if model_name in download_tasks and download_tasks[model_name]["status"] == "downloading":
        return {"status": "downloading", "msg": "该模型正在下载中"}

    dest_path = _get_dest_path(model_name, direct_url)

    # ===== 断点续传检测：文件已完整存在时直接标记成功 =====
    if os.path.exists(dest_path):
        existing_size = os.path.getsize(dest_path)
        if existing_size > 0:
            # 尝试获取远程文件大小来判断是否完整
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as head_client:
                    head_resp = await head_client.head(direct_url)
                    remote_size = int(head_resp.headers.get("content-length", 0))
                    if remote_size > 0 and existing_size >= remote_size:
                        download_tasks[model_name] = {
                            "status": "success",
                            "progress": 100,
                            "bytes_downloaded": existing_size,
                            "total_bytes": remote_size,
                            "dest_path": dest_path,
                            "error": None,
                        }
                        logger.info(f"[Downloader] 文件已完整存在，跳过下载: {model_name} ({existing_size} bytes)")
                        try:
                            await _auto_register_model(model_name, dest_path)
                        except Exception as exc:
                            logger.debug("[Downloader] Suppressed: %s", exc)
                        return {"status": "success", "dest_path": dest_path}
            except Exception:
                # 无法获取远程大小，如果文件 > 1GB 认为可能完整
                if existing_size > 1024 * 1024 * 1024:
                    download_tasks[model_name] = {
                        "status": "success",
                        "progress": 100,
                        "bytes_downloaded": existing_size,
                        "total_bytes": existing_size,
                        "dest_path": dest_path,
                        "error": None,
                    }
                    logger.info(f"[Downloader] 文件已存在且大于1GB，跳过下载: {model_name}")
                    try:
                        await _auto_register_model(model_name, dest_path)
                    except Exception as exc:
                        logger.debug("[Downloader] Suppressed: %s", exc)
                    return {"status": "success", "dest_path": dest_path}

    download_tasks[model_name] = {
        "status": "downloading",
        "progress": 0,
        "bytes_downloaded": 0,
        "total_bytes": 0,
        "dest_path": dest_path,
        "error": None,
    }

    _download_events[model_name] = asyncio.Event()
    _download_events[model_name].set()

    asyncio.create_task(_do_download(model_name, direct_url, dest_path))

    return {"status": "downloading", "dest_path": dest_path}


async def _do_download(model_name: str, direct_url: str, dest_path: str):
    task = download_tasks[model_name]
    try:
        # 断点续传：检测已下载的字节数
        existing_size = 0
        if os.path.exists(dest_path):
            existing_size = os.path.getsize(dest_path)
            if existing_size > 0:
                task["bytes_downloaded"] = existing_size
                logger.info(f"[Downloader] 断点续传: {model_name}, 已下载 {existing_size} bytes")

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) libai-downloader"}
        if existing_size > 0:
            headers["Range"] = f"bytes={existing_size}-"

        candidate_urls = _expand_download_candidates(direct_url)
        last_err: Optional[Exception] = None
        completed = False

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(connect=15.0, read=600.0, write=30.0, pool=5.0),
        ) as client:
            for idx, target_url in enumerate(candidate_urls):
                try:
                    logger.info(f"[Downloader] 尝试通道 {idx + 1}/{len(candidate_urls)}: {target_url}")
                    async with client.stream("GET", target_url, headers=headers) as response:
                        if response.status_code == 416:
                            # Range Not Satisfiable — 文件已完整
                            task["status"] = "success"
                            task["progress"] = 100
                            logger.info(f"[Downloader] 文件已完整，跳过下载: {model_name}")
                            return
                        if response.status_code not in (200, 206):
                            raise Exception(f"下载通道异常: HTTP {response.status_code}")

                        # 获取总大小（支持 206 Partial Content）
                        content_length = int(response.headers.get("content-length", 0))
                        if response.status_code == 206:
                            total = existing_size + content_length
                        else:
                            total = content_length
                            existing_size = 0
                        task["total_bytes"] = total

                        downloaded = existing_size
                        write_mode = "ab" if response.status_code == 206 else "wb"
                        with open(dest_path, write_mode) as f:
                            async for chunk in response.aiter_bytes(chunk_size=65536):
                                evt = _download_events.get(model_name)
                                if evt and not evt.is_set():
                                    task["status"] = "paused"
                                    logger.info(f"[Downloader] 模型下载已暂停: {model_name}")
                                    return

                                f.write(chunk)
                                downloaded += len(chunk)
                                task["bytes_downloaded"] = downloaded
                                if total > 0:
                                    task["progress"] = min(int((downloaded / total) * 100), 100)
                        completed = True
                        break
                except Exception as cand_err:
                    last_err = cand_err
                    if task.get("status") in ("cancelled", "paused"):
                        return
                    logger.warning(f"[Downloader] 通道 {idx + 1}/{len(candidate_urls)} 失败 ({cand_err})，尝试下一通道...")
                    # 若已有部分进度，切通道时更新 Range 以便续传
                    if os.path.exists(dest_path):
                        existing_size = os.path.getsize(dest_path)
                        if existing_size > 0:
                            headers["Range"] = f"bytes={existing_size}-"

        if not completed:
            raise last_err or Exception("所有下载通道均不可用，请检查网络后重试")

        task["status"] = "success"
        task["progress"] = 100
        # ===== 文件完整性校验：确保写入的字节数与声明的一致 =====
        if os.path.exists(dest_path):
            final_size = os.path.getsize(dest_path)
            task["bytes_downloaded"] = final_size
            if task["total_bytes"] > 0 and final_size < task["total_bytes"]:
                logger.warning(f"[Downloader] 文件大小不一致: 期望 {task['total_bytes']}, 实际 {final_size}")
        logger.info(f"[Downloader] 模型下载完成: {model_name} -> {dest_path}")

        try:
            await _auto_register_model(model_name, dest_path)
        except Exception as reg_err:
            logger.warning(f"[Downloader] 自动注册失败: {reg_err}")

    except Exception as e:
        if task.get("status") == "cancelled":
            return
        task["status"] = "failed"
        task["error"] = str(e)
        logger.error(f"[Downloader] 模型下载失败: {model_name}: {e}")
        # 不删除已下载的部分文件（支持断点续传）



def pause_download(model_name: str) -> bool:
    task = download_tasks.get(model_name)
    if not task or task["status"] != "downloading":
        return False
    evt = _download_events.get(model_name)
    if evt:
        evt.clear()
    task["status"] = "paused"
    return True


def resume_download(model_name: str, direct_url: str) -> bool:
    task = download_tasks.get(model_name)
    if not task or task["status"] != "paused":
        return False
    task["status"] = "downloading"
    evt = _download_events.get(model_name)
    if evt:
        evt.set()
    dest_path = task["dest_path"]
    asyncio.create_task(_do_download(model_name, direct_url, dest_path))
    return True


def cancel_download(model_name: str) -> bool:
    task = download_tasks.get(model_name)
    if not task or task["status"] not in ("downloading", "paused"):
        return False
    task["status"] = "cancelled"
    evt = _download_events.get(model_name)
    if evt:
        evt.set()
    dest_path = task.get("dest_path", "")
    if dest_path and os.path.exists(dest_path):
        try:
            os.remove(dest_path)
        except OSError as exc:
            logger.debug("[Downloader] Suppressed: %s", exc)
    download_tasks.pop(model_name, None)
    _download_events.pop(model_name, None)
    return True


def get_download_status(model_name: str) -> Optional[Dict]:
    return download_tasks.get(model_name)


def get_all_download_statuses() -> Dict[str, Dict]:
    return dict(download_tasks)


async def _auto_register_model(model_name: str, dest_path: str):
    """
    下载完成后自动注册模型到 model_config.json。
    使新模型直接出现在顶部模型选择器中。
    """
    import json
    from app.core.paths import model_config_path
    cfg_path = model_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    config = {}
    if cfg_path.exists():
        with open(cfg_path, "r", encoding="utf-8") as f:
            config = json.load(f)

    local_models = config.get("local_models", [])

    existing_paths = {m.get("path") for m in local_models}
    if dest_path in existing_paths:
        return

    local_models.append({
        "name": model_name,
        "path": dest_path,
        "type": "GGUF",
        "provider": "local",
        "registered_at": __import__("datetime").datetime.now().isoformat(),
    })
    config["local_models"] = local_models

    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

    logger.info(f"[Downloader] 模型已自动注册: {model_name} -> {cfg_path}")

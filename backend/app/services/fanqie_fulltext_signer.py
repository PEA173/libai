"""fanqie_fulltext_signer.py — 番茄 App 阅读接口本地签名服务桥接。

背景：
- 番茄短篇在网页端只下发试读片段（`chapterWordNumber` 远大于实际正文），
  网页通道无法拿到完整正文；
- 完整正文需要 App 侧 `batch_full` + `registerkey` + AES-128-CBC + gzip，
  且依赖 metasec 签名（X-Gorgon/X-Argus 等），纯 Python 无法生成；
- 本模块按需启动随包的 unidbg 签名服务（`backend/tools/fq_signer`），
  由它完成设备注册、签名、取密文与解密，再把纯文本回传给阅读接口。

边界：
- 只读取接口本身返回给游客/当前设备的内容，不做付费绕过；
- 服务不可用或失败时返回 None，由调用方保留原有网页试读链路。
"""

from __future__ import annotations

import asyncio
import atexit
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from loguru import logger

if getattr(sys, "frozen", False):
    _BACKEND_DIR = Path(sys.executable).resolve().parent
    _MEI_DIR = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "_MEIPASS", "") else None
    _SIGNER_CANDIDATES = ([_MEI_DIR / "tools" / "fq_signer"] if _MEI_DIR else []) + [
        _BACKEND_DIR / "tools" / "fq_signer"
    ]
else:
    _BACKEND_DIR = Path(__file__).resolve().parents[2]
    _SIGNER_CANDIDATES = [_BACKEND_DIR / "tools" / "fq_signer"]

_SIGNER_DIR = Path(
    os.environ.get("FQ_SIGNER_DIR")
    or next((p for p in _SIGNER_CANDIDATES if p.exists()), _SIGNER_CANDIDATES[0])
)
_JAR_PATH = _SIGNER_DIR / "unidbg-boot-server.jar"
_JAVA_PATH = _SIGNER_DIR / "runtime" / "bin" / "java.exe"
_PORT = int(os.environ.get("FQ_SIGNER_PORT") or "8099")
_BASE_URL = f"http://127.0.0.1:{_PORT}"
_LOG_PATH = Path(os.environ.get("TEMP") or os.environ.get("TMP") or ".") / "libai_fq_signer.log"

_CACHE_TTL_SECONDS = 3600
_health_lock = asyncio.Lock()
_process: Optional[subprocess.Popen] = None
_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}


def _stop_service() -> None:
    """应用退出时尽量回收签名服务进程。"""
    global _process
    if _process is not None and _process.poll() is None:
        try:
            _process.terminate()
        except Exception as exc:
            logger.warning(f"[FanqieFulltext] 终止签名服务进程失败: {exc}")


atexit.register(_stop_service)


def _spawn_service() -> Optional[subprocess.Popen]:
    """启动本地签名服务（无窗口、仅本机监听），返回进程句柄；资源缺失时返回 None。"""
    if not _JAVA_PATH.exists() or not _JAR_PATH.exists():
        logger.warning(
            "[FanqieFulltext] 签名服务资源缺失，跳过 App 全文通道（jar=%s, java=%s）",
            _JAR_PATH.exists(),
            _JAVA_PATH.exists(),
        )
        return None
    try:
        _SIGNER_DIR.mkdir(parents=True, exist_ok=True)
        log_file = open(_LOG_PATH, "ab")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        return subprocess.Popen(
            [
                str(_JAVA_PATH),
                "-jar",
                str(_JAR_PATH),
                f"--server.port={_PORT}",
                "--server.address=127.0.0.1",
                "--spring.redis.host=0.0.0.0",
                "--fq.api.device-pool.size=1",
                "--spring.main.banner-mode=off",
            ],
            cwd=str(_SIGNER_DIR),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
    except Exception as exc:
        logger.warning(f"[FanqieFulltext] 启动签名服务失败: {exc}")
        return None


async def _is_healthy(client: httpx.AsyncClient) -> bool:
    try:
        resp = await client.get(f"{_BASE_URL}/api/fqnovel/health", timeout=2.0)
        return resp.status_code == 200
    except Exception:
        return False


async def ensure_service(timeout: float = 90.0) -> bool:
    """确保签名服务可用；需要时按需启动并等待健康检查通过。"""
    global _process
    async with _health_lock:
        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                if await _is_healthy(client):
                    return True
                if _process is None or _process.poll() is not None:
                    _process = _spawn_service()
                    if _process is None:
                        return False
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    if await _is_healthy(client):
                        logger.info("[FanqieFulltext] 本地签名服务已就绪")
                        return True
                    if _process.poll() is not None:
                        logger.warning(
                            f"[FanqieFulltext] 签名服务提前退出，exit={_process.returncode}"
                        )
                        return False
                    await asyncio.sleep(0.5)
        except Exception as exc:
            logger.warning(f"[FanqieFulltext] 等待签名服务异常: {exc}")
        return False


async def fetch_full_chapter(
    book_id: str,
    item_id: str,
    *,
    timeout: float = 180.0,
) -> Optional[Dict[str, Any]]:
    """获取单章完整正文；失败返回 None（调用方保留原链路）。"""
    clean_book = str(book_id or "").replace("fanqie_", "").strip()
    clean_item = str(item_id or "").strip()
    if not clean_book or not clean_item:
        return None

    cache_key = f"{clean_book}:{clean_item}"
    cached = _cache.get(cache_key)
    now = time.time()
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]

    if not await ensure_service():
        return None

    url = f"{_BASE_URL}/api/fqnovel/chapter/{clean_book}/{clean_item}"
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            logger.warning(f"[FanqieFulltext] 章节接口 HTTP {resp.status_code}: {clean_book}/{clean_item}")
            return None
        payload = resp.json() or {}
        if payload.get("code") != 0:
            logger.warning(
                f"[FanqieFulltext] 章节接口失败 code={payload.get('code')} msg={payload.get('message')}"
            )
            return None
        data = payload.get("data") or {}
        text = str(data.get("txtContent") or "").strip()
        raw = str(data.get("rawContent") or "")
        if not text:
            return None
        result = {
            "title": str(data.get("title") or "").strip(),
            "author": str(data.get("authorName") or "").strip(),
            "content": text,
            "raw_content": raw,
            "word_count": len(text),
        }
        _cache[cache_key] = (now, result)
        return result
    except Exception as exc:
        logger.warning(f"[FanqieFulltext] 获取全文失败 {clean_book}/{clean_item}: {exc}")
        return None

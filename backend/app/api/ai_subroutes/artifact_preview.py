"""全类型对话内嵌交付物安全预览端点（MD / HTML / 图片 / 视频 / 音频 / 代码文本）。

路由合入 /api/ai/*（规则 A）：
  - GET /api/ai/artifact-preview?path=...&mode=preview  返回文件元信息 + 文本预览片段 + rawUrl
  - GET /api/ai/artifact-preview?path=...&mode=raw      安全返回原始文件流（支持视频 Range 拖动与图片/HTML 渲染）

安全边界：
  - 严格校验绝对路径，阻断敏感凭据（.env / .ssh / id_rsa / secrets）与系统关键目录（Windows / Program Files）；
  - 仅放行工作区 / 软件数据目录 / 导出目录 / 用户配置工作区根下的真实存在普通文件。
"""
from __future__ import annotations

import logging
import mimetypes
import os
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from app.middleware.auth import require_auth

logger = logging.getLogger(__name__)
router = APIRouter()

_MD_EXTS = {".md", ".markdown", ".mdx"}
_HTML_EXTS = {".html", ".htm"}
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp", ".ico", ".avif"}
_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v", ".ogv"}
_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}
_TEXT_EXTS = {
    ".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".csv", ".tsv",
    ".py", ".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".sql", ".sh", ".ps1",
    ".xml", ".log",
}

_SENSITIVE_NAMES = {
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", ".secret_key",
    ".auth_secret_key", "model_config.json", "mcp_servers.json", "provider_keys.json",
}
# 文件名含这些片段的（如 fanqie_cookies.json）一律按凭据处理：
# 工作区根被指到软件目录后，登录 Cookie 不能当普通 JSON 预览。
_SENSITIVE_NAME_TOKENS = ("cookie", "credential", "api_key", "apikey", "private_key")
_SENSITIVE_SUFFIXES = {".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".log", ".key", ".pem"}
_SENSITIVE_PARTS = {".ssh", ".aws", ".gnupg", "windows", "program files", "program files (x86)", "system32"}
_MAX_RAW_BYTES = 200 * 1024 * 1024  # 200 MB


def _classify_kind(ext: str) -> str:
    e = ext.lower()
    if e in _MD_EXTS:
        return "markdown"
    if e in _HTML_EXTS:
        return "html"
    if e in _IMG_EXTS:
        return "image"
    if e in _VIDEO_EXTS:
        return "video"
    if e in _AUDIO_EXTS:
        return "audio"
    if e in _TEXT_EXTS:
        return "text"
    return "file"


def _is_within_root(target: Path, root: Path) -> bool:
    """带路径段边界校验的目录归属判断（Windows 下大小写不敏感，防兄弟目录前缀穿透）。"""
    try:
        t_parts = tuple(part.lower() for part in target.resolve().parts)
        r_parts = tuple(part.lower() for part in root.resolve().parts)
        return len(t_parts) >= len(r_parts) and t_parts[: len(r_parts)] == r_parts
    except Exception as err:
        logger.debug("[artifact_preview] 路径归属校验异常: %s", err)
        return False


def _data_roots() -> List[Path]:
    """候选数据根目录：路径模块 / 打包后端 / 当前工作目录，逐个独立探测。

    不能把三者写在同一个 try 里——旧版 paths.py 没有 EXPORTS_DIR 时，
    一个 ImportError 会把后面所有根目录一起跳过，最终 roots=[]，
    导致所有交付物预览一律 403（2026-12-08 安装版实测）。
    """
    roots: List[Path] = []
    try:
        from app.core.paths import DATA_DIR

        roots.append(Path(DATA_DIR).resolve())
    except Exception as err:
        logger.warning("[artifact_preview] 读取 DATA_DIR 失败（继续探测其它根）: %s", err)
    try:
        import sys as _sys

        roots.append((Path(_sys.executable).resolve().parent / "data").resolve())
    except Exception as err:
        logger.warning("[artifact_preview] 推导可执行文件数据目录失败: %s", err)
    try:
        roots.append((Path.cwd().resolve() / "data").resolve())
    except Exception as err:
        logger.warning("[artifact_preview] 推导工作目录数据目录失败: %s", err)
    try:
        roots.append((Path(__file__).resolve().parents[3] / "data").resolve())
    except Exception as err:
        logger.warning("[artifact_preview] 推导模块数据目录失败: %s", err)

    uniq: List[Path] = []
    seen = set()
    for r in roots:
        s = str(r).lower()
        if s not in seen:
            seen.add(s)
            uniq.append(r)
    return uniq


def _allowed_roots(workspace_root: str = "") -> List[Path]:
    roots: List[Path] = []
    for data_root in _data_roots():
        for sub in (
            "artifacts",
            "exports",
            "covers",
            "uploads",
            "micro_plugins",
            "mcp_adapters",
            "workspace",
            "reports",
        ):
            roots.append(data_root / sub)

    # 旧版 paths.py 可能没有 EXPORTS_DIR；单独探测，缺了也不影响其它根
    try:
        from app.core.paths import EXPORTS_DIR

        if EXPORTS_DIR:
            roots.append(Path(EXPORTS_DIR).resolve())
    except Exception as err:
        logger.debug("[artifact_preview] 读取 EXPORTS_DIR 跳过: %s", err)

    # 安装版由 mcp_tools / AI 把自定义适配器落在 <app_root>/mcp 或 <backend>/mcp
    # （如 D:\libai\libai-desktop\mcp\wechat-chat.py）；这是 data/mcp_adapters 之外
    # 的另一条真实落盘路径，漏掉会让生成的脚本卡片一律 403。
    try:
        import sys as _sys

        roots.append((Path(_sys.executable).resolve().parents[2] / "mcp").resolve())
        roots.append((Path(_sys.executable).resolve().parent / "mcp").resolve())
    except Exception as err:
        logger.warning("[artifact_preview] 推导可执行文件 MCP 目录失败: %s", err)
    try:
        roots.append((Path.cwd().resolve().parents[1] / "mcp").resolve())
        roots.append((Path.cwd().resolve() / "mcp").resolve())
    except Exception as err:
        logger.warning("[artifact_preview] 推导工作目录 MCP 目录失败: %s", err)

    # 用户在设置里配置的工作区根（未配置时 = 软件根）。由调用方从策略库读出后传入，
    # 这里保持同步纯函数，避免把数据库读取塞进路径校验。
    if workspace_root:
        try:
            roots.append(Path(workspace_root).resolve())
        except Exception as err:
            logger.warning("[artifact_preview] 工作区根解析失败（跳过）: %s", err)

    # 去重
    uniq: List[Path] = []
    seen = set()
    for r in roots:
        s = str(r).lower()
        if s not in seen:
            seen.add(s)
            uniq.append(r)
    return uniq


def _resolve_safe_file(raw_path: str, workspace_root: str = "") -> Path:
    text = (raw_path or "").strip().strip('"').strip("'")
    if not text:
        raise HTTPException(status_code=400, detail="缺少文件路径")
    p = Path(text)
    if not p.is_absolute():
        # 优先在交付物/导出/工作区根中解析相对路径
        for root in _allowed_roots(workspace_root):
            cand = (root / p).resolve()
            if cand.is_file():
                p = cand
                break
        else:
            p = p.resolve()
    else:
        p = p.resolve()

    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    lower_name = p.name.lower()
    if (
        lower_name in _SENSITIVE_NAMES
        or lower_name.startswith(".env.")
        or any(tok in lower_name for tok in _SENSITIVE_NAME_TOKENS)
        or p.suffix.lower() in _SENSITIVE_SUFFIXES
    ):
        raise HTTPException(status_code=403, detail="受保护的应用数据或凭据文件不可预览")
    lower_parts = {part.lower() for part in p.parts}
    if lower_parts & _SENSITIVE_PARTS:
        raise HTTPException(status_code=403, detail="受保护的系统目录不可预览")

    roots = _allowed_roots(workspace_root)
    if not any(_is_within_root(p, r) for r in roots):
        logger.warning(
            "[artifact_preview] 拒绝预览（不在白名单）: %s；允许根=%s",
            p, [str(r) for r in roots],
        )
        raise HTTPException(status_code=403, detail="仅支持预览工作区或交付物目录内的文件")
    return p


@router.get("/artifact-preview")
async def get_artifact_preview(
    path: str = Query(..., description="本地交付物文件路径"),
    mode: str = Query("preview", description="preview 返回元信息与文本摘要；raw 返回原始文件流"),
    _auth: None = Depends(require_auth),
) -> Any:
    # 工作区根的唯一真源在权限策略里（未配置时 = 软件根），与写门禁/内核围栏同源。
    workspace_root = ""
    try:
        from app.core.ai_write_permission import effective_workspace_root

        workspace_root = await effective_workspace_root()
    except Exception as err:
        logger.warning("[artifact_preview] 读取工作区根失败（仅影响工作区文件预览）: %s", err)
    target = _resolve_safe_file(path, workspace_root=workspace_root)
    ext = target.suffix.lower()
    kind = _classify_kind(ext)
    size = target.stat().st_size
    mime, _ = mimetypes.guess_type(str(target))
    if not mime:
        mime = {
            "markdown": "text/markdown; charset=utf-8",
            "html": "text/html; charset=utf-8",
            "text": "text/plain; charset=utf-8",
            "image": "image/png",
            "video": "video/mp4",
            "audio": "audio/mpeg",
        }.get(kind, "application/octet-stream")

    if mode == "raw":
        if size > _MAX_RAW_BYTES:
            raise HTTPException(status_code=413, detail="文件超过 200MB 预览上限，请直接在本地目录打开")
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        # HTML/SVG 强制附件下载 + sandbox CSP，杜绝同源脚本执行
        if kind == "html" or ext == ".svg":
            headers["Content-Security-Policy"] = "sandbox"
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(target.name)}"
        return FileResponse(path=str(target), media_type=mime, filename=target.name, headers=headers)

    text_preview = ""
    truncated = False
    if kind in ("markdown", "html", "text"):
        max_bytes = 64 * 1024
        try:
            with target.open("rb") as fh:
                chunk = fh.read(max_bytes + 1)
            truncated = len(chunk) > max_bytes
            text_preview = chunk[:max_bytes].decode("utf-8", errors="replace")
        except Exception as err:
            raise HTTPException(status_code=500, detail=f"读取预览失败: {err}")

    encoded = quote(str(target), safe="")
    payload: Dict[str, Any] = {
        "kind": kind,
        "name": target.name,
        "ext": ext.lstrip(".").upper() or "FILE",
        "path": str(target),
        "size": size,
        "mime": mime,
        "truncated": truncated,
        "text_preview": text_preview,
        "raw_url": f"/api/ai/artifact-preview?path={encoded}&mode=raw",
    }
    return {"code": 0, "data": payload}

"""
backend/app/core/remote_web.py — 公网远程访问的生产装配（T-445）

背景：公网经 cloudflare 隧道访问时，若隧道指向 Vite 开发服务器，首屏要拉数百个
未压缩 ES 模块（每模块一个 RTT），经公网基本不可用。这里把 `ui-frontend/dist`
交给后端托管，使「一个端口 + 一条隧道 + 一套缓存」成立：

1. 静态资源命中内容哈希 → `Cache-Control: immutable`，二次访问零请求体；
2. index.html 不缓存，保证发版即生效；无哈希公共文件（logo.png、favicon 等）
   `no-cache` 每次用 ETag 校验，升级换图不用手动清缓存就能看到新图
   （2026-12-22 修复：原 max-age=3600 让安装版升级后旧 logo 在缓存有效期内继续显示）；
3. 构建期预压缩产物（dist 内同名 `*.br` / `*.gz`）优先直发，避免每个请求现压缩
   （brotli 由 vite 构建期的 node:zlib 生成，后端不需要第三方依赖）；
4. SPA 深链（/bookshelf/1 之类）回退到 index.html；
5. `/api`、`/ws`、`/docs` 等一律交还原有路由，"接口优先"不会被静态托管吞掉；
6. SSE 响应统一补 `X-Accel-Buffering: no`，避免隧道/反代把事件流攒成一坨。

开关（不改默认开发行为）：
    LZH_WEB_STATIC = auto(默认) | on | off   # auto：dist 存在才托管
    LZH_WEB_DIST   = 覆盖 dist 目录

开发模式仍用 http://127.0.0.1:5200（Vite，带 HMR）；只有启用静态托管时隧道
才改指后端端口（见 app/api/mobile_sync.py）。
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
import re
from pathlib import Path
from typing import Optional

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import FileResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

# ============================================================
# 目录解析与开关
# ============================================================

_DIST_CANDIDATES = (
    Path("ui-frontend") / "dist",
    Path("..") / "ui-frontend" / "dist",
)


def _repo_root() -> Path:
    """仓库主工作区（含 ui-frontend/）。打包后没有前端源码树，返回可执行目录。"""
    from app.core.paths import REPO_ROOT

    return Path(REPO_ROOT)


def resolve_dist_dir() -> Optional[Path]:
    """定位前端构建产物目录；找不到返回 None。"""
    override = (os.getenv("LZH_WEB_DIST") or "").strip()
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            path = _repo_root() / path
        return path.resolve() if (path / "index.html").is_file() else None

    root = _repo_root()
    for candidate in _DIST_CANDIDATES:
        path = (root / candidate).resolve()
        if (path / "index.html").is_file():
            return path
    return None


def static_host_enabled() -> bool:
    mode = (os.getenv("LZH_WEB_STATIC") or "auto").strip().lower()
    if mode in ("off", "0", "false", "no", "dev"):
        return False
    if mode in ("on", "1", "true", "yes", "prod"):
        return resolve_dist_dir() is not None
    return resolve_dist_dir() is not None


# ============================================================
# 缓存策略
# ============================================================

# 传递路径：接口/文档/WebSocket 等一律不进静态托管（"接口优先"）
PASSTHROUGH_PREFIXES: tuple[str, ...] = (
    "/api",
    "/ws",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/dsh-whale",
    "/health",
)

# 构建产物带内容哈希：Vite 默认 assets/<name>-<hash8>.js
_HASHED_ASSET = re.compile(r"-[A-Za-z0-9_-]{8,}\.(?:js|mjs|css|woff2?|ttf|svg|png|jpe?g|webp|avif|ico|wasm|json)$")

NO_STORE = "no-store, no-cache, must-revalidate"
IMMUTABLE = "public, max-age=31536000, immutable"
# 无哈希公共文件（public/ 直拷的 logo.png、favicon、平台图标等）：文件名不变、内容会随
# 版本变，必须每次校验。no-cache = 可存但用前必校验，ETag 命中走 304，本地托管代价可忽略；
# 给 max-age 会让升级后旧图在有效期内继续显示（2026-12-22 实测翻车）。
REVALIDATE = "no-cache"

# Windows 上注册表里的 MIME 映射不可靠（.js 常被映射成 text/plain），显式兜底
_EXPLICIT_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".wasm": "application/wasm",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


def _media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _EXPLICIT_TYPES:
        return _EXPLICIT_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _cache_policy(rel_path: str) -> str:
    name = rel_path.rsplit("/", 1)[-1]
    if name.endswith(".html"):
        return NO_STORE
    if _HASHED_ASSET.search(name):
        return IMMUTABLE
    return REVALIDATE


def _pick_encoding(path: Path, accept_encoding: str) -> tuple[Path, str]:
    """按 Accept-Encoding 选预压缩变体；没有则回退原文件。"""
    accepted = (accept_encoding or "").lower()
    if "br" in accepted:
        candidate = path.with_name(path.name + ".br")
        if candidate.is_file():
            return candidate, "br"
    if "gzip" in accepted:
        candidate = path.with_name(path.name + ".gz")
        if candidate.is_file():
            return candidate, "gzip"
    return path, ""


# ============================================================
# 静态托管（ASGI 中间件）
# ============================================================


class StaticSiteMiddleware:
    """把构建产物挂到站点根：先命中磁盘文件，再回退 index.html。"""

    def __init__(self, app: ASGIApp, dist_dir: Path) -> None:
        self.app = app
        self.dist_dir = dist_dir.resolve()
        self.index_file = self.dist_dir / "index.html"

    def _is_passthrough(self, path: str) -> bool:
        for prefix in PASSTHROUGH_PREFIXES:
            if path == prefix or path.startswith(prefix + "/"):
                return True
        return False

    def _resolve_file(self, path: str) -> Optional[Path]:
        rel = path.lstrip("/")
        if not rel or rel.endswith("/"):
            return None
        candidate = (self.dist_dir / rel).resolve()
        # 越界防护（../）：只允许 dist 目录内的文件
        try:
            candidate.relative_to(self.dist_dir)
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or "/"
        if self._is_passthrough(path) or scope.get("method", "GET").upper() not in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        target = self._resolve_file(path)

        if target is None:
            # 深链回退：无扩展名的路径（/、/bookshelf/42）当页面处理，回 index.html；
            # 带扩展名的资源缺失就老老实实 404，别把 index.html 当成 JS 发给浏览器。
            # 这里刻意不看 Accept 头：curl / 探活脚本不带 text/html 也该拿到页面。
            if "." in path.rsplit("/", 1)[-1]:
                await self.app(scope, receive, send)
                return
            target = self.index_file

        rel = target.relative_to(self.dist_dir).as_posix()
        variant, encoding = _pick_encoding(target, headers.get("accept-encoding", ""))
        response_headers = {"Cache-Control": _cache_policy(rel)}

        # 条件请求：FileResponse 只发 ETag 不处理 If-None-Match，不补这段
        # no-cache 的无哈希文件每次都要全量重下。ETag 公式与 FileResponse 一致。
        try:
            stat = variant.stat()
        except OSError:
            stat = None
        if stat is not None:
            etag = '"' + hashlib.md5(
                f"{stat.st_mtime}-{stat.st_size}".encode(), usedforsecurity=False
            ).hexdigest() + '"'
            inm = headers.get("if-none-match", "")
            candidates = [t.strip().removeprefix("W/") for t in inm.split(",") if t.strip()]
            if etag in candidates or "*" in candidates:
                not_modified = {"Cache-Control": response_headers["Cache-Control"], "ETag": etag}
                if encoding:
                    not_modified["Vary"] = "Accept-Encoding"
                await Response(status_code=304, headers=not_modified)(scope, receive, send)
                return
        if encoding:
            response_headers["Content-Encoding"] = encoding
            response_headers["Vary"] = "Accept-Encoding"

        # FileResponse 自带 ETag / Last-Modified / Range / HEAD 处理；
        # 预压缩变体是构建期一次生成的静态文件，直接交给它即可。
        response = FileResponse(
            variant,
            media_type=_media_type(target),
            headers=response_headers,
        )
        await response(scope, receive, send)


# ============================================================
# SSE 不被缓冲
# ============================================================


class SSEProxyHeaderMiddleware:
    """给所有 SSE 响应补反代/隧道需要的头。

    gzip 中间件已按 Content-Type 排除 text/event-stream（不压缩），这里只负责
    让中间层不要攒包：`X-Accel-Buffering: no` 是 nginx/cloudflare 系列认的开关。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if headers.get("content-type", "").lower().startswith("text/event-stream"):
                    headers["X-Accel-Buffering"] = "no"
                    if not headers.get("cache-control"):
                        headers["Cache-Control"] = "no-cache"
            await send(message)

        await self.app(scope, receive, _send)


# ============================================================
# 装配入口
# ============================================================


def install_remote_web(app, *, enable_static: Optional[bool] = None) -> dict:
    """装配远程访问相关中间件；返回一份可打印/可断言的装配摘要。"""
    summary = {"static_host": False, "dist_dir": "", "sse_headers": True}

    # SSE 头要在最外层之前装配：Starlette 后加入的中间件更靠外，这里先装一层
    if not getattr(app.state, "t445_sse_middleware", False):
        app.add_middleware(SSEProxyHeaderMiddleware)
        app.state.t445_sse_middleware = True

    enabled = static_host_enabled() if enable_static is None else enable_static
    if not enabled:
        logger.info("[RemoteWeb] 静态托管未启用（开发模式仍走 Vite 5200）")
        return summary

    dist_dir = resolve_dist_dir()
    if dist_dir is None:
        logger.warning("[RemoteWeb] 未找到前端构建产物（ui-frontend/dist/index.html），跳过静态托管")
        return summary
    if getattr(app.state, "t445_static_host", False):
        summary.update({"static_host": True, "dist_dir": str(dist_dir)})
        return summary

    app.add_middleware(StaticSiteMiddleware, dist_dir=dist_dir)
    app.state.t445_static_host = True
    summary.update({"static_host": True, "dist_dir": str(dist_dir)})
    logger.info("[RemoteWeb] 已托管前端静态目录: %s", dist_dir)
    return summary

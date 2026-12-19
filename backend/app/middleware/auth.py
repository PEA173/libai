"""统一鉴权中间件（纯 ASGI，同时覆盖 HTTP 与 WebSocket）。

口径：
- 直连回环（无转发头）是本机信任面；
- 局域网直连、Vite 代理转发（xfwd）、Cloudflare 隧道（cf 头 / trycloudflare 主机）
  一律视为远程，/api 与 WS 必须带凭据；
- 远程凭据二选一：设备密钥（Bearer / ?token= / ?authToken=），或远程访问 PIN
  （X-Libai-Pin 头 / ?pin= / libai_pin cookie）。PIN 只在远程访问已开启
  （局域网远程开 / 隧道活跃 / 配了自建域名）时放行，且校验限流；
  扫码打开的页面凭 PIN 即可加载完整工作区数据（不只同屏 WS）。
- PIN 经 URL/头首次校验通过后写入 HttpOnly cookie，之后页面内所有
  fetch/axios/WS 自动携带，不必每个请求拼 PIN。
- AUTH_ENABLED 开启时 HTTP 全量校验（白名单除外），WS 远程校验；
- DELETE 始终校验（本机也要设备密钥；远程带 PIN 或设备密钥均可，
  端点级的 require_destructive_auth 仍只认设备密钥，护住改 PIN/停隧道等控制面）。
"""
import logging
import secrets
from typing import List, Optional, Tuple
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.pipeline_config import settings

logger = logging.getLogger(__name__)
_LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient", ""}
PIN_COOKIE = "libai_pin"


def _headers(scope) -> dict:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


def _is_remote(scope) -> bool:
    client = (scope.get("client") or ("",))[0] or ""
    if client not in _LOOPBACK:
        return True
    headers = _headers(scope)
    for name in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        val = (headers.get(name) or "").split(",")[0].strip()
        if val and val not in _LOOPBACK:
            return True
    host = (headers.get("host") or "").split(":")[0].lower()
    if host.endswith(".trycloudflare.com"):
        return True
    return False


def _client_key(scope) -> str:
    headers = _headers(scope)
    for name in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        val = (headers.get(name) or "").split(",")[0].strip()
        if val:
            return val
    return (scope.get("client") or ("unknown",))[0] or "unknown"


def _token_from_scope(scope) -> str:
    headers = _headers(scope)
    auth = headers.get("authorization") or ""
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    qs = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    for key in ("token", "authToken"):
        if qs.get(key):
            return qs[key][0].strip()
    return ""


def _pin_from_scope(scope) -> Tuple[str, str]:
    """提取 PIN 及其来源（header/query/cookie），无则 ('', '')。

    ?token= 不在这里当 PIN：它首先是设备密钥通道，只有设备密钥校验失败后
    才在 _credentials_ok 里作为旧版二维码 PIN 兜底，避免正常设备密钥请求
    被误记 PIN 失败。
    """
    headers = _headers(scope)
    pin = (headers.get("x-libai-pin") or "").strip()
    if pin:
        return pin, "header"
    qs = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    if qs.get("pin") and qs["pin"][0].strip():
        return qs["pin"][0].strip(), "query"
    cookie = headers.get("cookie") or ""
    for part in cookie.split(";"):
        name, _, value = part.strip().partition("=")
        if name == PIN_COOKIE and value.strip():
            return value.strip(), "cookie"
    return "", ""


def _verify_pin_value(scope, pin: str, source: str) -> Tuple[bool, bool, str]:
    if not pin:
        return False, False, ""
    try:
        from app.core import remote_access

        if not remote_access.remote_access_enabled():
            return False, False, source
        ok, locked = remote_access.verify_pin(pin, _client_key(scope))
        return ok, locked, source
    except Exception as exc:  # 鉴权链异常一律 fail-closed
        logger.warning("[Auth] PIN 校验异常，按拒绝处理: %s", exc)
        return False, False, source


def _credentials_ok(scope) -> Tuple[bool, bool, str]:
    """设备密钥或 PIN 任一通过。返回 (通过, 限流锁定, PIN来源)。

    每个请求只评估一次 PIN，避免失败被重复计数加速锁定。
    """
    token = _token_from_scope(scope)
    if verify_token(token):
        return True, False, ""
    pin, source = _pin_from_scope(scope)
    if pin:
        return _verify_pin_value(scope, pin, source)
    if token:
        # 旧版公网二维码把 PIN 放在 ?token= 里：设备密钥不匹配时按 PIN 兜底
        return _verify_pin_value(scope, token, "query")
    return False, False, ""


class AuthMiddleware:
    def __init__(self, app, skip_paths: List[str] | None = None):
        self.app = app
        self.skip_paths = set(skip_paths or [])

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "websocket":
            path = scope.get("path") or ""
            # 手机同步 WS 自带 PIN 门禁（mobile_sync 端点内校验，含限流）
            if path.endswith("/sync/ws"):
                return await self.app(scope, receive, send)
            if _is_remote(scope):
                ok, _locked, _src = _credentials_ok(scope)
                if not ok:
                    await send({"type": "websocket.close", "code": 4401, "reason": "unauthorized"})
                    return
            return await self.app(scope, receive, send)

        if scope.get("type") != "http":
            return await self.app(scope, receive, send)

        request = Request(scope)
        path = request.url.path
        remote = _is_remote(scope)

        # 凭据只评估一次：远程请求（或全局鉴权开启）先算清，
        # 扫码落地页（非 /api 带 ?pin=）也靠这次评估种 cookie。
        cred_ok, cred_locked, pin_source = (False, False, "")
        if remote or settings.AUTH_ENABLED:
            cred_ok, cred_locked, pin_source = _credentials_ok(scope)

        async def send_with_cookie(message):
            if (
                message["type"] == "http.response.start"
                and cred_ok
                and pin_source in ("query", "header")
            ):
                pin, _ = _pin_from_scope(scope)
                if not pin:
                    pin = _token_from_scope(scope)  # 旧版 ?token=PIN 二维码
                headers = list(message.get("headers", []))
                cookie = f"{PIN_COOKIE}={pin}; Path=/; HttpOnly; SameSite=Lax"
                headers.append((b"set-cookie", cookie.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        if request.method == "DELETE" and path.startswith("/api/"):
            ok, locked = (cred_ok, cred_locked) if remote else (verify_token(_token_from_scope(scope)), False)
            if not ok:
                if locked:
                    resp = JSONResponse(status_code=429, content={"detail": "PIN 校验失败次数过多，请稍后再试"})
                elif _token_from_scope(scope) or _pin_from_scope(scope)[0]:
                    # 带了凭据但无效：403（与既有棘轮口径一致）
                    resp = JSONResponse(status_code=403, content={"detail": "认证凭据无效"})
                else:
                    resp = JSONResponse(status_code=401, content={"detail": "删除操作需要设备密钥或有效的远程访问 PIN"})
                return await resp(scope, receive, send)
            return await self.app(scope, receive, send_with_cookie)

        # 远程（LAN/隧道/代理转发）访问 API 必须鉴权，与全局开关无关；
        # 静态前端资源放行，凭据经 PIN cookie / Bearer 携带。
        tunnel = bool(getattr(settings, "TUNNEL_AUTH_REQUIRED", False))
        need = settings.AUTH_ENABLED or (remote and path.startswith("/api/")) or (tunnel and remote)
        if not need:
            return await self.app(scope, receive, send_with_cookie)
        if path in self.skip_paths and not (remote and path in ("/docs", "/redoc", "/openapi.json", "/ws/notifications")):
            return await self.app(scope, receive, send_with_cookie)
        ok, locked = cred_ok, cred_locked
        if not ok:
            if locked:
                resp = JSONResponse(status_code=429, content={"detail": "PIN 校验失败次数过多，请稍后再试"})
            else:
                resp = JSONResponse(status_code=401, content={"detail": "未提供或无效的认证凭据"})
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send_with_cookie)


def pin_cookie_header(scope) -> Optional[str]:
    """远程请求带有效 PIN（query/header）时返回应种下的 cookie 头值，否则 None。

    供不经本中间件的通道（如局域网网关代理开发服页面）复用同一口径。
    """
    if not _is_remote(scope):
        return None
    ok, _locked, source = _credentials_ok(scope)
    if not ok or source not in ("query", "header"):
        return None
    pin, _ = _pin_from_scope(scope)
    if not pin:
        pin = _token_from_scope(scope)
    if not pin:
        return None
    return f"{PIN_COOKIE}={pin}; Path=/; HttpOnly; SameSite=Lax"


def verify_token(token: str) -> bool:
    """校验设备密钥；空密钥或空 token 一律不通过。"""
    expected = str(getattr(settings, "AUTH_SECRET_KEY", "") or "")
    supplied = str(token or "")
    return bool(expected and supplied) and secrets.compare_digest(supplied, expected)


def _bearer_token(request: Request) -> str:
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="未提供认证凭据")
    return auth_header[7:].strip()


def require_auth(request: Request):
    if not settings.AUTH_ENABLED and not _is_remote(request.scope):
        return None
    ok, _locked, _src = _credentials_ok(request.scope)
    if not ok:
        from fastapi import HTTPException
        if not _token_from_scope(request.scope) and not _pin_from_scope(request.scope)[0]:
            raise HTTPException(status_code=401, detail="未提供认证凭据")
        raise HTTPException(status_code=403, detail="认证凭据无效")
    return None


def require_destructive_auth(request: Request):
    """破坏性/高危操作独立门禁：只认设备密钥，远程 PIN 不放行控制面。"""
    token = _bearer_token(request)
    if not verify_token(token):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="认证凭据无效")
    return None

"""
统一鉴权中间件
使用简单的设备密钥（Bearer Token）机制，无需完整的用户体系。
"""
import secrets
import logging
from typing import List

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.pipeline_config import settings

logger = logging.getLogger(__name__)


class AuthMiddleware(BaseHTTPMiddleware):
    """统一鉴权中间件

    当 AUTH_ENABLED=True 时生效：
    - 从 Authorization header 提取 Bearer token
    - 与 AUTH_SECRET_KEY 比对
    - 白名单路径跳过鉴权
    """

    def __init__(self, app, skip_paths: List[str] | None = None):
        super().__init__(app)
        self.skip_paths = set(skip_paths or [])

    async def dispatch(self, request: Request, call_next):
        # 破坏性请求（当前实现为全部 DELETE）：即使全局 AUTH_ENABLED=False，
        # 也必须携带设备密钥。删除类操作不可恢复，不能因为默认只监听回环
        # 就完全无认证；本机前端经 /api/auth/local-bootstrap 领取同一把密钥。
        if request.method == "DELETE" and request.url.path.startswith("/api/"):
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "删除操作需要设备密钥，请先完成本机鉴权引导"},
                )
            if not verify_token(auth_header[7:].strip()):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "认证凭据无效"},
                )
            return await call_next(request)

        if not settings.AUTH_ENABLED:
            return await call_next(request)

        if request.url.path in self.skip_paths:
            return await call_next(request)

        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={"detail": "未提供认证凭据，请在 Authorization header 中提供 Bearer token"}
            )

        token = auth_header[7:]
        if not secrets.compare_digest(token, settings.AUTH_SECRET_KEY):
            return JSONResponse(
                status_code=403,
                content={"detail": "认证凭据无效"}
            )

        return await call_next(request)


def verify_token(token: str) -> bool:
    """校验设备密钥；空密钥或空 token 一律不通过。"""
    expected = str(getattr(settings, "AUTH_SECRET_KEY", "") or "")
    supplied = str(token or "")
    return bool(expected and supplied) and secrets.compare_digest(supplied, expected)


def _bearer_token(request: Request) -> str:
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="未提供认证凭据")
    return auth_header[7:].strip()


def require_auth(request: Request):
    """FastAPI 依赖注入：全局鉴权开启时强制校验 Bearer 设备密钥。

    用法：
        @router.post("/api/settings/autostart")
        async def set_autostart(auth: None = Depends(require_auth)):
            ...
    """
    if not settings.AUTH_ENABLED:
        return None

    if not verify_token(_bearer_token(request)):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="认证凭据无效")

    return None


def require_destructive_auth(request: Request):
    """破坏性 REST 操作的独立门禁：即使全局 AUTH_ENABLED=False 也必须带设备密钥。

    全局开关管的是“所有接口是否都要登录”；删除作品等不可恢复操作不能因为
    默认只监听回环就完全无认证。本机前端可通过 /api/auth/local-bootstrap
    获取同一把设备密钥，远程客户端沿用现有 Bearer 流程。
    """
    token = _bearer_token(request)
    if not verify_token(token):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="认证凭据无效")
    return None
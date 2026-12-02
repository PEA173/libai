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


def require_auth(request: Request):
    """FastAPI 依赖注入：在特定路由上强制鉴权

    用法：
        @router.post("/api/settings/autostart")
        async def set_autostart(auth: None = Depends(require_auth)):
            ...
    """
    if not settings.AUTH_ENABLED:
        return None

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="未提供认证凭据")

    token = auth_header[7:]
    if not secrets.compare_digest(token, settings.AUTH_SECRET_KEY):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="认证凭据无效")

    return None
"""多平台登录态 / 会员身份检测 API。

只做三件事：查身份、保存用户自己登录得到的 Cookie、清除登录态。
不提供任何“绕过会员”的接口；正文能否获取始终由平台官方接口决定。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import platform_auth as auth

router = APIRouter(prefix="/platform-auth", tags=["platform-auth"])


class CookiePayload(BaseModel):
    cookie: str = Field("", description="应用内浏览器登录后读到的 Cookie 字符串")


@router.get("/specs")
async def get_platform_auth_specs():
    """平台登录入口与会员说明（前端据此打开正确的登录页）。"""
    return {"platforms": auth.list_specs()}


@router.get("/{platform}/status")
async def get_platform_auth_status(
    platform: str,
    probe: bool = Query(True, description="是否在线探测身份（知乎可验证昵称；离线只查本机 Cookie）"),
):
    try:
        saved = auth.get_saved_identity(platform)
        if not probe:
            return {"success": True, "identity": saved or None}
        return {"success": True, "identity": await auth.detect_identity(platform)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{platform}/cookie")
async def save_platform_cookie(platform: str, payload: CookiePayload):
    try:
        identity = await auth.save_cookie(platform, payload.cookie)
        return {"success": True, "identity": identity, "message": "登录态已保存"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/{platform}/cookie")
async def clear_platform_cookie(platform: str):
    try:
        cleared = auth.clear_cookie(platform)
        return {"success": True, "cleared": cleared}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{platform}/cookie")
async def read_platform_cookie(platform: str):
    """仅本机内部调用：给下载/正文适配器取登录态，不返回给浏览器以外的渠道。"""
    try:
        cookie = auth.get_cookie(platform)
        return {"success": True, "hasCookie": bool(cookie)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{platform}/login-url")
async def get_platform_login_url(platform: str):
    specs = auth.list_specs()
    spec = specs.get(platform)
    if not spec:
        raise HTTPException(status_code=404, detail=f"未登记的平台: {platform}")
    return {"success": True, **spec}

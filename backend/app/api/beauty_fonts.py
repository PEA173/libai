"""
ADOPT-010 美观字体 API（挂入 settings 域，复用现有前缀/存储/错误处理）
路由：/api/settings/fonts/*（不建独立前缀系统）
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import Optional
import logging

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/fonts", tags=["字体美化"])


class ApplyReq(BaseModel):
    font_id: Optional[str] = None


@router.get("/list")
async def list_beauty_fonts():
    from app.services.beauty_font_service import list_fonts
    return {"code": 0, "message": "success", "data": list_fonts()}


@router.post("/download")
async def download_beauty_font(req: ApplyReq):
    from app.services.beauty_font_service import download_font
    if not req.font_id:
        return {"code": 1, "message": "缺少 font_id", "data": None}
    r = await download_font(req.font_id)
    if not r.get("success"):
        return {"code": 1, "message": r.get("msg", "下载失败"), "data": r}
    return {"code": 0, "message": "success", "data": r}


@router.post("/apply")
async def apply_beauty_font(req: ApplyReq):
    from app.services.beauty_font_service import apply_font
    r = await apply_font(req.font_id)
    if not r.get("success"):
        return {"code": 1, "message": r.get("msg", "应用失败"), "data": r}
    return {"code": 0, "message": "success", "data": r}


@router.post("/reset")
async def reset_beauty_font():
    from app.services.beauty_font_service import apply_font
    r = await apply_font(None)
    return {"code": 0, "message": "success", "data": r}


@router.get("/file/{font_id}")
async def beauty_font_file(font_id: str):
    """把已下载的真字体文件发给前端 FontFace 加载；没下载/不是字体就 404，不假装。"""
    from app.services.beauty_font_service import font_file_path
    path = font_file_path(font_id)
    if path is None:
        raise HTTPException(status_code=404, detail="该字体尚未下载")
    return FileResponse(path, media_type="font/ttf")


@router.get("/active")
async def active_beauty_font():
    from app.services.beauty_font_service import get_active_font
    return {"code": 0, "message": "success", "data": await get_active_font()}

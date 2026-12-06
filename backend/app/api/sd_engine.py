"""本地生图引擎 (sd-server / stable-diffusion.cpp) 控制与按需下载 API。"""

from __future__ import annotations

import logging
import os
import platform
import subprocess
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.sd_server_runtime import get_sd_runtime, sd_models_dir
from app.middleware.auth import require_destructive_auth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sd-engine", tags=["本地生图引擎"])


class SDStartRequest(BaseModel):
    model_path: str
    vae_path: Optional[str] = ""
    llm_path: Optional[str] = ""
    low_vram: Optional[bool] = None


class SDBinaryDownloadRequest(BaseModel):
    variant: Optional[str] = "auto"


class SDModelDownloadRequest(BaseModel):
    model_id: str


@router.get("/status")
async def sd_engine_status():
    return {"code": 0, "success": True, "data": get_sd_runtime().status()}


@router.post("/start", dependencies=[Depends(require_destructive_auth)])
async def sd_engine_start(req: SDStartRequest):
    res = await get_sd_runtime().start(
        req.model_path,
        vae_path=req.vae_path or "",
        llm_path=req.llm_path or "",
        low_vram=req.low_vram,
    )
    if not res.get("success"):
        return {"code": 1, "success": False, "message": res.get("error", "启动失败"), "data": get_sd_runtime().status()}
    return {"code": 0, "success": True, "data": res.get("status")}


@router.post("/stop", dependencies=[Depends(require_destructive_auth)])
async def sd_engine_stop():
    res = await get_sd_runtime().stop()
    return {"code": 0, "success": True, "data": res.get("status")}


@router.post("/download-binary", dependencies=[Depends(require_destructive_auth)])
async def sd_engine_download_binary(req: SDBinaryDownloadRequest):
    res = get_sd_runtime().start_binary_download(req.variant or "auto")
    if not res.get("success"):
        return {"code": 1, "success": False, "message": res.get("error", "无法启动引擎下载"), "data": res.get("download")}
    return {"code": 0, "success": True, "data": res.get("download")}


@router.post("/download", dependencies=[Depends(require_destructive_auth)])
async def sd_engine_download_model(req: SDModelDownloadRequest):
    res = get_sd_runtime().start_model_download(req.model_id)
    if not res.get("success"):
        return {"code": 1, "success": False, "message": res.get("error", "无法启动模型下载"), "data": res.get("download")}
    return {"code": 0, "success": True, "data": res.get("download")}


@router.get("/download/status")
async def sd_engine_download_status():
    return {"code": 0, "success": True, "data": get_sd_runtime().download_status()}


@router.post("/download/cancel", dependencies=[Depends(require_destructive_auth)])
async def sd_engine_download_cancel():
    return {"code": 0, "success": True, "data": get_sd_runtime().cancel_download()}


@router.post("/open-models-dir", dependencies=[Depends(require_destructive_auth)])
async def sd_engine_open_models_dir():
    mdir = sd_models_dir()
    try:
        if platform.system().lower() == "windows":
            os.startfile(str(mdir))  # type: ignore[attr-defined]
        elif platform.system().lower() == "darwin":
            subprocess.Popen(["open", str(mdir)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(mdir)], shell=False)
        return {"code": 0, "success": True, "path": str(mdir)}
    except Exception as exc:
        logger.warning("[sd-engine] 打开模型目录失败: %s", exc)
        return {"code": 1, "success": False, "path": str(mdir), "message": "无法打开文件夹"}

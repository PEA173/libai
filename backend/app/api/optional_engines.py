"""optional_engines API — 可选引擎状态与一键安装/补齐（六项：Ollama / LibreOffice /
语音模型 / llama 视觉模型 / cloudflared 隧道 / Playwright 浏览器内核）。

- GET  /api/engines/optional                 六引擎状态（未下载/下载中/失败/已安装可用，
                                             missing_files 明示缺什么）
- POST /api/engines/optional/{engine_id}/install  一键下载安装（失败后同端点重试，断点续传）

安装失败不阻断主程序；状态如实，未下载不假装可用。下载进度同时落下载中心（kind=engine）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

logger = logging.getLogger(__name__)

router = APIRouter(tags=["可选引擎"])


@router.get("/engines/optional")
async def list_optional_engines():
    from app.services.optional_engines import get_optional_engine_service

    return {"success": True, "data": {"engines": get_optional_engine_service().list_status()}}


@router.post("/engines/optional/{engine_id}/install")
async def install_optional_engine(engine_id: str):
    from app.services.optional_engines import SPECS, get_optional_engine_service

    if engine_id not in SPECS:
        raise HTTPException(status_code=404, detail=f"未知可选引擎: {engine_id}")
    service = get_optional_engine_service()
    status = service.start_install(engine_id)
    return {
        "success": True,
        "message": "已开始下载" if status["state"] == "downloading" else status.get("message", ""),
        "data": status,
    }

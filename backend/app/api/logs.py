"""日志入口（T-351）：打开日志目录 / 查询日志落点。

界面文案纪律：面向用户只说"日志目录"，不解释内部实现、不回显异常细节。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys

from fastapi import APIRouter

from app.core import app_logging

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/logs/info")
async def log_info():
    """日志落点（不存在也如实返回 exists=False，不编路径）。"""
    directory = app_logging.log_dir()
    path = app_logging.log_file_path()
    return {
        "code": 0,
        "success": True,
        "data": {"dir": str(directory), "file": str(path), "exists": path.exists()},
    }


@router.post("/logs/open-dir")
async def open_log_dir():
    """在本机文件管理器中打开日志目录（目录不存在先建）。"""
    target = app_logging.log_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as exc:  # noqa: BLE001 - 打开失败只记账，回报中性文案
        logger.warning("[Logs] 打开日志目录失败: %s", exc)
        return {"code": 1, "success": False, "message": "请稍后再试"}
    return {"code": 0, "success": True, "message": "已打开日志目录", "data": {"dir": str(target)}}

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
    """日志落点（不存在也如实返回 exists=False，不编路径）。

    批次 S / P0-1：除 app.log 外，同时返回启动期兜底日志 startup.log 与
    退出记录 exit.log 的真实落点，供诊断页展示；文件不存在时 exists=False。
    """
    directory = app_logging.log_dir()
    path = app_logging.log_file_path()

    def _describe(name: str) -> dict:
        candidate = directory / name
        return {"path": str(candidate), "exists": candidate.exists()}

    return {
        "code": 0,
        "success": True,
        "data": {
            "dir": str(directory),
            "file": str(path),
            "exists": path.exists(),
            "files": {
                "app": _describe(app_logging.LOG_FILE_NAME),
                "startup": _describe("startup.log"),
                "exit": _describe("exit.log"),
                "backend": _describe("backend.log"),
            },
        },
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

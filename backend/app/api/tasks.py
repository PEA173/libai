"""
后台任务追踪 API
"""

import time
import uuid
import logging
from typing import Dict, Any
from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tasks", tags=["任务追踪"])

# ========== 内存级任务追踪 ==========

task_status: Dict[str, Dict[str, Any]] = {}


def create_task(description: str = "") -> str:
    task_id = str(uuid.uuid4())
    task_status[task_id] = {
        "status": "running",
        "start_time": time.time(),
        "description": description,
        "result": None,
        "error": None,
    }
    logger.info(f"[任务追踪] 新任务创建: {task_id[:8]}... ({description})")
    return task_id


def update_task(task_id: str, status: str, result: Any = None, error: str = None):
    if task_id in task_status:
        task_status[task_id]["status"] = status
        task_status[task_id]["end_time"] = time.time()
        elapsed = task_status[task_id]["end_time"] - task_status[task_id]["start_time"]
        task_status[task_id]["elapsed_seconds"] = round(elapsed, 2)
        if result is not None:
            task_status[task_id]["result"] = result
        if error:
            task_status[task_id]["error"] = error


@router.get("/{task_id}")
async def get_task_status(task_id: str):
    task = task_status.get(task_id)
    if not task:
        return {"status": "not_found", "message": f"任务 {task_id[:8]}... 不存在"}
    return task


@router.get("/")
async def list_tasks(limit: int = 20):
    sorted_tasks = sorted(
        task_status.items(),
        key=lambda x: x[1].get("start_time", 0),
        reverse=True,
    )[:limit]
    return {"total": len(task_status), "tasks": [{"task_id": tid, **info} for tid, info in sorted_tasks]}

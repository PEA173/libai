"""Agent todo tools — expose the existing Kanban state machine to the model.

Why this exists:
- The assistant loop already supports tools, but there was no todo/plan tool.
- `KanbanService` already has a task state machine (triage/todo/in_progress/
  blocked/done/archived), but it was only reachable from HTTP endpoints.
- These two tools are session-scoped: each task carries
  `metadata.session_id`, so one chat cannot read another chat's todo list.

Safety:
- session-scoped, non-destructive (no file/db writes outside the in-memory
  kanban), capped at 50 items per call.
- registered as READ so the assistant can plan without a confirmation dialog.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from app.core.agent_tool_registry import AgentToolRegistry
from app.core.session_journal import get_current_session

logger = logging.getLogger(__name__)

_MAX_ITEMS = 50
_STATUSES = {"pending", "in_progress", "completed"}


def _sid(explicit: str = "") -> str:
    return (explicit or get_current_session() or "anonymous").strip()[:120]


async def _session_tasks(session_id: str):
    from app.services.kanban_service import get_kanban_service

    kanban = get_kanban_service()
    tasks = await kanban.list_tasks()
    return kanban, [
        t for t in tasks
        if (t.metadata or {}).get("session_id") == session_id
        and not t.status.value == "archived"
    ]


def _view_status(status: str) -> str:
    if status in ("triage", "todo", "blocked"):
        return "pending"
    if status == "in_progress":
        return "in_progress"
    return "completed"


async def _set_status(kanban, task, target: str) -> bool:
    from app.services.kanban_service import TaskStatus

    chain = {
        "pending": [TaskStatus.TODO],
        "in_progress": [TaskStatus.TODO, TaskStatus.IN_PROGRESS],
        "completed": [TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.DONE],
    }[target]
    for step in chain:
        if task.status == step:
            continue
        ok = await kanban.transition(task.id, step)
        if not ok:
            return False
    return True


async def todo_write(todos: List[Dict[str, Any]], session_id: str = "") -> Dict[str, Any]:
    """Create/update this session's todo list.

    Each item: {id?, title, status: pending|in_progress|completed, description?}
    Missing id => create; existing id => update title/description/status.
    """
    from app.services.kanban_service import TaskPriority

    sid = _sid(session_id)
    if not isinstance(todos, list):
        return {"success": False, "error": "todos 必须是数组"}
    kanban, existing = await _session_tasks(sid)
    by_id = {t.id: t for t in existing}
    results: List[Dict[str, Any]] = []

    for raw in todos[:_MAX_ITEMS]:
        if not isinstance(raw, dict):
            continue
        content = str(raw.get("content") or raw.get("title") or "").strip()
        if not content:
            continue
        title = content
        status = str(raw.get("status") or "pending").strip().lower()
        if status not in _STATUSES:
            status = "pending"
        desc = str(raw.get("description") or "")
        tid = str(raw.get("id") or "").strip()

        task = by_id.get(tid) if tid else None
        if task is not None:
            task.title = title
            task.description = desc
            ok = await _set_status(kanban, task, status)
        else:
            task = await kanban.create_task(
                title=title,
                description=desc,
                priority=TaskPriority.MEDIUM,
                metadata={"session_id": sid},
                tags=["todo"],
            )
            ok = await _set_status(kanban, task, status)
            by_id[task.id] = task

        results.append({
            "id": task.id,
            "content": task.title,
            "title": task.title,
            "status": _view_status(task.status.value) if ok else "pending",
            "transition_ok": ok,
        })

    count_pending = sum(1 for r in results if r["status"] == "pending")
    count_in_progress = sum(1 for r in results if r["status"] == "in_progress")
    count_completed = sum(1 for r in results if r["status"] == "completed")

    return {
        "success": True,
        "session_id": sid,
        "count": len(results),
        "counts": {
            "pending": count_pending,
            "inProgress": count_in_progress,
            "completed": count_completed,
        },
        "todos": results,
    }


async def todo_read(session_id: str = "") -> Dict[str, Any]:
    """Read this session's todo list (newest state, capped at 50)."""
    sid = _sid(session_id)
    _kanban, tasks = await _session_tasks(sid)
    rows = [
        {
            "id": t.id,
            "content": t.title,
            "title": t.title,
            "description": t.description,
            "status": _view_status(t.status.value),
            "updated_at": t.updated_at,
        }
        for t in tasks[:_MAX_ITEMS]
    ]
    count_pending = sum(1 for r in rows if r["status"] == "pending")
    count_in_progress = sum(1 for r in rows if r["status"] == "in_progress")
    count_completed = sum(1 for r in rows if r["status"] == "completed")
    return {
        "success": True,
        "session_id": sid,
        "count": len(rows),
        "counts": {
            "pending": count_pending,
            "inProgress": count_in_progress,
            "completed": count_completed,
        },
        "todos": rows,
    }


def register_todo_tools() -> None:
    """Register todo_write/todo_read on the global tool registry (idempotent)."""
    AgentToolRegistry.register_tool(
        name="todo_write",
        description=(
            "创建/更新当前会话的待办清单（跨轮持久，按会话隔离）。"
            "每项 {id?, content/title, status: pending|in_progress|completed, description?}；"
            "无 id 则新建，有 id 则更新。用于多步任务规划与进度跟踪。"
        ),
        func=todo_write,
        schema={
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "maxItems": _MAX_ITEMS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "已有任务 ID（可选，更新时传入）"},
                            "content": {"type": "string", "description": "任务具体内容（DSH 标准契约）"},
                            "title": {"type": "string", "description": "任务标题（兼容旧契约）"},
                            "description": {"type": "string", "description": "任务补充说明（可选）"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed"],
                                "description": "pending (待处理) | in_progress (推进中) | completed (已完成)",
                            },
                        },
                        "required": ["status"],
                    },
                }
            },
            "required": ["todos"],
        },
        category="agent",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="todo_read",
        description="读取当前会话的待办清单与状态（按会话隔离）。",
        func=todo_read,
        schema={"type": "object", "properties": {}},
        category="agent",
        permission_level="READ",
    )
    logger.info("[TodoTools] todo_write/todo_read 已注册")

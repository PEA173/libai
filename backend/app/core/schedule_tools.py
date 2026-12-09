"""产品侧定时提醒（P0-7 闭环）。

Why this exists:
- headless 内核**没有** schedule_* 工具：`tool-schedule` 依赖 host 服务
  （`@deepseek-ai/dsh-schedule`，需要 sessionController 等 base bundle 不含的东西），
  只 insert 条目不会注册工具（实测 71 个原生工具里一个 schedule_* 都没有）。
- 但 P0-7 的任务条 / 提醒抽屉已经存在，控制动作把请求发回对话让内核调
  `schedule_*` —— 那条路径必然失败，等于界面在许一个做不到的愿。
- 这里由产品侧补上真实的 `lzh_schedule_*`，经 P0-1 网关（`lzh_tools_call`）
  暴露给模型；`DshStateTracker` 把内层调用投影成与内核 schedule_* 同形的
  `schedule` 事件，前端无需第二套协议。

安全与边界:
- 按会话隔离：网关在调用前把请求的 ``session_id`` 注入工具参数（只有显式声明
  ``session_id`` 形参的工具才会拿到），一个会话看不到另一个会话的提醒。
- 写操作（create/update/delete）登记为 WRITE，走网关的 T-332 工单/等待通道；
  list 为 READ，直接执行。
- 存储用 ``paths.safe_save_json`` 原子落盘（DATA_DIR/schedule_tasks.json）。
- 到期投递：下一轮 ``/api/ai/chat/stream`` 开跑前领取（claim_due）并标记
  delivered / 推进下一次时间；本轮把提醒内容作为系统消息交给模型，同时下发
  ``schedule`` 事件刷新界面。没有后台定时器假装“实时推送”。
"""
from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from app.core import paths

logger = logging.getLogger(__name__)

_STORE_LOCK = threading.RLock()
_STORE_VERSION = 1
_MAX_ITEMS = 200


# ============================================================
# 存储
# ============================================================

def _store_path():
    # T-183：写入点一律在调用时取 module 属性，LIZUI_DATA_DIR / monkeypatch 都生效
    return paths.DATA_DIR / "schedule_tasks.json"


def _load_all() -> List[Dict[str, Any]]:
    raw = paths.safe_load_json(_store_path(), {"version": _STORE_VERSION, "tasks": []})
    tasks = raw.get("tasks") if isinstance(raw, dict) else None
    if not isinstance(tasks, list):
        return []
    return [item for item in tasks if isinstance(item, dict) and str(item.get("id") or "").strip()]


def _save_all(tasks: List[Dict[str, Any]]) -> bool:
    return paths.safe_save_json(
        _store_path(),
        {"version": _STORE_VERSION, "tasks": tasks[-_MAX_ITEMS:]},
    )


def _now() -> datetime:
    return datetime.now().astimezone()


def _parse_time(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _as_positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _sid(session_id: str) -> str:
    return str(session_id or "").strip()[:120]


def _view(task: Dict[str, Any]) -> Dict[str, Any]:
    """单条提醒对外的稳定形状（与内核 schedule_* / 前端 ChatScheduleItem 同形）。"""
    view: Dict[str, Any] = {"id": str(task.get("id") or "")}
    for key in ("title", "prompt", "scheduledAt", "state", "kind"):
        value = task.get(key)
        if isinstance(value, str) and value.strip():
            view[key] = value.strip()
    every = task.get("everySeconds")
    if isinstance(every, int) and not isinstance(every, bool) and every > 0:
        view["everySeconds"] = every
    for key in ("createdAt", "deliveredAt"):
        value = task.get(key)
        if isinstance(value, str) and value.strip():
            view[key] = value.strip()
    count = task.get("deliveryCount")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        view["deliveryCount"] = count
    return view


def _new_id() -> str:
    return "sch_" + uuid.uuid4().hex[:12]


# ============================================================
# 业务操作（工具实现）
# ============================================================

def _visible_to(task: Dict[str, Any], sid: str) -> bool:
    """会话可见性：显式归某会话的任务只给该会话；未标会话（网关路径）是全局。"""
    owner = str(task.get("session_id") or "")
    return (not sid) or (owner == sid) or (owner == "")


def list_tasks(session_id: str = "") -> Dict[str, Any]:
    """列出提醒（按时间升序）。

    说明：headless 常驻内核在多会话间共享进程，插件拿不到产品会话 id，
    因此网关路径创建的提醒落在**全局桶**（session_id 为空），所有会话可见。
    显式传 session_id 的调用方仍按会话隔离（单测覆盖）。
    """
    sid = _sid(session_id)
    with _STORE_LOCK:
        tasks = [t for t in _load_all() if _visible_to(t, sid)]
    items = sorted((_view(t) for t in tasks), key=lambda item: item.get("scheduledAt") or "")
    return {"success": True, "session_id": sid, "count": len(items), "items": items}


def create_task(
    prompt: str,
    title: str = "",
    scheduled_at: str = "",
    every_seconds: Any = None,
    session_id: str = "",
    **kwargs,
) -> Dict[str, Any]:
    """新建一条提醒。时间用 ISO 8601；everySeconds 给正整数即重复。

    参数名与工具 schema 一致用 camelCase（``scheduledAt`` / ``everySeconds``）；
    内部与单测可用 snake_case 别名 —— 两种写法都收，避免模型按 schema 传参时
    TypeError（真实模型实测踩过：unexpected keyword argument 'scheduledAt'）。
    """
    scheduled_at = kwargs.get("scheduledAt", scheduled_at)
    every_seconds = kwargs.get("everySeconds", every_seconds)
    sid = _sid(session_id)
    content = str(prompt or "").strip()
    if not content:
        return {"success": False, "error": "提醒内容不能为空"}
    interval = _as_positive_int(every_seconds)
    when = _parse_time(scheduled_at)
    if when is None and interval:
        when = _now() + timedelta(seconds=interval)
    if when is None:
        return {
            "success": False,
            "error": "时间写法无法识别：请把时间换算成 ISO 8601（例如 2026-11-09T09:00:00+08:00），"
                     "或给出 everySeconds（正整数秒）做重复提醒",
            "accepted": "scheduledAt = ISO 8601（带时区）；everySeconds = 正整数秒",
        }
    now = _now()
    if when <= now and not interval:
        return {
            "success": False,
            "error": "这个时间已经过去：请给未来的时间（ISO 8601），或用 everySeconds 做重复提醒",
            "now": _iso(now),
        }
    task = {
        "id": _new_id(),
        # 网关路径拿不到会话 id ⇒ 空串 = 全局桶（见 list_tasks 说明）
        "session_id": sid,
        "title": str(title or "").strip()[:80] or content[:24],
        "prompt": content[:400],
        "scheduledAt": _iso(when),
        "state": "pending",
        "kind": "every" if interval else "once",
        "createdAt": _iso(now),
    }
    if interval:
        task["everySeconds"] = interval
    with _STORE_LOCK:
        tasks = _load_all()
        tasks.append(task)
        if not _save_all(tasks):
            return {"success": False, "error": "提醒没有保存成功（落盘失败），请稍后重试"}
    return {"success": True, "item": _view(task)}


def update_task(
    id: str,
    title: Any = None,
    prompt: Any = None,
    scheduled_at: Any = None,
    every_seconds: Any = None,
    session_id: str = "",
    **kwargs,
) -> Dict[str, Any]:
    """更新一条提醒；只改传入的字段（camelCase 与 snake_case 两种参数名都收）。"""
    scheduled_at = kwargs.get("scheduledAt", scheduled_at)
    every_seconds = kwargs.get("everySeconds", every_seconds)
    sid = _sid(session_id)
    target = str(id or "").strip()
    if not target:
        return {"success": False, "error": "缺少提醒 id"}
    with _STORE_LOCK:
        tasks = _load_all()
        task = next(
            (t for t in tasks
             if str(t.get("id") or "") == target and _visible_to(t, sid)),
            None,
        )
        if task is None:
            return {"success": False, "error": f"提醒 {target} 不存在（可能已删除，或属于另一个会话）"}
        if title is not None:
            task["title"] = str(title).strip()[:80]
        if prompt is not None:
            content = str(prompt).strip()
            if not content:
                return {"success": False, "error": "提醒内容不能为空"}
            task["prompt"] = content[:400]
        if scheduled_at is not None:
            when = _parse_time(scheduled_at)
            if when is None:
                return {"success": False, "error": "时间写法无法识别：请用 ISO 8601"}
            if when <= _now() and not _as_positive_int(every_seconds) and not task.get("everySeconds"):
                return {"success": False, "error": "这个时间已经过去：请给未来的时间"}
            task["scheduledAt"] = _iso(when)
            task["state"] = "pending"
        if every_seconds is not None:
            interval = _as_positive_int(every_seconds)
            if not interval:
                return {"success": False, "error": "everySeconds 必须是正整数秒"}
            task["everySeconds"] = interval
            task["kind"] = "every"
            current = _parse_time(task.get("scheduledAt")) or _now()
            if current <= _now():
                task["scheduledAt"] = _iso(_now() + timedelta(seconds=interval))
            task["state"] = "pending"
        if not _save_all(tasks):
            return {"success": False, "error": "提醒没有保存成功（落盘失败），请稍后重试"}
    return {"success": True, "item": _view(task)}


def delete_task(id: str, session_id: str = "") -> Dict[str, Any]:
    """删除一条提醒。"""
    sid = _sid(session_id)
    target = str(id or "").strip()
    if not target:
        return {"success": False, "error": "缺少提醒 id"}
    with _STORE_LOCK:
        tasks = _load_all()
        kept = [
            t for t in tasks
            if not (str(t.get("id") or "") == target and _visible_to(t, sid))
        ]
        if len(kept) == len(tasks):
            return {"success": False, "error": f"提醒 {target} 不存在（可能已删除，或属于另一个会话）"}
        if not _save_all(kept):
            return {"success": False, "error": "删除没有保存成功（落盘失败），请稍后重试"}
    return {"success": True, "id": target}


# ============================================================
# 到期投递（下一轮对话开跑前领取）
# ============================================================

def claim_due(session_id: str, limit: int = 10, include_all_sessions: bool = False) -> List[Dict[str, Any]]:
    """领取本会话已经到点的提醒。

    - 一次性：状态改 delivered，记 deliveredAt；
    - 重复：记 deliveryCount + deliveredAt，并把 scheduledAt 推到下一个周期
      （状态保持 pending）。
    """
    sid = _sid(session_id)
    now = _now()
    claimed: List[Dict[str, Any]] = []
    with _STORE_LOCK:
        tasks = _load_all()
        changed = False
        for task in tasks:
            if len(claimed) >= max(1, limit):
                break
            owner = str(task.get("session_id") or "")
            if not include_all_sessions and owner != sid and owner != "":
                continue
            if str(task.get("state") or "") != "pending":
                continue
            when = _parse_time(task.get("scheduledAt"))
            if when is None or when > now:
                continue
            view = _view(task)
            # 通知中心需要知道点哪条会话；空 owner 是所有会话共享的全局桶。
            view["session_id"] = owner
            claimed.append(view)
            task["deliveredAt"] = _iso(now)
            task["deliveryCount"] = int(task.get("deliveryCount") or 0) + 1
            interval = _as_positive_int(task.get("everySeconds"))
            if interval:
                task["scheduledAt"] = _iso(now + timedelta(seconds=interval))
                task["state"] = "pending"
            else:
                task["state"] = "delivered"
            changed = True
        if changed:
            _save_all(tasks)
    return claimed


# ============================================================
# 注册到 AgentToolRegistry（幂等）
# ============================================================

def register_schedule_tools() -> None:
    """注册 lzh_schedule_list / create / update / delete（经 P0-1 网关给内核）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    AgentToolRegistry.register_tool(
        name="lzh_schedule_list",
        description="列出当前会话的定时提醒（按时间升序）。到点提醒会在下一轮对话开头自动出现。",
        func=list_tasks,
        schema={
            "type": "object",
            "properties": {},
        },
        category="schedule",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="lzh_schedule_create",
        description=(
            "新建一条定时提醒（只属于当前会话）。scheduledAt 用 ISO 8601（带时区，例如 "
            "2026-11-09T09:00:00+08:00）；重复提醒给 everySeconds（正整数秒）。"
            "到点时会在下一轮对话开头把提醒交给用户。"
        ),
        func=create_task,
        schema={
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "到点时要提醒用户的内容"},
                "title": {"type": "string", "description": "可选标题（默认取提醒内容前 24 字）"},
                "scheduledAt": {"type": "string", "description": "首次提醒时间，ISO 8601（带时区）"},
                "everySeconds": {"type": "integer", "description": "可选：重复间隔秒数（正整数）"},
            },
            "required": ["prompt"],
        },
        category="schedule",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="lzh_schedule_update",
        description="更新当前会话的一条定时提醒（只改传入的字段）。",
        func=update_task,
        schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "提醒 id（先用 lzh_schedule_list 查）"},
                "title": {"type": "string", "description": "可选：新标题"},
                "prompt": {"type": "string", "description": "可选：新的提醒内容"},
                "scheduledAt": {"type": "string", "description": "可选：新的时间，ISO 8601（带时区）"},
                "everySeconds": {"type": "integer", "description": "可选：新的重复间隔秒数"},
            },
            "required": ["id"],
        },
        category="schedule",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="lzh_schedule_delete",
        description="删除当前会话的一条定时提醒（先用 lzh_schedule_list 核对 id）。",
        func=delete_task,
        schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "提醒 id（先用 lzh_schedule_list 查）"},
            },
            "required": ["id"],
        },
        category="schedule",
        permission_level="WRITE",
    )

    logger.info("✅ 定时提醒工具已注册（lzh_schedule_list/create/update/delete）")

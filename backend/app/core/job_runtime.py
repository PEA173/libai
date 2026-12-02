"""最小后台作业运行时（P0-4）。

- 只允许 READ 工具，避免后台任务绕过确认门执行写操作。
- **每一步执行前必须过 authorize_tool**（T-013i）：入队时把调用方会话档位记进
  作业行（row["tier"]），执行时用该档位重建最小 ctx 过门禁。ceiling 不允许 →
  不执行、把结构化 `tier_denied` 写进结果；需要人工确认（异步无确认通道）→
  同样不执行、记 `confirm_not_supported_in_job`。档位来源只有会话 ctx，
  **绝不从工具参数/请求体读取**（schema 里没有 tier）。
- 作业是进程内内存态，重启不保留；结果最多保留 50 条。
- 只提供 start/status/list/cancel，不做持久化队列/多 worker。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.core.agent_tool_registry import AgentToolRegistry

logger = logging.getLogger(__name__)

_MAX_JOBS = 50
_JOBS: Dict[str, Dict[str, Any]] = {}
_TASKS: Dict[str, asyncio.Task] = {}
_JOBS_FILE = Path(__file__).resolve().parents[2] / "data" / "jobs.json"


def _load() -> None:
    if not _JOBS_FILE.is_file():
        return
    try:
        rows = json.loads(_JOBS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict) or not row.get("job_id"):
            continue
        if row.get("status") == "running":
            # 进程重启后无法恢复协程，诚实标记中断，而不是假装仍在跑。
            row["status"] = "interrupted"
            row["result"] = {"success": False, "error": "进程重启，作业中断"}
            row["finished_at"] = time.time()
        _JOBS[str(row["job_id"])] = row


def _save() -> None:
    try:
        _JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _JOBS_FILE.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(list(_JOBS.values()), ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(tmp, _JOBS_FILE)
    except Exception as exc:
        # 持久化失败不影响当前进程内作业；下次启动只是少历史记录。
        logger.warning("[job_runtime] persist failed: %s", exc)


_load()


def _prune() -> None:
    if len(_JOBS) <= _MAX_JOBS:
        return
    rows = sorted(_JOBS.items(), key=lambda kv: kv[1].get("created_at", 0))
    for job_id, row in rows[: max(0, len(_JOBS) - _MAX_JOBS)]:
        if row.get("status") == "running":
            continue
        _JOBS.pop(job_id, None)


# ============================================================
# 执行前门禁（T-013i）：job_start / job_run_queued / workflow_run 不得按名字裸执行
# ============================================================
# 档位来源：调用方会话 ctx（RuntimeContext / LoopContext 的 tier），只有两条路进来——
#   ① 进程内调用方显式传 ctx=...；② 调用方用 bind_caller_ctx() 把 ctx 绑到当前上下文。
# 工具参数里没有、也不能有 tier：模型看不到这个 schema 字段，注册表也只会把
# schema 里的实参透传给 func（红线：绝不从工具参数/请求体读取档位）。
_CALLER_CTX: ContextVar[Any] = ContextVar("job_caller_ctx", default=None)


@contextmanager
def bind_caller_ctx(ctx: Any) -> Iterator[None]:
    """把调用方会话 ctx 绑进当前上下文，供 job_start/workflow_run 记录档位。"""
    token = _CALLER_CTX.set(ctx)
    try:
        yield
    finally:
        _CALLER_CTX.reset(token)


def caller_tier(ctx: Any = None) -> Optional[str]:
    """会话 ctx → 作业行档位（缺 ctx / 未声明 → None = global）。"""
    raw = getattr(ctx if ctx is not None else _CALLER_CTX.get(), "tier", None)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    # AgentTier 枚举同样接受（取 .value），但不强行 import agent_tier
    value = getattr(raw, "value", None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class _StepCtx:
    """作业/工作流单步的最小会话上下文：**只带 tier**。

    session_type 不设置 → authorize_tool 的 getattr 取默认 SessionType.CREATIVE
    （BLOCKING 同域），与后台作业"READ 放行、写工具走确认门"的历史语义一致。
    """

    __slots__ = ("tier",)

    def __init__(self, tier: Optional[str]) -> None:
        self.tier = tier


def authorize_step(
    tool_name: str, tier: Optional[str], registry: Any = None
) -> Optional[Dict[str, Any]]:
    """作业/工作流单步门禁：唯一决策点仍是 agent_runtime.authorize_tool。

    返回 None = 放行（照旧 execute_tool）；返回 dict = 结构化拒绝体，**绝不执行**该步。
    - DENY（含档位 ceiling）→ 原样透传 tier_denied 等拒绝体；
    - CONFIRM_*（需要人工确认）→ 异步作业没有确认通道 → 视为拒绝；
    - MOCK（沙箱伪造成功）→ 作业里没有这种语义 → 视为拒绝；
    - 门禁自身异常 → 失败关闭（gate_error），绝不放行。
    """
    from app.core.agent_runtime import AuthAction, Channel, authorize_tool
    from app.core.agent_tool_registry import AgentToolRegistry

    reg = registry if registry is not None else AgentToolRegistry
    try:
        auth = authorize_tool(tool_name, _StepCtx(tier), channel=Channel.BLOCKING, registry=reg)
    except Exception as exc:
        logger.error("[job_runtime] 门禁判定异常，失败关闭 tool=%s: %s", tool_name, exc)
        return {
            "code": "gate_error",
            "success": False,
            "error_code": "gate_error",
            "message": f"门禁判定失败（{exc}），按失败关闭处理，未执行 {tool_name}",
            "data": {"tier": tier, "tool": tool_name},
        }

    if auth.action == AuthAction.EXECUTE:
        return None

    if auth.action in (AuthAction.CONFIRM_TRUST_DIALOG, AuthAction.CONFIRM_SSE):
        return {
            "code": "confirm_not_supported_in_job",
            "success": False,
            "error_code": "confirm_not_supported_in_job",
            "message": (
                f"工具 '{tool_name}' 需要人工确认（{auth.reason}）；后台作业/工作流是异步的，"
                "没有确认通道，按拒绝处理，未执行"
            ),
            "data": {
                "tier": tier,
                "tool": tool_name,
                "auth_action": auth.action.value,
                "confirm_reason": auth.reason,
            },
        }

    if auth.action == AuthAction.MOCK:
        return {
            "code": "mock_not_supported_in_job",
            "success": False,
            "error_code": "mock_not_supported_in_job",
            "message": f"工具 '{tool_name}' 在沙箱会话里只会被伪造成功，作业不支持该语义，未执行",
            "data": {"tier": tier, "tool": tool_name, "auth_action": auth.action.value},
        }

    # DENY：档位门禁的 tier_denied 拒绝体原样透传，其余拒绝路径补齐同形结构
    denial: Dict[str, Any] = dict(auth.error) if isinstance(auth.error, dict) else {}
    denial.setdefault("code", auth.reason or "denied")
    denial.setdefault("error_code", denial["code"])
    denial["success"] = False
    denial.setdefault("message", f"工具 '{tool_name}' 被门禁拒绝（{auth.reason}）")
    data = dict(denial.get("data") or {})
    data.setdefault("tier", tier)
    data.setdefault("tool", tool_name)
    denial["data"] = data
    denial.setdefault("auth_action", auth.action.value)
    denial["denied_by"] = "authorize_tool"
    return denial


def _row_tier(row: Dict[str, Any]) -> Optional[str]:
    """作业行 → 档位。历史行没有 tier 字段 → None（global），并告警说明。"""
    if "tier" not in row:
        # 一行只执行一次，故这是一次性的告警，不会在轮询/列表里重复刷屏。
        logger.warning(
            "[job_runtime] 旧作业行 job_id=%s 无档位信息（缺 tier 字段），按 global 执行",
            row.get("job_id"),
        )
        return None
    tier = row.get("tier")
    return tier.strip() if isinstance(tier, str) and tier.strip() else None


async def _execute(job_id: str) -> None:
    row = _JOBS.get(job_id)
    if row is None:
        return
    tool_name = str(row.get("tool") or "")
    arguments = row.get("arguments") or {}
    tier = _row_tier(row)
    row["tier"] = tier
    row["status"] = "running"
    row["started_at"] = time.time()
    _save()
    try:
        denial = authorize_step(tool_name, tier, AgentToolRegistry)
        if denial is not None:
            logger.warning(
                "[job_runtime] 门禁拒绝执行 job_id=%s tool=%s tier=%s code=%s",
                job_id, tool_name, tier or "global", denial.get("code"),
            )
            row["result"] = denial
            row["status"] = "failed"
            return
        result = await AgentToolRegistry.execute_tool(tool_name, arguments)
        row["result"] = result
        row["status"] = "completed" if bool(result.get("success")) else "failed"
    except asyncio.CancelledError:
        row["status"] = "cancelled"
        raise
    except Exception as exc:
        row["status"] = "failed"
        row["result"] = {"success": False, "error": str(exc)}
    finally:
        row["finished_at"] = time.time()
        _prune()
        _save()


async def job_start(
    tool: str,
    arguments: Dict[str, Any] = None,
    defer: bool = False,
    *,
    ctx: Any = None,
) -> Dict[str, Any]:
    """入队一个只读作业。

    ctx 只由**进程内调用方**显式注入（会话 RuntimeContext / LoopContext），
    用于记录提交者档位；它不是工具参数，schema 里也没有 tier——模型拿不到、
    也改不了这个值。拿不到 ctx 时档位记 None（= global，与三档分层前一致）。
    """
    name = str(tool or "").strip()
    args = arguments if isinstance(arguments, dict) else {}
    readonly = AgentToolRegistry.get_read_only_tool_names()
    if not name:
        return {"success": False, "error": "tool 不能为空"}
    if name not in readonly:
        return {"success": False, "error": f"{name} 不是只读工具；后台作业不允许写操作"}
    if name in ("job_start", "job_status", "job_list", "job_cancel", "job_run_queued", "job_retry", "job_progress"):
        return {"success": False, "error": "job 工具不允许自嵌套"}

    job_id = f"job_{uuid.uuid4().hex[:12]}"
    now = time.time()
    _JOBS[job_id] = {
        "job_id": job_id,
        "tool": name,
        "arguments": args,
        # 提交者档位（唯一来源会话 ctx）：执行前据此过 authorize_tool
        "tier": caller_tier(ctx),
        "status": "queued" if defer else "running",
        "created_at": now,
        "started_at": None if defer else now,
        "finished_at": None,
        "result": None,
    }

    if not defer:
        _TASKS[job_id] = asyncio.create_task(_execute(job_id))
    _save()
    return {
        "success": True,
        "job_id": job_id,
        "status": "queued" if defer else "running",
    }


async def job_run_queued() -> Dict[str, Any]:
    """按创建顺序执行所有 queued 作业；运行中的作业不会自动恢复。"""
    queued = sorted(
        (r for r in _JOBS.values() if r.get("status") == "queued"),
        key=lambda r: r.get("created_at", 0),
    )
    if not queued:
        return {"success": True, "started": 0, "jobs": []}
    started = []
    for row in queued:
        await _execute(str(row["job_id"]))
        started.append(str(row["job_id"]))
    return {"success": True, "started": len(started), "jobs": started}


def job_status(job_id: str) -> Dict[str, Any]:
    row = _JOBS.get(str(job_id or ""))
    if row is None:
        return {"success": False, "error": "job 不存在（进程内作业，重启后不保留）"}
    return {"success": True, "job": dict(row)}


def job_list() -> Dict[str, Any]:
    rows = sorted(_JOBS.values(), key=lambda r: r.get("created_at", 0), reverse=True)
    return {"success": True, "jobs": [dict(r) for r in rows], "count": len(rows)}


def job_cancel(job_id: str) -> Dict[str, Any]:
    task = _TASKS.get(str(job_id or ""))
    row = _JOBS.get(str(job_id or ""))
    if task is None or row is None:
        return {"success": False, "error": "job 不存在"}
    if row.get("status") != "running":
        return {"success": False, "error": f"job 已结束: {row.get('status')}"}
    task.cancel()
    row["status"] = "cancelled"
    _save()
    return {"success": True, "job_id": str(job_id), "status": "cancelled"}


def job_progress(job_id: str, current: int, total: int, message: str = "") -> Dict[str, Any]:
    """更新后台作业执行进度（当前步数/总步数/提示信息）。"""
    row = _JOBS.get(str(job_id or ""))
    if row is None:
        return {"success": False, "error": "job 不存在"}
    pct = round(current / total * 100, 1) if total > 0 else 0.0
    row["progress"] = {
        "current": int(current),
        "total": int(total),
        "percent": pct,
        "message": str(message or ""),
        "updated_at": time.time(),
    }
    _save()
    return {"success": True, "job_id": str(job_id), "progress": row["progress"]}


async def job_retry(
    job_id: str,
    defer: bool = False,
    *,
    ctx: Any = None,
) -> Dict[str, Any]:
    """重试或恢复一个被中断、失败或取消的后台作业。"""
    row = _JOBS.get(str(job_id or ""))
    if row is None:
        return {"success": False, "error": "job 不存在"}
    if row.get("status") == "running":
        return {"success": False, "error": "job 正在运行中，无需重试"}

    caller = caller_tier(ctx)
    if caller is not None:
        row["tier"] = caller
    now = time.time()
    row["status"] = "queued" if defer else "running"
    row["started_at"] = None if defer else now
    row["finished_at"] = None
    row["result"] = None
    if not defer:
        _TASKS[job_id] = asyncio.create_task(_execute(job_id))
    _save()
    return {
        "success": True,
        "job_id": str(job_id),
        "status": "queued" if defer else "running",
    }


def register_job_tools() -> None:
    AgentToolRegistry.register_tool(
        name="job_start",
        description="启动一个只读后台作业（返回 job_id；写操作禁止）",
        func=job_start,
        schema={
            "type": "object",
            "properties": {
                "tool": {"type": "string"},
                "arguments": {"type": "object"},
                "defer": {"type": "boolean", "description": "true 时只入队并持久化，需 job_run_queued 执行"},
            },
            "required": ["tool"],
        },
        category="system",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_status",
        description="查询后台作业状态/结果",
        func=job_status,
        schema={"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
        category="system",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_list",
        description="列出当前进程内的后台作业",
        func=job_list,
        schema={"type": "object", "properties": {}},
        category="system",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_cancel",
        description="取消一个运行中的后台作业",
        func=job_cancel,
        schema={"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
        category="system",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_progress",
        description="更新后台作业执行进度（当前步数/总步数/提示信息）",
        func=job_progress,
        schema={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "current": {"type": "integer"},
                "total": {"type": "integer"},
                "message": {"type": "string"},
            },
            "required": ["job_id", "current", "total"],
        },
        category="system",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_retry",
        description="重试或恢复一个失败/中断/取消的后台作业",
        func=job_retry,
        schema={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "defer": {"type": "boolean", "description": "true 时只入队并持久化，需 job_run_queued 执行"},
            },
            "required": ["job_id"],
        },
        category="system",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="job_run_queued",
        description="执行当前所有 queued 后台作业（按创建顺序，只读）",
        func=job_run_queued,
        schema={"type": "object", "properties": {}},
        category="system",
        permission_level="READ",
    )

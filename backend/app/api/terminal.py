"""
backend/app/api/terminal.py — 开发者工作台底层终端与子进程管理 API

对标 VS Code / Trae / Claude Code 终端管理规范：
  - GET    /api/terminal/status          — 查询终端执行策略、受信任工作区根目录与活跃子进程快照
  - GET    /api/terminal/processes       — 查询所有正在后台运行的命令进程清单
  - POST   /api/terminal/execute         — 同步/普通异步执行受限命令
  - POST   /api/terminal/stream-execute  — SSE 流式实时推送命令标准输出与错误输出
  - POST   /api/terminal/terminate       — 按 process_session_id 强行终止子进程树 (SIGINT/SIGKILL)
  - GET    /api/terminal/cwd             — 查询指定会话的当前工作目录 (CWD)
"""

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.paths import get_trusted_workspace_roots, REPO_ROOT
from app.core.pipeline_config import settings
from app.core.creative_crud_tools import (
    terminal_execute,
    get_active_terminal_processes,
    terminate_terminal_process,
    get_terminal_session_cwd,
    set_terminal_session_cwd,
)

logger = logging.getLogger(__name__)

terminal_router = APIRouter(prefix="/terminal", tags=["工作台终端与进程管理"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
    "Content-Type": "text/event-stream; charset=utf-8",
}

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testclient"}
_TRUSTED_ORIGIN_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$", re.IGNORECASE)


def _verify_terminal_access(request: Request) -> None:
    """终端命令执行安全护栏：阻断跨站 Origin 与未鉴权的远程调用。"""
    origin = (request.headers.get("origin") or "").strip()
    if origin and not _TRUSTED_ORIGIN_RE.match(origin):
        logger.warning(f"[TerminalAPI] 拦截非本机 Origin 的终端执行请求: origin={origin}")
        raise HTTPException(status_code=403, detail="终端执行仅限本机访问")

    if settings.AUTH_ENABLED:
        auth_header = (request.headers.get("authorization") or "").strip()
        if not auth_header.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="未提供访问令牌")
        from app.middleware.auth import verify_token
        token = auth_header[7:].strip()
        if not verify_token(token):
            raise HTTPException(status_code=401, detail="访问令牌无效或已过期")
        return

    client_host = (request.client.host if request.client else "").strip().lower()
    forwarded_for = (
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-forwarded-for")
        or ""
    ).split(",")[0].strip().lower()

    if client_host not in _LOOPBACK_HOSTS or (forwarded_for and forwarded_for not in _LOOPBACK_HOSTS):
        logger.warning(
            f"[TerminalAPI] 拦截非本机终端执行请求: client={client_host}, forwarded={forwarded_for}"
        )
        raise HTTPException(status_code=403, detail="终端执行仅限本机访问")


class TerminalExecuteRequest(BaseModel):
    command: str = Field(..., description="要执行的系统命令行文本", min_length=1)
    workdir: Optional[str] = Field("", description="指定工作目录（受项目边界限制）")
    timeout: Optional[int] = Field(30, description="超时秒数（5-600）")
    process_session_id: Optional[str] = Field(None, description="自定义进程会话ID（若无则自动生成）")
    actor: Optional[str] = Field("user", description="执行主体：'user' (控制台交互) 或 'agent' (AI 智能体)")
    novel_id: Optional[str] = Field(None, description="关联作品 ID")


class TerminalTerminateRequest(BaseModel):
    process_session_id: str = Field(..., description="要终止的进程会话唯一ID", min_length=1)


@terminal_router.get("/status")
async def get_terminal_status(
    session_id: Optional[str] = Query(None, description="可选终端会话ID"),
    novel_id: Optional[str] = Query(None, description="可选关联作品ID"),
):
    """查询终端执行策略开关、受信任工作区根列表与当前正在运行的后台子进程列表"""
    allow_terminal = False
    try:
        from app.core.paths import DATABASE_PATH
        import sqlite3
        if DATABASE_PATH.exists():
            with sqlite3.connect(str(DATABASE_PATH)) as conn:
                cur = conn.cursor()
                cur.execute("SELECT value FROM settings WHERE key = 'agent_security_policy'")
                row = cur.fetchone()
                if row and row[0]:
                    pol = json.loads(row[0])
                    allow_terminal = bool(pol.get("allow_terminal", False))
    except Exception as e:
        logger.debug(f"[TerminalAPI] 读取终端安全策略异常: {e}")
        allow_terminal = False

    processes = list(get_active_terminal_processes().values())
    trusted_roots = [str(p) for p in get_trusted_workspace_roots(novel_id=novel_id)]
    current_cwd = str(get_terminal_session_cwd(session_id)) if session_id else str(REPO_ROOT)

    return {
        "success": True,
        "allow_terminal": allow_terminal,
        "trusted_roots": trusted_roots,
        "current_cwd": current_cwd,
        "active_processes": processes,
        "running_count": len(processes),
    }


@terminal_router.get("/processes")
async def list_terminal_processes():
    """获取所有在后台处于运行中的终端子进程"""
    return {
        "success": True,
        "processes": list(get_active_terminal_processes().values()),
    }


@terminal_router.get("/cwd")
async def get_cwd(session_id: Optional[str] = Query(None, description="终端会话ID")):
    """获取指定终端会话的当前工作目录"""
    cwd = get_terminal_session_cwd(session_id or "")
    return {
        "success": True,
        "session_id": session_id or "",
        "cwd": str(cwd),
    }


async def _execute_in_execution_world(
    *,
    command: str,
    timeout: int,
    workdir: str,
    process_session_id: Optional[str],
    actor: str,
    novel_id: Optional[str],
    on_chunk: Optional[Any] = None,
) -> Dict[str, Any]:
    """HTTP 终端的唯一执行入口：受限策略要么真隔离，要么 fail-closed。

    - danger-full-access（未显式设策略时的默认值）：保持旧本机实现。进程注册表、
      终止按钮、会话 CWD 都挂在那条路上，且"本机全权进程"正是该策略的语义；
      结果里照样标注 execution_world / confine_policy / confined，不静默。
    - read-only / workspace-write：改道工具总线同一条 confine 路由，让策略真正生效；
      没有可用的受限执行世界时由路由直接返回 blocked（命令不会被本机执行）。
    """
    from app.core import agent_tool_registry as tool_registry

    world, _seams, _provider, fallback_reason = tool_registry._resolve_confine_seam()
    policy = tool_registry._effective_terminal_policy(world)

    if policy != "danger-full-access":
        routed, _route_fallback = await tool_registry._route_terminal_via_confine(
            "terminal",
            {
                "command": command,
                "workdir": workdir or "",
                "timeout": timeout,
                "process_session_id": process_session_id or "",
                "novel_id": novel_id,
            },
            on_chunk=on_chunk,
            require_allow_terminal=(str(actor or "user").strip().lower() == "agent"),
        )
        if routed is not None:
            return routed
        # 受限策略却拿不到路由结果：不猜、不改道，直接拒绝。
        return tool_registry._terminal_world_blocked_result(
            command=command,
            session_id=process_session_id or "",
            invocation_id="",
            workdir=workdir or "",
            message=(
                f"受限策略 {policy} 没有可用的执行世界路由：已拒绝执行，不会降级为本机执行"
            ),
            world=world or "legacy",
            policy=policy,
            fallback="routing-unavailable",
        )

    result = await terminal_execute(
        command=command,
        timeout=timeout,
        workdir=workdir or "",
        on_chunk=on_chunk,
        process_session_id=process_session_id,
        actor=actor or "user",
        novel_id=novel_id,
    )
    if isinstance(result, dict):
        result.setdefault("execution_world", "legacy")
        result.setdefault("confined", False)
        result["confine_policy"] = policy
        if fallback_reason:
            result["confine_fallback"] = fallback_reason
    return result


@terminal_router.post("/execute")
async def execute_command(req: TerminalExecuteRequest, request: Request):
    """
    普通执行终端命令，执行完成后返回全量结构化执行结果。
    受限模式：危险命令阻止 + 项目边界保护 + 超时截断；
    执行世界（confine）为受限策略时生效，结果里带 execution_world / confine_policy。
    """
    _verify_terminal_access(request)
    return await _execute_in_execution_world(
        command=req.command,
        timeout=req.timeout or 30,
        workdir=req.workdir or "",
        process_session_id=req.process_session_id,
        actor=req.actor or "user",
        novel_id=req.novel_id,
    )


@terminal_router.post("/terminate")
async def terminate_command(req: TerminalTerminateRequest, request: Request):
    """
    强行中止指定的终端命令子进程及其子进程树（对标 Ctrl+C / SIGINT / 终止按钮）。
    """
    _verify_terminal_access(request)
    success = await terminate_terminal_process(req.process_session_id)
    if success:
        logger.info(f"[TerminalAPI] 成功终止进程 {req.process_session_id}")
        return {
            "success": True,
            "process_session_id": req.process_session_id,
            "msg": f"进程 {req.process_session_id} 已成功终止并清理。",
        }
    else:
        logger.warning(f"[TerminalAPI] 未找到或无法终止进程 {req.process_session_id}")
        return {
            "success": False,
            "process_session_id": req.process_session_id,
            "msg": f"未找到运行中的进程 {req.process_session_id}，可能已自行退出。",
        }


@terminal_router.post("/stream-execute")
async def stream_execute_command(req: TerminalExecuteRequest, request: Request):
    """
    SSE 流式执行终端命令：实时逐 chunk 输出 stdout/stderr。
    前端终端可逐字或逐行渲染，并可在命令进行中发起终止。
    """
    _verify_terminal_access(request)
    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()

        def on_chunk_sync(stream_name: str, chunk_text: str):
            try:
                queue.put_nowait({"type": "chunk", "stream": stream_name, "text": chunk_text})
            except Exception as e:
                logger.debug(f"[TerminalSSE] 压入输出队列异常: {e}")

        # 在异步任务中启动命令执行（同样归 confine 管，受限策略不隔离就拒绝）
        exec_task = asyncio.create_task(
            _execute_in_execution_world(
                command=req.command,
                timeout=req.timeout or 30,
                workdir=req.workdir or "",
                on_chunk=on_chunk_sync,
                process_session_id=req.process_session_id,
                actor=req.actor or "user",
                novel_id=req.novel_id,
            )
        )

        try:
            while not exec_task.done() or not queue.empty():
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=0.1)
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    continue

            # 命令结束，读取最终结果
            final_res = await exec_task
            yield f"data: {json.dumps({'type': 'end', 'result': final_res}, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            if req.process_session_id:
                await terminate_terminal_process(req.process_session_id)
            yield f"data: {json.dumps({'type': 'cancelled', 'msg': '客户端断开连接，已终止执行'}, ensure_ascii=False)}\n\n"
        except Exception as err:
            logger.warning(f"[TerminalSSE] 执行流异常: {err}")
            yield f"data: {json.dumps({'type': 'error', 'error': str(err)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream", headers=_SSE_HEADERS)

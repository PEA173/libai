"""
assistant_hub.py — 「历史对话」与「助手模式」的 HTTP 端点（只加不改既有语义）

历史对话：列表 / 搜索 / 打开（回填）/ 继续对话（回填进新会话）/ 追加消息 /
          改名 / 删除 / 清空。写入一律落 backend/data/app.db 的自有表；
          内核侧会话文件只读展示，标 read_only，不给写入口。

助手模式：列出模式（含真实工具数量）+ 切换当前模式（落自有表）。

失败提示中性：不回显表名 / 端点名 / 内部错误码。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.database import get_standalone_db
from app.services import assistant_hub as hub

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assistant-hub", tags=["历史对话与助手模式"])

_READY = False


async def _db():
    """取自有库连接，并保证三张表存在（幂等，进程内只建一次）。"""
    global _READY
    db = await get_standalone_db()
    if not _READY:
        await hub.ensure_tables(db)
        _READY = True
    return db


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


class CreateSessionRequest(BaseModel):
    title: Optional[str] = ""
    model: Optional[str] = ""
    mode: Optional[str] = ""


class AppendMessageRequest(BaseModel):
    role: Optional[str] = "user"
    content: str = Field(default="", description="消息正文")


class ContinueSessionRequest(BaseModel):
    mode: Optional[str] = Field(default="", description="这次续聊用的助手模式（空则由服务端取当前模式）")


class RenameSessionRequest(BaseModel):
    title: str = Field(default="", description="新标题")


class SetModeRequest(BaseModel):
    mode_id: str = Field(default="", description="助手模式 id")


# ------------------------------------------------------------------ 历史对话

@router.get("/sessions")
async def list_sessions(
    query: str = Query("", description="按标题或消息内容搜索"),
    limit: int = Query(200, ge=1, le=500),
    include_kernel: bool = Query(True, description="是否合并内核侧会话（只读）"),
):
    db = await _db()
    try:
        local = await hub.list_local_sessions(db, query=query, limit=limit)
        kernel: List[Dict[str, Any]] = []
        if include_kernel and not (query or "").strip():
            kernel = [
                {k: v for k, v in item.items() if k != "messages"}
                for item in hub.scan_kernel_sessions(limit=limit)
            ]
        sessions = sorted(
            local + kernel,
            key=lambda s: str(s.get("updated_at") or ""),
            reverse=True,
        )
        return _ok({
            "sessions": sessions,
            "counts": {"local": len(local), "kernel": len(kernel), "total": len(sessions)},
            "storage": hub.storage_info(),
        })
    finally:
        await db.close()


@router.get("/sessions/{session_id}")
async def open_session(session_id: str):
    """打开某条会话：消息按 seq 顺序回填。内核侧会话只读。"""
    if session_id.startswith(hub.KERNEL_ID_PREFIX):
        session = hub.find_kernel_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
        return _ok({"session": session, "storage": hub.storage_info()})
    db = await _db()
    try:
        session = await hub.get_local_session(db, session_id)
    finally:
        await db.close()
    if session is None:
        raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
    return _ok({"session": session, "storage": hub.storage_info()})


@router.post("/sessions")
async def create_session(request: CreateSessionRequest):
    db = await _db()
    try:
        session = await hub.create_session(
            db,
            title=request.title or "",
            model=request.model or "",
            mode=(request.mode if hub.is_selectable(request.mode) else hub.MODE_AUTO),
        )
        return _ok({"session": session})
    finally:
        await db.close()


@router.post("/sessions/{session_id}/continue")
async def continue_session(session_id: str, request: Optional[ContinueSessionRequest] = None):
    """继续对话：旧会话消息按顺序回填进一条新会话，旧会话保持原样。

    请求体可带 mode：带上就按它装配这条新会话，不带则由服务端取当前模式。
    """
    requested_mode = (request.mode if request else "") or ""
    if requested_mode and not hub.is_selectable(requested_mode):
        # 手动档位已下线：旧客户端/旧存量传来的手动值收敛为智能自适应，不报错卡死
        requested_mode = hub.MODE_AUTO
    if session_id.startswith(hub.KERNEL_ID_PREFIX):
        kernel_session = hub.find_kernel_session(session_id)
        if kernel_session is None:
            raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
        db = await _db()
        try:
            created = await hub.create_session(
                db,
                title=hub._continue_title(str(kernel_session.get("title") or "")),
                model=str(kernel_session.get("model") or ""),
                mode=requested_mode or await hub.get_current_mode(db),
                messages=[
                    {"role": m["role"], "content": m["content"], "created_at": str(m.get("created_at") or "")}
                    for m in kernel_session.get("messages") or []
                ],
            )
            return _ok({"session": created, "from": session_id})
        finally:
            await db.close()
    db = await _db()
    try:
        created = await hub.continue_session(
            db, session_id, mode=requested_mode or await hub.get_current_mode(db)
        )
        if created is None:
            raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
        return _ok({"session": created, "from": session_id})
    finally:
        await db.close()


@router.post("/sessions/{session_id}/messages")
async def append_message(session_id: str, request: AppendMessageRequest):
    if session_id.startswith(hub.KERNEL_ID_PREFIX):
        raise HTTPException(status_code=400, detail="这条记录是只读的，不能直接续写")
    db = await _db()
    try:
        session = await hub.append_message(db, session_id, request.role, request.content)
    finally:
        await db.close()
    if session is None:
        raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
    return _ok({"session": session})


@router.patch("/sessions/{session_id}")
async def rename_session(session_id: str, request: RenameSessionRequest):
    if session_id.startswith(hub.KERNEL_ID_PREFIX):
        raise HTTPException(status_code=400, detail="这条记录是只读的，不能改名")
    db = await _db()
    try:
        session = await hub.rename_session(db, session_id, request.title)
    finally:
        await db.close()
    if session is None:
        raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
    return _ok({"session": session})


@router.delete("/sessions")
async def clear_sessions():
    db = await _db()
    try:
        result = await hub.clear_sessions(db)
        return _ok(result)
    finally:
        await db.close()


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    if session_id.startswith(hub.KERNEL_ID_PREFIX):
        raise HTTPException(status_code=400, detail="这条记录是只读的，不能删除")
    db = await _db()
    try:
        deleted = await hub.delete_session(db, session_id)
    finally:
        await db.close()
    if not deleted:
        raise HTTPException(status_code=404, detail="会话已不在这里了，请刷新后再看")
    return _ok({"deleted": session_id})


# ------------------------------------------------------------------ 助手模式

@router.get("/modes")
async def list_modes():
    db = await _db()
    try:
        current = await hub.get_current_mode(db)
        payload = hub.list_modes(current)
        payload["storage"] = hub.storage_info()
        return _ok(payload)
    finally:
        await db.close()


@router.put("/modes/current")
async def set_current_mode(request: SetModeRequest):
    mode_id = (request.mode_id or "").strip()
    if not hub.is_valid_mode(mode_id):
        raise HTTPException(status_code=400, detail="这个模式现在选不了")
    if not hub.is_selectable(mode_id):
        # 中性提示：只说当下选不了，不解释内部原因
        raise HTTPException(status_code=409, detail="这个模式暂时不可用")
    db = await _db()
    try:
        current = await hub.set_current_mode(db, mode_id)
        payload = hub.list_modes(current)
        payload["storage"] = hub.storage_info()
        return _ok(payload)
    finally:
        await db.close()

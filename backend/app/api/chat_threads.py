"""
T-217 统一对话线程 API

三个入口（全局 AI 助手 / 孵化 AI / 创作面板）统一走这一套端点：
  POST   /chat/threads                     取/建该范围在线线程
  GET    /chat/threads                     列出线程（默认不含已归档）
  GET    /chat/threads/resume              恢复该范围最近一条线程 + 历史消息
  GET    /chat/threads/{id}/messages       读线程消息（原始消息永久保留）
  POST   /chat/threads/{id}/messages       追加消息（msg_key 幂等，并发写不丢）
  POST   /chat/threads/{id}/rename         用户改名（锁住标题）
  POST   /chat/threads/{id}/auto-title     自动生成标题（不改用户已改的名）
  DELETE /chat/threads/{id}                软删（archived=1）
  POST   /chat/messages/{id}/supersede     重生成：只加引用，不删原文
  GET    /chat/search                      关键词搜历史消息
  GET    /chat/threads/legacy-state        旧会话迁移前后行数
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.database import get_standalone_db
from app.services import chat_thread_service as svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["对话线程"])


class ThreadRequest(BaseModel):
    scope: str = Field("global", description="global | incubation | editor")
    project_id: Optional[str] = None
    chapter_id: Optional[str] = None
    stage: Optional[str] = None
    title: Optional[str] = None


class AppendMessageRequest(BaseModel):
    role: str = Field(..., description="user | assistant | system")
    content: str = Field("", description="消息内容")
    model: Optional[str] = None
    msg_key: Optional[str] = Field(None, description="跨端幂等键")
    meta: Optional[str] = None
    supersedes: Optional[int] = Field(None, description="被替换的旧消息 id（只加引用）")


class RenameRequest(BaseModel):
    title: str = Field(..., description="新标题")


class SupersedeRequest(BaseModel):
    new_message_id: int = Field(..., description="新版本消息 id")


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/threads/legacy-state")
async def legacy_state():
    """旧会话迁移状态：50 条旧会话 / 140 条旧消息必须一条不少。"""
    db = await get_standalone_db()
    try:
        return {"code": 0, "message": "success", "data": await svc.legacy_migration_state(db)}
    except Exception as e:
        logger.error(f"[ChatThreads] 旧会话迁移状态读取失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/threads/resume")
async def resume(
    scope: str = Query("global"),
    project_id: Optional[str] = Query(None),
    chapter_id: Optional[str] = Query(None),
    stage: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=2000),
    create: bool = Query(True, description="false=只读，不因访问而新建空线程"),
):
    """进入任一入口时恢复该范围最近一条线程（接着上次继续说）。"""
    db = await get_standalone_db()
    try:
        data = await svc.resume_thread(
            db, scope, project_id, chapter_id, stage, limit=limit, create=create
        )
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise _bad_request(e)
    except Exception as e:
        logger.error(f"[ChatThreads] 恢复线程失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/threads")
async def list_threads(
    scope: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    chapter_id: Optional[str] = Query(None),
    stage: Optional[str] = Query(None),
    include_archived: bool = Query(False),
    limit: int = Query(50, ge=1, le=500),
):
    db = await get_standalone_db()
    try:
        data = await svc.list_threads(
            db, scope=scope, project_id=project_id, chapter_id=chapter_id,
            stage=stage, include_archived=include_archived, limit=limit,
        )
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise _bad_request(e)
    except Exception as e:
        logger.error(f"[ChatThreads] 线程列表读取失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/threads")
async def create_thread(request: ThreadRequest):
    db = await get_standalone_db()
    try:
        data = await svc.ensure_thread(
            db, request.scope, request.project_id, request.chapter_id,
            request.stage, request.title,
        )
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise _bad_request(e)
    except Exception as e:
        logger.error(f"[ChatThreads] 创建线程失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/threads/{thread_id}/messages")
async def get_messages(
    thread_id: int,
    limit: int = Query(200, ge=1, le=2000),
    include_superseded: bool = Query(True),
):
    db = await get_standalone_db()
    try:
        thread = await svc.get_thread(db, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail=f"对话线程 {thread_id} 不存在")
        messages = await svc.list_messages(
            db, thread_id, limit=limit, include_superseded=include_superseded
        )
        return {"code": 0, "message": "success",
                "data": {"thread": thread, "messages": messages}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ChatThreads] 消息读取失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/threads/{thread_id}/messages")
async def append_messages(thread_id: int, request: AppendMessageRequest):
    db = await get_standalone_db()
    try:
        result = await svc.order_message_as_new_version(
            db, thread_id, request.role, request.content,
            supersedes=request.supersedes, model=request.model,
            msg_key=request.msg_key,
        )
        if request.role == "user":
            await svc.auto_title(db, thread_id, svc.derive_title(request.content))
            # 注：meta 只在没有同步旧路径时使用，保持 request.meta 不丢
            if request.meta:
                await db.execute(
                    "UPDATE chat_messages SET meta=? WHERE id=?", (request.meta, result["id"])
                )
                await db.commit()
        thread = await svc.get_thread(db, thread_id)
        return {"code": 0, "message": "success",
                "data": {"message": result, "thread": thread}}
    except ValueError as e:
        raise _bad_request(e)
    except Exception as e:
        logger.error(f"[ChatThreads] 消息写入失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/threads/{thread_id}/rename")
async def rename_thread(thread_id: int, request: RenameRequest):
    db = await get_standalone_db()
    try:
        thread = await svc.rename_thread(db, thread_id, request.title)
        if thread is None:
            raise HTTPException(status_code=404, detail=f"对话线程 {thread_id} 不存在")
        return {"code": 0, "message": "success", "data": thread}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ChatThreads] 线程改名失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/threads/{thread_id}/auto-title")
async def auto_title(thread_id: int, request: RenameRequest):
    db = await get_standalone_db()
    try:
        applied = await svc.auto_title(db, thread_id, request.title)
        thread = await svc.get_thread(db, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail=f"对话线程 {thread_id} 不存在")
        return {"code": 0, "message": "success",
                "data": {"applied": applied, "thread": thread}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ChatThreads] 自动标题失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


class DeleteMessagesByKeysRequest(BaseModel):
    msg_keys: List[str] = Field(..., min_length=1, max_length=2000, description="要删除的完整 msg_key 列表")


@router.post("/threads/{thread_id}/messages/delete-by-keys")
async def delete_thread_messages_by_keys(thread_id: int, request: DeleteMessagesByKeysRequest):
    """按完整 msg_key 精确删除，禁止用宽前缀清空共享线程。"""
    keys = list(dict.fromkeys(k for k in request.msg_keys if isinstance(k, str) and k.strip()))
    if not keys:
        return {"code": 0, "message": "success",
                "data": {"thread_id": thread_id, "deleted": 0}}
    db = await get_standalone_db()
    try:
        placeholders = ",".join("?" for _ in keys)
        cursor = await db.execute(
            f"DELETE FROM chat_messages WHERE thread_id=? AND msg_key IN ({placeholders})",
            (thread_id, *keys),
        )
        deleted = max(0, int(cursor.rowcount or 0))
        await db.commit()
        return {"code": 0, "message": "success",
                "data": {"thread_id": thread_id, "deleted": deleted}}
    except Exception as e:
        logger.error(f"[ChatThreads] 按消息键删除失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.delete("/threads/{thread_id}")
async def delete_thread(thread_id: int):
    """软删：archived=1，消息与线程行都留在库里。"""
    db = await get_standalone_db()
    try:
        archived = await svc.soft_delete_thread(db, thread_id)
        return {"code": 0, "message": "success",
                "data": {"id": thread_id, "archived": archived}}
    except Exception as e:
        logger.error(f"[ChatThreads] 线程软删失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/messages/{message_id}/supersede")
async def supersede(message_id: int, request: SupersedeRequest):
    db = await get_standalone_db()
    try:
        ok = await svc.supersede_message(db, message_id, request.new_message_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"消息 {message_id} 不存在")
        return {"code": 0, "message": "success",
                "data": {"id": message_id, "supersededBy": request.new_message_id}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ChatThreads] 消息引用写入失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/search")
async def search(
    q: str = Query("", description="关键词"),
    scope: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    include_archived: bool = Query(False),
    limit: int = Query(20, ge=1, le=200),
):
    db = await get_standalone_db()
    try:
        hits: List[dict] = await svc.search_messages(
            db, q, scope=scope, project_id=project_id,
            limit=limit, include_archived=include_archived,
        )
        return {"code": 0, "message": "success",
                "data": {"keyword": q, "count": len(hits), "hits": hits}}
    except ValueError as e:
        raise _bad_request(e)
    except Exception as e:
        logger.error(f"[ChatThreads] 历史消息搜索失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- P1-3 会话单一真源（批4）----------
# 真源 = chat_sessions(session_key) + chat_messages(msg_key/meta)；
# localStorage 是前端缓存、chat_threads 是范围镜像、磁盘归档是备份。

class CanonicalSyncRequest(BaseModel):
    session: dict = Field(..., description="前端 ChatSession（含 id/title/scope 等）")
    messages: List[dict] = Field(default_factory=list, description="整份消息（含结构化字段）")


@router.post("/canonical/sync")
async def canonical_sync(request: CanonicalSyncRequest):
    """前端会话整份幂等同步进真源（流式快照/终稿同行演进）。"""
    import asyncio as _asyncio

    from app.core import session_canonical as _canon

    result = await _asyncio.to_thread(
        _canon.sync_session, request.session, request.messages)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "sync failed")
    return {"code": 0, "message": "success", "data": result}


@router.get("/canonical/sessions")
async def canonical_sessions(limit: int = Query(50, ge=1, le=200)):
    """读真源会话供前端启动对账合并（本地缓存不再是恢复依据）。"""
    import asyncio as _asyncio

    from app.core import session_canonical as _canon

    data = await _asyncio.to_thread(_canon.list_canonical_sessions, limit)
    return {"code": 0, "message": "success", "data": data}


@router.post("/canonical/migrate")
async def canonical_migrate(body: Optional[dict] = None):
    """四份存储收敛迁移（幂等，先备份 app.db 再迁）。"""
    import asyncio as _asyncio

    from app.core import session_canonical as _canon

    result = await _asyncio.to_thread(_canon.migrate_single_source)
    return {"code": 0, "message": "success", "data": result}

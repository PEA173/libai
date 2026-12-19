"""
梨最好食小说创作软件 - 对话API路由
提供对话会话管理和消息收发功能，接入 SQLite 持久化
"""

import json
import logging
import asyncio
from datetime import datetime
from fastapi import APIRouter, Query, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import Optional, List

from app.core.database import get_standalone_db
from app.core.llm_helper import (
    PROVIDER_BASE_URLS, PROVIDER_DEFAULT_MODELS, DEFAULT_MODEL,
    load_model_config, get_model_credentials, stream_openai_compatible,
    stream_ollama_native, OPENAI_COMPATIBLE_PROVIDERS, _resolve_model_alias,
    _stream_with_key_rotation, validate_and_resolve_model,
)

logger = logging.getLogger(__name__)

# 流式传输保活心跳间隔（秒）：若上游模型未产生新内容达到此间隔，下发 ping 帧保活
STREAM_HEARTBEAT_INTERVAL_S = 15.0

router = APIRouter(prefix="/chat", tags=["对话管理"])


# ---------- 请求/响应模型 ----------

class SendMessageRequest(BaseModel):
    """发送消息请求"""
    session_id: str = Field(..., description="会话ID")
    content: str = Field(..., description="消息内容")
    model: Optional[str] = None
    temperature: Optional[float] = 0.7


class CreateSessionRequest(BaseModel):
    """创建会话请求"""
    title: Optional[str] = "新对话"
    novel_id: Optional[str] = None
    chapter_id: Optional[str] = None
    system_prompt: Optional[str] = None


class FlushSessionRequest(BaseModel):
    """会话落盘请求（Local-First 书籍专属归档）"""
    session_id: str = Field(..., description="会话ID")
    novel_id: Optional[str] = Field(None, description="小说ID，空则归档到 global")
    title: Optional[str] = Field("", description="会话标题")
    model: Optional[str] = Field("", description="使用的模型")
    messages: List[dict] = Field(default_factory=list, description="完整消息数组")


# ---------- 会话 CRUD ----------

@router.get("/sessions")
async def get_sessions():
    """获取所有对话会话列表"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT id, title, novel_id, chapter_id, model, created_at, updated_at "
            "FROM chat_sessions ORDER BY updated_at DESC"
        )
        rows = await cursor.fetchall()
        sessions = []
        for row in rows:
            sid = row[0]
            # 获取每个会话的消息数和最后一条消息
            msg_cursor = await db.execute(
                "SELECT COUNT(*), content FROM chat_messages "
                "WHERE session_id=? ORDER BY id DESC LIMIT 1",
                (sid,)
            )
            msg_row = await msg_cursor.fetchone()
            msg_count = msg_row[0] if msg_row else 0
            last_preview = (msg_row[1][:80] if msg_row and msg_row[1] else "")

            sessions.append({
                "id": str(sid),
                "title": row[1] or "新对话",
                "novelId": row[2],
                "chapterId": row[3],
                "model": row[4],
                "createdAt": row[5] or "",
                "updatedAt": row[6] or "",
                "messageCount": msg_count,
                "lastMessagePreview": last_preview,
                "messages": [],
            })
        return {"code": 0, "message": "success", "data": sessions}
    except Exception as e:
        logger.error(f"[Chat] 获取会话列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/sessions")
async def create_session(request: CreateSessionRequest):
    """创建新对话会话"""
    db = await get_standalone_db()
    try:
        now = datetime.now().isoformat()
        cursor = await db.execute(
            "INSERT INTO chat_sessions (title, novel_id, chapter_id, system_prompt, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (request.title or "新对话", request.novel_id, request.chapter_id,
             request.system_prompt, now, now)
        )
        await db.commit()
        session_id = cursor.lastrowid
        return {
            "code": 0,
            "message": "success",
            "data": {
                "id": str(session_id),
                "title": request.title or "新对话",
                "novelId": request.novel_id,
                "chapterId": request.chapter_id,
                "createdAt": now,
                "updatedAt": now,
                "messages": [],
            }
        }
    except Exception as e:
        logger.error(f"[Chat] 创建会话失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/sessions/{session_id}/messages")
async def get_session_messages(session_id: str, limit: int = Query(100, ge=1, le=500)):
    """获取指定会话的消息列表"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT id, role, content, model, tokens, created_at "
            "FROM chat_messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
            (session_id, limit)
        )
        rows = await cursor.fetchall()
        messages = []
        for row in reversed(rows):
            messages.append({
                "id": str(row[0]),
                "sessionId": session_id,
                "role": row[1],
                "content": row[2],
                "model": row[3],
                "tokenCount": row[4],
                "timestamp": row[5] or "",
            })
        return {"code": 0, "message": "success", "data": messages}
    except Exception as e:
        logger.error(f"[Chat] 获取消息列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.delete("/sessions/{session_key}")
async def delete_session(session_key: str):
    """删除会话及其所有消息。

    前端传的是 UUID 形态的 chat_sessions.session_key；旧调用方可能传整数主键。
    chat_messages.session_id 始终引用整数主键，不能直接拿 UUID 去删。
    """
    db = await get_standalone_db()
    try:
        row = None
        if session_key.isdigit():
            cursor = await db.execute(
                "SELECT id FROM chat_sessions WHERE id=?", (int(session_key),)
            )
            row = await cursor.fetchone()
        if row is None:
            cursor = await db.execute(
                "SELECT id FROM chat_sessions WHERE session_key=?", (session_key,)
            )
            row = await cursor.fetchone()
        if row is None:
            # 删除是幂等操作：记录已不存在时明确返回 0，不能谎报删掉了现有会话。
            return {
                "code": 0,
                "message": "success",
                "data": {"deleted_id": session_key, "deleted": False},
            }

        internal_id = int(row[0])
        await db.execute("DELETE FROM chat_messages WHERE session_id=?", (internal_id,))
        await db.execute("DELETE FROM chat_sessions WHERE id=?", (internal_id,))
        await db.commit()
        return {
            "code": 0,
            "message": "success",
            "data": {"deleted_id": session_key, "internal_id": internal_id, "deleted": True},
        }
    except Exception as e:
        logger.error(f"[Chat] 删除会话失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 会话落盘归档（Local-First） ----------

@router.post("/sessions/flush")
async def flush_session_to_disk(request: FlushSessionRequest):
    """
    将会话完整上下文落盘到书籍专属文件夹:
      .novel_assistant/novels/{novel_id}/chats/chat_{session_id}.json + .md
    """
    from app.services import chat_archive_service
    try:
        result = chat_archive_service.flush_session(
            novel_id=request.novel_id,
            session_id=request.session_id,
            title=request.title or "",
            messages=request.messages,
            model=request.model or "",
        )
        return {"code": 0, "message": "success", "data": result}
    except Exception as e:
        logger.error(f"[ChatArchive] 会话落盘失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/archive/list")
async def list_archived_sessions(novel_id: Optional[str] = Query(None, description="小说ID，空则查 global")):
    """列出某书的全部归档会话（读取 index.json）"""
    from app.services import chat_archive_service
    try:
        sessions = chat_archive_service.list_archived_sessions(novel_id)
        return {"code": 0, "message": "success", "data": sessions}
    except Exception as e:
        logger.error(f"[ChatArchive] 归档列表读取失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/archive/{session_id}")
async def load_archived_session(session_id: str, novel_id: Optional[str] = Query(None)):
    """载入任一历史归档会话的完整上下文（随时重构历史窗口）"""
    from app.services import chat_archive_service
    try:
        session = chat_archive_service.load_archived_session(novel_id, session_id)
        if session is None:
            raise HTTPException(status_code=404, detail=f"归档会话 {session_id} 不存在")
        return {"code": 0, "message": "success", "data": session}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ChatArchive] 归档会话载入失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/archive/{session_id}")
async def delete_archived_session(session_id: str, novel_id: Optional[str] = Query(None)):
    """删除归档会话（JSON + MD + index 条目）"""
    from app.services import chat_archive_service
    try:
        result = chat_archive_service.delete_session(novel_id, session_id)
        return {"code": 0, "message": "success", "data": result}
    except Exception as e:
        logger.error(f"[ChatArchive] 归档会话删除失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------- 消息收发 ----------

@router.post("/send")
async def send_message(request: SendMessageRequest):
    """
    发送消息并获取 AI 回复
    - 保存用户消息到数据库
    - 调用 LLM 获取回复
    - 保存 AI 回复到数据库
    """
    db = await get_standalone_db()
    try:
        now = datetime.now().isoformat()

        # 保存用户消息
        await db.execute(
            "INSERT INTO chat_messages (session_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
            (request.session_id, request.content, now)
        )
        await db.commit()

        # 更新会话时间
        await db.execute(
            "UPDATE chat_sessions SET updated_at=? WHERE id=?",
            (now, request.session_id)
        )
        await db.commit()

        # 获取历史消息（最近20条用于上下文）
        hist_cursor = await db.execute(
            "SELECT role, content FROM chat_messages WHERE session_id=? ORDER BY id DESC LIMIT 20",
            (request.session_id,)
        )
        hist_rows = await hist_cursor.fetchall()
        history = [{"role": r[0], "content": r[1]} for r in reversed(hist_rows)]

        # 调用 LLM（动态解析活动模型，杜绝硬编码锁死 deepseek）
        from app.core.llm_helper import call_llm
        raw_model = _resolve_model_alias(request.model or "")
        try:
            resolved_prov, resolved_m, _, _, _ = validate_and_resolve_model(
                model_id=raw_model or None, provider=None
            )
            provider = resolved_prov
            model = resolved_m
        except Exception:
            provider = "deepseek"
            model = raw_model or DEFAULT_MODEL

        # 从模型配置读取 max_tokens（默认 4096）
        max_tokens = 4096
        if model:
            config = load_model_config()
            for m in config.get("models", []):
                if m.get("modelId") == model or m.get("id") == model:
                    if m.get("maxTokens"):
                        max_tokens = m.get("maxTokens")
                    break

        ai_reply = await call_llm(
            messages=history,
            temperature=request.temperature or 0.7,
            max_tokens=max_tokens,
            provider=provider,
            model=model,
        )

        # 保存 AI 回复
        await db.execute(
            "INSERT INTO chat_messages (session_id, role, content, model, created_at) VALUES (?, 'assistant', ?, ?, ?)",
            (request.session_id, ai_reply, model, datetime.now().isoformat())
        )
        await db.commit()

        # 更新会话时间
        await db.execute(
            "UPDATE chat_sessions SET updated_at=?, model=? WHERE id=?",
            (datetime.now().isoformat(), model, request.session_id)
        )
        await db.commit()

        return {
            "code": 0,
            "message": "success",
            "data": {
                "id": str(int(datetime.now().timestamp() * 1000)),
                "sessionId": request.session_id,
                "role": "assistant",
                "content": ai_reply,
                "timestamp": datetime.now().isoformat(),
            }
        }
    except Exception as e:
        logger.error(f"[Chat] 发送消息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- SSE 流式响应 ----------

@router.get("/stream")
async def stream_chat(
    session_id: str = Query("", description="会话ID"),
    message: str = Query("", description="消息内容"),
    model: Optional[str] = Query(None, description="模型名称"),
    provider: Optional[str] = Query(None, description="提供商"),
    apiKey: Optional[str] = Query(None, description="API Key"),
    baseUrl: Optional[str] = Query(None, description="Base URL"),
    temperature: float = Query(0.7, description="温度"),
    enable_thinking: bool = Query(False, description="是否开启深度思考模式"),
):
    """
    SSE流式响应
    - 以Server-Sent Events方式流式返回AI回复
    - 如果提供了 session_id 和 message，自动保存到数据库
    """
    if not message:
        async def empty_gen():
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        return StreamingResponse(empty_gen(), media_type="text/event-stream")

    # 异步保存消息到数据库（不阻塞流式响应）
    async def _persist_messages(user_msg: str, ai_reply: str):
        if not session_id:
            return
        try:
            db = await get_standalone_db()
            now = datetime.now().isoformat()
            await db.execute(
                "INSERT INTO chat_messages (session_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                (session_id, user_msg, now)
            )
            await db.execute(
                "INSERT INTO chat_messages (session_id, role, content, model, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                (session_id, ai_reply, model or "", datetime.now().isoformat())
            )
            await db.execute(
                "UPDATE chat_sessions SET updated_at=? WHERE id=?",
                (datetime.now().isoformat(), session_id)
            )
            await db.commit()
            await db.close()
        except Exception as e:
            logger.error(f"[Chat Stream] 持久化消息失败: {e}")

    # 确定模型配置
    # ===== 模型 ID 别名纠正：修复前端缓存中残留的无效模型 ID =====
    model = _resolve_model_alias(model) if model else model
    if not provider or not model or not apiKey:
        try:
            resolved_prov, resolved_m, resolved_k, resolved_url, _ = validate_and_resolve_model(
                model_id=model or None, provider=provider or None
            )
            provider = provider or resolved_prov
            model = model or resolved_m
            apiKey = apiKey or resolved_k
            baseUrl = baseUrl or resolved_url
        except Exception:
            if not provider:
                provider = "deepseek"
            if not model:
                model = PROVIDER_DEFAULT_MODELS.get(provider, DEFAULT_MODEL)

    actual_key, actual_url, actual_model = get_model_credentials(provider, model)
    if apiKey:
        actual_key = apiKey
    if baseUrl:
        actual_url = baseUrl

    if not actual_key and provider not in ("ollama", "local-engine", "local", "lmstudio", "llama_server"):
        async def error_gen():
            yield f"data: {json.dumps({'type': 'error', 'content': f'未找到 {provider}/{model} 的 API Key，请在模型配置中设置'}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        return StreamingResponse(error_gen(), media_type="text/event-stream")

    # 构建消息列表（含历史上下文）
    messages = []
    if session_id:
        try:
            db = await get_standalone_db()
            cursor = await db.execute(
                "SELECT role, content FROM chat_messages WHERE session_id=? ORDER BY id DESC LIMIT 20",
                (session_id,)
            )
            rows = await cursor.fetchall()
            for r in reversed(rows):
                messages.append({"role": r[0], "content": r[1]})
            await db.close()
        except Exception as exc:
            logger.debug("[ChatAPI] Suppressed: %s", exc)

    messages.append({"role": "user", "content": message})

    # 收集完整回复用于持久化
    full_reply = []
    usage_info = {}

    async def _stream_with_persist():
        nonlocal usage_info
        # Ollama 本地模型：使用原生流式协议（支持 num_keep KV Cache）
        if provider == "ollama":
            async for chunk in stream_ollama_native(
                actual_url, actual_model, messages, temperature
            ):
                if chunk.startswith("data: "):
                    try:
                        data = json.loads(chunk[6:])
                        if data.get("type") == "content":
                            full_reply.append(data.get("content", ""))
                        elif data.get("type") == "done":
                            if data.get("prompt_tokens") or data.get("completion_tokens"):
                                usage_info = {
                                    "prompt_tokens": data.get("prompt_tokens", 0),
                                    "completion_tokens": data.get("completion_tokens", 0),
                                }
                    except json.JSONDecodeError as exc:
                        logger.debug("[ChatAPI] Suppressed: %s", exc)
                yield chunk
        elif provider in OPENAI_COMPATIBLE_PROVIDERS:
            async for chunk in _stream_with_key_rotation(
                actual_key, actual_url, actual_model, messages, temperature,
                enable_thinking=enable_thinking
            ):
                if chunk.startswith("data: "):
                    try:
                        data = json.loads(chunk[6:])
                        if data.get("type") == "content":
                            full_reply.append(data.get("content", ""))
                        elif data.get("type") == "done":
                            if data.get("prompt_tokens") or data.get("completion_tokens"):
                                usage_info = {
                                    "prompt_tokens": data.get("prompt_tokens", 0),
                                    "completion_tokens": data.get("completion_tokens", 0),
                                    "cached_tokens": data.get("cached_tokens", 0),
                                    "usage_recorded": bool(data.get("usage_recorded")),
                                }
                    except json.JSONDecodeError as exc:
                        logger.debug("[ChatAPI] Suppressed: %s", exc)
                yield chunk
        else:
            async def fallback_gen():
                yield f"data: {json.dumps({'type': 'error', 'content': f'提供商 {provider} 暂不支持流式响应'}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
            async for chunk in fallback_gen():
                yield chunk

        # 流结束后持久化消息
        if full_reply and session_id:
            await _persist_messages(message, "".join(full_reply))

        # 流结束后记录 Token 用量（usage_recorded = 已自记，不双记；ollama 照旧记）
        if (
            usage_info
            and usage_info.get("prompt_tokens", 0) > 0
            and not usage_info.get("usage_recorded")
        ):
            try:
                import asyncio
                from app.core.llm_helper import _record_token_usage
                asyncio.create_task(_record_token_usage(
                    actual_model,
                    usage_info.get("prompt_tokens", 0),
                    usage_info.get("completion_tokens", 0),
                    usage_info.get("cached_tokens", 0),
                ))
            except Exception as e:
                logger.warning(f"[TokenTracker] 流式记录 Token 用量失败: {e}")

    async def _stream_with_heartbeat():
        queue: asyncio.Queue = asyncio.Queue()
        sentinel = object()
        exception_holder: list[Exception] = []

        async def _producer():
            try:
                async for chunk in _stream_with_persist():
                    await queue.put(chunk)
            except Exception as e:
                exception_holder.append(e)
            finally:
                await queue.put(sentinel)

        producer_task = asyncio.create_task(_producer())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=STREAM_HEARTBEAT_INTERVAL_S)
                    if item is sentinel:
                        if exception_holder:
                            raise exception_holder[0]
                        break
                    yield item
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'type': 'ping'}, ensure_ascii=False)}\n\n"
        finally:
            if not producer_task.done():
                producer_task.cancel()
                try:
                    await producer_task
                except (asyncio.CancelledError, Exception) as _task_err:
                    logger.debug("[Chat Stream] producer_task cleanup: %s", _task_err)

    return StreamingResponse(_stream_with_heartbeat(), media_type="text/event-stream")

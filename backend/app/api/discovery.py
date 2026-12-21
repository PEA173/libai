"""
发现引擎 API 路由
提供双轨语义发现的 HTTP 接口
"""
from fastapi import APIRouter, Query, HTTPException, BackgroundTasks
from pydantic import BaseModel
from typing import Optional, List, Union
import asyncio
import logging
import time
import jieba

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/discovery", tags=["发现引擎"])


class ImportDiscoveryRequest(BaseModel):
    novel_id: Union[int, str]
    chapters: List[dict]  # [{"id": "xxx", "title": "章节标题", "content": "HTML内容"}, ...]
    total_words: int = 0


class IncrementalDiscoveryRequest(BaseModel):
    novel_id: Union[int, str]
    chapter_id: str
    chapter_title: str
    html_content: str


@router.post("/import")
async def run_import_discovery(request: ImportDiscoveryRequest):
    """导入轨：对整部小说进行自适应采样分析"""
    from app.services.discovery_engine import discovery_engine

    if not request.chapters:
        raise HTTPException(status_code=400, detail="章节列表不能为空")

    # 如果没有提供总字数，自动估算
    total_words = request.total_words or sum(len(ch.get("content", "")) for ch in request.chapters)

    result = await discovery_engine.run_import_discovery(
        novel_id=request.novel_id,
        chapters=request.chapters,
        total_words=total_words,
    )

    return {
        "code": 0,
        "message": "success",
        "data": {
            "total_chapters": result.total_chapters,
            "sampled_chunks": result.sampled_chunks,
            "total_items": result.total_items,
            "duration_seconds": result.duration_seconds,
            "results": [
                {
                    "tool_key": r.tool_key,
                    "action": r.action,
                    "item_count": len(r.items),
                    "confidence": r.confidence,
                    "source": r.source,
                }
                for r in result.results
            ],
            "errors": result.errors,
        }
    }


# =====================================================================
# 导入轨：后台全文识别（从数据库自取章节，异步执行 + 进度轮询）
# =====================================================================

# novel_id -> {"phase": "running/done/failed/idle", "progress": 0-100, "message": str, "result": dict|None}
_import_scan_status: dict = {}
_import_scan_tasks: dict = {}


class ImportScanRequest(BaseModel):
    novel_id: str


async def _run_import_scan(novel_id: str):
    """后台任务：读取全部章节 → 采样分析 → 写入设定库"""
    from app.core.database import get_standalone_db
    from app.services.discovery_engine import discovery_engine

    status = _import_scan_status[novel_id]
    try:
        # 1. 从数据库读取章节
        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT id, title, content FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC",
                (novel_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        finally:
            await db.close()

        chapters = [{"id": str(r[0]), "title": r[1] or "", "content": r[2] or ""} for r in rows]
        chapters = [ch for ch in chapters if len(ch["content"]) >= 50]
        # [Phase 0-B 诊断] 记录读取的章节数量
        logger.info(f"[Phase0-B] _run_import_scan novel={novel_id} total_rows={len(rows)} valid_chapters={len(chapters)} total_words={sum(len(ch['content']) for ch in chapters)}")
        if not chapters:
            status.update(phase="failed", progress=0, message="该作品没有可分析的章节内容")
            return

        total_words = sum(len(ch["content"]) for ch in chapters)
        status.update(message=f"共 {len(chapters)} 章 {total_words} 字，开始采样分析…", updated_at=time.time())

        # 2. 进度回调
        def on_progress(done: int, total: int, msg: str):
            pct = int(done / max(total, 1) * 100)
            status.update(progress=pct, message=f"{msg}（{done}/{total}）", updated_at=time.time())

        # 3. 执行采样分析（写库使用与创作轨相同的合并器）
        summary = await discovery_engine.run_import_discovery(
            novel_id=novel_id,
            chapters=chapters,
            total_words=total_words,
            progress_cb=on_progress,
        )

        errors = summary.errors or []
        if errors and summary.total_items == 0:
            phase = "failed"
            message = (f"AI 分析失败：{len(errors)} 个采样片段全部没跑成（多为模型超时）。"
                       "换一个更快的模型，或稍后在书架菜单点「AI 识别设定」重试。")
        elif errors:
            phase = "partial"
            message = f"AI 分析部分完成：发现 {summary.total_items} 项，{len(errors)} 个片段失败，可重试补齐"
        else:
            phase = "done"
            message = f"识别完成：共发现 {summary.total_items} 项设定"
        status.update(
            phase=phase,
            progress=100,
            message=message,
            updated_at=time.time(),
            result={
                "total_chapters": summary.total_chapters,
                "sampled_chunks": summary.sampled_chunks,
                "total_items": summary.total_items,
                "duration_seconds": summary.duration_seconds,
                "results": [
                    {
                        "tool_key": r.tool_key,
                        "action": r.action,
                        "item_count": len(r.items),
                        "confidence": r.confidence,
                        "source": r.source,
                    }
                    for r in summary.results
                ],
                "errors": summary.errors,
            },
        )
    except Exception as e:
        logger.error(f"[import-scan] 后台扫描失败 novel={novel_id}: {e}")
        status.update(phase="failed", message=f"AI 分析失败：{e}。可稍后在书架菜单点「AI 识别设定」重试。", updated_at=time.time())


@router.post("/import/start")
async def start_import_scan(request: ImportScanRequest, background_tasks: BackgroundTasks):
    """启动后台全文识别（自动从数据库读取章节，识别角色/世界观/伏笔等并写入设定库）"""
    novel_id = request.novel_id
    current = _import_scan_status.get(novel_id)
    if current and current.get("phase") == "running":
        return {"code": 0, "message": "already_running", "data": current}

    _import_scan_status[novel_id] = {
        "phase": "running",
        "progress": 0,
        "message": "正在读取章节…",
        "result": None,
        "started_at": time.time(),
        "updated_at": time.time(),
    }
    _import_scan_tasks[novel_id] = asyncio.create_task(_run_import_scan(novel_id))
    return {"code": 0, "message": "started", "data": _import_scan_status[novel_id]}


@router.get("/import/status/{novel_id}")
async def get_import_scan_status(novel_id: str):
    """查询后台全文识别进度"""
    status = _import_scan_status.get(novel_id) or {
        "phase": "idle", "progress": 0, "message": "", "result": None
    }
    return {"code": 0, "message": "success", "data": status}


@router.post("/import/cancel/{novel_id}")
async def cancel_import_scan(novel_id: str):
    """取消正在跑的后台全文识别"""
    task = _import_scan_tasks.get(novel_id)
    status = _import_scan_status.get(novel_id)
    if not task or task.done() or not status or status.get("phase") != "running":
        return {"code": 0, "message": "not_running", "data": status or {"phase": "idle"}}
    task.cancel()
    status.update(phase="cancelled", message="AI 分析已取消，可在书架菜单点「AI 识别设定」重新开始",
                  updated_at=time.time())
    return {"code": 0, "message": "cancelled", "data": status}


@router.post("/incremental")
async def run_incremental_discovery(request: IncrementalDiscoveryRequest):
    """创作轨：单章增量分析"""
    from app.services.discovery_engine import discovery_engine

    result = await discovery_engine.run_incremental_discovery(
        novel_id=request.novel_id,
        chapter_id=request.chapter_id,
        chapter_title=request.chapter_title,
        html_content=request.html_content,
    )

    return {
        "code": 0,
        "message": "success",
        "data": {
            "chapter_id": result.chapter_id,
            "total_items": result.total_items,
            "results": [
                {
                    "tool_key": r.tool_key,
                    "action": r.action,
                    "item_count": len(r.items),
                    "confidence": r.confidence,
                    "source": r.source,
                }
                for r in result.results
            ],
            "errors": result.errors,
        }
    }


@router.get("/status/{novel_id}")
async def get_discovery_status(novel_id: str):
    """获取发现状态摘要（各工具的数据量统计）"""
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        tables = {
            "characters": "characters",
            "world": "world_settings",
            "foreshadow": "foreshadowings",
            "causality": "causality_chains",
            "truths": "truth_files",
            "timeline": "timeline_events",
            "emotions": "emotion_curves",
            "memos": "memos",
        }

        stats = {}
        for key, table in tables.items():
            try:
                async with db.execute(f"SELECT COUNT(*) FROM {table} WHERE novel_id=?", (novel_id,)) as cursor:
                    row = await cursor.fetchone()
                    stats[key] = row[0] if row else 0
            except Exception:
                stats[key] = 0

        # 活跃伏笔数
        try:
            async with db.execute("SELECT COUNT(*) FROM foreshadowings WHERE novel_id=? AND status='planted'", (novel_id,)) as cursor:
                row = await cursor.fetchone()
                stats["active_foreshadows"] = row[0] if row else 0
        except Exception:
            stats["active_foreshadows"] = 0

        return {"code": 0, "message": "success", "data": stats}
    finally:
        await db.close()


# =====================================================================
# 创作轨：增量缓冲感知端点
# =====================================================================

class CreativePayload(BaseModel):
    novel_id: str
    chapter_id: str
    active_chunk: str
    char_count: int


async def _process_creative_track(payload: CreativePayload):
    """后台任务：jieba 提取关键词 → ChromaDB upsert → 伏笔探测"""
    from app.core.database import get_standalone_db
    from app.services.hybrid_search import HybridSearchEngine
    from app.services.context_retriever import ContextRetriever

    try:
        # 1. jieba 提取关键词（filter len >= 2, take top 20）
        keywords = [
            w for w in jieba.cut_for_search(payload.active_chunk) if len(w) >= 2
        ][:20]
        logger.info(
            f"[creative-track] novel={payload.novel_id} ch={payload.chapter_id} "
            f"keywords={keywords}"
        )

        # 2. ChromaDB upsert：将活跃区文本索引到向量库
        try:
            retriever = ContextRetriever()
            retriever._collection.upsert(
                documents=[payload.active_chunk],
                ids=[f"chunk_{payload.novel_id}_{payload.chapter_id}"],
                metadatas=[{
                    "novel_id": payload.novel_id,
                    "chapter_id": payload.chapter_id,
                    "char_count": payload.char_count,
                    "keywords": ",".join(keywords),
                }],
            )
            logger.info(f"[creative-track] ChromaDB upsert done for ch={payload.chapter_id}")
        except Exception as e:
            logger.warning(f"[creative-track] ChromaDB upsert failed: {e}")

        # 3. 伏笔探测
        db = await get_standalone_db("app")
        try:
            engine = HybridSearchEngine(db_session=db, chroma_collection=None)
            suggestions = await engine.check_and_wakeup_foreshadowing(
                novel_id=payload.novel_id,
                active_chunk=payload.active_chunk,
            )
            if suggestions:
                logger.info(
                    f"[creative-track] foreshadow wakeup suggestions: "
                    f"{len(suggestions)} items for ch={payload.chapter_id}"
                )
                for s in suggestions:
                    logger.info(
                        f"  -> [{s.get('category')}] {s.get('title')}: "
                        f"{s.get('suggestion')}"
                    )
        finally:
            await db.close()

    except Exception as e:
        logger.error(f"[creative-track] background processing failed: {e}")


@router.post("/creative-track")
async def creative_track(payload: CreativePayload, background_tasks: BackgroundTasks):
    """创作轨：接收增量缓冲，异步处理关键词提取 + 伏笔探测"""
    background_tasks.add_task(_process_creative_track, payload)
    return {"code": 0, "message": "accepted"}


@router.get("/external")
async def external_discovery(
    q: str = Query("", description="查询关键词"),
    sources: Optional[str] = Query(None, description="逗号分隔：openlibrary,v2ex_hot"),
    count: int = Query(5, ge=1, le=10),
):
    """ADOPT-012 外部发现（仅合规公开 API，保留来源，超时/限流/空结果可控，离线可用）"""
    from app.services.external_discovery_service import external_discover
    src_list = [s.strip() for s in sources.split(",")] if sources else None
    data = await external_discover(q, src_list, count)
    return {"code": 0, "message": "success", "data": data}

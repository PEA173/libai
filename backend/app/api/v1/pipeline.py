"""
API 路由 - 梗库系统并行处理流水线
"""
from fastapi import APIRouter, UploadFile, File, HTTPException, BackgroundTasks, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import List, Optional, Dict
import os
import uuid
import aiofiles
from datetime import datetime
import asyncio
from loguru import logger

from app.core.pipeline_config import settings
# 极速冷启动优化：recognizer / chunker 延迟到具体端点被调用时加载，
# 彻底移除未使用的 detect_tropes 模块导入（节省 Celery/NLP 重型依赖约 1.2s）
def _get_recognizer():
    from app.services.recognizer import default_recognizer
    return default_recognizer

def _get_chunker():
    from app.services.chunker import default_chunker
    return default_chunker

router = APIRouter(tags=["梗库系统"])

# 存储任务状态（生产环境应使用 Redis）
task_states = {}

# 模块级缓存：Redis 是否可用（10 秒短 TTL 探测，防止后台异步拉起 Redis 前被永久锁死为 False）
_REDIS_AVAILABLE = None
_REDIS_CHECKED_AT = 0.0
def is_redis_available() -> bool:
    global _REDIS_AVAILABLE, _REDIS_CHECKED_AT
    import time as _t
    now = _t.monotonic()
    if _REDIS_AVAILABLE is not None and (now - _REDIS_CHECKED_AT) < 10.0:
        return _REDIS_AVAILABLE
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.3)
        s.connect(('127.0.0.1', 6379))
        s.close()
        _REDIS_AVAILABLE = True
    except Exception:
        _REDIS_AVAILABLE = False
    _REDIS_CHECKED_AT = now
    return _REDIS_AVAILABLE


# ========== 请求/响应模型 ==========

class TropeDetectionRequest(BaseModel):
    """梗检测请求"""
    text: str = Field(..., description="待检测文本")
    context: Optional[str] = Field(None, description="上下文")
    use_semantic: bool = Field(False, description="是否使用语义轨")


class TropeDetectionResponse(BaseModel):
    """梗检测响应"""
    total_detected: int
    tropes: List[Dict]
    category_stats: Dict
    function_stats: Dict


class NovelUploadRequest(BaseModel):
    """小说上传请求"""
    title: str
    author: Optional[str] = None


class AnalysisProgressResponse(BaseModel):
    """分析进度响应"""
    task_id: str
    status: str
    progress: float
    current_step: str
    processed_chapters: int
    total_chapters: int
    detected_tropes: int
    error_message: Optional[str] = None


class AnalysisResultResponse(BaseModel):
    """分析结果响应"""
    novel_id: str
    analysis_id: str
    status: str
    word_count: int
    chapter_count: int
    detected_tropes: int
    tropes_by_category: Dict
    tropes_by_function: Dict
    processing_time: float


class CreativeSuggestRequest(BaseModel):
    """创作建议请求"""
    current_text: str = Field(..., description="当前已写的文本")
    chapter: int = Field(..., description="当前章节")
    tension_level: str = Field("medium", description="张力等级: low/medium/high")
    target_trope_types: Optional[List[str]] = Field(None, description="目标梗类型")


class CreativeSuggestResponse(BaseModel):
    """创作建议响应"""
    tension_level: str
    suggested_tropes: List[Dict]
    foreshadowing_hints: List[Dict]
    subversion_options: List[Dict]


# ========== API 端点 ==========

@router.get("/health")
async def health_check():
    """健康检查"""
    return {
        "status": "healthy",
        "service": "梗库系统并行处理流水线",
        "version": settings.APP_VERSION,
        "timestamp": datetime.utcnow().isoformat()
    }


@router.post("/upload/novel", response_model=Dict)
async def upload_novel(
    file: UploadFile = File(...),
    background_tasks: BackgroundTasks = None
):
    """
    上传单本小说并开始分析

    Args:
        file: 小说文件 (.txt, .md, .docx)

    Returns:
        Dict: {novel_id, task_id, status}
    """
    # 验证文件类型
    file_ext = os.path.splitext(file.filename)[1].lower()
    if file_ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {file_ext}，仅支持 {settings.ALLOWED_EXTENSIONS}"
        )

    # 验证文件大小
    file.file.seek(0, 2)
    file_size = file.file.tell()
    file.file.seek(0)

    if file_size > settings.MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"文件过大，最大支持 {settings.MAX_FILE_SIZE // (1024*1024)}MB"
        )

    # 生成ID
    novel_id = str(uuid.uuid4())
    analysis_id = str(uuid.uuid4())
    task_id = str(uuid.uuid4())

    # 保存文件 — 安全处理文件名
    upload_dir = os.path.join(settings.UPLOAD_DIR, novel_id)
    os.makedirs(upload_dir, exist_ok=True)

    # 清洗文件名：拒绝路径穿越，使用服务端生成的安全文件名
    import re as _re
    original_filename = file.filename or "uploaded_file"
    # 1. 仅保留 basename（去除任何路径前缀）
    safe_basename = os.path.basename(original_filename)
    # 2. 拒绝含非法字符的文件名
    if _re.search(r'[<>:"/\\|?*]', safe_basename) or safe_basename in ('.', '..'):
        raise HTTPException(status_code=400, detail=f"文件名包含非法字符: {original_filename}")
    # 3. 使用 UUID 前缀 + 安全 basename 作为存储名，避免冲突
    safe_filename = f"{uuid.uuid4().hex[:12]}_{safe_basename}"
    file_path = os.path.join(upload_dir, safe_filename)

    logger.info(f"[上传] 原始文件名={original_filename}, 存储路径={file_path}")

    async with aiofiles.open(file_path, "wb") as f:
        # 流式分块写入，避免一次性将整个文件加载到内存
        chunk_size = 1024 * 1024  # 1MB per chunk
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            await f.write(chunk)

    # 初始化任务状态
    task_states[task_id] = {
        "novel_id": novel_id,
        "analysis_id": analysis_id,
        "status": "pending",
        "progress": 0,
        "file_path": file_path,
        "created_at": datetime.utcnow().isoformat()
    }

    # 触发异步分析任务（默认极速模式）
    if is_redis_available():
        try:
            # 懒加载：避免模块级 import 拖慢启动（sklearn 链重依赖）
            from app.tasks.analyze_novel import analyze_novel
            analyze_novel.apply_async(
                args=[file_path, novel_id, analysis_id],
                task_id=task_id,
                kwargs={"options": {"fast_mode": True}}
            )
        except Exception:
            import logging
            logging.getLogger(__name__).warning("Celery apply_async失败，文件已保存")
            task_states[task_id]["status"] = "completed"
            task_states[task_id]["progress"] = 100
    else:
        import logging
        logging.getLogger(__name__).info("Redis不可用，文件已保存，跳过异步分析")
        task_states[task_id]["status"] = "completed"
        task_states[task_id]["progress"] = 100

    return {
        "novel_id": novel_id,
        "analysis_id": analysis_id,
        "task_id": task_id,
        "status": "pending",
        "file_path": file_path
    }


@router.post("/upload/batch", response_model=Dict)
async def upload_batch(
    files: List[UploadFile] = File(...),
    background_tasks: BackgroundTasks = None
):
    """
    批量上传多本小说

    Returns:
        Dict: {task_ids, status}
    """
    task_ids = []

    for file in files:
        try:
            result = await upload_novel(file, background_tasks)
            task_ids.append({
                "filename": file.filename,
                "task_id": result["task_id"],
                "novel_id": result["novel_id"]
            })
        except Exception as e:
            task_ids.append({
                "filename": file.filename,
                "error": str(e)
            })

    return {
        "total_files": len(files),
        "submitted": len([t for t in task_ids if "task_id" in t]),
        "failed": len([t for t in task_ids if "error" in t]),
        "tasks": task_ids
    }


@router.get("/tasks/{task_id}", response_model=AnalysisProgressResponse)
async def get_task_status(task_id: str):
    """
    获取任务状态

    Args:
        task_id: 任务ID

    Returns:
        AnalysisProgressResponse: 任务进度
    """
    # 从 Celery 获取状态
    from app.core.celery_app import celery_app

    try:
        # AsyncResult 不支持 await，需要同步获取
        result = celery_app.AsyncResult(task_id)

        if result.state == "PENDING":
            status = "pending"
            progress = 0
        elif result.state == "PROCESSING":
            status = "processing"
            meta = result.info or {}
            progress = meta.get("progress", 0)
        elif result.state == "SUCCESS":
            status = "completed"
            progress = 100
        elif result.state == "FAILURE":
            status = "failed"
            progress = 0
        else:
            status = result.state.lower()
            progress = 0

        meta = result.info or {}

        return AnalysisProgressResponse(
            task_id=task_id,
            status=status,
            progress=progress,
            current_step=meta.get("current_step", ""),
            processed_chapters=meta.get("processed_chapters", 0),
            total_chapters=meta.get("total_chapters", 0),
            detected_tropes=meta.get("detected_tropes", 0),
            error_message=meta.get("error") if status == "failed" else None
        )

    except Exception as e:
        raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")


@router.get("/tasks/{task_id}/result")
async def get_task_result(task_id: str):
    """
    获取任务结果（含 Redis 未启动/连接失败时的安全降级防护，避免抛 HTTP 500）
    """
    if task_id in task_states and task_states[task_id].get("result"):
        return task_states[task_id]["result"]
    if not is_redis_available():
        raise HTTPException(status_code=404, detail="后台队列服务未就绪或任务结果不存在")

    from app.core.celery_app import celery_app
    try:
        result = celery_app.AsyncResult(task_id)
        state = result.state
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"任务队列暂时不可用: {e}")

    if state == "SUCCESS":
        return result.result
    elif state == "FAILURE":
        raise HTTPException(status_code=500, detail=str(result.info))
    else:
        raise HTTPException(status_code=404, detail="任务尚未完成或不存在")


@router.post("/analyze/tropes", response_model=TropeDetectionResponse)
async def detect_tropes(request: TropeDetectionRequest):
    """
    对文本进行梗检测（同步接口，适合小文本）

    Args:
        request: 包含待检测文本的请求

    Returns:
        TropeDetectionResponse: 检测结果
    """
    # 启用语义轨会调用 LLM，较慢
    if request.use_semantic:
        tropes = await _get_recognizer().detect_async(request.text, request.context)
    else:
        tropes = _get_recognizer().detect(request.text, request.context)

    # 转换结果
    trope_list = []
    for trope in tropes:
        trope_list.append({
            "name": trope.name,
            "category": trope.category,
            "carrier": trope.carrier,
            "source": trope.source,
            "function": trope.function,
            "confidence": trope.confidence,
            "evidence": trope.evidence,
            "position": {"start": trope.position_start, "end": trope.position_end},
            "context": trope.context,
            "detection_track": trope.detection_track
        })

    # 统计
    category_stats = {}
    function_stats = {"light": 0, "mood": 0, "framework": 0}

    for trope in tropes:
        category_stats[trope.category] = category_stats.get(trope.category, 0) + 1
        if trope.function in function_stats:
            function_stats[trope.function] += 1

    return TropeDetectionResponse(
        total_detected=len(tropes),
        tropes=trope_list,
        category_stats=category_stats,
        function_stats=function_stats
    )


@router.post("/chunk/text", response_model=Dict)
async def chunk_text(text: str, chapter: int = 1):
    """
    文本切块

    Args:
        text: 待切分文本
        chapter: 章节编号

    Returns:
        Dict: 切块结果
    """
    chunks = _get_chunker().chunk_text(text, chapter)

    return {
        "total_chunks": len(chunks),
        "chunks": [
            {
                "id": chunk.id,
                "content": chunk.content,
                "start_pos": chunk.start_pos,
                "end_pos": chunk.end_pos,
                "chapter": chunk.chapter,
                "chunk_type": chunk.chunk_type,
                "metadata": chunk.metadata
            }
            for chunk in chunks
        ]
    }


@router.post("/creative/suggest", response_model=CreativeSuggestResponse)
async def creative_suggest(request: CreativeSuggestRequest):
    """
    创作辅助建议

    基于当前上下文推荐梗和技法

    Args:
        request: 创作建议请求

    Returns:
        CreativeSuggestResponse: 建议结果
    """
    # 1. 评估当前张力等级
    tension_level = evaluate_tension(request.current_text)

    # 2. 检索推荐梗
    suggested_tropes = []
    if tension_level == "low":
        # 轻松场景：推荐轻量彩蛋和排版梗
        filter_function = ["light"]
    elif tension_level == "high":
        # 紧张场景：推荐框架伏笔和基调梗
        filter_function = ["framework", "mood"]
    else:
        filter_function = ["light", "mood", "framework"]

    # 规则轨快速扫描
    detected = _get_recognizer().detect(request.current_text)
    for trope in detected:
        if trope.function in filter_function:
            suggested_tropes.append({
                "name": trope.name,
                "category": trope.category,
                "function": trope.function,
                "confidence": trope.confidence,
                "application_hint": get_application_hint(trope)
            })

    # 3. 伏笔建议（简化版）
    foreshadowing_hints = []
    if request.chapter % 10 == 0:
        foreshadowing_hints.append({
            "type": "foreshadow_reminder",
            "message": f"第{request.chapter}章是埋设伏笔的好时机",
            "suggestion": "考虑在日常场景中引入一个不起眼的道具或人物态度变化"
        })

    # 4. 反套路建议
    subversion_options = [
        {
            "type": "subversion",
            "name": "经典重现",
            "description": "严格执行经典梗的公式",
            "trigger": "当需要强化爽感时"
        },
        {
            "type": "subversion",
            "name": "反套路颠覆",
            "description": "在关键时刻打破读者预期",
            "trigger": "当需要制造惊喜时"
        },
        {
            "type": "subversion",
            "name": "梗融合",
            "description": "将两个梗的特性混合",
            "trigger": "当需要创新时"
        }
    ]

    return CreativeSuggestResponse(
        tension_level=tension_level,
        suggested_tropes=suggested_tropes[:10],
        foreshadowing_hints=foreshadowing_hints,
        subversion_options=subversion_options
    )


# ========== 辅助函数 ==========

def evaluate_tension(text: str) -> str:
    """
    评估文本张力等级

    Returns:
        str: low/medium/high
    """
    tension_markers = {
        "high": ["战斗", "危机", "死亡", "决战", "冲突", "阴谋", "背叛", "追杀"],
        "medium": ["对话", "交流", "商议", "计划", "对话"],
        "low": ["日常", "轻松", "休息", "散步", "吃饭", "聊天"]
    }

    scores = {"high": 0, "medium": 0, "low": 0}

    for level, markers in tension_markers.items():
        for marker in markers:
            if marker in text:
                scores[level] += 1

    max_level = max(scores, key=scores.get)
    return max_level if scores[max_level] > 0 else "medium"


def get_application_hint(trope) -> str:
    """获取梗的应用提示"""
    hints = {
        "format": "适合在对话或旁白中添加括号注释，增加趣味性",
        "dialogue": "适合作为角色台词，营造氛围",
        "plot": "可作为剧情转折点，需要前后铺垫",
        "character": "适合用于刻画人物形象",
        "worldview": "适合用于展开世界观设定",
        "relationship": "适合用于发展角色关系",
    }
    return hints.get(trope.carrier, "根据上下文灵活使用")


# ========== WebSocket 端点 ==========

@router.websocket("/ws/tasks/{task_id}")
async def task_progress_websocket(websocket: WebSocket, task_id: str):
    """
    WebSocket 实时推送任务进度
    """
    await websocket.accept()

    from app.core.celery_app import celery_app

    try:
        while True:
            result = celery_app.AsyncResult(task_id)

            if result.state == "PENDING":
                await websocket.send_json({
                    "status": "pending",
                    "progress": 0
                })
            elif result.state == "PROCESSING":
                meta = result.info or {}
                await websocket.send_json({
                    "status": "processing",
                    "progress": meta.get("progress", 0),
                    "current_step": meta.get("current_step", ""),
                    "processed_chapters": meta.get("processed_chapters", 0),
                    "total_chapters": meta.get("total_chapters", 0),
                    "detected_tropes": meta.get("detected_tropes", 0)
                })
            elif result.state == "SUCCESS":
                await websocket.send_json({
                    "status": "completed",
                    "progress": 100,
                    "result": result.result
                })
                break
            elif result.state == "FAILURE":
                await websocket.send_json({
                    "status": "failed",
                    "error": str(result.info)
                })
                break

            await asyncio.sleep(2)  # 每2秒更新一次

    except Exception as e:
        await websocket.close(code=1011, reason=str(e))

"""
梨最好食小说创作软件 - 搜索 API 路由
提供 FTS5 全文搜索、混合搜索（FTS5 + 语义搜索）、跨书检索接口
"""

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.fts5_search import (
    FTS5SearchEngine,
    hybrid_search,
    fts_engine,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["搜索"])


# ---------- 请求/响应模型 ----------

class ReindexRequest(BaseModel):
    novel_id: Optional[str] = None


class ReindexResponse(BaseModel):
    success: bool
    indexed_count: int
    message: str


class CrossBookSearchRequest(BaseModel):
    query: str
    novel_ids: list[str]
    limit: int = Field(default=30, ge=1, le=100)
    scope_all: bool = Field(default=True, description="是否全书架范围（未手动选书时为 true）")


# ---------- 路由 ----------

@router.get("/fts")
async def fts_search(
    query: str = Query(..., min_length=1, description="搜索关键词"),
    novel_id: Optional[str] = Query(None, description="限制搜索范围到指定小说"),
    limit: int = Query(20, ge=1, le=100, description="返回结果数上限"),
    offset: int = Query(0, ge=0, description="分页偏移"),
):
    """
    FTS5 全文搜索章节内容。

    使用 SQLite FTS5 + trigram tokenizer，支持中日韩模糊搜索。
    返回匹配的章节列表 + 匹配片段（高亮标记 <mark>...</mark>）。

    参数:
        query: 搜索关键词
        novel_id: 可选，限制搜索范围到指定小说ID
        limit: 最大返回结果数（默认20，最大100）
        offset: 分页偏移（默认0）

    返回:
        {
            "code": 0,
            "message": "success",
            "data": {
                "query": "搜索词",
                "total": 总匹配数,
                "results": [
                    {
                        "id": "章节ID",
                        "novel_id": "小说ID",
                        "title": "章节标题",
                        "chapter_number": 1,
                        "word_count": 3000,
                        "status": "draft",
                        "created_at": "2024-01-01T00:00:00",
                        "updated_at": "2024-01-01T00:00:00",
                        "snippet": "匹配片段<mark>高亮</mark>...",
                        "score": 0.5
                    }
                ]
            }
        }
    """
    try:
        result = await fts_engine.search(
            query=query,
            novel_id=novel_id,
            limit=limit,
            offset=offset,
        )
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except Exception as e:
        logger.error(f"[搜索API] FTS5 搜索失败: {e}")
        raise HTTPException(status_code=500, detail=f"搜索失败: {e}")


@router.get("/hybrid")
async def hybrid_search_endpoint(
    query: str = Query(..., min_length=1, description="搜索关键词"),
    novel_id: Optional[str] = Query(None, description="限制搜索范围到指定小说"),
    limit: int = Query(20, ge=1, le=100, description="返回结果数上限"),
    semantic_weight: float = Query(0.3, ge=0.0, le=1.0, description="语义搜索权重"),
    fts_weight: float = Query(0.7, ge=0.0, le=1.0, description="FTS5 搜索权重"),
):
    """
    混合搜索：FTS5 全文搜索 + 语义搜索补充。

    搜索策略：
    1. 先执行 FTS5 全文搜索，获取精确匹配结果
    2. 如果 FTS5 结果不足 limit 条，用语义搜索补充
    3. 合并去重后按 hybrid_score 排序返回

    参数:
        query: 搜索关键词
        novel_id: 可选，限制搜索范围到指定小说ID
        limit: 最大返回结果数（默认20，最大100）
        semantic_weight: 语义搜索结果权重（默认0.3）
        fts_weight: FTS5 搜索结果权重（默认0.7）

    返回:
        {
            "code": 0,
            "message": "success",
            "data": {
                "query": "搜索词",
                "total": 总匹配数,
                "fts_count": FTS5结果数,
                "semantic_count": 语义结果数,
                "results": [
                    {
                        "id": "章节ID",
                        "novel_id": "小说ID",
                        "title": "章节标题",
                        "chapter_number": 1,
                        "word_count": 3000,
                        "status": "draft",
                        "created_at": "2024-01-01T00:00:00",
                        "updated_at": "2024-01-01T00:00:00",
                        "snippet": "匹配片段...",
                        "score": 0.5,
                        "source": "fts5",
                        "hybrid_score": 0.65
                    }
                ]
            }
        }
    """
    try:
        result = await hybrid_search(
            query=query,
            novel_id=novel_id,
            limit=limit,
            semantic_weight=semantic_weight,
            fts_weight=fts_weight,
        )
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except Exception as e:
        logger.error(f"[搜索API] 混合搜索失败: {e}")
        raise HTTPException(status_code=500, detail=f"混合搜索失败: {e}")


@router.post("/reindex")
async def reindex_chapters(request: Optional[ReindexRequest] = None):
    """
    重建 FTS5 全文索引。

    参数:
        novel_id: 可选，仅重建指定小说的索引；不传则重建全部

    返回:
        {
            "code": 0,
            "message": "success",
            "data": {
                "success": true,
                "indexed_count": 150,
                "message": "FTS5 索引重建完成，共索引 150 条章节记录"
            }
        }
    """
    try:
        novel_id = request.novel_id if request else None
        result = await fts_engine.rebuild_index(novel_id=novel_id)
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except Exception as e:
        logger.error(f"[搜索API] 重建索引失败: {e}")
        raise HTTPException(status_code=500, detail=f"重建索引失败: {e}")


@router.post("/cross-book")
async def cross_book_search(request: CrossBookSearchRequest):
    """跨书 AI 智能检索（书架主页专用）：Query → Recall → Rerank → Evidence。

    只返回可定位的检索证据（作品/章节/段落/原文），不编造答案。
    四路召回：FTS 全文 / Chroma 语义 / 实体 / 关系事件，统一合并去重排序。

    参数:
        query: 自然语言问题或关键词
        novel_ids: 要搜索的作品 ID 列表
        limit: 最大返回结果数（默认30，上限100；服务内按 Top20 截断）
    """
    if not request.query or not request.query.strip():
        return {"code": 1, "message": "搜索关键词不能为空", "data": None}
    if not request.novel_ids:
        return {"code": 1, "message": "请至少选择一个作品", "data": None}

    try:
        from app.services.crossbook_search import cross_book_search as run_search
        data = await run_search(
            query=request.query,
            novel_ids=[str(n) for n in request.novel_ids],
            limit=request.limit,
            scope_all=request.scope_all,
        )
        return {"code": 0, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[跨书检索] 搜索失败: {e}")
        raise HTTPException(status_code=500, detail=f"跨书检索失败: {e}")

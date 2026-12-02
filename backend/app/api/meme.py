"""
热梗采集 API 路由
提供热梗预加载、智能推荐、采纳/忽略回写、热榜获取等功能
"""

import json
import logging
import time
import asyncio
from functools import partial
from typing import List, Optional, Dict, Any
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel, Field

from app.core.database import get_db, get_standalone_db
from app.services.meme_collector import HotMemePipeline
from app.services.meme_recommend import meme_recommend_service
from app.services.meme_adapter import meme_adapter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/meme", tags=["热梗采集"])

# 采集冷却时间（秒），防止重复请求
_collect_cooldown_seconds = 10
_last_collect_time: float = 0.0


# ============ Pydantic 模型 ============

class MemeItem(BaseModel):
    """热梗条目响应模型"""
    id: str
    title: str
    heat: int
    source: str
    rank: int
    genre_tags: List[str]
    suitability_score: float
    usage_suggestion: str
    raw_sources: List[str]
    collected_at: str
    status: str


class PreloadResponse(BaseModel):
    """预加载响应"""
    success: bool
    data: List[MemeItem]
    total: int
    genre: Optional[str] = None


class SuggestRequest(BaseModel):
    """智能推荐请求"""
    genre: Optional[str] = Field(None, description="目标网文品类，如 都市脑洞、玄幻言情")
    novel_id: Optional[str] = Field(None, description="当前小说ID，用于个性化推荐")
    chapter_context: Optional[str] = Field(None, description="当前章节上下文，用于语义匹配")
    limit: int = Field(10, ge=1, le=50, description="推荐数量")


class SuggestResponse(BaseModel):
    """智能推荐响应"""
    success: bool
    data: List[MemeItem]
    total: int
    genre: Optional[str] = None


class AcceptRequest(BaseModel):
    """采纳回写请求"""
    meme_id: str
    novel_id: Optional[str] = None
    chapter_id: Optional[str] = None
    context: Optional[str] = None


class AcceptResponse(BaseModel):
    """采纳回写响应"""
    success: bool
    message: str
    meme_id: str


class DismissRequest(BaseModel):
    """忽略回写请求"""
    meme_id: str
    reason: Optional[str] = None


class DismissResponse(BaseModel):
    """忽略回写响应"""
    success: bool
    message: str
    meme_id: str


class HotListResponse(BaseModel):
    """热榜响应"""
    success: bool
    data: List[MemeItem]
    total: int
    source: Optional[str] = None
    updated_at: Optional[str] = None


# ============ 数据库操作辅助函数 ============

async def _save_memes_to_db(db, memes: List[Any]) -> int:
    """将热梗批量写入数据库，存在则更新"""
    count = 0
    for meme in memes:
        try:
            genre_tags = json.dumps(meme.genre_tags) if hasattr(meme, "genre_tags") else "[]"
            raw_sources = json.dumps(meme.raw_sources) if hasattr(meme, "raw_sources") else "[]"
            await db.execute(
                """
                INSERT INTO memes (id, title, heat, source, rank, genre_tags, suitability_score, usage_suggestion, raw_sources, collected_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    heat=excluded.heat,
                    rank=excluded.rank,
                    genre_tags=excluded.genre_tags,
                    suitability_score=excluded.suitability_score,
                    usage_suggestion=excluded.usage_suggestion,
                    raw_sources=excluded.raw_sources,
                    collected_at=excluded.collected_at
                """,
                (
                    meme.id,
                    meme.title,
                    meme.heat,
                    meme.source,
                    meme.rank,
                    genre_tags,
                    meme.suitability_score,
                    meme.usage_suggestion,
                    raw_sources,
                    meme.collected_at,
                    getattr(meme, "status", "pending"),
                ),
            )
            count += 1
        except Exception as e:
            logger.warning(f"[_save_memes_to_db] 写入单条失败: {e}")
    await db.commit()
    return count


async def _load_memes_from_db(
    db,
    genre: Optional[str] = None,
    status: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 30,
    min_score: float = 0.0,
) -> List[Dict[str, Any]]:
    """从数据库读取热梗列表"""
    conditions = ["1=1"]
    params: List[Any] = []

    if status:
        conditions.append("status = ?")
        params.append(status)
    if source:
        conditions.append("source = ?")
        params.append(source)
    if min_score > 0:
        conditions.append("suitability_score >= ?")
        params.append(min_score)

    where_clause = " AND ".join(conditions)
    sql = f"""
        SELECT * FROM memes
        WHERE {where_clause}
        ORDER BY collected_at DESC, heat DESC
        LIMIT ?
    """
    params.append(limit)

    cursor = await db.execute(sql, params)
    rows = await cursor.fetchall()

    results = []
    for row in rows:
        row_dict = dict(row)
        # 解析 JSON 字段
        for key in ("genre_tags", "raw_sources"):
            raw = row_dict.get(key, "[]")
            if isinstance(raw, str):
                try:
                    row_dict[key] = json.loads(raw)
                except json.JSONDecodeError:
                    row_dict[key] = []
            else:
                row_dict[key] = list(raw) if raw else []
        results.append(row_dict)

    # 如果指定了 genre，在 Python 层进行二次过滤
    if genre:
        genre_lower = genre.lower()
        filtered = []
        for item in results:
            tags = item.get("genre_tags", [])
            if any(genre_lower in t.lower() for t in tags):
                filtered.append(item)
        results = filtered

    return results


async def _log_meme_action(
    db,
    meme_id: str,
    action: str,
    novel_id: Optional[str] = None,
    chapter_id: Optional[str] = None,
    context: Optional[str] = None,
) -> None:
    """记录热梗使用行为"""
    await db.execute(
        """
        INSERT INTO meme_usage_log (meme_id, action, novel_id, chapter_id, context)
        VALUES (?, ?, ?, ?, ?)
        """,
        (meme_id, action, novel_id or "", chapter_id or "", context or ""),
    )
    await db.commit()


async def _update_meme_status(db, meme_id: str, status: str) -> bool:
    """更新热梗状态"""
    cursor = await db.execute(
        "UPDATE memes SET status = ? WHERE id = ?",
        (status, meme_id),
    )
    await db.commit()
    return cursor.rowcount > 0


async def _get_meme_by_id(db, meme_id: str) -> Optional[Dict[str, Any]]:
    """根据 ID 获取单条热梗"""
    cursor = await db.execute("SELECT * FROM memes WHERE id = ?", (meme_id,))
    row = await cursor.fetchone()
    if not row:
        return None
    row_dict = dict(row)
    for key in ("genre_tags", "raw_sources"):
        raw = row_dict.get(key, "[]")
        if isinstance(raw, str):
            try:
                row_dict[key] = json.loads(raw)
            except json.JSONDecodeError:
                row_dict[key] = []
        else:
            row_dict[key] = list(raw) if raw else []
    return row_dict


# ============ API 端点 ============

@router.get("/preload", response_model=PreloadResponse)
async def preload_memes(
    genre: Optional[str] = Query(None, description="目标网文品类筛选"),
    limit: int = Query(30, ge=1, le=100, description="返回数量"),
    db=Depends(partial(get_db, "crawler")),
):
    """
    预加载热门梗

    优先从数据库读取已采集的热梗，如果数据库为空或数据过旧（>2小时），
    则触发后台采集流水线补充数据。
    """
    try:
        # 先尝试从数据库读取
        memes = await _load_memes_from_db(db, genre=genre, limit=limit, min_score=0.3)

        # 检查数据新鲜度
        need_refresh = False
        if not memes:
            need_refresh = True
        else:
            # 检查最新一条的采集时间
            latest_str = memes[0].get("collected_at", "")
            if latest_str:
                try:
                    latest = datetime.fromisoformat(latest_str.replace("Z", "+00:00"))
                    if datetime.now() - latest > timedelta(hours=2):
                        need_refresh = True
                except Exception:
                    need_refresh = True
            else:
                need_refresh = True

        # 如果需要刷新，触发采集（不阻塞响应）
        if need_refresh:
            logger.info("[preload_memes] 数据需要刷新，触发后台采集")
            # 使用独立连接进行后台写入，避免 get_db 生成器关闭后连接失效
            import asyncio
            asyncio.create_task(_background_collect_and_save(limit))

        return PreloadResponse(
            success=True,
            data=[MemeItem(**m) for m in memes],
            total=len(memes),
            genre=genre,
        )

    except Exception as e:
        logger.error(f"[preload_memes] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"预加载失败: {str(e)}")


async def _background_collect_and_save(limit: int = 50):
    """后台采集并保存热梗"""
    try:
        pipeline = HotMemePipeline()
        memes = await pipeline.run(limit_per_source=limit, min_suitability=0.3)
        if memes:
            db = await get_standalone_db("crawler")
            try:
                saved = await _save_memes_to_db(db, memes)
                logger.info(f"[_background_collect_and_save] 后台保存 {saved} 条热梗")
            finally:
                await db.close()
    except Exception as e:
        logger.error(f"[_background_collect_and_save] 后台采集失败: {e}")


@router.post("/suggest", response_model=SuggestResponse)
async def suggest_memes(
    request: SuggestRequest,
    db=Depends(partial(get_db, "crawler")),
):
    """
    智能推荐热梗

    使用 MemeRecommendService 进行动态评分排序：
    - 适配分（suitability_score）
    - 采纳率（从 meme_usage_log 统计）
    - 题材匹配度
    - 时效性

    如果数据库中没有足够数据，会触发采集补充。
    """
    try:
        # 使用推荐服务获取动态评分的推荐列表
        scored_memes = await meme_recommend_service.get_recommendations(
            genre=request.genre,
            chapter_context=request.chapter_context,
            limit=request.limit,
        )

        # 如果推荐不足，触发实时采集
        if len(scored_memes) < request.limit:
            logger.info("[suggest_memes] 候选不足，触发实时采集")
            pipeline = HotMemePipeline()
            fresh_memes = await pipeline.run(
                limit_per_source=30,
                min_suitability=0.4,
            )
            if fresh_memes:
                saved_count = await _save_memes_to_db(db, fresh_memes)
                logger.info(f"[suggest_memes] 实时采集保存 {saved_count} 条")
                # 重新获取推荐
                scored_memes = await meme_recommend_service.get_recommendations(
                    genre=request.genre,
                    chapter_context=request.chapter_context,
                    limit=request.limit,
                )

        # 转换为响应格式
        results = []
        for m in scored_memes:
            results.append(MemeItem(
                id=m.id,
                title=m.title,
                heat=m.heat,
                source=m.source,
                rank=m.rank,
                genre_tags=m.genre_tags,
                suitability_score=m.suitability_score,
                usage_suggestion=m.usage_suggestion,
                raw_sources=m.raw_sources,
                collected_at=m.collected_at,
                status=m.status,
            ))

        return SuggestResponse(
            success=True,
            data=results,
            total=len(results),
            genre=request.genre,
        )

    except Exception as e:
        logger.error(f"[suggest_memes] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"推荐失败: {str(e)}")


@router.post("/accept", response_model=AcceptResponse)
async def accept_meme(
    request: AcceptRequest,
    db=Depends(partial(get_db, "crawler")),
):
    """
    采纳热梗回写

    将热梗状态更新为 accepted，并记录使用日志。
    """
    try:
        meme = await _get_meme_by_id(db, request.meme_id)
        if not meme:
            raise HTTPException(status_code=404, detail=f"热梗 {request.meme_id} 不存在")

        updated = await _update_meme_status(db, request.meme_id, "accepted")
        if not updated:
            logger.warning(f"[accept_meme] 状态更新未影响任何行: {request.meme_id}")

        await _log_meme_action(
            db,
            meme_id=request.meme_id,
            action="accept",
            novel_id=request.novel_id,
            chapter_id=request.chapter_id,
            context=request.context,
        )

        return AcceptResponse(
            success=True,
            message=f"已采纳热梗: {meme.get('title', request.meme_id)}",
            meme_id=request.meme_id,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[accept_meme] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"采纳失败: {str(e)}")


@router.post("/dismiss", response_model=DismissResponse)
async def dismiss_meme(
    request: DismissRequest,
    db=Depends(partial(get_db, "crawler")),
):
    """
    忽略热梗回写

    将热梗状态更新为 dismissed，并记录忽略日志。
    """
    try:
        meme = await _get_meme_by_id(db, request.meme_id)
        if not meme:
            raise HTTPException(status_code=404, detail=f"热梗 {request.meme_id} 不存在")

        updated = await _update_meme_status(db, request.meme_id, "dismissed")
        if not updated:
            logger.warning(f"[dismiss_meme] 状态更新未影响任何行: {request.meme_id}")

        await _log_meme_action(
            db,
            meme_id=request.meme_id,
            action="dismiss",
            context=request.reason,
        )

        return DismissResponse(
            success=True,
            message=f"已忽略热梗: {meme.get('title', request.meme_id)}",
            meme_id=request.meme_id,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[dismiss_meme] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"忽略失败: {str(e)}")


@router.get("/hot", response_model=HotListResponse)
async def get_hot_memes(
    source: Optional[str] = Query(None, description="来源筛选: weibo/baidu/zhihu"),
    limit: int = Query(30, ge=1, le=100),
    db=Depends(partial(get_db, "crawler")),
):
    """
    获取热榜

    返回当前最热的热梗列表，可按来源筛选。
    如果数据库数据不足，会触发实时采集。
    """
    try:
        memes = await _load_memes_from_db(
            db,
            source=source,
            limit=limit,
            min_score=0.0,
        )

        # 如果数据不足，触发实时采集
        if len(memes) < limit:
            logger.info("[get_hot_memes] 数据不足，触发实时采集")
            pipeline = HotMemePipeline()
            sources = [source] if source else None
            fresh_memes = await pipeline.run(
                sources=sources,
                limit_per_source=limit,
                min_suitability=0.0,
            )
            if fresh_memes:
                await _save_memes_to_db(db, fresh_memes)
                # 重新读取
                memes = await _load_memes_from_db(
                    db,
                    source=source,
                    limit=limit,
                    min_score=0.0,
                )

        return HotListResponse(
            success=True,
            data=[MemeItem(**m) for m in memes],
            total=len(memes),
            source=source,
            updated_at=datetime.now().isoformat(),
        )

    except Exception as e:
        logger.error(f"[get_hot_memes] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"获取热榜失败: {str(e)}")


@router.get("/search", response_model=PreloadResponse)
async def search_memes(
    keyword: str = Query(..., min_length=1, description="搜索关键词"),
    genre: Optional[str] = Query(None, description="题材筛选"),
    limit: int = Query(20, ge=1, le=100),
    db=Depends(partial(get_db, "crawler")),
):
    """
    搜索热梗

    根据关键词搜索热梗，支持题材筛选。
    """
    try:
        all_memes = await _load_memes_from_db(db, limit=200, min_score=0.0)
        keyword_lower = keyword.lower()
        results = []
        for meme in all_memes:
            title = meme.get("title", "").lower()
            if keyword_lower in title:
                results.append(meme)
                continue
            tags = meme.get("genre_tags", [])
            if any(keyword_lower in t.lower() for t in tags):
                results.append(meme)

        if genre:
            genre_lower = genre.lower()
            results = [m for m in results if any(genre_lower in t.lower() for t in m.get("genre_tags", []))]

        return PreloadResponse(
            success=True,
            data=[MemeItem(**m) for m in results[:limit]],
            total=len(results[:limit]),
            genre=genre,
        )
    except Exception as e:
        logger.error(f"[search_memes] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"搜索失败: {str(e)}")


class FavoriteRequest(BaseModel):
    """收藏/取消收藏请求"""
    meme_id: str
    favorite: bool


@router.post("/favorite")
async def toggle_favorite(
    request: FavoriteRequest,
    db=Depends(partial(get_db, "crawler")),
):
    """
    收藏/取消收藏热梗
    """
    try:
        meme = await _get_meme_by_id(db, request.meme_id)
        if not meme:
            raise HTTPException(status_code=404, detail=f"热梗 {request.meme_id} 不存在")

        new_status = "favorited" if request.favorite else "pending"
        await _update_meme_status(db, request.meme_id, new_status)

        action = "收藏" if request.favorite else "取消收藏"
        return {
            "success": True,
            "message": f"已{action}热梗: {meme.get('title', request.meme_id)}",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[toggle_favorite] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"操作失败: {str(e)}")


@router.get("/favorites", response_model=PreloadResponse)
async def get_favorites(
    limit: int = Query(50, ge=1, le=200),
    db=Depends(partial(get_db, "crawler")),
):
    """
    获取收藏的热梗列表
    """
    try:
        memes = await _load_memes_from_db(db, status="favorited", limit=limit)
        return PreloadResponse(
            success=True,
            data=[MemeItem(**m) for m in memes],
            total=len(memes),
        )
    except Exception as e:
        logger.error(f"[get_favorites] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"获取收藏失败: {str(e)}")


@router.get("/genres")
async def get_genres(
    db=Depends(partial(get_db, "crawler")),
):
    """
    获取题材分类列表
    """
    try:
        memes = await _load_memes_from_db(db, limit=1000, min_score=0.0)
        genres_set = set()
        for meme in memes:
            tags = meme.get("genre_tags", [])
            if isinstance(tags, str):
                try:
                    tags = json.loads(tags)
                except json.JSONDecodeError:
                    tags = []
            for tag in tags:
                if tag:
                    genres_set.add(tag)
        genres = sorted(genres_set)
        return {
            "success": True,
            "data": genres,
            "total": len(genres),
        }
    except Exception as e:
        logger.error(f"[get_genres] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"获取分类失败: {str(e)}")


class AdaptRequest(BaseModel):
    """AI 适配请求"""
    meme_text: str = Field(..., description="原始梗文本")
    context: str = Field(..., description="当前写作上下文")
    genre: Optional[str] = Field(None, description="题材")
    style: Optional[str] = Field(None, description="风格偏好")


@router.post("/adapt")
async def adapt_meme(request: AdaptRequest):
    """
    AI 适配梗文本

    根据当前写作语境，使用 AI 自动改写梗文本，使其自然融入上下文。
    """
    try:
        adapted_text = await meme_adapter.adapt(
            meme_text=request.meme_text,
            context=request.context,
            genre=request.genre,
            style=request.style,
        )
        return {
            "success": True,
            "data": {
                "original": request.meme_text,
                "adapted": adapted_text,
            },
        }
    except Exception as e:
        logger.error(f"[adapt_meme] 异常: {e}")
        raise HTTPException(status_code=500, detail=f"适配失败: {str(e)}")


@router.post("/collect")
async def collect_memes(
    source: Optional[str] = Query(None, description="来源筛选: weibo/baidu/zhihu"),
    limit: int = Query(30, ge=1, le=100),
    db=Depends(partial(get_db, "crawler")),
):
    """
    强制采集全网热点

    无论数据库是否有数据，都会触发实时采集并返回最新结果。
    如果采集失败，返回数据库中已有的数据。
    冷却时间：10秒内不重复触发。
    """
    global _last_collect_time
    collection_errors = []

    # 冷却检查
    now = time.time()
    if now - _last_collect_time < _collect_cooldown_seconds:
        logger.info("[collect_memes] 采集冷却中，跳过重复请求")
        memes = await _load_memes_from_db(db, source=source, limit=limit, min_score=0.0)
        return HotListResponse(
            success=True,
            data=[MemeItem(**m) for m in memes],
            total=len(memes),
            source=source,
            updated_at=datetime.now().isoformat(),
        )

    try:
        logger.info("[collect_memes] 触发强制采集")
        _last_collect_time = now
        # 仅采集原始数据，跳过 LLM 过滤以提高速度
        from app.services.meme_collector.collectors import (
            WeiboHotCollector, BaiduHotCollector, ZhihuHotCollector
        )
        collectors = []
        if source == "weibo" or source is None:
            collectors.append(("weibo", WeiboHotCollector()))
        if source == "baidu" or source is None:
            collectors.append(("baidu", BaiduHotCollector()))
        if source == "zhihu" or source is None:
            collectors.append(("zhihu", ZhihuHotCollector()))

        async def collect_one(name, collector):
            try:
                return await collector.collect(limit=limit)
            except Exception as e:
                logger.warning(f"[collect_memes] {name} 失败: {e}")
                return []

        tasks = [collect_one(n, c) for n, c in collectors]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        raw_items = []
        for r in results:
            if isinstance(r, list):
                raw_items.extend(r)

        if raw_items:
            # 简单去重
            seen = set()
            unique = []
            for item in raw_items:
                if item.title not in seen:
                    seen.add(item.title)
                    unique.append(item)
            
            # 直接转为 ProcessedMeme（跳过 LLM）
            from app.services.meme_collector.pipeline import ProcessedMeme
            import hashlib
            memes_to_save = []
            for item in unique:
                memes_to_save.append(ProcessedMeme(
                    id=hashlib.md5(item.title.encode()).hexdigest()[:16],
                    title=item.title,
                    heat=item.heat,
                    source=item.source,
                    rank=item.rank,
                    genre_tags=[],
                    suitability_score=0.5,
                    usage_suggestion="",
                    raw_sources=[item.source],
                ))
            await _save_memes_to_db(db, memes_to_save)
        else:
            collection_errors.append("所有数据源采集失败")
    except Exception as e:
        logger.error(f"[collect_memes] 采集异常: {e}")
        collection_errors.append(str(e))

    # 重新读取最新数据（无论采集是否成功）
    memes = await _load_memes_from_db(
        db,
        source=source,
        limit=limit,
        min_score=0.0,
    )

    return HotListResponse(
        success=True,
        data=[MemeItem(**m) for m in memes],
        total=len(memes),
        source=source,
        updated_at=datetime.now().isoformat(),
    )

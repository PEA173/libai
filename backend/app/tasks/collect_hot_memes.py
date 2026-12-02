"""
热梗采集 Celery 定时任务
每日自动从微博、百度、知乎采集热门梗，经过去重和 LLM 过滤后写入数据库
"""

import asyncio
import json
import logging
from typing import List, Any
from celery import Task

from app.core.celery_app import celery_app
from app.core.database import get_standalone_db
from app.services.meme_collector import HotMemePipeline

logger = logging.getLogger(__name__)


class HotMemeCollectTask(Task):
    """热梗采集任务基类"""

    def on_success(self, retval, task_id, args, kwargs):
        logger.info(f"[热梗采集] 任务 {task_id} 成功完成，采集 {retval.get('saved_count', 0)} 条")

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(f"[热梗采集] 任务 {task_id} 失败: {exc}")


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


async def _async_collect() -> dict:
    """异步采集主流程"""
    # 默认模型守卫：无默认模型时跳过，避免后台静默消耗 token
    from app.core.llm_helper import has_user_configured_default_model
    if not has_user_configured_default_model():
        logger.info("[热梗采集] 用户未设置默认模型，跳过本次采集")
        return {"status": "skipped", "reason": "no_default_model"}

    logger.info("[热梗采集] 启动定时采集任务...")

    # 1. 执行采集流水线
    pipeline = HotMemePipeline()
    memes = await pipeline.run(
        sources=["weibo", "baidu", "zhihu"],
        limit_per_source=50,
        min_suitability=0.3,
    )

    if not memes:
        logger.warning("[热梗采集] 本次未采集到任何热梗")
        return {"status": "completed", "saved_count": 0, "message": "未采集到数据"}

    logger.info(f"[热梗采集] 流水线输出 {len(memes)} 条热梗")

    # 2. 写入数据库
    db = await get_standalone_db()
    try:
        saved_count = await _save_memes_to_db(db, memes)
        logger.info(f"[热梗采集] 成功写入数据库 {saved_count} 条")
    except Exception as e:
        logger.error(f"[热梗采集] 数据库写入失败: {e}")
        saved_count = 0
    finally:
        await db.close()

    return {
        "status": "completed",
        "saved_count": saved_count,
        "total_collected": len(memes),
        "message": f"成功采集并保存 {saved_count} 条热梗",
    }


@celery_app.task(
    bind=True,
    base=HotMemeCollectTask,
    name="app.tasks.collect_hot_memes.run_collect_hot_memes",
    max_retries=2,
    default_retry_delay=300,
)
def run_collect_hot_memes(self) -> dict:
    """
    定时热梗采集任务

    由 Celery Beat 调度执行，建议频率：每小时一次
    执行流程：多平台采集 -> 去重合并 -> LLM 过滤分类 -> 写入数据库
    """
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        result = loop.run_until_complete(_async_collect())
        return result
    except Exception as e:
        logger.error(f"[热梗采集] 任务异常: {e}")
        raise self.retry(exc=e)
    finally:
        loop.close()

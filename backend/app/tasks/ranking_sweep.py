"""
异步任务 - v9.1 每日自动扫榜与趋势预测
由 Celery Beat 每日凌晨 2:00 自动触发

工作流：
  1. 高并发协程抓取 160+ 榜单 → daily_ranking_snapshots 表
  2. 对每个活跃品类执行 AI 趋势分析 → category_trends 表
"""
import asyncio
import logging
from celery import Task
from app.core.celery_app import celery_app

logger = logging.getLogger(__name__)


class RankingSweepTask(Task):
    """扫榜任务基类"""

    def on_success(self, retval, task_id, args, kwargs):
        logger.info(f"[v9.1] 每日扫榜任务 {task_id} 成功完成")

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(f"[v9.1] 每日扫榜任务 {task_id} 失败: {exc}")


@celery_app.task(
    bind=True,
    base=RankingSweepTask,
    name="app.tasks.ranking_sweep.run_daily_ranking_sweep",
    max_retries=1,
    default_retry_delay=300,
)
def run_daily_ranking_sweep(self) -> dict:
    """
    每日自动扫榜主任务

    由 Celery Beat 在凌晨 2:00 触发
    执行流程：抓取 → 计算波动 → AI 趋势分析 → 写入报告
    """
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        result = loop.run_until_complete(_async_sweep())
        return result
    except Exception as e:
        logger.error(f"[v9.1] 扫榜任务异常: {e}")
        raise self.retry(exc=e)
    finally:
        loop.close()


async def _async_sweep() -> dict:
    """异步扫榜主流程"""
    # 默认模型守卫：无默认模型时跳过，避免后台静默消耗 token
    from app.core.llm_helper import has_user_configured_default_model
    if not has_user_configured_default_model():
        logger.info("[扫榜] 用户未设置默认模型，跳过本次扫榜")
        return {"status": "skipped", "reason": "no_default_model"}

    import aiosqlite
    from app.core.config import settings
    from app.services.ranking_engine_v91 import RankingScraperPipeline, TrendAnalysisEngine
    from app.core.llm_helper import call_llm

    db_path = settings.data_path / "crawler.db"
    db = await aiosqlite.connect(str(db_path))
    db.row_factory = aiosqlite.Row

    try:
        # ===== 阶段 1：高并发抓取 =====
        logger.info("[v9.1] 阶段 1：启动高并发协程抓取...")
        scraper = RankingScraperPipeline(db)
        snapshots = await scraper.scrape_all_boards()

        # ===== 阶段 2：品类趋势分析 =====
        logger.info("[v9.1] 阶段 2：启动品类趋势分析...")

        async def _llm_call(messages, model="deepseek-v4-pro", provider="deepseek", enable_thinking=True):
            return await call_llm(
                messages=messages, model=model, provider=provider,
                enable_thinking=enable_thinking
            )

        analyzer = TrendAnalysisEngine(db, llm_call_fn=_llm_call)

        # 活跃品类列表（可配置化）
        active_categories = [
            ("male", "都市脑洞"),
            ("male", "东方仙侠"),
            ("male", "玄幻脑洞"),
            ("male", "科幻末世"),
            ("female", "现言脑洞"),
            ("female", "古言脑洞"),
        ]

        reports_generated = 0
        for channel, category in active_categories:
            try:
                trend = await analyzer.generate_trend_report(channel, category)
                if trend:
                    reports_generated += 1
            except Exception as e:
                logger.warning(f"[v9.1] {channel}/{category} 趋势分析失败: {e}")

        result = {
            "status": "completed",
            "snapshots_count": len(snapshots),
            "reports_generated": reports_generated,
            "categories_analyzed": len(active_categories),
        }

        logger.info(f"[v9.1] 每日扫榜完成: {len(snapshots)} 条快照, {reports_generated} 份报告")
        return result

    finally:
        await db.close()

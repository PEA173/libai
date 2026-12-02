"""
异步任务 - 梗检测
"""
from celery import Task
from app.core.celery_app import celery_app
from app.services.recognizer import default_recognizer
import logging

logger = logging.getLogger(__name__)


class TropeDetectionTask(Task):
    """梗检测任务"""

    def on_success(self, retval, task_id, args, kwargs):
        logger.info(f"梗检测任务 {task_id} 成功完成")

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(f"梗检测任务 {task_id} 失败: {exc}")


@celery_app.task(
    bind=True,
    base=TropeDetectionTask,
    name="app.tasks.detect_tropes.detect_in_chunks",
    max_retries=2,
    default_retry_delay=30
)
def detect_in_chunks(self, chunks: list) -> dict:
    """
    对多个文本块进行梗检测

    Args:
        chunks: 文本块列表，每项包含 {id, content, chapter, metadata}

    Returns:
        dict: 检测结果
    """
    results = []

    for chunk in chunks:
        chunk_id = chunk.get("id")
        content = chunk.get("content")
        chapter = chunk.get("chapter", 0)

        try:
            # 规则轨识别
            tropes = default_recognizer.detect(content)

            for trope in tropes:
                results.append({
                    "chunk_id": chunk_id,
                    "chapter": chapter,
                    "trope_name": trope.name,
                    "category": trope.category,
                    "carrier": trope.carrier,
                    "source": trope.source,
                    "function": trope.function,
                    "confidence": trope.confidence,
                    "evidence": trope.evidence,
                    "position_start": trope.position_start,
                    "position_end": trope.position_end,
                    "context": trope.context,
                })

        except Exception as e:
            logger.error(f"检测块 {chunk_id} 失败: {e}")
            # 继续处理其他块

    return {
        "total_chunks": len(chunks),
        "detected_tropes": len(results),
        "results": results
    }


@celery_app.task(
    bind=True,
    base=TropeDetectionTask,
    name="app.tasks.detect_tropes.batch_detect",
)
def batch_detect(self, texts: list) -> dict:
    """
    批量检测多个文本片段

    Args:
        texts: 文本列表

    Returns:
        dict: 检测结果统计
    """
    all_tropes = []
    category_stats = {}

    for i, text in enumerate(texts):
        tropes = default_recognizer.detect(text)
        for trope in tropes:
            trope_dict = {
                "index": i,
                "name": trope.name,
                "category": trope.category,
                "confidence": trope.confidence,
                "evidence": trope.evidence[:50] if trope.evidence else "",
            }
            all_tropes.append(trope_dict)

            # 统计
            cat = trope.category
            category_stats[cat] = category_stats.get(cat, 0) + 1

    return {
        "total_texts": len(texts),
        "total_tropes": len(all_tropes),
        "category_stats": category_stats,
        "tropes": all_tropes
    }

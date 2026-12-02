"""
批量章节摘要异步生成管线（Summary Pipeline）

功能：
  - 对指定小说的所有章节（或指定章节）批量生成 AI 摘要
  - 摘要存储到 chapters.summary 字段
  - 支持 Celery 异步执行 + 进度追踪
  - 支持跳过已有摘要的章节（增量模式）或强制重新生成
  - 支持并发控制（避免 LLM API 限流）

调用方式：
  from app.tasks.summary_pipeline import generate_chapter_summaries
  result = generate_chapter_summaries.delay(novel_id, options={...})

进度查询：
  task = generate_chapter_summaries.AsyncResult(task_id)
  progress = task.info  # {"current": 5, "total": 20, "status": "processing", ...}
"""
import asyncio
import logging
import time
import json
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict

from app.core.celery_app import celery_app
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


@dataclass
class SummaryProgress:
    """摘要生成进度"""
    task_id: str
    novel_id: str
    status: str  # pending | processing | completed | failed
    current: int = 0
    total: int = 0
    current_chapter_title: str = ""
    completed_chapters: List[Dict] = None
    errors: List[Dict] = None
    started_at: float = 0
    elapsed_seconds: float = 0

    def __post_init__(self):
        if self.completed_chapters is None:
            self.completed_chapters = []
        if self.errors is None:
            self.errors = []


# ===== 摘要生成 Prompt =====

SUMMARY_SYSTEM_PROMPT_DEFAULT = (
"""你是一个专业的小说编辑和文学分析师。
你的任务是为一部小说的章节生成简洁、准确、有信息量的摘要。

摘要要求：
1. 控制在 2-3 句话，不超过 100 字
2. 概括本章的核心剧情发展（谁做了什么）
3. 提及关键人物、重要转折、新出场角色
4. 不包含评价或剧透性暗示
5. 使用第三人称客观叙述

输出格式：直接输出摘要文本，不要加前缀标签。"""
)
SUMMARY_USER_TEMPLATE = """请为以下章节生成摘要：

章节标题：{title}
章节内容：
{content}

请生成 2-3 句话的章节摘要（不超过 100 字）。"""


async def _generate_single_summary(
    chapter_id: str,
    chapter_title: str,
    chapter_content: str,
    model: str = "",
    provider: str = "deepseek",
    api_key: str = "",
    base_url: str = "",
) -> Dict:
    """
    为单个章节生成 AI 摘要。

    Args:
        chapter_id: 章节 ID
        chapter_title: 章节标题
        chapter_content: 章节正文
        model: LLM 模型名
        provider: LLM 提供商
        api_key: API Key
        base_url: Base URL

    Returns:
        {"chapter_id": str, "title": str, "summary": str, "success": bool, "error": str}
    """
    # 截断过长的章节内容（避免超出 token 限制）
    max_content_chars = 8000
    content = chapter_content[:max_content_chars]
    if len(chapter_content) > max_content_chars:
        content += "\n\n[内容已截断...]"

    from app.core.llm_helper import call_llm

    try:
        messages = [
            {"role": "system", "content": get_prompt("summary_system", SUMMARY_SYSTEM_PROMPT_DEFAULT)},
            {"role": "user", "content": SUMMARY_USER_TEMPLATE.format(
                title=chapter_title,
                content=content,
            )},
        ]

        # 调用 LLM 生成摘要
        kwargs = {
            "messages": messages,
            "model": model or "deepseek-chat",
            "provider": provider,
            "temperature": 0.3,  # 低温度确保摘要稳定
            "max_tokens": 200,   # 摘要不需要太长
            "skip_auto_injection": True,  # 跳过公理锁等注入，摘要任务不需要
        }
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["base_url"] = base_url

        summary = await call_llm(**kwargs)

        # 清理摘要文本
        summary = summary.strip()
        # 去除可能的引号包裹
        if summary.startswith('"') and summary.endswith('"'):
            summary = summary[1:-1]
        if summary.startswith('"') and summary.endswith('"'):
            summary = summary[1:-1]

        # 限制摘要长度
        if len(summary) > 200:
            summary = summary[:200] + "..."

        return {
            "chapter_id": chapter_id,
            "title": chapter_title,
            "summary": summary,
            "success": True,
            "error": "",
        }

    except Exception as e:
        logger.error(f"[摘要管线] 章节 '{chapter_title}' 摘要生成失败: {e}")
        return {
            "chapter_id": chapter_id,
            "title": chapter_title,
            "summary": "",
            "success": False,
            "error": str(e),
        }


async def _async_generate_summaries(
    novel_id: str,
    chapter_ids: Optional[List[str]],
    force_regenerate: bool,
    model: str,
    provider: str,
    api_key: str,
    base_url: str,
    task_id: str,
    update_state_fn,
) -> Dict:
    """
    异步执行批量摘要生成。

    Args:
        novel_id: 小说 ID
        chapter_ids: 指定章节 ID 列表（None = 全部章节）
        force_regenerate: 是否强制重新生成（True = 跳过已有摘要的章节）
        model/provider/api_key/base_url: LLM 配置
        task_id: Celery 任务 ID
        update_state_fn: Celery update_state 回调

    Returns:
        最终结果字典
    """
    import aiosqlite
    from app.core.database import get_standalone_db

    start_time = time.time()

    # ===== 1. 从数据库获取章节列表 =====
    db = await get_standalone_db("app")
    try:
        if chapter_ids:
            # 指定章节 ID
            placeholders = ",".join("?" * len(chapter_ids))
            query = f"""
                SELECT id, title, content, summary, chapter_number
                FROM chapters
                WHERE novel_id=? AND id IN ({placeholders})
                ORDER BY chapter_number ASC
            """
            params = [novel_id] + chapter_ids
        else:
            # 全部章节
            query = """
                SELECT id, title, content, summary, chapter_number
                FROM chapters
                WHERE novel_id=?
                ORDER BY chapter_number ASC
            """
            params = [novel_id]

        async with db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
    finally:
        await db.close()

    if not rows:
        return {
            "status": "failed",
            "error": f"未找到小说 '{novel_id}' 的章节",
            "total": 0,
        }

    # 过滤：跳过已有摘要的章节（除非 force_regenerate）
    chapters_to_process = []
    skipped_count = 0
    for row in rows:
        ch_id, ch_title, ch_content, ch_summary, ch_number = row
        if ch_summary and ch_summary.strip() and not force_regenerate:
            skipped_count += 1
            continue
        chapters_to_process.append({
            "id": ch_id,
            "title": ch_title or f"第{ch_number}章",
            "content": ch_content or "",
            "number": ch_number,
        })

    total = len(chapters_to_process)

    if total == 0:
        return {
            "status": "completed",
            "message": f"所有 {skipped_count} 个章节已有摘要，无需生成（使用 force_regenerate=true 可强制重新生成）",
            "total": skipped_count,
            "completed": skipped_count,
            "skipped": skipped_count,
        }

    logger.info(f"[摘要管线] 小说 {novel_id}: 共 {len(rows)} 章，跳过 {skipped_count} 章，待生成 {total} 章")

    # ===== 2. 逐章生成摘要 =====
    # 注意：不使用并发，避免 LLM API 限流。逐章串行处理 + 进度更新
    completed_chapters = []
    errors = []

    update_state_fn(
        state="PROCESSING",
        meta=asdict(SummaryProgress(
            task_id=task_id,
            novel_id=novel_id,
            status="processing",
            current=0,
            total=total,
            current_chapter_title="",
            started_at=start_time,
        ))
    )

    for i, ch in enumerate(chapters_to_process):
        # 更新进度
        elapsed = time.time() - start_time
        update_state_fn(
            state="PROCESSING",
            meta=asdict(SummaryProgress(
                task_id=task_id,
                novel_id=novel_id,
                status="processing",
                current=i,
                total=total,
                current_chapter_title=ch["title"],
                completed_chapters=completed_chapters[-10:],  # 只保留最近 10 条避免 meta 过大
                errors=errors[-5:],
                started_at=start_time,
                elapsed_seconds=round(elapsed, 1),
            ))
        )

        # 调用 LLM 生成摘要
        result = await _generate_single_summary(
            chapter_id=ch["id"],
            chapter_title=ch["title"],
            chapter_content=ch["content"],
            model=model,
            provider=provider,
            api_key=api_key,
            base_url=base_url,
        )

        if result["success"]:
            # 写入数据库
            db = await get_standalone_db("app")
            try:
                await db.execute(
                    "UPDATE chapters SET summary=?, updated_at=? WHERE id=?",
                    (result["summary"], time.strftime("%Y-%m-%dT%H:%M:%S"), ch["id"])
                )
                await db.commit()
            except Exception as e:
                logger.error(f"[摘要管线] 写入摘要到数据库失败: {e}")
                errors.append({"chapter_id": ch["id"], "title": ch["title"], "error": f"数据库写入失败: {e}"})
            finally:
                await db.close()

            completed_chapters.append({
                "chapter_id": ch["id"],
                "title": ch["title"],
                "summary": result["summary"][:80] + "..." if len(result["summary"]) > 80 else result["summary"],
            })
            logger.info(f"[摘要管线] [{i+1}/{total}] '{ch['title']}' 摘要生成完成")
        else:
            errors.append({
                "chapter_id": ch["id"],
                "title": ch["title"],
                "error": result["error"],
            })

        # 短暂延迟，避免 API 限流
        await asyncio.sleep(0.5)

    # ===== 3. 返回最终结果 =====
    elapsed = time.time() - start_time
    final_result = {
        "status": "completed",
        "novel_id": novel_id,
        "total": len(rows),
        "processed": total,
        "skipped": skipped_count,
        "succeeded": len(completed_chapters),
        "failed": len(errors),
        "elapsed_seconds": round(elapsed, 1),
        "completed_chapters": completed_chapters,
        "errors": errors,
    }

    update_state_fn(
        state="SUCCESS",
        meta=final_result,
    )

    return final_result


# ===== Celery 任务定义 =====

@celery_app.task(
    bind=True,
    name="app.tasks.summary_pipeline.generate_chapter_summaries",
    max_retries=1,
    default_retry_delay=60,
)
def generate_chapter_summaries(
    self,
    novel_id: str,
    chapter_ids: Optional[List[str]] = None,
    options: Optional[Dict] = None,
) -> Dict:
    """
    批量章节摘要生成管线（Celery 异步任务）。

    Args:
        novel_id: 小说 ID
        chapter_ids: 指定章节 ID 列表（None = 全部章节）
        options: 配置选项
            - force_regenerate: bool — 是否强制重新生成已有摘要的章节
            - model: str — LLM 模型名
            - provider: str — LLM 提供商
            - api_key: str — API Key
            - base_url: str — Base URL

    Returns:
        生成结果字典
    """
    options = options or {}
    task_id = self.request.id

    logger.info(f"[摘要管线] 任务启动: novel_id={novel_id}, task_id={task_id}")

    # 初始化进度
    self.update_state(
        state="PENDING",
        meta=asdict(SummaryProgress(
            task_id=task_id,
            novel_id=novel_id,
            status="pending",
        ))
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        result = loop.run_until_complete(_async_generate_summaries(
            novel_id=novel_id,
            chapter_ids=chapter_ids,
            force_regenerate=options.get("force_regenerate", False),
            model=options.get("model", ""),
            provider=options.get("provider", "deepseek"),
            api_key=options.get("api_key", ""),
            base_url=options.get("base_url", ""),
            task_id=task_id,
            update_state_fn=self.update_state,
        ))
        return result

    except Exception as e:
        logger.error(f"[摘要管线] 任务异常: {e}", exc_info=True)
        self.update_state(
            state="FAILURE",
            meta={
                "status": "failed",
                "novel_id": novel_id,
                "error": str(e),
                "task_id": task_id,
            }
        )
        raise

    finally:
        loop.close()

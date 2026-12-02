"""AI-Reader 引擎生命周期集成（融合入口）。

在现有 app.main 的 startup 中调用 init_reader_engine()，完成：
  1. 初始化 reader.db 表结构（init_db）
  2. 恢复持久化的 LLM 设置（llm_mode / max_tokens）
  3. 检测模型上下文窗口
  4. 恢复历史遗留的 running 分析任务

注意：不再自动导入示例小说（auto_import_samples 关闭）——
  融合后的小说数据来自创作软件的书架/章节，通过 import-from-novel 桥接。
"""

import logging

logger = logging.getLogger(__name__)


async def init_reader_engine() -> None:
    """初始化 AI-Reader 数据层与运行时状态（幂等，可重复调用）。"""
    try:
        import asyncio
        from app.reader_v2.db.sqlite_db import init_db
        from app.reader_v2.api.main import _restore_persisted_settings, _detect_context_window
        from app.reader_v2.db.analysis_task_store import recover_stale_tasks

        await init_db()
        await _restore_persisted_settings()
        asyncio.create_task(_detect_context_window())
        await recover_stale_tasks()
        logger.info("✅ AI-Reader 引擎初始化完成（reader.db + LLM 设置恢复 + 任务自愈）")
    except Exception as exc:  # 引擎初始化失败不应阻断主应用启动
        logger.error(f"AI-Reader 引擎初始化失败: {exc}", exc_info=True)
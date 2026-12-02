# backend/app/services/m2_18/orchestrator/tasks.py
"""
M2.18 T11 - Celery 异步任务

实现 analyze_with_llm Celery 任务，提供：
- 缓存检查 -> LLM 调用 -> 验证 -> 结果组装 -> 缓存写入
- WebSocket 进度推送 (0% -> 20% -> 80% -> 100%)
- 失败重试 (max_retries=3)

设计参考: docs/m2_18_llm_intelligence_layer_design.md Section 9.1
"""
import logging
from typing import Any, Optional

from app.core.celery_app import celery_app
from app.services.m2_18.models.intelligence_context import IntelligenceContext

logger = logging.getLogger(__name__)

# 全局 orchestrator 实例（延迟初始化）
_orchestrator: Optional[Any] = None


def _get_orchestrator() -> Any:
    """
    获取或创建 LLMOrchestrator 实例（延迟初始化）

    使用工厂模式延迟创建 orchestrator，避免在导入时创建依赖。

    Returns:
        LLMOrchestrator 实例
    """
    global _orchestrator
    if _orchestrator is None:
        # 延迟导入避免循环依赖
        from app.llm.adapter import AdapterFactory
        from app.llm.cache.llm_cache import LLMCache
        from app.llm.evaluation.validator import TwoPhaseValidator
        from app.llm.prompt.resolver import PromptResolver
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator

        # 从配置创建依赖
        # 注意：实际部署时从配置读取
        import os
        from pathlib import Path

        provider = os.getenv("LLM_PROVIDER", "openai")
        api_key = os.getenv("LLM_API_KEY", "")

        # 创建 LLM Adapter
        llm_adapter = AdapterFactory.create(provider, api_key=api_key)

        # 创建 Prompt Resolver
        versions_dir = Path(__file__).resolve().parent.parent.parent / "llm" / "prompt" / "versions"
        prompt_resolver = PromptResolver(versions_dir)

        # 创建 Validator
        validator = TwoPhaseValidator()

        # 创建 Cache（使用临时目录，实际部署时根据 novel_id 创建）
        cache_dir = Path("./vaults/cache")
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache = LLMCache(cache_dir / "m2_18_cache.db")

        # 创建 WebSocket Manager（使用简单的内存实现）
        # 实际部署时替换为真实的 IntelligenceProgressManager
        from app.services.m2_18.api.websocket import IntelligenceProgressManager
        ws_manager = IntelligenceProgressManager()

        _orchestrator = LLMOrchestrator(
            llm_adapter=llm_adapter,
            prompt_resolver=prompt_resolver,
            cache=cache,
            validator=validator,
            ws_manager=ws_manager,
        )

    return _orchestrator


def set_orchestrator(orchestrator: Any) -> None:
    """
    设置全局 orchestrator 实例（用于测试注入）

    Args:
        orchestrator: LLMOrchestrator 实例
    """
    global _orchestrator
    _orchestrator = orchestrator


@celery_app.task(
    bind=True,
    name="app.services.m2_18.orchestrator.tasks.analyze_with_llm",
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
    reject_on_worker_lost=True,
)
async def analyze_with_llm(
    self,
    novel_id: str,
    analyzer_type: str,
    context_dict: dict,
    prompt_version: str = "latest",
) -> dict:
    """
    LLM 异步分析任务

    通过 WebSocket 推送进度：
    - 0%: 任务开始
    - 20%: 缓存未命中，调用 LLM
    - 80%: LLM 返回，验证中
    - 100%: 完成

    Args:
        self: Celery 任务实例 (bind=True)
        novel_id: 小说 ID
        analyzer_type: 分析器类型 (emotion | motivation | conflict | summary)
        context_dict: IntelligenceContext 字典表示
        prompt_version: Prompt 版本号

    Returns:
        dict: IntelligenceResult 字典表示

    Raises:
        self.retry: 失败时触发重试
    """
    try:
        # 1. 从字典重建 IntelligenceContext
        context = IntelligenceContext(**context_dict)

        # 2. 获取 orchestrator
        orchestrator = _get_orchestrator()

        # 3. 执行分析
        result = await orchestrator.analyze(
            novel_id=novel_id,
            analyzer_type=analyzer_type,
            context=context,
            prompt_version=prompt_version,
        )

        # 4. 返回结果字典
        return _result_to_dict(result)

    except Exception as exc:
        logger.error(f"analyze_with_llm task failed: {exc}")
        # 推送错误进度
        try:
            orchestrator = _get_orchestrator()
            await orchestrator.ws_manager.push_progress(
                novel_id=novel_id,
                data={
                    "progress": -1,
                    "message": f"任务失败: {str(exc)}",
                    "error": str(exc),
                },
            )
        except Exception:
            pass  # 忽略 WebSocket 推送失败

        # 触发重试
        raise self.retry(exc=exc)


def _result_to_dict(result: Any) -> dict:
    """
    将 IntelligenceResult 转换为可序列化的字典

    Args:
        result: IntelligenceResult 实例

    Returns:
        dict: 序列化后的字典
    """
    if hasattr(result, 'model_dump'):
        return result.model_dump()
    elif isinstance(result, dict):
        return result
    else:
        # 手动转换
        return {
            "raw_analysis": getattr(result, 'raw_analysis', ''),
            "structured_output": getattr(result, 'structured_output', {}),
            "model_version": getattr(result, 'model_version', ''),
            "prompt_version": getattr(result, 'prompt_version', ''),
            "confidence_score": getattr(result, 'confidence_score', 0.0),
            "evaluation_scores": getattr(result, 'evaluation_scores', {}),
            "validation_status": getattr(result, 'validation_status', 'unknown'),
            "validation_messages": getattr(result, 'validation_messages', []),
            "request_id": getattr(result, 'request_id', ''),
            "processing_time_ms": getattr(result, 'processing_time_ms', 0),
            "cache_hit": getattr(result, 'cache_hit', False),
        }

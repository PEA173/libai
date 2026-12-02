# backend/app/services/m2_18/orchestrator/llm_orchestrator.py
"""
M2.18 T11 - LLM Orchestrator

主编排器，负责协调 LLM 异步分析任务的完整流程：
1. 缓存检查
2. LLM 调用
3. 两阶段验证
4. 结果组装
5. 缓存写入
6. WebSocket 进度推送

设计参考: docs/m2_18_llm_intelligence_layer_design.md Section 9.1
"""
import logging
import time
from typing import Any, Optional

from app.llm.adapter.base import LLMAdapter
from app.llm.evaluation.validator import TwoPhaseValidator
from app.llm.prompt.resolver import PromptResolver
from app.services.m2_18.models.intelligence_context import IntelligenceContext
from app.services.m2_18.models.intelligence_result import (
    EvaluationScores,
    IntelligenceResult,
    StructuredIntelligence,
)
from app.services.m2_18.models.enums import ValidationStatus

logger = logging.getLogger(__name__)


class LLMOrchestrator:
    """
    LLM 主编排器

    协调 LLM 异步分析任务的完整流程，包括：
    - 缓存检查与命中快速返回
    - Prompt 渲染与 LLM 调用
    - 两阶段验证 (Pydantic Schema + 语义验证)
    - 结果组装与缓存写入
    - WebSocket 进度推送 (0% -> 20% -> 80% -> 100%)

    Attributes:
        llm: LLM Adapter 实例
        prompts: Prompt Resolver 实例
        cache: LLMCache 实例
        validator: TwoPhaseValidator 实例
        ws_manager: IntelligenceProgressManager 实例
    """

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        prompt_resolver: PromptResolver,
        cache: Any,  # LLMCache
        validator: TwoPhaseValidator,
        ws_manager: Any,  # IntelligenceProgressManager
    ) -> None:
        """
        初始化 LLMOrchestrator

        Args:
            llm_adapter: LLM Adapter 实例，用于调用 LLM
            prompt_resolver: Prompt Resolver 实例，用于渲染 Prompt 模板
            cache: LLMCache 实例，用于缓存管理
            validator: TwoPhaseValidator 实例，用于验证 LLM 输出
            ws_manager: IntelligenceProgressManager 实例，用于 WebSocket 进度推送
        """
        self.llm = llm_adapter
        self.prompts = prompt_resolver
        self.cache = cache
        self._validator = validator
        self.ws_manager = ws_manager

    async def analyze(
        self,
        novel_id: str,
        analyzer_type: str,
        context: IntelligenceContext,
        prompt_version: str = "latest",
    ) -> IntelligenceResult:
        """
        执行 LLM 分析（完整流程）

        流程：
        1. 推送 0% 进度（任务开始）
        2. 渲染 Prompt
        3. 检查缓存，命中则立即返回
        4. 推送 20% 进度（缓存未命中，调用 LLM）
        5. 调用 LLM
        6. 推送 80% 进度（LLM 返回，验证中）
        7. 两阶段验证
        8. 组装结果
        9. 写入缓存
        10. 推送 100% 进度（完成）

        Args:
            novel_id: 小说 ID
            analyzer_type: 分析器类型 (emotion | motivation | conflict | summary)
            context: 输入上下文 (IntelligenceContext)
            prompt_version: Prompt 版本号

        Returns:
            IntelligenceResult: 分析结果

        Raises:
            Exception: LLM 调用或验证失败时抛出异常（由 Celery 处理重试）
        """
        start_time = time.time()
        try:
            # 1. 推送 0% 进度（任务开始）
            await self._push_progress(novel_id, 0, "任务开始")

            # 2. 渲染 Prompt（提前渲染以确保缓存键一致）
            prompt = self._render_prompt(analyzer_type, context, prompt_version)

            # 3. 检查缓存（使用渲染后的 prompt）
            cached = await self._check_cache(prompt, prompt_version, context)
            if cached is not None:
                logger.info(f"Cache hit for {novel_id}/{analyzer_type}")
                await self._push_progress(novel_id, 100, "缓存命中", cache_hit=True)
                return cached

            # 4. 推送 20% 进度（缓存未命中，调用 LLM）
            await self._push_progress(novel_id, 20, "缓存未命中，调用 LLM")

            # 5. 调用 LLM
            raw_response = await self._call_llm(analyzer_type, prompt)

            # 6. 推送 80% 进度（LLM 返回，验证中）
            await self._push_progress(novel_id, 80, "LLM 返回，验证中")

            # 7. 两阶段验证
            structured, scores = await self._validate_response(
                raw_response, context
            )

            # 8. 组装结果
            result = self._assemble_result(
                raw_response=raw_response,
                structured=structured,
                scores=scores,
                context=context,
                start_time=start_time,
                prompt_version=prompt_version,
            )

            # 9. 写入缓存
            await self._write_cache(prompt, context, result)

            # 10. 推送 100% 进度（完成）
            await self._push_progress(novel_id, 100, "完成", cache_hit=False)

            return result

        except Exception as exc:
            # 推送错误进度
            await self._push_progress(novel_id, -1, f"错误: {str(exc)}", error=str(exc))
            logger.error(f"LLM analysis failed for {novel_id}/{analyzer_type}: {exc}")
            raise

    async def _check_cache(
        self,
        prompt: str,
        prompt_version: str,
        context: IntelligenceContext,
    ) -> Optional[IntelligenceResult]:
        """
        检查缓存

        Args:
            prompt: 渲染后的 Prompt
            prompt_version: Prompt 版本号
            context: 输入上下文

        Returns:
            缓存命中时返回 IntelligenceResult，否则返回 None
        """
        try:
            cached = await self.cache.get(
                prompt=prompt,
                context=context,
                model=self.llm.model_name,
                prompt_version=prompt_version,
            )
            if cached is not None:
                # 转换为 IntelligenceResult
                return self._cache_result_to_intelligence_result(cached)
            return None
        except Exception as e:
            logger.warning(f"Cache check failed: {e}")
            return None

    def _render_prompt(
        self,
        analyzer_type: str,
        context: IntelligenceContext,
        prompt_version: str,
    ) -> str:
        """
        渲染 Prompt 模板

        Args:
            analyzer_type: 分析器类型
            context: 输入上下文
            prompt_version: Prompt 版本号

        Returns:
            渲染后的 Prompt 字符串
        """
        return self.prompts.render(
            analyzer_type,
            {
                "target_character": context.target_characters[0]
                if context.target_characters
                else "",
                "world_snapshot": context.world_snapshot.model_dump(),
                "narrative_context": context.narrative_context.model_dump(),
                "enhancement_result": context.enhancement_result.model_dump(),
            },
            version=prompt_version,
        )

    async def _call_llm(self, analyzer_type: str, prompt: str) -> str:
        """
        调用 LLM

        Args:
            analyzer_type: 分析器类型（用于确定温度等参数）
            prompt: 渲染后的 Prompt

        Returns:
            LLM 原始响应
        """
        # 根据分析器类型调整温度
        temperature = self._get_temperature_for_analyzer(analyzer_type)

        return await self.llm.generate(
            prompt,
            temperature=temperature,
            response_format={"type": "json_object"},
        )

    def _get_temperature_for_analyzer(self, analyzer_type: str) -> float:
        """
        根据分析器类型获取温度参数

        Args:
            analyzer_type: 分析器类型

        Returns:
            温度值 (0.0-1.0)
        """
        # 情感分析和动机推理需要低温度（更确定性）
        # 冲突和摘要可以使用稍高温度（更有创意）
        temperature_map = {
            "emotion": 0.3,
            "motivation": 0.3,
            "conflict": 0.5,
            "summary": 0.4,
        }
        return temperature_map.get(analyzer_type, 0.5)

    async def _validate_response(
        self,
        raw_response: str,
        context: IntelligenceContext,
    ) -> tuple[StructuredIntelligence, EvaluationScores]:
        """
        两阶段验证

        Args:
            raw_response: LLM 原始响应
            context: 输入上下文

        Returns:
            (structured, scores) 元组
        """
        # Phase 1: Pydantic Schema 验证
        validator_structured = self._validator.validate_phase1(raw_response)

        # 转换为 M2.18 StructuredIntelligence（跨模块类型适配）
        structured = StructuredIntelligence(
            emotion_deep_analysis=validator_structured.emotion_deep_analysis,
            motivation_deep_analysis=validator_structured.motivation_deep_analysis,
            conflict_escalation_paths=validator_structured.conflict_escalation_paths,
            narrative_intelligent_summary=validator_structured.narrative_intelligent_summary,
        )

        # Phase 2: 连贯性 + 幻觉检测
        validator_scores = await self._validator.validate_phase2(
            validator_structured,
            world_state=context.world_snapshot.model_dump(),
        )

        # 转换为 M2.18 EvaluationScores
        scores = EvaluationScores(
            coherence=validator_scores.coherence,
            hallucination=validator_scores.hallucination,
            relevance=validator_scores.relevance,
            consistency=validator_scores.consistency,
        )

        return structured, scores

    def _assemble_result(
        self,
        raw_response: str,
        structured: StructuredIntelligence,
        scores: EvaluationScores,
        context: IntelligenceContext,
        start_time: float,
        prompt_version: str = "latest",
    ) -> IntelligenceResult:
        """
        组装 IntelligenceResult

        Args:
            raw_response: LLM 原始响应
            structured: 验证后的结构化数据
            scores: 评估分数
            context: 输入上下文
            start_time: 开始时间戳
            prompt_version: Prompt 版本号

        Returns:
            IntelligenceResult 实例
        """
        # 计算验证状态
        validation_status = self._compute_status(scores)

        # 计算处理时间
        processing_time_ms = int((time.time() - start_time) * 1000)

        return IntelligenceResult(
            raw_analysis=raw_response,
            structured_output=structured,
            model_version=self.llm.model_name,
            prompt_version=prompt_version,
            confidence_score=self._extract_confidence(structured),
            evaluation_scores=scores,
            validation_status=validation_status,
            validation_messages=[],
            request_id=context.request_id,
            processing_time_ms=processing_time_ms,
            cache_hit=False,
        )

    def _compute_status(self, scores: EvaluationScores) -> ValidationStatus:
        """
        根据评估分数计算验证状态

        Args:
            scores: 评估分数

        Returns:
            ValidationStatus: 验证状态
        """
        # 如果幻觉分数过高或连贯性过低，标记为 WARNING
        if scores.hallucination > 0.5 or scores.coherence < 0.2:
            return ValidationStatus.WARNING
        return ValidationStatus.PASSED

    def _extract_confidence(self, structured: StructuredIntelligence) -> float:
        """
        从结构化输出中提取置信度

        Args:
            structured: 结构化输出

        Returns:
            置信度 (0.0-1.0)
        """
        # 尝试从 emotion_deep_analysis 中提取
        if structured.emotion_deep_analysis:
            trajectory = structured.emotion_deep_analysis.get("trajectory", {})
            if isinstance(trajectory, dict):
                confidence = trajectory.get("confidence")
                if isinstance(confidence, (int, float)):
                    return float(confidence)

        # 默认置信度
        return 0.7

    async def _write_cache(
        self,
        prompt: str,
        context: IntelligenceContext,
        result: IntelligenceResult,
    ) -> None:
        """
        写入缓存

        Args:
            prompt: 渲染后的 Prompt
            context: 输入上下文
            result: 分析结果
        """
        try:
            await self.cache.set(prompt, context, result)
        except Exception as e:
            logger.warning(f"Cache write failed: {e}")

    async def _push_progress(
        self,
        novel_id: str,
        progress: int,
        message: str,
        cache_hit: bool = False,
        error: Optional[str] = None,
    ) -> None:
        """
        推送 WebSocket 进度

        Args:
            novel_id: 小说 ID
            progress: 进度百分比 (0-100, -1 表示错误)
            message: 进度消息
            cache_hit: 是否缓存命中
            error: 错误信息
        """
        try:
            await self.ws_manager.push_progress(
                novel_id=novel_id,
                data={
                    "progress": progress,
                    "message": message,
                    "cache_hit": cache_hit,
                    "error": error,
                },
            )
        except Exception as e:
            logger.warning(f"WebSocket push failed: {e}")

    def _cache_result_to_intelligence_result(
        self,
        cached: Any,
    ) -> IntelligenceResult:
        """
        将缓存结果转换为 IntelligenceResult

        Args:
            cached: 缓存结果对象

        Returns:
            IntelligenceResult 实例
        """
        # 如果已经是 IntelligenceResult，直接返回
        if isinstance(cached, IntelligenceResult):
            cached.cache_hit = True
            return cached

        # 否则从缓存数据重建
        structured_data = None
        if hasattr(cached, 'structured_output') and cached.structured_output:
            try:
                structured_data = StructuredIntelligence(**cached.structured_output)
            except Exception:
                structured_data = StructuredIntelligence()

        return IntelligenceResult(
            raw_analysis=getattr(cached, 'raw_analysis', ''),
            structured_output=structured_data or StructuredIntelligence(),
            model_version=getattr(cached, 'model_version', 'unknown'),
            prompt_version=getattr(cached, 'prompt_version', 'unknown'),
            confidence_score=0.7,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            validation_messages=["Cache hit"],
            request_id=getattr(cached, 'request_id', ''),
            processing_time_ms=0,
            cache_hit=True,
        )

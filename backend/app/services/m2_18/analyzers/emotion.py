# backend/app/services/m2_18/analyzers/emotion.py
"""
M2.18 T7 - Emotion Analyzer (LLM + Fallback)

EmotionLLMAnalyzer 实现 IntelligenceAnalyzer Protocol，
支持 LLM 调用 + M2.17 确定性 Fallback 双模式分析。
"""
import logging
import time
from typing import Any, Optional

from app.llm.adapter.base import LLMAdapter
from app.llm.evaluation.validator import TwoPhaseValidator
from app.llm.prompt.resolver import PromptResolver
from app.services.m2_18.models.enums import ValidationStatus
from app.services.m2_18.models.intelligence_context import IntelligenceContext
from app.services.m2_18.models.intelligence_result import (
    EvaluationScores,
    IntelligenceResult,
    StructuredIntelligence,
)

logger = logging.getLogger(__name__)


class EmotionLLMAnalyzer:
    """
    情感分析器：LLM + Deterministic Fallback

    实现 IntelligenceAnalyzer Protocol，支持三种工作模式：
    1. LLM 分析 (use_llm=True): 调用 LLM 进行深度情感分析
    2. LLM 失败 Fallback: LLM 异常时自动回退到 M2.17 确定性分析
    3. 确定性分析 (use_llm=False): 直接调用 M2.17 确定性分析器

    Attributes:
        analyzer_type: 分析器类型标识，固定为 "emotion"
        llm: LLM Adapter 实例
        prompts: Prompt Resolver 实例
        fallback: M2.17 EmotionAnalyzerService 实例
    """

    analyzer_type = "emotion"

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        prompt_resolver: PromptResolver,
        fallback: Any,  # M2.17 EmotionAnalyzerService (冻结，通过 Service Import 使用)
    ) -> None:
        """
        初始化 EmotionLLMAnalyzer

        Args:
            llm_adapter: LLM Adapter 实例，用于调用 LLM
            prompt_resolver: Prompt Resolver 实例，用于渲染 Prompt 模板
            fallback: M2.17 EmotionAnalyzerService 实例，作为 Fallback
        """
        self.llm = llm_adapter
        self.prompts = prompt_resolver
        self.fallback = fallback
        self._validator = TwoPhaseValidator()

    async def analyze(
        self,
        context: IntelligenceContext,
        use_llm: bool = True,
    ) -> IntelligenceResult:
        """
        执行情感分析

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)
            use_llm: 是否使用 LLM（False 则使用确定性 Fallback）

        Returns:
            IntelligenceResult: 分析结果
        """
        if not use_llm:
            return await self.analyze_deterministic(context)

        try:
            # 1. 渲染 Prompt
            prompt = self.prompts.render(
                "emotion",
                {
                    "target_character": context.target_characters[0]
                    if context.target_characters
                    else "",
                    "world_snapshot": context.world_snapshot.model_dump(),
                    "narrative_context": context.narrative_context.model_dump(),
                    "enhancement_result": context.enhancement_result.model_dump(),
                },
            )

            # 2. 调用 LLM
            raw = await self.llm.generate(
                prompt,
                temperature=0.3,  # 情感分析需要低温度
                response_format={"type": "json_object"},
            )

            # 3. 验证 Phase 1: Pydantic Schema 验证
            structured = self._validator.validate_phase1(raw)

            # 4. 验证 Phase 2: 连贯性 + 幻觉检测
            validator_scores = await self._validator.validate_phase2(
                structured,
                world_state=context.world_snapshot.model_dump(),
            )

            # 5. 转换为 M2.18 EvaluationScores (跨模块类型适配)
            scores = EvaluationScores(
                coherence=validator_scores.coherence,
                hallucination=validator_scores.hallucination,
                relevance=validator_scores.relevance,
                consistency=validator_scores.consistency,
            )

            # 6. 计算验证状态
            validation_status = self._compute_status(scores)

            # 7. 组装结果
            return IntelligenceResult(
                raw_analysis=raw,
                structured_output=StructuredIntelligence(
                    emotion_deep_analysis=structured.emotion_deep_analysis
                ),
                model_version=self.llm.model_name,
                prompt_version="emotion/v1",
                confidence_score=0.8,  # 默认置信度
                evaluation_scores=scores,
                validation_status=validation_status,
                validation_messages=[],
                request_id=context.request_id,
                processing_time_ms=0,  # 简化实现
            )

        except Exception as e:
            # LLM 失败 -> Fallback 到确定性分析
            logger.warning(f"LLM emotion analysis failed: {e}, using fallback")
            return await self.analyze_deterministic(context)

    async def analyze_deterministic(
        self,
        context: IntelligenceContext,
    ) -> IntelligenceResult:
        """
        确定性分析（Fallback 路径）

        调用 M2.17 EmotionAnalyzerService 进行基于规则的情感分析。

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)

        Returns:
            IntelligenceResult: 确定性分析结果
        """
        # 调用 M2.17 确定性分析器
        # M2.17 analyze 方法是同步的，参数: narrative_result, world_snapshot, character_ids
        fallback_result = self.fallback.analyze(
            narrative_result=context.narrative_context.model_dump(),
            world_snapshot=context.world_snapshot.model_dump(),
            character_ids=context.target_characters,
        )

        return IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis={"fallback": fallback_result}
            ),
            model_version="m2_17_deterministic",
            prompt_version="n/a",
            confidence_score=0.5,
            evaluation_scores=EvaluationScores(
                coherence=1.0, hallucination=0.0, relevance=0.5, consistency=1.0
            ),
            validation_status=ValidationStatus.PASSED,
            validation_messages=["Used deterministic fallback for emotion analysis"],
            request_id=context.request_id,
            processing_time_ms=0,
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

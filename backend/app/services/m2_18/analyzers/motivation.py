# backend/app/services/m2_18/analyzers/motivation.py
"""
M2.18 T8 - Motivation Analyzer (LLM + Fallback)

实现 MotivationLLMAnalyzer，支持 LLM 调用 + M2.17 确定性 Fallback。
遵循 IntelligenceAnalyzer Protocol，当 LLM 失败时自动回退到确定性分析器。
"""
import logging
import time
from typing import Any, Optional

from app.services.m2_18.models.intelligence_context import IntelligenceContext
from app.services.m2_18.models.intelligence_result import (
    IntelligenceResult,
    StructuredIntelligence,
    EvaluationScores,
    ValidationStatus,
)
from app.services.m2_18.models.enums import AnalysisFocus
from app.llm.evaluation.validator import TwoPhaseValidator, IntelligenceValidationError

logger = logging.getLogger(__name__)


class MotivationLLMAnalyzer:
    """
    动机分析器：LLM + Deterministic Fallback

    实现 IntelligenceAnalyzer Protocol，支持：
    1. LLM 深度分析（当 use_llm=True 且 LLM 可用时）
    2. M2.17 确定性 Fallback（当 LLM 失败或 use_llm=False 时）

    Attributes:
        analyzer_type: 分析器类型标识，固定为 "motivation"
    """

    analyzer_type: str = "motivation"

    def __init__(
        self,
        llm_adapter: Any,
        prompt_resolver: Any,
        fallback: Any,
    ) -> None:
        """
        初始化 MotivationLLMAnalyzer

        Args:
            llm_adapter: LLM Adapter 实例（实现 LLMAdapter Protocol）
            prompt_resolver: Prompt 版本解析器（PromptResolver 实例）
            fallback: M2.17 MotivationAnalyzerService 实例（确定性 Fallback）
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
        执行动机分析

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)
            use_llm: 是否使用 LLM（False 则使用确定性 Fallback）

        Returns:
            IntelligenceResult: 分析结果
        """
        if not use_llm:
            return await self.analyze_deterministic(context)

        try:
            start_time = time.time()

            # 1. 渲染 Prompt
            prompt = self._render_prompt(context)

            # 2. 调用 LLM
            raw = await self.llm.generate(
                prompt,
                temperature=0.4,  # 动机分析需要中等温度，平衡创造性与一致性
                response_format={"type": "json_object"},
            )

            # 3. 验证 Phase 1: Pydantic Schema
            structured = self._validator.validate_phase1(raw)

            # 4. 验证 Phase 2: 语义验证
            scores_raw = await self._validator.validate_phase2(
                structured,
                world_state={"characters": context.world_snapshot.characters},
            )

            # 转换验证器的 EvaluationScores 为 IntelligenceResult 的 EvaluationScores
            scores = EvaluationScores(
                coherence=scores_raw.coherence,
                hallucination=scores_raw.hallucination,
                relevance=scores_raw.relevance,
                consistency=scores_raw.consistency,
            )

            # 5. 计算处理时间
            processing_time_ms = int((time.time() - start_time) * 1000)

            # 6. 组装结果
            return IntelligenceResult(
                raw_analysis=raw,
                structured_output=StructuredIntelligence(
                    motivation_deep_analysis=structured.motivation_deep_analysis
                    or structured.model_dump(),
                ),
                model_version=self.llm.model_name,
                prompt_version="motivation/v1",
                confidence_score=self._extract_confidence(structured),
                evaluation_scores=scores,
                validation_status=self._compute_validation_status(scores),
                validation_messages=[],
                request_id=context.request_id,
                processing_time_ms=processing_time_ms,
            )

        except Exception as e:
            # LLM 失败 → Fallback 到确定性分析
            logger.warning(
                f"LLM motivation analysis failed: {e}, using M2.17 deterministic fallback"
            )
            return await self.analyze_deterministic(context)

    async def analyze_deterministic(
        self,
        context: IntelligenceContext,
    ) -> IntelligenceResult:
        """
        确定性分析（Fallback 路径）

        当 LLM 不可用或 use_llm=False 时调用，
        返回基于 M2.17 规则的分析结果。

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)

        Returns:
            IntelligenceResult: 确定性分析结果
        """
        # 调用 M2.17 确定性分析器
        fallback_result = self.fallback.analyze(
            narrative_result=context.narrative_result or {},
            world_snapshot=context.world_snapshot.model_dump(),
            character_ids=context.target_characters,
        )

        # 将 M2.17 结果转换为 IntelligenceResult
        motivation_analysis = None
        if fallback_result and len(fallback_result) > 0:
            first = fallback_result[0]
            motivation_analysis = {
                "fallback": {
                    "character_id": first.character_id,
                    "character_name": first.character_name,
                    "primary_motivation": first.primary_motivation,
                    "goals": [g.model_dump() for g in first.goals] if first.goals else [],
                    "motivation_conflicts": first.motivation_conflicts,
                }
            }

        return IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                motivation_deep_analysis=motivation_analysis,
            ),
            model_version="m2_17_deterministic",
            prompt_version="n/a",
            confidence_score=0.5,
            evaluation_scores=EvaluationScores(
                coherence=1.0,
                hallucination=0.0,
                relevance=0.8,
                consistency=1.0,
            ),
            validation_status=ValidationStatus.PASSED,
            validation_messages=["Used M2.17 deterministic fallback"],
            request_id=context.request_id,
            processing_time_ms=0,
        )

    def _render_prompt(self, context: IntelligenceContext) -> str:
        """
        渲染动机分析 Prompt

        Args:
            context: 输入上下文

        Returns:
            渲染后的 Prompt 字符串
        """
        # 获取目标角色信息
        target_character = (
            context.target_characters[0] if context.target_characters else "unknown"
        )

        # 使用 PromptResolver 渲染模板
        return self.prompts.render(
            "motivation",
            {
                "target_character": target_character,
                "world_snapshot": context.world_snapshot.model_dump(),
                "narrative_context": context.narrative_context.model_dump(),
                "enhancement_result": context.enhancement_result.model_dump(),
            },
        )

    def _extract_confidence(self, structured: Any) -> float:
        """
        从结构化输出中提取置信度

        Args:
            structured: 验证后的结构化数据

        Returns:
            置信度分数 (0.0-1.0)
        """
        # 尝试从 motivation_deep_analysis 中提取 confidence
        motivation_data = getattr(structured, "motivation_deep_analysis", None)
        if motivation_data and isinstance(motivation_data, dict):
            # 检查 evolution.confidence
            evolution = motivation_data.get("evolution", {})
            if isinstance(evolution, dict) and "confidence" in evolution:
                return float(evolution["confidence"])
        # 默认置信度
        return 0.7

    def _compute_validation_status(self, scores: EvaluationScores) -> ValidationStatus:
        """
        根据评估分数计算验证状态

        Args:
            scores: 评估分数

        Returns:
            ValidationStatus 枚举值
        """
        # 如果幻觉检测分数过高或一致性过低，标记为 WARNING
        if scores.hallucination > 0.5 or scores.consistency < 0.5:
            return ValidationStatus.WARNING
        # 如果连贯性极低，标记为 FAILED
        if scores.coherence < 0.2:
            return ValidationStatus.FAILED
        return ValidationStatus.PASSED

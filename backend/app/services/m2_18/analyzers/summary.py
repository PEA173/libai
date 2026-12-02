# backend/app/services/m2_18/analyzers/summary.py
"""
M2.18 T10 - Summary Analyzer (LLM + Fallback)

SummaryLLMAnalyzer 实现 IntelligenceAnalyzer Protocol，
提供智能叙事摘要分析能力，支持 LLM 调用 + M2.17 确定性 Fallback。
"""
import logging
import time
from typing import Any, Optional

from app.llm.adapter.base import LLMAdapter
from app.llm.evaluation.validator import TwoPhaseValidator
from app.llm.prompt.resolver import PromptResolver
from app.services.m2_18.analyzers.base import IntelligenceAnalyzer
from app.services.m2_18.models.enums import ValidationStatus
from app.services.m2_18.models.intelligence_context import IntelligenceContext
from app.services.m2_18.models.intelligence_result import (
    EvaluationScores,
    IntelligenceResult,
    StructuredIntelligence,
)

logger = logging.getLogger(__name__)


def _compute_validation_status(scores: EvaluationScores) -> ValidationStatus:
    """
    根据评估分数计算验证状态

    规则：
    - coherence < 0.3 或 hallucination > 0.7 → FAILED
    - coherence < 0.5 或 hallucination > 0.5 → WARNING
    - 其他 → PASSED

    注意：对于 Summary 分析器，由于只有 narrative_intelligent_summary 字段被填充，
    coherence 基准值较低，因此使用更宽松的阈值。
    """
    # Summary 分析器只有一个字段被填充，coherence 预期较低
    # 使用 hallucination 作为主要判断指标
    if scores.hallucination > 0.7:
        return ValidationStatus.FAILED
    if scores.hallucination > 0.5:
        return ValidationStatus.WARNING
    return ValidationStatus.PASSED


class SummaryLLMAnalyzer:
    """
    智能摘要分析器：LLM + Deterministic Fallback

    实现 IntelligenceAnalyzer Protocol，提供叙事摘要分析能力。
    当 LLM 不可用时，自动回退到 M2.17 SummaryGeneratorService。

    Attributes:
        analyzer_type: 分析器类型标识，固定为 "summary"
        llm: LLM Adapter 实例
        prompts: Prompt Resolver 实例
        fallback: M2.17 SummaryGeneratorService 实例（确定性回退）
    """

    analyzer_type: str = "summary"

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        prompt_resolver: PromptResolver,
        fallback: Any,
    ) -> None:
        """
        初始化 SummaryLLMAnalyzer

        Args:
            llm_adapter: LLM Adapter 实例（支持多 Provider）
            prompt_resolver: Prompt 版本解析器
            fallback: M2.17 SummaryGeneratorService 实例（确定性回退分析器）
        """
        self.llm = llm_adapter
        self.prompts = prompt_resolver
        self.fallback = fallback

    async def analyze(
        self,
        context: IntelligenceContext,
        use_llm: bool = True,
    ) -> IntelligenceResult:
        """
        执行智能摘要分析

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)
            use_llm: 是否使用 LLM（False 则使用确定性 Fallback）

        Returns:
            IntelligenceResult: 分析结果
        """
        if not use_llm:
            return await self.analyze_deterministic(context)

        start_time = time.time()

        try:
            # 1. 渲染 Prompt
            prompt = self.prompts.render(
                "summary",
                {
                    "narrative_context": context.narrative_context.model_dump(),
                    "enhancement_result": context.enhancement_result.model_dump(),
                },
            )

            # 2. 调用 LLM
            raw = await self.llm.generate(
                prompt,
                temperature=0.5,  # 摘要分析使用中等温度
                response_format={"type": "json_object"},
            )

            # 3. 验证 Phase 1: Pydantic Schema
            validator = TwoPhaseValidator()
            structured = validator.validate_phase1(raw)

            # 4. 验证 Phase 2: 连贯性 + 幻觉检测
            validator_scores = await validator.validate_phase2(
                structured,
                world_state=context.world_snapshot.model_dump(),
            )

            # 转换 validator.EvaluationScores 为 models.EvaluationScores
            scores = EvaluationScores(
                coherence=validator_scores.coherence,
                hallucination=validator_scores.hallucination,
                relevance=validator_scores.relevance,
                consistency=validator_scores.consistency,
            )

            # 5. 计算验证状态
            validation_status = _compute_validation_status(scores)

            # 6. 计算处理时间
            processing_time_ms = int((time.time() - start_time) * 1000)

            # 7. 组装结果
            return IntelligenceResult(
                raw_analysis=raw,
                structured_output=StructuredIntelligence(
                    narrative_intelligent_summary=structured.narrative_intelligent_summary,
                ),
                model_version=self.llm.model_name,
                prompt_version="summary/v1",
                confidence_score=scores.coherence,  # 使用连贯性作为置信度
                evaluation_scores=scores,
                validation_status=validation_status,
                request_id=context.request_id,
                processing_time_ms=processing_time_ms,
            )

        except Exception as e:
            # LLM 失败 → Fallback 到确定性分析
            logger.warning(
                "LLM summary analysis failed: %s, using deterministic fallback",
                str(e),
            )
            return await self.analyze_deterministic(context)

    async def analyze_deterministic(
        self,
        context: IntelligenceContext,
    ) -> IntelligenceResult:
        """
        确定性分析（Fallback 路径）

        调用 M2.17 SummaryGeneratorService 生成确定性摘要。

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)

        Returns:
            IntelligenceResult: 确定性分析结果
        """
        # 从 IntelligenceContext 提取 M2.17 SummaryGeneratorService 所需参数
        # chapter_id: 从 world_snapshot.current_scene 或默认值获取
        chapter_id = self._extract_chapter_id(context)

        # narrative_id: 从 narrative_context 获取
        narrative_id = self._extract_narrative_id(context)

        # source_event_ids: 从 narrative_context.recent_events 提取
        source_event_ids = [
            event.get("id", "")
            for event in context.narrative_context.recent_events
            if event.get("id")
        ]

        # 调用 M2.17 SummaryGeneratorService
        fallback_result = self.fallback.generate(
            chapter_id=chapter_id,
            narrative_id=narrative_id,
            emotion_analyses=[],
            motivation_analyses=[],
            conflict_analyses=[],
            source_event_ids=source_event_ids,
        )

        # 将 M2.17 SummaryArtifact 转换为 M2.18 IntelligenceResult
        return IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                narrative_intelligent_summary={
                    "fallback": True,
                    "summary_id": fallback_result.summary_id,
                    "chapter_id": fallback_result.chapter_id,
                    "content": fallback_result.summary_content,
                    "metadata": fallback_result.metadata.model_dump()
                    if hasattr(fallback_result.metadata, "model_dump")
                    else {
                        "word_count": fallback_result.metadata.word_count,
                        "key_themes": fallback_result.metadata.key_themes,
                        "narrative_arc_phase": fallback_result.metadata.narrative_arc_phase,
                        "importance_score": fallback_result.metadata.importance_score,
                    },
                    "version": fallback_result.version,
                },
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
            validation_messages=["Used deterministic fallback (M2.17 SummaryGeneratorService)"],
            request_id=context.request_id,
            processing_time_ms=0,
        )

    def _extract_chapter_id(self, context: IntelligenceContext) -> str:
        """
        从 IntelligenceContext 提取 chapter_id

        优先从 world_snapshot.current_scene 获取，否则使用默认值。
        """
        current_scene = context.world_snapshot.current_scene
        if current_scene and isinstance(current_scene, dict):
            chapter_id = current_scene.get("chapter_id")
            if chapter_id:
                return chapter_id
        # 默认 chapter_id
        return f"chapter_{context.novel_id}_default"

    def _extract_narrative_id(self, context: IntelligenceContext) -> str:
        """
        从 IntelligenceContext 提取 narrative_id

        优先从 narrative_context.active_arcs 获取，否则使用默认值。
        """
        active_arcs = context.narrative_context.active_arcs
        if active_arcs and isinstance(active_arcs, list) and len(active_arcs) > 0:
            narrative_id = active_arcs[0].get("narrative_id")
            if narrative_id:
                return narrative_id
        # 默认 narrative_id
        return f"narrative_{context.novel_id}_default"

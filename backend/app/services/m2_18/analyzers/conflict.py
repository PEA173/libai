# backend/app/services/m2_18/analyzers/conflict.py
"""
M2.18 T9 - Conflict Analyzer (LLM + Fallback)

ConflictLLMAnalyzer 实现 IntelligenceAnalyzer Protocol，
提供冲突升级建议分析能力，支持 LLM 调用 + M2.17 确定性 Fallback。
"""
import logging
import time
from typing import Any

from app.services.m2_18.analyzers.base import IntelligenceAnalyzer
from app.services.m2_18.models.intelligence_context import IntelligenceContext
from app.services.m2_18.models.intelligence_result import (
    IntelligenceResult,
    StructuredIntelligence,
    EvaluationScores,
)
from app.services.m2_18.models.enums import ValidationStatus
from app.llm.adapter.base import LLMAdapter
from app.llm.prompt.resolver import PromptResolver
from app.llm.evaluation.validator import TwoPhaseValidator

logger = logging.getLogger(__name__)


class ConflictLLMAnalyzer:
    """
    冲突分析器：LLM + Deterministic Fallback

    实现 IntelligenceAnalyzer Protocol，提供冲突升级建议分析。
    当 LLM 不可用或调用失败时，自动 Fallback 到 M2.17 确定性分析器。

    Attributes:
        analyzer_type: 分析器类型标识，固定为 "conflict"
        llm: LLM Adapter 实例
        prompts: Prompt Resolver 实例
        fallback: M2.17 ConflictAnalyzerService 实例
    """

    analyzer_type = "conflict"

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        prompt_resolver: PromptResolver,
        fallback: Any,  # M2.17 ConflictAnalyzerService
    ) -> None:
        """
        初始化 ConflictLLMAnalyzer

        Args:
            llm_adapter: LLM Adapter 实例，用于调用 LLM API
            prompt_resolver: Prompt Resolver 实例，用于渲染 Prompt 模板
            fallback: M2.17 ConflictAnalyzerService 实例，作为 Fallback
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
        执行冲突分析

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
                "conflict",
                {
                    "world_snapshot": context.world_snapshot.model_dump(),
                    "narrative_context": context.narrative_context.model_dump(),
                    "enhancement_result": context.enhancement_result.model_dump(),
                },
            )

            # 2. 调用 LLM
            raw = await self.llm.generate(
                prompt,
                temperature=0.5,  # 冲突分析需要中等温度，平衡创造性与一致性
                response_format={"type": "json_object"},
            )

            # 3. 验证 Phase 1: Pydantic Schema 验证
            validator = TwoPhaseValidator()
            structured = validator.validate_phase1(raw)

            # 4. 验证 Phase 2: 连贯性 + 幻觉检测
            world_state_dict = context.world_snapshot.model_dump()
            validator_scores = await validator.validate_phase2(structured, world_state_dict)
            
            # 转换 validator 的 EvaluationScores 为 intelligence_result 的 EvaluationScores
            scores = EvaluationScores(
                coherence=validator_scores.coherence,
                hallucination=validator_scores.hallucination,
                relevance=validator_scores.relevance,
                consistency=validator_scores.consistency,
            )

            # 5. 计算处理时间
            processing_time_ms = int((time.time() - start_time) * 1000)

            # 6. 组装结果
            return IntelligenceResult(
                raw_analysis=raw,
                structured_output=StructuredIntelligence(
                    conflict_escalation_paths=structured.conflict_escalation_paths,
                ),
                model_version=self.llm.model_name,
                prompt_version="conflict/v1",
                confidence_score=self._extract_confidence(structured),
                evaluation_scores=scores,
                validation_status=self._compute_validation_status(scores),
                request_id=context.request_id,
                processing_time_ms=processing_time_ms,
            )

        except Exception as e:
            # LLM 失败 → Fallback 到确定性分析
            logger.warning(f"LLM conflict analysis failed: {e}, using fallback")
            return await self.analyze_deterministic(context)

    async def analyze_deterministic(
        self,
        context: IntelligenceContext,
    ) -> IntelligenceResult:
        """
        确定性分析（Fallback 路径）

        调用 M2.17 ConflictAnalyzerService 执行基于规则的冲突分析。

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)

        Returns:
            IntelligenceResult: 确定性分析结果
        """
        # 从 IntelligenceContext 提取 M2.17 所需的参数
        narrative_result = context.narrative_result if context.narrative_result else {}
        event_graph = {
            "events": context.world_snapshot.events,
            "characters": context.world_snapshot.characters,
        }

        # 调用 M2.17 确定性分析器
        fallback_result = self.fallback.analyze(
            narrative_result=narrative_result,
            event_graph=event_graph,
        )

        # 将 M2.17 结果转换为 M2.18 IntelligenceResult
        return IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                conflict_escalation_paths=[
                    {
                        "conflict_id": getattr(conflict, "conflict_id", "unknown"),
                        "conflict_type": getattr(conflict, "conflict_type", "unknown"),
                        "participants": getattr(conflict, "participants", []),
                        "intensity": getattr(conflict, "intensity", 0.5),
                    }
                    for conflict in fallback_result
                ] if fallback_result else [],
            ),
            model_version="m2_17_deterministic",
            prompt_version="n/a",
            confidence_score=0.5,
            evaluation_scores=EvaluationScores(
                coherence=1.0,
                hallucination=0.0,
                relevance=1.0,
                consistency=1.0,
            ),
            validation_status=ValidationStatus.PASSED,
            validation_messages=["Used deterministic fallback"],
            request_id=context.request_id,
            processing_time_ms=0,
        )

    def _extract_confidence(self, structured: Any) -> float:
        """
        从结构化输出中提取置信度

        Args:
            structured: Phase 1 验证通过的结构化数据

        Returns:
            float: 置信度分数 0-1
        """
        if structured.conflict_escalation_paths:
            # 从 escalation_paths 的 character_alignment 计算平均置信度
            alignments = [
                path.get("character_alignment", 0.5)
                for path in structured.conflict_escalation_paths
                if isinstance(path, dict)
            ]
            if alignments:
                return sum(alignments) / len(alignments)
        return 0.5

    def _compute_validation_status(self, scores: EvaluationScores) -> ValidationStatus:
        """
        根据评估分数计算验证状态

        Args:
            scores: 评估分数

        Returns:
            ValidationStatus: 验证状态
        """
        # 如果幻觉检测分数过高或连贯性过低，返回 WARNING
        if scores.hallucination > 0.5 or scores.coherence < 0.3:
            return ValidationStatus.WARNING
        return ValidationStatus.PASSED

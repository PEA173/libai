# backend/app/llm/evaluation/validator.py
"""两阶段验证器 - Phase 1: Pydantic Schema 验证, Phase 2: 幻觉检测"""
import json
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class IntelligenceValidationError(Exception):
    """LLM 输出验证错误"""
    pass


class StructuredIntelligence(BaseModel):
    """
    结构化分析输出 (Phase 1 验证目标)
    
    对应 M2.18 IntelligenceResult 的结构化部分
    """
    model_config = ConfigDict(
        extra="forbid",  # 禁止额外字段，确保 Schema 严格校验
        json_schema_extra={
            "description": "M2.18 LLM 分析器结构化输出"
        }
    )

    emotion_deep_analysis: Optional[dict[str, Any]] = Field(
        default=None,
        description="深度情感分析结果"
    )
    motivation_deep_analysis: Optional[dict[str, Any]] = Field(
        default=None,
        description="动机推理增强结果"
    )
    conflict_escalation_paths: Optional[list[dict[str, Any]]] = Field(
        default=None,
        description="冲突升级建议路径"
    )
    narrative_intelligent_summary: Optional[dict[str, Any]] = Field(
        default=None,
        description="智能叙事摘要"
    )


class EvaluationScores(BaseModel):
    """
    评估分数 (Phase 2 输出)
    
    所有分数范围 0.0-1.0
    """
    coherence: float = Field(default=0.0, ge=0.0, le=1.0, description="连贯性分数 (高=好)")
    hallucination: float = Field(default=0.0, ge=0.0, le=1.0, description="幻觉检测分数 (低=好)")
    relevance: float = Field(default=0.0, ge=0.0, le=1.0, description="相关性分数 (高=好)")
    consistency: float = Field(default=0.0, ge=0.0, le=1.0, description="与 World State 一致性 (高=好)")


class TwoPhaseValidator:
    """
    两阶段验证 (Q3)
    
    Phase 1: Pydantic Schema 验证 (同步)
        - JSON 解析
        - 类型检查
        - 必填字段验证
        - 数值范围检查
    
    Phase 2: 连贯性 + 幻觉检测 (可扩展为异步)
        - 连贯性检查
        - 幻觉检测 (对比 World State)
        - 相关性评分
        - 一致性检查
    """

    def validate_phase1(self, raw: str) -> StructuredIntelligence:
        """
        Phase 1: JSON 解析 + Pydantic 强校验
        
        Args:
            raw: LLM 返回的原始 JSON 字符串
            
        Returns:
            StructuredIntelligence: 验证通过的结构化数据
            
        Raises:
            IntelligenceValidationError: JSON 解析失败或 Schema 验证失败
        """
        try:
            # 1. JSON 解析
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise IntelligenceValidationError(f"JSON 解析失败: {e}")

        try:
            # 2. Pydantic Schema 强校验
            structured = StructuredIntelligence(**data)
            return structured
        except ValidationError as e:
            raise IntelligenceValidationError(f"Schema 验证失败: {e}")

    async def validate_phase2(
        self,
        structured: StructuredIntelligence,
        world_state: Optional[dict[str, Any]] = None
    ) -> EvaluationScores:
        """
        Phase 2: 连贯性 + 幻觉检测
        
        v1 实现:
        - 幻觉检测仅检查角色名称是否存在于 World State
        - 连贯性检查基于字段完整性
        
        Args:
            structured: Phase 1 验证通过的结构化数据
            world_state: World State 快照 (用于幻觉检测)
            
        Returns:
            EvaluationScores: 评估分数
        """
        # 1. 连贯性检查 (基于字段填充完整性)
        coherence = self._check_coherence(structured)

        # 2. 幻觉检测 (对比 World State)
        hallucination = self._detect_hallucination(structured, world_state)

        # 3. 相关性评分 (基于字段非空比例)
        relevance = self._score_relevance(structured)

        # 4. 一致性检查 (基于幻觉检测的反向)
        consistency = 1.0 - hallucination

        return EvaluationScores(
            coherence=coherence,
            hallucination=hallucination,
            relevance=relevance,
            consistency=consistency
        )

    def _check_coherence(self, structured: StructuredIntelligence) -> float:
        """
        连贯性检查
        
        基于已填充字段的比例和结构完整性
        """
        fields = [
            structured.emotion_deep_analysis,
            structured.motivation_deep_analysis,
            structured.conflict_escalation_paths,
            structured.narrative_intelligent_summary,
        ]
        filled = sum(1 for f in fields if f is not None)
        # 基础连贯性 = 填充字段比例
        return filled / len(fields)

    def _detect_hallucination(
        self,
        structured: StructuredIntelligence,
        world_state: Optional[dict[str, Any]]
    ) -> float:
        """
        幻觉检测 v1
        
        检查角色名称是否存在于 World State 中。
        返回 0-1 分数，0 = 无幻觉，1 = 严重幻觉
        """
        if world_state is None:
            # 无 World State 时跳过幻觉检测
            return 0.0

        hallucination_scores = []
        characters = world_state.get("characters", {})

        # 检查 emotion_deep_analysis 中引用的角色
        if structured.emotion_deep_analysis:
            emotion_chars = self._extract_character_refs(structured.emotion_deep_analysis)
            for char_id in emotion_chars:
                if char_id not in characters:
                    hallucination_scores.append(0.8)  # 高幻觉分

        # 检查 motivation_deep_analysis 中引用的角色
        if structured.motivation_deep_analysis:
            motivation_chars = self._extract_character_refs(structured.motivation_deep_analysis)
            for char_id in motivation_chars:
                if char_id not in characters:
                    hallucination_scores.append(0.8)

        # 检查 conflict_escalation_paths 中引用的角色
        if structured.conflict_escalation_paths:
            for path in structured.conflict_escalation_paths:
                path_chars = self._extract_character_refs(path)
                for char_id in path_chars:
                    if char_id not in characters:
                        hallucination_scores.append(0.6)

        if not hallucination_scores:
            return 0.0
        return sum(hallucination_scores) / len(hallucination_scores)

    def _score_relevance(self, structured: StructuredIntelligence) -> float:
        """
        相关性评分
        
        基于非空字段比例 (简化实现)
        """
        fields = [
            structured.emotion_deep_analysis,
            structured.motivation_deep_analysis,
            structured.conflict_escalation_paths,
            structured.narrative_intelligent_summary,
        ]
        filled = sum(1 for f in fields if f is not None)
        return filled / len(fields)

    def _extract_character_refs(self, data: Any) -> set[str]:
        """
        从数据中提取角色引用
        
        递归搜索可能包含角色 ID 的字段
        """
        refs = set()

        if isinstance(data, dict):
            # 检查常见的角色引用字段
            for key in ["character_id", "character", "target", "source", "involved_characters"]:
                if key in data and isinstance(data[key], str):
                    refs.add(data[key])
            # 递归搜索嵌套结构
            for value in data.values():
                refs.update(self._extract_character_refs(value))
        elif isinstance(data, list):
            for item in data:
                refs.update(self._extract_character_refs(item))

        return refs

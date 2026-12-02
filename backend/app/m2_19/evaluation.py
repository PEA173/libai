# backend/app/m2_19/evaluation.py
"""
M2.19 Multi-Factor Evaluation — 多因素复合评分引擎

提供对候选情节的四维评分：
- 叙事连贯性 (Narrative Coherence)
- 角色一致性 (Character Alignment)
- 冲突潜力 (Conflict Potential)
- 情感冲击力 (Emotion Impact)
"""
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.plot_score import PlotScore
from app.m2_19.adapters.intelligence_adapter import (
    PlotEngineContext,
    EmotionContext,
    ConflictContext,
    MotivationContext,
    NarrativeContext,
)


class MultiFactorEvaluation:
    """
    多因素复合评分引擎

    评估候选情节并根据综合评分降序排序。
    """

    def evaluate(
        self,
        candidates: list[PlotCandidate],
        context: PlotEngineContext,
    ) -> list[PlotCandidate]:
        """
        评估候选情节列表并返回按综合评分排序的结果。

        Args:
            candidates: 待评估的候选情节列表
            context: 情节引擎上下文，包含情感/动机/冲突/叙事信息

        Returns:
            按综合评分降序排列的候选情节列表
        """
        scored = []
        for candidate in candidates:
            score = self._compute_score(candidate, context)
            candidate.score = score
            scored.append(candidate)

        # 按综合评分降序排序
        scored.sort(key=lambda c: c.score.overall if c.score else 0, reverse=True)
        return scored

    def _compute_score(
        self, candidate: PlotCandidate, context: PlotEngineContext
    ) -> PlotScore:
        """
        计算单个候选情节的四维评分。

        Args:
            candidate: 候选情节
            context: 情节引擎上下文

        Returns:
            PlotScore 四维评分结果
        """
        narrative = self._score_narrative_coherence(
            candidate.description, context.narrative
        )
        character = self._score_character_alignment(
            candidate.description, context.motivation
        )
        conflict = self._score_conflict_potential(candidate.description, context.conflict)
        emotion = self._score_emotion_impact(candidate.description, context.emotion)

        return PlotScore(
            narrative_coherence=narrative,
            character_alignment=character,
            conflict_potential=conflict,
            emotion_impact=emotion,
        )

    def _score_narrative_coherence(self, description: str, narrative: NarrativeContext) -> float:
        """
        评估叙事连贯性评分。

        检查描述与叙事主题的对齐程度，以及当前叙事阶段的匹配度。

        Args:
            description: 情节描述文本
            narrative: 叙事上下文

        Returns:
            [0.0, 1.0] 之间的连贯性评分
        """
        score = 0.5
        desc_lower = description.lower()

        # 主题对齐检查
        for theme in narrative.themes:
            if theme.lower() in desc_lower:
                score += 0.15

        # 阶段对齐检查 - 上升行动阶段与发现/揭示类动作匹配
        if narrative.current_phase == "rising_action" and any(
            w in desc_lower for w in ["discover", "reveal", "confront", "escalat"]
        ):
            score += 0.2

        return min(score, 1.0)

    def _score_character_alignment(
        self, description: str, motivation: MotivationContext
    ) -> float:
        """
        评估角色一致性评分。

        检查描述与角色动机、隐藏欲望的对齐程度。

        Args:
            description: 情节描述文本
            motivation: 动机上下文

        Returns:
            [0.0, 1.0] 之间的一致性评分
        """
        score = 0.5
        desc_lower = description.lower()

        # 隐藏欲望对齐
        if motivation.hidden_desire and motivation.hidden_desire.lower() in desc_lower:
            score += 0.2

        # 推断动机对齐
        if motivation.inferred_motivation and motivation.inferred_motivation.lower() in desc_lower:
            score += 0.15

        # 动机冲突加分
        if motivation.motivation_conflict and any(
            w in desc_lower for w in ["struggle", "conflict", "torn", "choice"]
        ):
            score += 0.1

        return min(score, 1.0)

    def _score_conflict_potential(
        self, description: str, conflict: ConflictContext
    ) -> float:
        """
        评估冲突潜力评分。

        基于下一阶段概率和描述中的冲突关键词计算。

        Args:
            description: 情节描述文本
            conflict: 冲突上下文

        Returns:
            [0.0, 1.0] 之间的冲突潜力评分
        """
        score = conflict.next_phase_probability * 0.7

        desc_lower = description.lower()
        if any(w in desc_lower for w in ["confront", "betray", "reveal", "accuse", "challenge"]):
            score += 0.2

        return min(score, 1.0)

    def _score_emotion_impact(self, description: str, emotion: EmotionContext) -> float:
        """
        评估情感冲击力评分。

        检查描述中的情感关键词与主导情感的匹配度。

        Args:
            description: 情节描述文本
            emotion: 情感上下文

        Returns:
            [0.0, 1.0] 之间的情感冲击力评分
        """
        score = 0.5
        desc_lower = description.lower()

        # 主导情感匹配
        if emotion.dominant_emotion and emotion.dominant_emotion.lower() in desc_lower:
            score += 0.2

        # 情感关键词检查
        emotional_keywords = [
            "anger", "rage", "fear", "joy", "grief", "love", "hate", "trust", "betrayal",
        ]
        for keyword in emotional_keywords:
            if keyword in desc_lower:
                score += 0.05

        return min(score, 1.0)

# backend/tests/m2_19/test_evaluation.py
"""
M2.19 Task 6: Multi-Factor Evaluation — 多因素复合评分引擎测试
"""
import pytest
from app.m2_19.evaluation import MultiFactorEvaluation
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.plot_score import PlotScore
from app.m2_19.adapters.intelligence_adapter import (
    PlotEngineContext,
    EmotionContext,
    MotivationContext,
    ConflictContext,
    NarrativeContext,
)


class TestMultiFactorEvaluation:
    """MultiFactorEvaluation 复合评分引擎测试类"""

    def test_scores_candidates(self):
        """测试候选情节评分与排序功能"""
        evaluator = MultiFactorEvaluation()

        candidates = [
            PlotCandidate(
                id="c1",
                title="Reveal Betrayal",
                description="A discovers B's betrayal through a hidden letter.",
                source_intelligence_id="req_001",
            ),
            PlotCandidate(
                id="c2",
                title="Sudden Peace",
                description="Everyone suddenly becomes friends without reason.",
                source_intelligence_id="req_001",
            ),
        ]

        context = PlotEngineContext(
            request_id="req_001",
            emotion=EmotionContext(
                anger=0.8,
                trust=0.2,
                fear=0.3,
                dominant_emotion="anger",
                trajectory_direction="escalating",
            ),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="seek_justice",
                hidden_desire="revenge",
                motivation_conflict=True,
            ),
            conflict=ConflictContext(
                current_phase="escalation",
                next_phase_probability=0.7,
                trigger_conditions=["betrayal_revealed"],
                escalation_paths=[],
            ),
            narrative=NarrativeContext(
                summary="Betrayal discovered",
                themes=["betrayal", "trust"],
                character_arcs={},
                current_phase="rising_action",
            ),
        )

        scored = evaluator.evaluate(candidates, context)

        assert len(scored) == 2
        assert scored[0].score is not None
        assert 0 <= scored[0].score.overall <= 1
        # 第一个候选情节应该得分更高 (与愤怒/背叛主题对齐)
        assert scored[0].score.overall > scored[1].score.overall

    def test_narrative_coherence_scoring(self):
        """测试叙事连贯性内部评分方法"""
        evaluator = MultiFactorEvaluation()

        score = evaluator._score_narrative_coherence(
            "A confronts B about betrayal",
            NarrativeContext(
                summary="Betrayal discovered",
                themes=["betrayal"],
                character_arcs={},
                current_phase="rising_action",
            ),
        )
        assert score > 0.5  # 应该与背叛主题对齐

    def test_character_alignment_scoring(self):
        """测试角色一致性内部评分方法"""
        evaluator = MultiFactorEvaluation()

        score = evaluator._score_character_alignment(
            "A seeks revenge on B",
            MotivationContext(
                character_id="char_001",
                inferred_motivation="seek_justice",
                hidden_desire="revenge",
                motivation_conflict=True,
            ),
        )
        assert score > 0.6  # 应该与复仇欲望对齐

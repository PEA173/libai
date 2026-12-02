# backend/tests/m2_19/test_rule_engine.py
"""
M2.19 Task 3: Rule Constraint Engine — 单元测试

验证 PlotConstraintEngine 能够根据 PlotEngineContext 确定性生成约束空间。
"""
import pytest
from app.m2_19.rule_engine import PlotConstraintEngine
from app.m2_19.adapters.intelligence_adapter import (
    PlotEngineContext, EmotionContext, MotivationContext,
    ConflictContext, NarrativeContext
)


class TestPlotConstraintEngine:
    """PlotConstraintEngine 测试套件"""

    def test_high_anger_generates_conflict_rule(self):
        """高愤怒值应生成 conflict_escalation 规则"""
        engine = PlotConstraintEngine()
        context = PlotEngineContext(
            request_id="req_001",
            emotion=EmotionContext(
                anger=0.8, trust=0.2, fear=0.3,
                dominant_emotion="anger", trajectory_direction="escalating"
            ),
            motivation=MotivationContext(
                character_id="char_001", inferred_motivation="seek_justice",
                hidden_desire="revenge", motivation_conflict=True
            ),
            conflict=ConflictContext(
                current_phase="escalation", next_phase_probability=0.7,
                trigger_conditions=["betrayal_revealed"], escalation_paths=[]
            ),
            narrative=NarrativeContext(
                summary="", themes=["betrayal"], character_arcs={},
                current_phase="rising_action"
            )
        )

        space = engine.compute_space(context)
        conflict_rules = space.get_rules_by_type("conflict_escalation")
        assert len(conflict_rules) > 0
        assert conflict_rules[0].probability >= 0.6

    def test_low_trust_generates_betrayal_rule(self):
        """低信任值应生成 betrayal 规则"""
        engine = PlotConstraintEngine()
        context = PlotEngineContext(
            request_id="req_002",
            emotion=EmotionContext(
                anger=0.3, trust=0.1, fear=0.5,
                dominant_emotion="fear", trajectory_direction="stable"
            ),
            motivation=MotivationContext(
                character_id="char_001", inferred_motivation="protect_self",
                hidden_desire="safety", motivation_conflict=False
            ),
            conflict=ConflictContext(
                current_phase="latent", next_phase_probability=0.4,
                trigger_conditions=[], escalation_paths=[]
            ),
            narrative=NarrativeContext(
                summary="", themes=["suspense"], character_arcs={},
                current_phase="setup"
            )
        )

        space = engine.compute_space(context)
        betrayal_rules = space.get_rules_by_type("betrayal")
        assert len(betrayal_rules) > 0

    def test_multiple_rules_for_complex_emotions(self):
        """复杂情感组合应生成多条规则 (>=3)"""
        engine = PlotConstraintEngine()
        context = PlotEngineContext(
            request_id="req_003",
            emotion=EmotionContext(
                anger=0.6, trust=0.4, fear=0.7,
                dominant_emotion="fear", trajectory_direction="escalating"
            ),
            motivation=MotivationContext(
                character_id="char_001", inferred_motivation="protect_self",
                hidden_desire="revenge", motivation_conflict=True
            ),
            conflict=ConflictContext(
                current_phase="escalation", next_phase_probability=0.8,
                trigger_conditions=["betrayal_revealed", "alliance_broken"],
                escalation_paths=[]
            ),
            narrative=NarrativeContext(
                summary="", themes=["betrayal", "revenge"], character_arcs={},
                current_phase="rising_action"
            )
        )

        space = engine.compute_space(context)
        assert len(space.rules) >= 3  # conflict_escalation + betrayal + confrontation

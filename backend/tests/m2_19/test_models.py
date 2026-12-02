# backend/tests/m2_19/test_models.py
"""
M2.19 Plot Domain Models — 全面测试

测试 PlotScore, PlotCandidate, PlotPlan, ConstraintSpace 的
Pydantic v2 领域模型行为。
"""
import pytest
from datetime import datetime

from app.m2_19.models.plot_candidate import PlotCandidate, CharacterImpact
from app.m2_19.models.plot_plan import (
    PlotPlan,
    PlotArc,
    ChapterPlan,
    TurningPoint,
    PlotPlanStatus,
)
from app.m2_19.models.plot_score import PlotScore
from app.m2_19.models.constraint_space import ConstraintSpace, PlotRule


class TestPlotScore:
    """PlotScore 模型测试"""

    def test_plot_score_valid_range(self):
        """验证分数在有效范围内可正常创建"""
        score = PlotScore(
            narrative_coherence=0.85,
            character_alignment=0.75,
            conflict_potential=0.90,
            emotion_impact=0.80,
            overall=0.825,
        )
        assert score.overall == pytest.approx(0.825)
        assert 0 <= score.narrative_coherence <= 1

    def test_plot_score_auto_compute_overall(self):
        """未提供 overall 时自动计算平均值"""
        score = PlotScore(
            narrative_coherence=0.8,
            character_alignment=0.8,
            conflict_potential=0.8,
            emotion_impact=0.8,
        )
        assert score.overall == pytest.approx(0.8)

    def test_plot_score_auto_compute_weighted(self):
        """验证不同分数时的自动计算结果"""
        score = PlotScore(
            narrative_coherence=1.0,
            character_alignment=0.0,
            conflict_potential=0.5,
            emotion_impact=0.5,
        )
        expected = (1.0 + 0.0 + 0.5 + 0.5) / 4
        assert score.overall == pytest.approx(expected)

    def test_plot_score_boundary_values(self):
        """边界值测试: 0.0 和 1.0"""
        score = PlotScore(
            narrative_coherence=0.0,
            character_alignment=1.0,
            conflict_potential=0.0,
            emotion_impact=1.0,
        )
        assert score.overall == pytest.approx(0.5)

    def test_plot_score_reject_out_of_range(self):
        """超出范围的分数应被拒绝"""
        with pytest.raises(Exception):
            PlotScore(narrative_coherence=1.5)

        with pytest.raises(Exception):
            PlotScore(character_alignment=-0.1)

    def test_plot_score_extra_forbid(self):
        """验证 extra='forbid' 配置生效"""
        with pytest.raises(Exception):
            PlotScore(narrative_coherence=0.5, unknown_field="should_fail")

    def test_plot_score_model_dump(self):
        """验证 model_dump() 正常工作 (Pydantic v2 API)"""
        score = PlotScore(
            narrative_coherence=0.7,
            character_alignment=0.6,
            conflict_potential=0.8,
            emotion_impact=0.9,
        )
        data = score.model_dump()
        assert isinstance(data, dict)
        assert "overall" in data
        assert data["narrative_coherence"] == 0.7


class TestPlotCandidate:
    """PlotCandidate 模型测试"""

    def test_candidate_creation(self, mock_intelligence_result):
        """使用 mock_intelligence_result fixture 创建候选情节"""
        candidate = PlotCandidate(
            id="cand_001",
            title="Reveal Betrayal",
            description="Character A discovers B's betrayal publicly.",
            character_impacts=[
                CharacterImpact(
                    character_id="char_001", trust_change=-50, anger_change=30
                )
            ],
            expected_conflict_growth=0.7,
            source_intelligence_id=mock_intelligence_result.request_id,
        )
        assert candidate.title == "Reveal Betrayal"
        assert len(candidate.character_impacts) == 1

    def test_character_impact_defaults(self):
        """CharacterImpact 默认值测试"""
        impact = CharacterImpact(character_id="char_001")
        assert impact.trust_change == 0.0
        assert impact.anger_change == 0.0
        assert impact.motivation_alignment == 0.5

    def test_character_impact_range_validation(self):
        """CharacterImpact 范围校验"""
        with pytest.raises(Exception):
            CharacterImpact(character_id="char_001", trust_change=150)

        with pytest.raises(Exception):
            CharacterImpact(character_id="char_001", anger_change=-150)

    def test_candidate_min_description_length(self):
        """描述长度最小值校验"""
        with pytest.raises(Exception):
            PlotCandidate(
                id="cand_002",
                title="Short",
                description="Too short",
                source_intelligence_id="req_001",
            )

    def test_candidate_extra_forbid(self):
        """验证 extra='forbid' 配置生效"""
        with pytest.raises(Exception):
            PlotCandidate(
                id="cand_003",
                title="Test",
                description="A valid description that is long enough.",
                source_intelligence_id="req_001",
                unknown_field="fail",
            )

    def test_candidate_with_score(self):
        """候选情节可附带评分"""
        score = PlotScore(
            narrative_coherence=0.8,
            character_alignment=0.7,
            conflict_potential=0.9,
            emotion_impact=0.6,
        )
        candidate = PlotCandidate(
            id="cand_004",
            title="With Score",
            description="A candidate that has a score attached to it.",
            source_intelligence_id="req_001",
            score=score,
        )
        assert candidate.score is not None
        assert candidate.score.overall > 0


class TestPlotPlan:
    """PlotPlan 模型测试"""

    def test_plan_lifecycle(self):
        """计划状态流转: draft -> accepted"""
        plan = PlotPlan(
            id="plan_001",
            title="Betrayal Arc",
            status=PlotPlanStatus.DRAFT,
            arc=PlotArc(
                chapters=[
                    ChapterPlan(
                        chapter_number=12,
                        title="Discovery",
                        description="A finds evidence",
                    )
                ],
                turning_points=[
                    TurningPoint(
                        chapter_number=12,
                        event="Evidence found",
                        impact="high",
                    )
                ],
            ),
        )
        assert plan.status == PlotPlanStatus.DRAFT
        plan.status = PlotPlanStatus.ACCEPTED
        assert plan.status == PlotPlanStatus.ACCEPTED

    def test_chapter_plan_validation(self):
        """章节计划校验"""
        with pytest.raises(Exception):
            ChapterPlan(chapter_number=0, title="Invalid", description="Number too low")

    def test_turning_point_impact_pattern(self):
        """转折点 impact 字段模式校验"""
        # 有效值
        for impact in ["low", "medium", "high"]:
            tp = TurningPoint(chapter_number=1, event="Test", impact=impact)
            assert tp.impact == impact

        # 无效值
        with pytest.raises(Exception):
            TurningPoint(chapter_number=1, event="Test", impact="extreme")

    def test_plan_timestamps(self):
        """计划自动设置时间戳"""
        plan = PlotPlan(id="plan_002", title="Timestamp Test")
        assert isinstance(plan.created_at, datetime)
        assert isinstance(plan.updated_at, datetime)

    def test_plan_default_status(self):
        """默认状态为 DRAFT"""
        plan = PlotPlan(id="plan_003", title="Default Status")
        assert plan.status == PlotPlanStatus.DRAFT

    def test_plan_extra_forbid(self):
        """验证 extra='forbid' 配置生效"""
        with pytest.raises(Exception):
            PlotPlan(id="plan_004", title="Test", unknown_field="fail")


class TestConstraintSpace:
    """ConstraintSpace 模型测试"""

    def test_constraint_space_rules(self):
        """规则列表创建与访问"""
        space = ConstraintSpace(
            rules=[
                PlotRule(
                    type="betrayal",
                    probability=0.8,
                    characters=["char_001", "char_002"],
                )
            ]
        )
        assert len(space.rules) == 1
        assert space.rules[0].probability == 0.8

    def test_get_rules_for_character(self):
        """按角色查询规则"""
        space = ConstraintSpace(
            rules=[
                PlotRule(
                    type="betrayal",
                    probability=0.8,
                    characters=["char_001", "char_002"],
                ),
                PlotRule(
                    type="alliance",
                    probability=0.5,
                    characters=["char_003"],
                ),
            ]
        )
        char_001_rules = space.get_rules_for_character("char_001")
        assert len(char_001_rules) == 1
        assert char_001_rules[0].type == "betrayal"

    def test_get_rules_by_type(self):
        """按类型查询规则"""
        space = ConstraintSpace(
            rules=[
                PlotRule(type="betrayal", probability=0.8),
                PlotRule(type="betrayal", probability=0.6),
                PlotRule(type="alliance", probability=0.5),
            ]
        )
        betrayal_rules = space.get_rules_by_type("betrayal")
        assert len(betrayal_rules) == 2

    def test_plot_rule_probability_range(self):
        """规则概率范围校验"""
        with pytest.raises(Exception):
            PlotRule(type="test", probability=1.5)

        with pytest.raises(Exception):
            PlotRule(type="test", probability=-0.1)

    def test_constraint_space_extra_forbid(self):
        """验证 extra='forbid' 配置生效"""
        with pytest.raises(Exception):
            ConstraintSpace(rules=[], unknown_field="fail")

    def test_empty_constraint_space(self):
        """空约束空间创建"""
        space = ConstraintSpace()
        assert space.rules == []
        assert space.character_ids == []
        assert space.world_snapshot_id is None

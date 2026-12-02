# backend/tests/m2_19/test_validator.py
"""
M2.19 CandidateValidator — 单元测试
"""
import pytest

from app.m2_19.validator import CandidateValidator
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.constraint_space import ConstraintSpace, PlotRule


class TestCandidateValidator:
    """CandidateValidator 测试套件"""

    def test_filters_invalid_candidates(self):
        """测试过滤掉违反硬约束的候选情节"""
        validator = CandidateValidator()

        space = ConstraintSpace(
            rules=[
                PlotRule(
                    type="confrontation",
                    probability=0.7,
                    characters=["char_001"],
                )
            ]
        )

        candidates = [
            PlotCandidate(
                id="c1",
                title="Valid Confrontation",
                description="A confronts B about betrayal evidence.",
                source_intelligence_id="req_001",
            ),
            PlotCandidate(
                id="c2",
                title="Invalid World Mutation",
                description="A suddenly gains superpower and flies.",
                source_intelligence_id="req_001",
            ),
        ]

        valid = validator.validate(candidates, space)
        assert len(valid) == 1
        assert valid[0].id == "c1"

    def test_empty_candidates_returns_empty(self):
        """测试空候选列表返回空列表"""
        validator = CandidateValidator()
        space = ConstraintSpace(rules=[])
        assert validator.validate([], space) == []

    def test_all_valid_candidates_pass(self):
        """测试所有有效候选都能通过验证"""
        validator = CandidateValidator()

        space = ConstraintSpace(
            rules=[
                PlotRule(
                    type="confrontation",
                    probability=0.7,
                    characters=["char_001"],
                ),
                PlotRule(
                    type="alliance_shift",
                    probability=0.6,
                    characters=["char_001"],
                ),
            ]
        )

        candidates = [
            PlotCandidate(
                id="c1",
                title="Confrontation",
                description="A confronts B about betrayal.",
                source_intelligence_id="req_001",
            ),
            PlotCandidate(
                id="c2",
                title="Alliance Shift",
                description="A seeks new allies for support.",
                source_intelligence_id="req_001",
            ),
        ]

        valid = validator.validate(candidates, space)
        assert len(valid) == 2

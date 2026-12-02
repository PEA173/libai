# backend/tests/test_logic_debt_evaluator.py
"""P3-2: LogicDebtEvaluator 单元测试"""
import pytest
from unittest.mock import AsyncMock, patch
from app.core.logic_debt_evaluator import (
    LogicDebtInput,
    CausalBreakAssessment,
    OOCAssessment,
    PatchStrategy,
    LogicDebtReport,
    LogicDebtEvaluator,
)


class TestPydanticModels:
    """Pydantic 模型校验测试"""

    def test_causal_break_clamp(self):
        """severity 自动 clamp 到 [0.0, 1.0]"""
        a = CausalBreakAssessment(
            affected_foreshadows=["伏笔A"],
            severity=1.5,
            description="测试",
        )
        assert a.severity == 1.0

        b = CausalBreakAssessment(
            affected_foreshadows=[],
            severity=-0.3,
            description="测试",
        )
        assert b.severity == 0.0

    def test_ooc_index_clamp(self):
        a = OOCAssessment(deviation_score=0.85, reason="角色性格突变")
        assert a.deviation_score == 0.85

        b = OOCAssessment(deviation_score=2.0, reason="x")
        assert b.deviation_score == 1.0

    def test_logic_debt_report_overall_clamp(self):
        r = LogicDebtReport(
            causal_break=CausalBreakAssessment(
                affected_foreshadows=[], severity=0.5, description="x"
            ),
            ooc=OOCAssessment(deviation_score=0.3, reason="x"),
            patch=PatchStrategy(suggestion="无", estimated_cost_after_patch=0.5),
            overall_debt=1.5,
        )
        assert r.overall_debt == 1.0

    def test_logic_debt_input_required_fields(self):
        inp = LogicDebtInput(
            creative_change="主角变为反派",
            novel_id=1,
            context_summary="前文已铺垫主角正义性格",
        )
        assert inp.creative_change == "主角变为反派"
        assert inp.character_name is None


class TestLogicDebtEvaluator:
    """LogicDebtEvaluator 评估测试"""

    @pytest.mark.asyncio
    async def test_evaluate_returns_report(self):
        """evaluate → 返回 LogicDebtReport"""
        evaluator = LogicDebtEvaluator()
        mock_response = '''```json
        {
          "causal_break": {
            "affected_foreshadows": ["正义之剑伏笔", "师父遗愿"],
            "severity": 0.85,
            "description": "主角变反派导致正义铺垫全部作废"
          },
          "ooc": {
            "deviation_score": 0.9,
            "reason": "与角色核心正义性格严重偏离"
          },
          "patch": {
            "suggestion": "在第15章补充上古遗迹变异暗线，将代价降至0.2",
            "estimated_cost_after_patch": 0.2
          },
          "overall_debt": 0.85
        }
        ```'''
        with patch("app.core.logic_debt_evaluator.call_llm",
                    new_callable=AsyncMock, return_value=mock_response):
            inp = LogicDebtInput(
                creative_change="主角变为反派",
                novel_id=1,
                context_summary="主角是正义骑士",
                character_name="主角",
            )
            report = await evaluator.evaluate(inp)
            assert isinstance(report, LogicDebtReport)
            assert report.assessment_status == "success"
            assert report.causal_break.severity == pytest.approx(0.85)
            assert report.ooc.deviation_score == pytest.approx(0.9)
            assert report.patch.estimated_cost_after_patch == pytest.approx(0.2)
            assert len(report.causal_break.affected_foreshadows) == 2

    @pytest.mark.asyncio
    async def test_evaluate_llm_failure_returns_safe_default(self):
        """LLM 调用失败 → 返回安全默认报告（不崩溃）"""
        evaluator = LogicDebtEvaluator()
        with patch("app.core.logic_debt_evaluator.call_llm",
                    new_callable=AsyncMock, side_effect=Exception("API 超时")):
            inp = LogicDebtInput(
                creative_change="测试",
                novel_id=1,
                context_summary="x",
            )
            report = await evaluator.evaluate(inp)
            assert report.overall_debt == 0.0
            assert report.causal_break.severity == 0.0
            assert report.assessment_status == "fallback"
            assert "评估失败" in report.patch.suggestion

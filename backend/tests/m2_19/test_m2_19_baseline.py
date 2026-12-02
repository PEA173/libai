"""M2.19 Plot Engine — 基线测试

验证 M2.19 模块可以被正常导入和实例化。
这是 Task 0 的基线确认测试，确保后续任务有可工作的起点。
"""
import pytest
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.plot_plan import PlotPlan, PlotPlanStatus
from app.m2_19.models.plot_score import PlotScore


class TestM219Baseline:
    """M2.19 基线测试套件"""

    def test_plot_score_importable(self):
        """验证 PlotScore 可正常导入和实例化"""
        score = PlotScore(
            narrative_coherence=0.8,
            character_alignment=0.7,
            conflict_potential=0.9,
            emotion_impact=0.8,
            overall=0.8
        )
        assert score.overall == 0.8

    def test_plot_candidate_importable(self):
        """验证 PlotCandidate 可正常导入和实例化"""
        candidate = PlotCandidate(
            id="cand_001",
            title="Test",
            description="Test description.",
            source_intelligence_id="req_001"
        )
        assert candidate.title == "Test"

    def test_plot_plan_importable(self):
        """验证 PlotPlan 可正常导入和实例化"""
        plan = PlotPlan(id="plan_001", title="Test Plan", status=PlotPlanStatus.DRAFT)
        assert plan.status == "draft"

    def test_plot_score_extra_forbid(self):
        """验证 PlotScore 拒绝额外字段（Pydantic extra forbid）"""
        with pytest.raises(Exception):
            PlotScore(
                narrative_coherence=0.8,
                character_alignment=0.7,
                conflict_potential=0.9,
                emotion_impact=0.8,
                overall=0.8,
                extra_field="should_fail"
            )

    def test_plot_plan_default_status(self):
        """验证 PlotPlan 默认状态为 draft"""
        plan = PlotPlan(id="plan_002", title="Default Status Plan")
        assert plan.status == PlotPlanStatus.DRAFT

    def test_m2_18_to_m2_19_import_chain(self, mock_intelligence_result):
        """验证 M2.18 → M2.19 导入链正常
        
        使用 M2.18 IntelligenceResult fixture 验证可以基于 M2.18 输出创建 M2.19 实体。
        """
        # 从 M2.18 的 intelligence result 提取信息创建 M2.19 PlotCandidate
        candidate = PlotCandidate(
            id="cand_from_m2_18",
            title="Based on M2.18 Analysis",
            description=mock_intelligence_result.structured_output.narrative_intelligent_summary["summary_text"],
            source_intelligence_id=mock_intelligence_result.request_id
        )
        assert candidate.source_intelligence_id == "req_m2_19_001"
        assert candidate.title == "Based on M2.18 Analysis"

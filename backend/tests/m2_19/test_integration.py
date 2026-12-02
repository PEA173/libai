# backend/tests/m2_19/test_integration.py
"""
M2.19 Integration Tests — 端到端集成测试

验证完整 M2.19 流水线：约束计算 -> 候选生成 -> 验证 -> 评分排序。
"""
import pytest
from unittest.mock import AsyncMock

from app.m2_19.engine import PlotEngine, PlotEngineResult
from app.m2_19.adapters.intelligence_adapter import (
    PlotEngineContext,
    EmotionContext,
    MotivationContext,
    ConflictContext,
    NarrativeContext,
)
from app.m2_19.models.constraint_space import ConstraintSpace, PlotRule
from app.m2_19.models.plot_candidate import PlotCandidate


class TestPlotEngineIntegration:
    """PlotEngine 端到端集成测试套件。

    验证 PlotEngine 作为编排器正确协调各子系统：
    - PlotConstraintEngine: 约束空间计算
    - LLMCandidateGenerator: LLM 候选生成
    - CandidateValidator: 硬约束验证
    - MultiFactorEvaluation: 多因素评分
    """

    @pytest.mark.asyncio
    async def test_full_generation_pipeline(self):
        """测试完整生成流水线：从上下文到评分候选列表。

        验证 PlotEngine.generate() 返回包含正确数量候选的结果，
        且第一个候选的标题与 LLM 响应匹配。
        """
        # Arrange: 模拟 LLM 返回两个候选情节
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '''{"candidates": [
            {"id": "int_001", "title": "Reveal Truth", "description": "A discovers the hidden letter."},
            {"id": "int_002", "title": "New Alliance", "description": "A seeks new allies."}
        ]}'''

        engine = PlotEngine(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_int_001",
            emotion=EmotionContext(
                anger=0.7,
                trust=0.3,
                fear=0.4,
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

        # Act: 执行完整流水线
        result = await engine.generate(context)

        # Assert: 验证结果结构和内容
        assert result is not None
        assert isinstance(result, PlotEngineResult)
        assert len(result.candidates) == 2
        assert result.candidates[0].title == "Reveal Truth"
        assert result.candidates[1].title == "New Alliance"

    @pytest.mark.asyncio
    async def test_pipeline_respects_constraints(self):
        """测试流水线将约束信息传递给 LLM。

        验证 LLM 调用参数中包含情感信息（anger），
        确保约束空间被正确编码到提示词中。
        """
        # Arrange
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '''{"candidates": [
            {"id": "c1", "title": "Test", "description": "A confronts B about the betrayal."}
        ]}'''

        engine = PlotEngine(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_int_002",
            emotion=EmotionContext(
                anger=0.8,
                trust=0.2,
                fear=0.3,
            ),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="test",
                hidden_desire="test",
                motivation_conflict=True,
            ),
            conflict=ConflictContext(
                current_phase="escalation",
                next_phase_probability=0.8,
            ),
            narrative=NarrativeContext(
                summary="Test",
                themes=["test"],
                character_arcs={},
                current_phase="rising_action",
            ),
        )

        # Act
        result = await engine.generate(context)

        # Assert: 验证 LLM 被调用且参数包含情感信息
        assert mock_llm.generate.called
        call_args = mock_llm.generate.call_args
        prompt_text = call_args[0][0]
        assert "anger" in prompt_text.lower()

    @pytest.mark.asyncio
    async def test_pipeline_returns_constraint_space(self):
        """测试流水线返回计算得到的约束空间。

        验证 PlotEngineResult.constraint_space 包含根据上下文
        正确计算的规则。
        """
        # Arrange
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '{"candidates": []}'

        engine = PlotEngine(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_int_003",
            emotion=EmotionContext(
                anger=0.9,  # 高愤怒 -> 冲突升级规则
                trust=0.1,  # 低信任 -> 背叛规则
                fear=0.2,
            ),
            motivation=MotivationContext(
                character_id="char_002",
                inferred_motivation="revenge",
                hidden_desire="power",
                motivation_conflict=True,  # 动机冲突 -> 内心挣扎规则
            ),
            conflict=ConflictContext(
                current_phase="climax",
                next_phase_probability=0.85,  # 高概率 -> 高潮构建规则
            ),
            narrative=NarrativeContext(
                summary="Dark moment",
                themes=["power", "betrayal"],
                character_arcs={},
                current_phase="climax",
            ),
        )

        # Act
        result = await engine.generate(context)

        # Assert: 验证约束空间包含预期规则类型
        assert result.constraint_space is not None
        rule_types = [r.type for r in result.constraint_space.rules]
        assert "conflict_escalation" in rule_types
        assert "betrayal" in rule_types
        assert "internal_struggle" in rule_types
        assert "climax_building" in rule_types

    @pytest.mark.asyncio
    async def test_pipeline_passes_candidates_through_validator(self):
        """测试流水线经过验证器过滤无效候选。

        验证包含硬约束关键词的候选被过滤掉。
        """
        # Arrange: 一个有效候选 + 一个包含 "suddenly" 的无效候选
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '''{"candidates": [
            {"id": "valid_001", "title": "Confrontation", "description": "A confronts B directly about the issue."},
            {"id": "invalid_001", "title": "Magic Powers", "description": "A suddenly gains superpower and flies away."}
        ]}'''

        engine = PlotEngine(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_int_004",
            emotion=EmotionContext(anger=0.5, trust=0.5, fear=0.5),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="test",
                hidden_desire="test",
                motivation_conflict=False,
            ),
            conflict=ConflictContext(
                current_phase="development",
                next_phase_probability=0.3,
            ),
            narrative=NarrativeContext(
                summary="Test",
                themes=[],
                character_arcs={},
                current_phase="rising_action",
            ),
        )

        # Act
        result = await engine.generate(context)

        # Assert: 无效候选被过滤，只剩有效候选
        assert len(result.candidates) == 1
        assert result.candidates[0].title == "Confrontation"

    @pytest.mark.asyncio
    async def test_pipeline_evaluates_and_sorts_candidates(self):
        """测试流水线对候选进行评分和排序。

        验证返回的候选按综合评分降序排列。
        """
        # Arrange: 两个候选，描述不同，预期评分不同
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '''{"candidates": [
            {"id": "low_score", "title": "Boring Option", "description": "Nothing happens today."},
            {"id": "high_score", "title": "Dramatic Reveal", "description": "anger betrayal confrontation reveals hidden truth."}
        ]}'''

        engine = PlotEngine(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_int_005",
            emotion=EmotionContext(
                anger=0.8,
                trust=0.2,
                fear=0.3,
                dominant_emotion="anger",
            ),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="seek_justice",
                hidden_desire="revenge",
                motivation_conflict=True,
            ),
            conflict=ConflictContext(
                current_phase="escalation",
                next_phase_probability=0.8,
            ),
            narrative=NarrativeContext(
                summary="Betrayal and revenge arc",
                themes=["betrayal", "revenge"],
                character_arcs={},
                current_phase="rising_action",
            ),
        )

        # Act
        result = await engine.generate(context)

        # Assert: 候选已评分且按综合评分降序排列
        assert len(result.candidates) == 2
        # 第二个候选描述包含更多匹配关键词，预期评分更高，排到前面
        assert result.candidates[0].title == "Dramatic Reveal"
        assert result.candidates[1].title == "Boring Option"
        assert result.candidates[0].score is not None
        assert result.candidates[1].score is not None
        assert result.candidates[0].score.overall >= result.candidates[1].score.overall

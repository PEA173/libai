# backend/tests/m2_19/test_llm_generator.py
"""
M2.19 Task 4: LLM Candidate Generator 测试

验证 LLM 在确定性约束空间内生成候选情节的功能。
"""
import pytest
from unittest.mock import AsyncMock

from app.m2_19.llm_generator import LLMCandidateGenerator
from app.m2_19.models.constraint_space import ConstraintSpace, PlotRule
from app.m2_19.adapters.intelligence_adapter import (
    PlotEngineContext,
    EmotionContext,
    MotivationContext,
    ConflictContext,
    NarrativeContext,
)


class TestLLMCandidateGenerator:
    """LLMCandidateGenerator 测试套件"""

    @pytest.mark.asyncio
    async def test_generates_candidates_within_constraints(self):
        """测试：LLM 在约束空间内生成候选情节"""
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '''
        {"candidates": [
            {"id": "gen_001", "title": "Confrontation", "description": "A confronts B about the betrayal."},
            {"id": "gen_002", "title": "Alliance Shift", "description": "A seeks new allies."}
        ]}
        '''

        generator = LLMCandidateGenerator(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_001",
            emotion=EmotionContext(
                anger=0.8, trust=0.2, fear=0.3, dominant_emotion="anger"
            ),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="seek_justice",
                hidden_desire="revenge",
                motivation_conflict=True,
            ),
            conflict=ConflictContext(
                current_phase="escalation", next_phase_probability=0.7
            ),
            narrative=NarrativeContext(
                summary="Betrayal discovered",
                themes=["betrayal"],
                character_arcs={},
                current_phase="rising_action",
            ),
        )

        space = ConstraintSpace(
            rules=[
                PlotRule(
                    type="confrontation",
                    probability=0.7,
                    characters=["char_001"],
                )
            ]
        )

        candidates = await generator.generate(space, context, num_candidates=2)

        assert len(candidates) == 2
        assert candidates[0].title == "Confrontation"
        mock_llm.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_respects_num_candidates_limit(self):
        """测试：生成请求中包含候选数量限制"""
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = '{"candidates": []}'

        generator = LLMCandidateGenerator(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_002",
            emotion=EmotionContext(
                anger=0.5, trust=0.5, fear=0.5, dominant_emotion="neutral"
            ),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="test",
                hidden_desire="test",
                motivation_conflict=False,
            ),
            conflict=ConflictContext(
                current_phase="test", next_phase_probability=0.5
            ),
            narrative=NarrativeContext(
                summary="Test",
                themes=[],
                character_arcs={},
                current_phase="test",
            ),
        )
        space = ConstraintSpace(rules=[])

        await generator.generate(space, context, num_candidates=5)

        call_args = mock_llm.generate.call_args
        assert "5" in call_args[0][0] or "five" in call_args[0][0].lower()

    @pytest.mark.asyncio
    async def test_handles_invalid_json_gracefully(self):
        """测试：LLM 返回无效 JSON 时返回空列表"""
        mock_llm = AsyncMock()
        mock_llm.generate.return_value = "invalid json response"

        generator = LLMCandidateGenerator(llm_adapter=mock_llm)
        context = PlotEngineContext(
            request_id="req_003",
            emotion=EmotionContext(
                anger=0.5, trust=0.5, fear=0.5, dominant_emotion="neutral"
            ),
            motivation=MotivationContext(
                character_id="char_001",
                inferred_motivation="test",
                hidden_desire="test",
                motivation_conflict=False,
            ),
            conflict=ConflictContext(
                current_phase="test", next_phase_probability=0.5
            ),
            narrative=NarrativeContext(
                summary="Test",
                themes=[],
                character_arcs={},
                current_phase="test",
            ),
        )
        space = ConstraintSpace(rules=[])

        candidates = await generator.generate(space, context)

        assert candidates == []

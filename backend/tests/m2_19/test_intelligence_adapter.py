# backend/tests/m2_19/test_intelligence_adapter.py
"""
M2.19 IntelligenceAdapter — 适配器单元测试

测试 IntelligenceAdapter 将 M2.18 IntelligenceResult 转换为 M2.19 PlotEngineContext 的能力。
覆盖正常路径与防御性边界情况（空数据、缺失字段、部分数据）。
"""
import pytest
from app.m2_19.adapters.intelligence_adapter import (
    IntelligenceAdapter,
    PlotEngineContext,
    EmotionContext,
    MotivationContext,
    ConflictContext,
    NarrativeContext,
)


class TestIntelligenceAdapter:
    """IntelligenceAdapter 适配器测试 — 正常路径"""

    def test_extract_context(self, mock_intelligence_result):
        """验证适配器能正确提取上下文，并映射关键字段"""
        adapter = IntelligenceAdapter()
        context = adapter.extract_context(mock_intelligence_result)

        assert isinstance(context, PlotEngineContext)
        assert context.request_id == "req_m2_19_001"
        assert context.emotion.anger > 0.5
        assert context.motivation.inferred_motivation == "seek_justice"
        assert len(context.conflict.escalation_paths) > 0

    def test_context_contains_all_dimensions(self, mock_intelligence_result):
        """验证提取的上下文包含所有维度（情感、动机、冲突、叙事）"""
        adapter = IntelligenceAdapter()
        context = adapter.extract_context(mock_intelligence_result)

        assert context.emotion is not None
        assert context.motivation is not None
        assert context.conflict is not None
        assert context.narrative is not None

    def test_emotion_trajectory_extracted(self, mock_intelligence_result):
        """验证情感轨迹方向被正确提取"""
        adapter = IntelligenceAdapter()
        context = adapter.extract_context(mock_intelligence_result)

        assert context.emotion.trajectory_direction == "escalating"

    def test_narrative_themes_extracted(self, mock_intelligence_result):
        """验证叙事主题被正确提取"""
        adapter = IntelligenceAdapter()
        context = adapter.extract_context(mock_intelligence_result)

        assert "betrayal" in context.narrative.themes
        assert "trust" in context.narrative.themes

    def test_motivation_conflict_flag(self, mock_intelligence_result):
        """验证动机冲突标志被正确设置"""
        adapter = IntelligenceAdapter()
        context = adapter.extract_context(mock_intelligence_result)

        assert context.motivation.motivation_conflict is True

    def test_character_arcs_built(self, mock_intelligence_result):
        """验证角色发展轨迹被正确构建"""
        adapter = IntelligenceAdapter()
        context = adapter.extract_context(mock_intelligence_result)

        assert "char_001" in context.narrative.character_arcs
        assert context.narrative.character_arcs["char_001"] == "descending_into_anger"


class TestIntelligenceAdapterEdgeCases:
    """IntelligenceAdapter 边界情况测试 — 防御性 .get() 验证"""

    def test_minimal_intelligence_result_defaults(self):
        """验证当所有可选字段为 None 时，适配器返回默认值而不崩溃"""
        from app.services.m2_18.models.intelligence_result import (
            IntelligenceResult, StructuredIntelligence, EvaluationScores
        )
        from app.services.m2_18.models.enums import ValidationStatus

        result = IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis=None,
                motivation_deep_analysis=None,
                conflict_escalation_paths=None,
                narrative_intelligent_summary=None,
            ),
            model_version="test",
            prompt_version="test/v1",
            confidence_score=0.0,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            request_id="req_empty_001",
            processing_time_ms=0,
        )

        adapter = IntelligenceAdapter()
        context = adapter.extract_context(result)

        # 验证默认值
        assert isinstance(context, PlotEngineContext)
        assert context.request_id == "req_empty_001"
        assert context.emotion.anger == 0.0
        assert context.emotion.trust == 0.0
        assert context.emotion.fear == 0.0
        assert context.emotion.dominant_emotion == ""
        assert context.emotion.trajectory_direction == ""
        assert context.motivation.character_id == ""
        assert context.motivation.inferred_motivation == ""
        assert context.motivation.hidden_desire == ""
        assert context.motivation.motivation_conflict is False
        assert context.conflict.current_phase == ""
        assert context.conflict.next_phase_probability == 0.0
        assert context.conflict.trigger_conditions == []
        assert context.conflict.escalation_paths == []
        assert context.narrative.summary == ""
        assert context.narrative.themes == []
        assert context.narrative.character_arcs == {}
        assert context.narrative.current_phase == ""

    def test_partial_emotion_data_only(self):
        """验证仅包含情感数据时，其他维度返回默认值"""
        from app.services.m2_18.models.intelligence_result import (
            IntelligenceResult, StructuredIntelligence, EvaluationScores
        )
        from app.services.m2_18.models.enums import ValidationStatus

        result = IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis={
                    "surface_emotions": [
                        {"emotion": "fear", "intensity": 0.9, "trigger": "darkness"}
                    ],
                    "trajectory": {"direction": "descending", "confidence": 0.7},
                },
                motivation_deep_analysis=None,
                conflict_escalation_paths=None,
                narrative_intelligent_summary=None,
            ),
            model_version="test",
            prompt_version="test/v1",
            confidence_score=0.5,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            request_id="req_partial_001",
            processing_time_ms=100,
        )

        adapter = IntelligenceAdapter()
        context = adapter.extract_context(result)

        # 情感数据正确提取
        assert context.emotion.fear == 0.9
        assert context.emotion.dominant_emotion == "fear"
        assert context.emotion.trajectory_direction == "descending"

        # 其他维度为默认值
        assert context.motivation.inferred_motivation == ""
        assert context.conflict.current_phase == ""
        assert context.narrative.summary == ""

    def test_empty_dict_fields_handled_gracefully(self):
        """验证空字典字段不会导致崩溃"""
        from app.services.m2_18.models.intelligence_result import (
            IntelligenceResult, StructuredIntelligence, EvaluationScores
        )
        from app.services.m2_18.models.enums import ValidationStatus

        result = IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis={},
                motivation_deep_analysis={},
                conflict_escalation_paths=[],
                narrative_intelligent_summary={},
            ),
            model_version="test",
            prompt_version="test/v1",
            confidence_score=0.0,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            request_id="req_empty_dict_001",
            processing_time_ms=0,
        )

        adapter = IntelligenceAdapter()
        context = adapter.extract_context(result)

        # 空字典不崩溃，返回默认值
        assert isinstance(context, PlotEngineContext)
        assert context.emotion.anger == 0.0
        assert context.emotion.dominant_emotion == ""
        assert context.motivation.motivation_conflict is False
        assert context.conflict.escalation_paths == []
        assert context.narrative.character_arcs == {}

    def test_multiple_conflict_paths_with_probabilities(self):
        """验证多条冲突路径时，触发条件从最高概率阶段提取"""
        from app.services.m2_18.models.intelligence_result import (
            IntelligenceResult, StructuredIntelligence, EvaluationScores
        )
        from app.services.m2_18.models.enums import ValidationStatus

        result = IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis=None,
                motivation_deep_analysis=None,
                conflict_escalation_paths=[
                    {
                        "path_id": "path_001",
                        "current_stage": "latent",
                        "next_stages": [
                            {"stage": "triggered", "probability": 0.3, "trigger_conditions": ["condition_a"]},
                            {"stage": "explosive", "probability": 0.8, "trigger_conditions": ["condition_b", "condition_c"]},
                        ],
                        "escalation_potential": 0.6,
                    }
                ],
                narrative_intelligent_summary=None,
            ),
            model_version="test",
            prompt_version="test/v1",
            confidence_score=0.7,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            request_id="req_multi_path_001",
            processing_time_ms=200,
        )

        adapter = IntelligenceAdapter()
        context = adapter.extract_context(result)

        assert context.conflict.current_phase == "latent"
        assert context.conflict.next_phase_probability == 0.6
        # 触发条件应来自最高概率阶段（explosive, 0.8）
        assert "condition_b" in context.conflict.trigger_conditions
        assert "condition_c" in context.conflict.trigger_conditions
        assert "condition_a" not in context.conflict.trigger_conditions

    def test_multiple_character_insights(self):
        """验证多个角色洞察被正确构建为角色轨迹字典"""
        from app.services.m2_18.models.intelligence_result import (
            IntelligenceResult, StructuredIntelligence, EvaluationScores
        )
        from app.services.m2_18.models.enums import ValidationStatus

        result = IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis=None,
                motivation_deep_analysis=None,
                conflict_escalation_paths=None,
                narrative_intelligent_summary={
                    "summary_text": "Multi-character development.",
                    "key_themes": ["growth", "redemption"],
                    "narrative_arc_analysis": {"current_phase": "climax"},
                    "character_insights": [
                        {"character_id": "char_001", "development_trajectory": "heroic_sacrifice"},
                        {"character_id": "char_002", "development_trajectory": "fall_from_grace"},
                        {"character_id": "char_003", "development_trajectory": "redemption_arc"},
                    ]
                },
            ),
            model_version="test",
            prompt_version="test/v1",
            confidence_score=0.8,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            request_id="req_multi_char_001",
            processing_time_ms=300,
        )

        adapter = IntelligenceAdapter()
        context = adapter.extract_context(result)

        assert len(context.narrative.character_arcs) == 3
        assert context.narrative.character_arcs["char_001"] == "heroic_sacrifice"
        assert context.narrative.character_arcs["char_002"] == "fall_from_grace"
        assert context.narrative.character_arcs["char_003"] == "redemption_arc"
        assert context.narrative.current_phase == "climax"
        assert "growth" in context.narrative.themes

    def test_motivation_with_empty_lists(self):
        """验证动机推理空列表时返回空字符串"""
        from app.services.m2_18.models.intelligence_result import (
            IntelligenceResult, StructuredIntelligence, EvaluationScores
        )
        from app.services.m2_18.models.enums import ValidationStatus

        result = IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis=None,
                motivation_deep_analysis={
                    "inferred_motivations": [],
                    "hidden_desires": [],
                    "motivation_conflicts": [],
                },
                conflict_escalation_paths=None,
                narrative_intelligent_summary=None,
            ),
            model_version="test",
            prompt_version="test/v1",
            confidence_score=0.0,
            evaluation_scores=EvaluationScores(),
            validation_status=ValidationStatus.PASSED,
            request_id="req_empty_lists_001",
            processing_time_ms=0,
        )

        adapter = IntelligenceAdapter()
        context = adapter.extract_context(result)

        assert context.motivation.character_id == ""
        assert context.motivation.inferred_motivation == ""
        assert context.motivation.hidden_desire == ""
        assert context.motivation.motivation_conflict is False

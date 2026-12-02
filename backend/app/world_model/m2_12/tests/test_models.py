# backend/app/world_model/m2_12/tests/test_models.py
import pytest
from app.world_model.m2_12.models import (
    InterventionType,
    SimulationSessionStatus,
    SimulationSession,
    Intervention,
    SimulationRequest,
    SimulationOptions,
    EntityOverride,
    SimulationState,
    EntityChange,
    RelationshipChange,
    StateDiff,
    CausalImpact,
    NarrativeImpact,
    InterventionSummary,
    SimulationMetrics,
    AnalyzerOutput,
    SimulationResult,
)


class TestModels:
    def test_simulation_session_defaults(self):
        """默认状态为 active"""
        session = SimulationSession(
            session_id="sess_001",
            source_branch_id="main",
            source_chapter=1,
        )
        assert session.status == SimulationSessionStatus.ACTIVE
        assert session.created_at is not None

    def test_intervention_creation(self):
        """基本创建测试"""
        intervention = Intervention(
            target_type=InterventionType.ENTITY,
            target_id="char_zs",
            operation="update",
            payload={"status": "dead"},
        )
        assert intervention.target_type == InterventionType.ENTITY
        assert intervention.target_id == "char_zs"
        assert intervention.operation == "update"
        assert intervention.payload == {"status": "dead"}

    def test_simulation_request_defaults(self):
        """默认选项值测试"""
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[],
            analyzers=[],
        )
        assert request.options.max_depth == 10
        assert request.options.enable_cache is True
        assert request.options.lazy_evaluation is False

    def test_simulation_state_resolution_order(self):
        """覆盖优先于基础快照"""
        override = EntityOverride(
            entity_id="char_zs",
            snapshot={"status": "dead"},
            source="intervention",
        )
        state = SimulationState(
            base_snapshot={"char_zs": {"status": "alive"}},
            entity_overrides={"char_zs": override},
            relationship_overrides={},
            dirty_events=[],
        )
        resolved = state.get_entity_state("char_zs")
        assert resolved == {"status": "dead"}

    def test_simulation_state_fallback_to_base(self):
        """回退到基础快照"""
        state = SimulationState(
            base_snapshot={"char_zs": {"status": "alive"}},
            entity_overrides={},
            relationship_overrides={},
            dirty_events=[],
        )
        resolved = state.get_entity_state("char_zs")
        assert resolved == {"status": "alive"}

    def test_analyzer_output_versioning(self):
        """版本字段存在"""
        output = AnalyzerOutput(
            analyzer_id="state_diff_analyzer",
            analyzer_version="1.0.0",
            output={"changes": []},
        )
        assert output.analyzer_id == "state_diff_analyzer"
        assert output.analyzer_version == "1.0.0"
        assert output.output == {"changes": []}

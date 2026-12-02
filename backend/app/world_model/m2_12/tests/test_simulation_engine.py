# backend/app/world_model/m2_12/tests/test_simulation_engine.py
"""Tests for SimulationEngine - TDD for Task 3."""
import pytest
from app.world_model.m2_12.simulation_engine import SimulationEngine
from app.world_model.m2_12.models import (
    Intervention,
    InterventionType,
    SimulationRequest,
    SimulationOptions,
    SimulationResult,
)


class TestSimulationEnginePreview:
    """Tests for SimulationEngine.preview() method."""

    def test_preview_returns_result(self):
        """preview() must return a SimulationResult instance."""
        engine = SimulationEngine()
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[
                Intervention(
                    target_type=InterventionType.ENTITY,
                    target_id="char_zs",
                    operation="update",
                    payload={"status": "dead"},
                )
            ],
            analyzers=[],
        )
        result = engine.preview(request)
        assert isinstance(result, SimulationResult)

    def test_preview_does_not_persist(self):
        """preview() must NOT persist anything - ID starts with 'sim_'."""
        engine = SimulationEngine()
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[],
            analyzers=[],
        )
        result = engine.preview(request)
        assert result.simulation_id.startswith("sim_")

    def test_preview_applies_interventions(self):
        """preview() should apply interventions and reflect in summary."""
        engine = SimulationEngine()
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[
                Intervention(
                    target_type=InterventionType.ENTITY,
                    target_id="char_zs",
                    operation="update",
                    payload={"status": "dead"},
                ),
                Intervention(
                    target_type=InterventionType.EVENT,
                    target_id="evt_001",
                    operation="delete",
                    payload={},
                ),
                Intervention(
                    target_type=InterventionType.RELATIONSHIP,
                    target_id="rel_001",
                    operation="update",
                    payload={"type": "enemy"},
                ),
            ],
            analyzers=[],
        )
        result = engine.preview(request)
        assert result.intervention_summary.total > 0
        assert result.intervention_summary.entity == 1
        assert result.intervention_summary.event == 1
        assert result.intervention_summary.relationship == 1

    def test_preview_computes_state_diff(self):
        """preview() should compute state diff with entity changes."""
        engine = SimulationEngine()
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[
                Intervention(
                    target_type=InterventionType.ENTITY,
                    target_id="char_zs",
                    operation="update",
                    payload={"status": "dead"},
                )
            ],
            analyzers=[],
        )
        result = engine.preview(request)
        # State diff should contain entity changes
        assert len(result.state_diff.entity_changes) > 0
        change = result.state_diff.entity_changes[0]
        assert change.entity_id == "char_zs"


class TestSimulationEngineCommit:
    """Tests for SimulationEngine.commit() method."""

    def test_commit_returns_result_and_branch_id(self):
        """commit() must return tuple of (SimulationResult, branch_id)."""
        engine = SimulationEngine()
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[
                Intervention(
                    target_type=InterventionType.ENTITY,
                    target_id="char_zs",
                    operation="update",
                    payload={"status": "dead"},
                )
            ],
            analyzers=[],
        )
        result, branch_id = engine.commit(request)
        assert isinstance(result, SimulationResult)
        assert branch_id.startswith("what_if_")

    def test_commit_preserves_intervention_summary(self):
        """commit() should preserve intervention summary from preview."""
        engine = SimulationEngine()
        request = SimulationRequest(
            source_branch_id="main",
            source_chapter=1,
            interventions=[
                Intervention(
                    target_type=InterventionType.ENTITY,
                    target_id="char_zs",
                    operation="update",
                    payload={"status": "dead"},
                )
            ],
            analyzers=[],
        )
        preview_result = engine.preview(request)
        commit_result, _ = engine.commit(request)
        assert commit_result.intervention_summary.total == preview_result.intervention_summary.total

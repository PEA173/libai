# backend/app/world_model/m2_12/tests/test_analyzer_pipeline.py
"""Tests for AnalyzerPipeline - TDD for Task 5."""
import pytest
from app.world_model.m2_12.analyzer_pipeline import (
    Analyzer,
    CausalAnalyzer,
    NarrativeAnalyzer,
    AnalyzerPipeline,
)
from app.world_model.m2_12.models import (
    SimulationResult,
    InterventionSummary,
    StateDiff,
    CausalImpact,
    NarrativeImpact,
    SimulationMetrics,
    AnalyzerOutput,
)


def _create_test_result() -> SimulationResult:
    """Helper to create a minimal SimulationResult for testing."""
    return SimulationResult(
        simulation_id="sim_test_001",
        source_branch_id="main",
        intervention_summary=InterventionSummary(total=1, entity=1, event=0, relationship=0),
        state_diff=StateDiff(),
        causal_impact=CausalImpact(affected_events=["evt_002", "evt_003"]),
        narrative_impact=NarrativeImpact(summary=""),
        metrics=SimulationMetrics(duration_ms=100, entities_affected=1, events_affected=2),
        analyzer_outputs=[],
    )


class TestCausalAnalyzer:
    """Tests for CausalAnalyzer."""

    def test_causal_analyzer_returns_output(self):
        """CausalAnalyzer.analyze() must return AnalyzerOutput with correct ID."""
        analyzer = CausalAnalyzer()
        result = _create_test_result()
        output = analyzer.analyze(result)
        assert isinstance(output, AnalyzerOutput)
        assert output.analyzer_id == "causal"
        assert output.analyzer_version == "v1"

    def test_causal_analyzer_output_contains_affected_events(self):
        """CausalAnalyzer output should include affected events from causal impact."""
        analyzer = CausalAnalyzer()
        result = _create_test_result()
        output = analyzer.analyze(result)
        assert "affected_events" in output.output
        assert output.output["affected_events"] == ["evt_002", "evt_003"]

    def test_causal_analyzer_respects_version(self):
        """CausalAnalyzer should store and report its version."""
        analyzer = CausalAnalyzer(version="v2")
        result = _create_test_result()
        output = analyzer.analyze(result)
        assert output.analyzer_version == "v2"


class TestNarrativeAnalyzer:
    """Tests for NarrativeAnalyzer."""

    def test_narrative_analyzer_returns_output(self):
        """NarrativeAnalyzer.analyze() must return AnalyzerOutput with correct ID."""
        analyzer = NarrativeAnalyzer()
        result = _create_test_result()
        output = analyzer.analyze(result)
        assert isinstance(output, AnalyzerOutput)
        assert output.analyzer_id == "narrative"
        assert output.analyzer_version == "v1"

    def test_narrative_analyzer_output_contains_summary(self):
        """NarrativeAnalyzer output should include narrative summary."""
        analyzer = NarrativeAnalyzer()
        result = _create_test_result()
        result.narrative_impact.summary = "Test narrative impact"
        output = analyzer.analyze(result)
        assert "summary" in output.output

    def test_narrative_analyzer_respects_version(self):
        """NarrativeAnalyzer should store and report its version."""
        analyzer = NarrativeAnalyzer(version="v3")
        result = _create_test_result()
        output = analyzer.analyze(result)
        assert output.analyzer_version == "v3"


class TestAnalyzerPipeline:
    """Tests for AnalyzerPipeline."""

    def test_pipeline_runs_all_analyzers(self):
        """Pipeline should run all added analyzers and return outputs."""
        pipeline = AnalyzerPipeline()
        causal = CausalAnalyzer()
        narrative = NarrativeAnalyzer()
        pipeline.add(causal)
        pipeline.add(narrative)

        result = _create_test_result()
        outputs = pipeline.run(result)

        assert len(outputs) == 2
        assert outputs[0].analyzer_id == "causal"
        assert outputs[1].analyzer_id == "narrative"

    def test_pipeline_empty_returns_empty_list(self):
        """Pipeline with no analyzers should return empty list."""
        pipeline = AnalyzerPipeline()
        result = _create_test_result()
        outputs = pipeline.run(result)
        assert outputs == []

    def test_pipeline_preserves_order(self):
        """Pipeline should preserve analyzer execution order."""
        pipeline = AnalyzerPipeline()
        narrative = NarrativeAnalyzer()
        causal = CausalAnalyzer()
        pipeline.add(narrative)
        pipeline.add(causal)

        result = _create_test_result()
        outputs = pipeline.run(result)

        assert outputs[0].analyzer_id == "narrative"
        assert outputs[1].analyzer_id == "causal"

    def test_pipeline_initial_analyzers(self):
        """Pipeline should accept initial analyzers in constructor."""
        pipeline = AnalyzerPipeline(analyzers=[CausalAnalyzer(), NarrativeAnalyzer()])
        result = _create_test_result()
        outputs = pipeline.run(result)
        assert len(outputs) == 2

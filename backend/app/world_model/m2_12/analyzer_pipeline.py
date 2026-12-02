# backend/app/world_model/m2_12/analyzer_pipeline.py
"""Analyzer Pipeline with plugin system.

M2.12 Simulation Layer - Task 5: Analyzer Pipeline.

This module provides:
- Analyzer Protocol: structural interface for all analyzers
- CausalAnalyzer: analyzes causal impact using M2.10 Event Causality
- NarrativeAnalyzer: analyzes narrative impact (M2.11 optional)
- AnalyzerPipeline: runs multiple analyzers in sequence
"""
from typing import Protocol, runtime_checkable

from app.world_model.m2_12.models import SimulationResult, AnalyzerOutput


# ============================================================================
# Analyzer Protocol
# ============================================================================


@runtime_checkable
class Analyzer(Protocol):
    """Analyzer protocol - all analyzers must implement this interface.

    This is a structural Protocol, allowing any class with an `analyze` method
    that accepts SimulationResult and returns AnalyzerOutput to be used as
    an analyzer without explicit inheritance.
    """

    def analyze(self, result: SimulationResult) -> AnalyzerOutput:
        """Analyze a simulation result and return structured output."""
        ...


# ============================================================================
# Causal Analyzer
# ============================================================================


class CausalAnalyzer:
    """Analyzes causal impact using M2.10 Event Causality.

    This analyzer extracts affected events from the simulation result's
    causal_impact field and packages them into an AnalyzerOutput.

    Note: Full M2.10 get_descendants() integration is available when
    the simulation engine provides event-level detail. For now, this
    analyzer uses the pre-computed causal_impact from the simulation result.
    """

    def __init__(self, version: str = "v1") -> None:
        """Initialize CausalAnalyzer.

        Args:
            version: Analyzer version identifier for tracking/auditing.
        """
        self._version = version

    @property
    def analyzer_id(self) -> str:
        """Return the analyzer identifier."""
        return "causal"

    @property
    def analyzer_version(self) -> str:
        """Return the analyzer version."""
        return self._version

    def analyze(self, result: SimulationResult) -> AnalyzerOutput:
        """Analyze causal impact of interventions.

        Extracts affected events from the simulation result's causal_impact
        and packages them into a structured AnalyzerOutput.

        Args:
            result: The simulation result to analyze.

        Returns:
            AnalyzerOutput containing the causal analysis results.
        """
        affected_events = list(result.causal_impact.affected_events)
        added_events = list(result.causal_impact.added_events)
        removed_events = list(result.causal_impact.removed_events)

        return AnalyzerOutput(
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            output={
                "affected_events": affected_events,
                "added_events": added_events,
                "removed_events": removed_events,
            },
        )


# ============================================================================
# Narrative Analyzer
# ============================================================================


class NarrativeAnalyzer:
    """Analyzes narrative impact using M2.11 Narrative Reasoning (optional).

    This analyzer extracts narrative impact information from the simulation
    result. When M2.11 Narrative Reasoning module is available, it can be
    extended to call M2.11's analyze() method for deeper narrative analysis.

    M2.11 is NOT a hard dependency - this analyzer works with the
    narrative_impact field already present in SimulationResult.
    """

    def __init__(self, version: str = "v1") -> None:
        """Initialize NarrativeAnalyzer.

        Args:
            version: Analyzer version identifier for tracking/auditing.
        """
        self._version = version

    @property
    def analyzer_id(self) -> str:
        """Return the analyzer identifier."""
        return "narrative"

    @property
    def analyzer_version(self) -> str:
        """Return the analyzer version."""
        return self._version

    def analyze(self, result: SimulationResult) -> AnalyzerOutput:
        """Analyze narrative impact of interventions.

        Extracts narrative impact data from the simulation result including
        character arcs, theme changes, and summary.

        Args:
            result: The simulation result to analyze.

        Returns:
            AnalyzerOutput containing the narrative analysis results.
        """
        character_arcs = dict(result.narrative_impact.character_arcs)
        theme_changes = dict(result.narrative_impact.theme_changes)
        summary = result.narrative_impact.summary

        return AnalyzerOutput(
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            output={
                "character_arcs": character_arcs,
                "theme_changes": theme_changes,
                "summary": summary,
            },
        )


# ============================================================================
# Analyzer Pipeline
# ============================================================================


class AnalyzerPipeline:
    """Runs multiple analyzers in sequence.

    The pipeline manages a collection of Analyzer instances and runs them
    against a SimulationResult, collecting all outputs in order.

    Usage:
        pipeline = AnalyzerPipeline()
        pipeline.add(CausalAnalyzer())
        pipeline.add(NarrativeAnalyzer())
        outputs = pipeline.run(simulation_result)
    """

    def __init__(self, analyzers: list[Analyzer] | None = None) -> None:
        """Initialize AnalyzerPipeline.

        Args:
            analyzers: Optional list of initial analyzers to register.
        """
        self._analyzers: list[Analyzer] = list(analyzers) if analyzers else []

    @property
    def analyzers(self) -> list[Analyzer]:
        """Return a copy of the current analyzer list."""
        return list(self._analyzers)

    def add(self, analyzer: Analyzer) -> None:
        """Add an analyzer to the pipeline.

        Args:
            analyzer: An instance implementing the Analyzer protocol.
        """
        self._analyzers.append(analyzer)

    def run(self, result: SimulationResult) -> list[AnalyzerOutput]:
        """Run all analyzers and return outputs.

        Executes each registered analyzer in sequence against the provided
        simulation result, collecting all outputs.

        Args:
            result: The simulation result to analyze.

        Returns:
            List of AnalyzerOutput from each analyzer, in registration order.
        """
        outputs: list[AnalyzerOutput] = []
        for analyzer in self._analyzers:
            output = analyzer.analyze(result)
            outputs.append(output)
        return outputs

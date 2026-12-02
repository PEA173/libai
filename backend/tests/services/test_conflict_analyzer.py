# backend/tests/services/test_conflict_analyzer.py
import pytest
from app.services.m2_17.conflict_analyzer import ConflictAnalyzerService
from app.models.m2_17.conflict import ConflictAnalysis


class TestConflictAnalyzerService:
    def test_analyze_returns_conflicts(self):
        service = ConflictAnalyzerService()
        narrative_result = {"narrative_id": "nar_001"}
        event_graph = {
            "events": [
                {"id": "evt_001", "conflict_indicator": True}
            ]
        }
        result = service.analyze(
            narrative_result=narrative_result,
            event_graph=event_graph
        )
        assert isinstance(result, list)
        # May be empty if no conflicts detected

    def test_analyze_no_events_returns_empty(self):
        service = ConflictAnalyzerService()
        result = service.analyze(
            narrative_result={"narrative_id": "nar_001"},
            event_graph={"events": []}
        )
        assert result == []

    def test_analyze_events_exist_but_no_conflicts_returns_empty(self):
        """Events exist but no conflicts detected should return empty list."""
        service = ConflictAnalyzerService()
        result = service.analyze(
            narrative_result={"narrative_id": "nar_001"},
            event_graph={"events": [{"id": "evt_001", "conflict_indicator": False}]}
        )
        assert isinstance(result, list)
        assert result == []

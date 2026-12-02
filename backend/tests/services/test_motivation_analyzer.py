# backend/tests/services/test_motivation_analyzer.py
import pytest
from app.services.m2_17.motivation_analyzer import MotivationAnalyzerService
from app.models.m2_17.motivation import MotivationAnalysis


class TestMotivationAnalyzerService:
    def test_analyze_returns_motivation_analysis(self):
        service = MotivationAnalyzerService()
        narrative_result = {"narrative_id": "nar_001"}
        world_snapshot = {
            "characters": [{"id": "char_abc123", "name": "李明"}]
        }
        result = service.analyze(
            narrative_result=narrative_result,
            world_snapshot=world_snapshot,
            character_ids=["char_abc123"]
        )
        assert isinstance(result, list)
        assert len(result) > 0
        assert isinstance(result[0], MotivationAnalysis)

    def test_analyze_empty_returns_empty(self):
        service = MotivationAnalyzerService()
        result = service.analyze(
            narrative_result={"narrative_id": "nar_001"},
            world_snapshot={"characters": []},
            character_ids=[]
        )
        assert result == []

    def test_analyze_missing_character_skipped(self):
        """Character IDs not in world_snapshot are silently skipped."""
        service = MotivationAnalyzerService()
        result = service.analyze(
            narrative_result={"narrative_id": "nar_001"},
            world_snapshot={"characters": [{"id": "char_abc123", "name": "李明"}]},
            character_ids=["char_abc123", "non_existent_id"]
        )
        assert len(result) == 1
        assert result[0].character_id == "char_abc123"

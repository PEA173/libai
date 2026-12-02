# backend/tests/services/test_emotion_analyzer.py
import pytest
from app.services.m2_17.emotion_analyzer import EmotionAnalyzerService
from app.models.m2_17.emotion import EmotionAnalysis


class TestEmotionAnalyzerService:
    def test_analyze_returns_emotion_curve(self):
        service = EmotionAnalyzerService()
        narrative_result = {
            "narrative_id": "nar_001",
            "suggestions": [
                {"entity_id": "char_abc123", "type": "event_creation", "confidence": 0.8}
            ]
        }
        world_snapshot = {
            "characters": [
                {"id": "char_abc123", "name": "李明"}
            ]
        }
        result = service.analyze(
            narrative_result=narrative_result,
            world_snapshot=world_snapshot,
            character_ids=["char_abc123"]
        )
        assert isinstance(result, list)
        assert len(result) > 0
        assert isinstance(result[0], EmotionAnalysis)

    def test_analyze_empty_characters_returns_empty(self):
        service = EmotionAnalyzerService()
        result = service.analyze(
            narrative_result={"narrative_id": "nar_001"},
            world_snapshot={"characters": []},
            character_ids=[]
        )
        assert result == []

    def test_analyze_missing_character_skipped(self):
        """Character IDs not in world_snapshot are silently skipped."""
        service = EmotionAnalyzerService()
        result = service.analyze(
            narrative_result={"narrative_id": "nar_001"},
            world_snapshot={"characters": [{"id": "char_abc123", "name": "李明"}]},
            character_ids=["char_abc123", "non_existent_id"]
        )
        assert len(result) == 1
        assert result[0].character_id == "char_abc123"

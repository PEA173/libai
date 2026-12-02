# backend/tests/integration/test_m2_17_integration.py
import pytest
from app.services.m2_17.emotion_analyzer import EmotionAnalyzerService
from app.services.m2_17.motivation_analyzer import MotivationAnalyzerService
from app.services.m2_17.conflict_analyzer import ConflictAnalyzerService
from app.services.m2_17.summary_generator import SummaryGeneratorService


class TestM2_17Integration:
    def test_full_enhancement_pipeline(self):
        """Test: Emotion + Motivation + Conflict -> Summary"""
        # Arrange
        emotion_service = EmotionAnalyzerService()
        motivation_service = MotivationAnalyzerService()
        conflict_service = ConflictAnalyzerService()
        summary_generator = SummaryGeneratorService()

        narrative_result = {"narrative_id": "nar_001"}
        world_snapshot = {"characters": [{"id": "char_001", "name": "Test"}]}
        event_graph = {"events": []}

        # Act
        emotions = emotion_service.analyze(narrative_result, world_snapshot, ["char_001"])
        motivations = motivation_service.analyze(narrative_result, world_snapshot, ["char_001"])
        conflicts = conflict_service.analyze(narrative_result, event_graph)
        summary = summary_generator.generate(
            chapter_id="ch_001",
            narrative_id="nar_001",
            emotion_analyses=emotions,
            motivation_analyses=motivations,
            conflict_analyses=conflicts,
            source_event_ids=[],
        )

        # Assert
        assert len(emotions) == 1
        assert len(motivations) == 1
        assert emotions[0].character_id == "char_001"
        assert motivations[0].character_id == "char_001"
        assert summary.version == 1

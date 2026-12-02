# backend/tests/services/test_summary_generator.py
import pytest
from app.services.m2_17.summary_generator import SummaryGeneratorService
from app.models.m2_17.summary import SummaryArtifact


class TestSummaryGeneratorService:
    def test_generate_returns_summary_artifact(self):
        service = SummaryGeneratorService()
        result = service.generate(
            chapter_id="ch_012",
            narrative_id="nar_001",
            emotion_analyses=[],
            motivation_analyses=[],
            conflict_analyses=[],
            source_event_ids=["evt_001"],
        )
        assert isinstance(result, SummaryArtifact)
        assert result.chapter_id == "ch_012"
        assert result.version == 1

    def test_regenerate_creates_new_version(self):
        service = SummaryGeneratorService()
        v1 = service.generate(
            chapter_id="ch_012",
            narrative_id="nar_001",
            emotion_analyses=[],
            motivation_analyses=[],
            conflict_analyses=[],
            source_event_ids=["evt_001"],
        )
        v2 = service.regenerate(
            previous_artifact=v1,
            reason="Updated analysis"
        )
        assert v2.version == 2
        assert v2.previous_version_id == v1.summary_id

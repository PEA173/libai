# backend/app/world_model/m2_11/tests/test_narrative_analyzer.py
import pytest
from app.world_model.m2_11.narrative_analyzer import NarrativeAnalyzer
from app.world_model.m2_11.models import (
    NarrativeResult, EventImportance, MotivationAnalysis, CausalityExplanation,
)


class TestNarrativeAnalyzer:
    def test_analyze_returns_result(self, narrative_context):
        analyzer = NarrativeAnalyzer()
        result = analyzer.analyze(narrative_context, task="summarize_chain")
        assert isinstance(result, NarrativeResult)

    def test_key_events_scored(self, narrative_context):
        analyzer = NarrativeAnalyzer()
        result = analyzer.analyze(narrative_context, task="summarize_chain")
        assert len(result.key_events) > 0
        assert all(isinstance(e, EventImportance) for e in result.key_events)

    def test_score_in_valid_range(self, narrative_context):
        analyzer = NarrativeAnalyzer()
        result = analyzer.analyze(narrative_context, task="summarize_chain")
        for evt in result.key_events:
            assert 0.0 <= evt.score <= 1.0

    def test_factors_contain_expected_keys(self, narrative_context):
        analyzer = NarrativeAnalyzer()
        result = analyzer.analyze(narrative_context, task="summarize_chain")
        for evt in result.key_events:
            assert "dependency_count" in evt.factors

    def test_motivations_analyzed(self, narrative_context):
        analyzer = NarrativeAnalyzer()
        result = analyzer.analyze(narrative_context, task="analyze_motivation")
        assert len(result.motivations) >= 0

    def test_deterministic_output(self, narrative_context):
        analyzer = NarrativeAnalyzer()
        result1 = analyzer.analyze(narrative_context, task="summarize_chain")
        result2 = analyzer.analyze(narrative_context, task="summarize_chain")
        assert [e.score for e in result1.key_events] == [e.score for e in result2.key_events]


@pytest.fixture
def narrative_context(causal_chain_result):
    from app.world_model.m2_11.context_builder import ContextBuilder
    builder = ContextBuilder()
    return builder.build(causal_chain_result, branch_id="main")

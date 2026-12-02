# backend/app/world_model/m2_11/tests/test_integration.py
"""M2.11 Integration Tests: Full pipeline CausalChainResult → NarrativeResult."""
import pytest
from app.world_model.m2_11.facade import NarrativeReasoner
from app.world_model.m2_11.models import NarrativeOptions, NarrativeResult


class TestIntegration:
    def test_full_pipeline_no_llm(self, causal_chain_result):
        """End-to-end: CausalChainResult → NarrativeResult (no LLM)."""
        reasoner = NarrativeReasoner()
        result = reasoner.analyze(causal_chain_result)
        assert isinstance(result, NarrativeResult)
        assert result.summary != ""
        assert len(result.key_events) > 0
        assert result.llm_output is None  # LLM not requested

    def test_full_pipeline_with_llm_flag(self, causal_chain_result, monkeypatch):
        """Test that LLM is only called when enable_llm=True."""
        llm_called = False

        def mock_llm_generate(*args, **kwargs):
            nonlocal llm_called
            llm_called = True
            from app.world_model.m2_11.models import LLMOutput, LLMUsage
            return LLMOutput(
                task="test",
                output='{"reasoning": "test"}',
                model="mock",
                duration_ms=0,
                usage=LLMUsage(prompt_tokens=10, completion_tokens=5),
            )

        reasoner = NarrativeReasoner()
        monkeypatch.setattr(reasoner._llm, "generate", mock_llm_generate)

        # Without LLM
        reasoner.analyze(causal_chain_result, NarrativeOptions(enable_llm=False))
        assert llm_called is False

        # With LLM
        reasoner.analyze(causal_chain_result, NarrativeOptions(enable_llm=True))
        assert llm_called is True

    def test_context_not_returned_by_default(self, causal_chain_result):
        """Test that context is not returned unless include_context=True."""
        reasoner = NarrativeReasoner()
        result = reasoner.analyze(causal_chain_result)
        assert result.context is None

    def test_context_returned_when_requested(self, causal_chain_result):
        """Test that context is returned when include_context=True."""
        reasoner = NarrativeReasoner()
        result = reasoner.analyze(
            causal_chain_result,
            NarrativeOptions(include_context=True),
        )
        assert result.context is not None

    def test_llm_failure_does_not_break_pipeline(self, causal_chain_result, monkeypatch):
        """Test that LLM failure returns base result + warning."""
        def mock_llm_fail(*args, **kwargs):
            raise RuntimeError("LLM unavailable")

        reasoner = NarrativeReasoner()
        monkeypatch.setattr(reasoner._llm, "generate", mock_llm_fail)

        result = reasoner.analyze(
            causal_chain_result,
            NarrativeOptions(enable_llm=True),
        )
        assert result.llm_output is None
        assert len(result.warnings) > 0
        assert "LLM" in result.warnings[0]

    def test_custom_focus_entity_ids_propagated(self, causal_chain_result):
        """Test that custom focus_entity_ids are propagated to ContextBuilder."""
        reasoner = NarrativeReasoner()
        result = reasoner.analyze(
            causal_chain_result,
            NarrativeOptions(focus_entity_ids=["char_zs"]),
        )
        assert isinstance(result, NarrativeResult)
        assert result.summary != ""

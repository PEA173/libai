# backend/app/world_model/m2_11/tests/test_llm_adapter.py
"""Test M2.11 LLMAdapter with Mock LLM."""
import pytest
from app.world_model.m2_11.llm_adapter import LLMAdapter
from app.world_model.m2_11.models import LLMOutput, LLMUsage


class MockLLM:
    """Mock LLM provider for testing."""

    def __init__(self, response='{"reasoning":"test","confidence":0.9,"evidence":[]}'):
        self.response = response
        self.call_count = 0
        self.last_prompt = None

    def generate(self, prompt: str) -> str:
        self.call_count += 1
        self.last_prompt = prompt
        return self.response


class TestLLMAdapter:
    def test_build_prompt_summarize_chain(self):
        """Test prompt building for summarize_chain task."""
        adapter = LLMAdapter(provider=MockLLM())
        prompt = adapter._build_prompt(
            task="summarize_chain",
            variables={"event_chain": "evt_1 -> evt_2", "timeline": "ch1"},
        )
        assert "evt_1 -> evt_2" in prompt
        assert "ch1" in prompt

    def test_build_prompt_analyze_motivation(self):
        """Test prompt building for analyze_motivation task."""
        adapter = LLMAdapter(provider=MockLLM())
        prompt = adapter._build_prompt(
            task="analyze_motivation",
            variables={"entity_name": "张三", "entity_state": "active", "event_chain": "evt_1"},
        )
        assert "张三" in prompt
        assert "active" in prompt
        assert "evt_1" in prompt

    def test_build_prompt_explain_causality(self):
        """Test prompt building for explain_causality task."""
        adapter = LLMAdapter(provider=MockLLM())
        prompt = adapter._build_prompt(
            task="explain_causality",
            variables={"cause_event": "evt_1", "effect_event": "evt_2", "causal_evidence": "link"},
        )
        assert "evt_1" in prompt
        assert "evt_2" in prompt
        assert "link" in prompt

    def test_parse_valid_json_output(self):
        """Test parsing valid JSON output from LLM."""
        adapter = LLMAdapter(provider=MockLLM())
        raw = '{"reasoning":"角色因失去盟友而改变行为","confidence":0.82,"evidence":["event_001"]}'
        result = adapter._parse_output(raw)
        assert isinstance(result, dict)
        assert result["reasoning"] == "角色因失去盟友而改变行为"
        assert result["confidence"] == 0.82
        assert result["evidence"] == ["event_001"]

    def test_parse_invalid_json_output(self):
        """Test parsing invalid JSON returns error dict."""
        adapter = LLMAdapter(provider=MockLLM())
        raw = "not valid json"
        result = adapter._parse_output(raw)
        assert isinstance(result, dict)
        assert "error" in result

    def test_parse_missing_required_keys(self):
        """Test parsing JSON missing required keys returns error."""
        adapter = LLMAdapter(provider=MockLLM())
        raw = '{"foo": "bar"}'
        result = adapter._parse_output(raw)
        assert isinstance(result, dict)
        assert "error" in result

    def test_generate_returns_llm_output(self):
        """Test generate returns LLMOutput on success."""
        mock = MockLLM()
        adapter = LLMAdapter(provider=mock)
        output = adapter.generate(task="summarize_chain", variables={"event_chain": "evt_1"})
        assert isinstance(output, LLMOutput)
        assert output.task == "summarize_chain"
        assert output.model == "mock"
        assert mock.call_count == 1

    def test_generate_handles_llm_failure(self):
        """Test generate handles LLM failure gracefully."""
        class FailingLLM:
            def generate(self, prompt):
                raise TimeoutError("LLM timeout")

        adapter = LLMAdapter(provider=FailingLLM())
        output = adapter.generate(task="summarize_chain", variables={})
        assert isinstance(output, LLMOutput)
        assert output.success is False
        assert "error" in output.metadata

    def test_generate_handles_json_parse_failure(self):
        """Test generate handles JSON parse failure gracefully."""
        mock = MockLLM(response="invalid json")
        adapter = LLMAdapter(provider=mock)
        output = adapter.generate(task="summarize_chain", variables={})
        assert isinstance(output, LLMOutput)
        assert output.success is False

    def test_usage_tracking(self):
        """Test token usage tracking."""
        mock = MockLLM()
        adapter = LLMAdapter(provider=mock)
        output = adapter.generate(task="summarize_chain", variables={})
        assert output.usage is not None
        assert isinstance(output.usage, LLMUsage)

# backend/app/world_model/m2_11/tests/test_prompts.py
"""Test M2.11 prompt templates exist and are valid."""
import os
import pytest

PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "prompts")

PROMPT_FILES = {
    "summarize_chain.txt": {
        "placeholders": ["{event_chain}", "{timeline}"],
        "task": "SUMMARIZE_CHAIN",
    },
    "analyze_motivation.txt": {
        "placeholders": ["{entity_name}", "{entity_state}", "{event_chain}"],
        "task": "ANALYZE_MOTIVATION",
    },
    "explain_causality.txt": {
        "placeholders": ["{cause_event}", "{effect_event}", "{causal_evidence}"],
        "task": "EXPLAIN_CAUSALITY",
    },
}

FORBIDDEN_CONTENT = ["generate_plot", "future_prediction", "modify_world", "create_fact"]


class TestPromptTemplates:
    def test_all_prompt_files_exist(self):
        """Verify all three prompt template files exist."""
        for filename in PROMPT_FILES:
            filepath = os.path.join(PROMPTS_DIR, filename)
            assert os.path.exists(filepath), f"Prompt file missing: {filename}"

    def test_prompt_files_not_empty(self):
        """Verify all prompt files have content."""
        for filename in PROMPT_FILES:
            filepath = os.path.join(PROMPTS_DIR, filename)
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    content = f.read()
                assert len(content.strip()) > 0, f"Prompt file empty: {filename}"

    def test_prompts_contain_expected_placeholders(self):
        """Verify prompts contain their required variable placeholders."""
        for filename, config in PROMPT_FILES.items():
            filepath = os.path.join(PROMPTS_DIR, filename)
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    content = f.read()
                for placeholder in config["placeholders"]:
                    assert placeholder in content, (
                        f"Missing placeholder {placeholder} in {filename}"
                    )

    def test_prompts_contain_output_format(self):
        """Verify prompts request structured JSON output."""
        for filename in PROMPT_FILES:
            filepath = os.path.join(PROMPTS_DIR, filename)
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    content = f.read()
                assert "reasoning" in content, (
                    f"Missing 'reasoning' in output format: {filename}"
                )
                assert "confidence" in content, (
                    f"Missing 'confidence' in output format: {filename}"
                )
                assert "evidence" in content, (
                    f"Missing 'evidence' in output format: {filename}"
                )

    def test_prompts_do_not_contain_forbidden_content(self):
        """Verify prompts do not contain forbidden instructions."""
        for filename in PROMPT_FILES:
            filepath = os.path.join(PROMPTS_DIR, filename)
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    content = f.read().lower()
                for forbidden in FORBIDDEN_CONTENT:
                    assert forbidden not in content, (
                        f"Forbidden content '{forbidden}' found in {filename}"
                    )

# backend/app/world_model/m2_11/llm_adapter.py
"""M2.11 LLMAdapter — isolated LLM integration layer."""
import json
import os
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.world_model.m2_11.models import LLMOutput, LLMUsage


class LLMAdapter:
    """Isolated LLM adapter with prompt management and error handling.

    Allowed:
    - Prompt management (load from prompts/ directory)
    - Runtime LLM call (via injected provider)
    - Retry on transient failures
    - Timeout handling
    - JSON parse and validate
    - Structured output (reasoning, confidence, evidence)

    Forbidden:
    - Querying database
    - Modifying World Model
    - Calling Graph API
    - Generating new NarrativeContext
    """

    PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "prompts")

    def __init__(self, provider=None, model=None, timeout=30, max_retries=2):
        """Initialize LLMAdapter with injected provider.

        Args:
            provider: LLM provider with generate(prompt) -> str method
            model: Model name (optional, for tracking)
            timeout: Timeout in seconds for LLM calls
            max_retries: Maximum retry attempts for transient failures
        """
        self.provider = provider
        self.model = model or "mock"
        self.timeout = timeout
        self.max_retries = max_retries

    def _build_prompt(self, task: str, variables: dict) -> str:
        """Build prompt by loading template and injecting variables.

        Args:
            task: Task name (summarize_chain, analyze_motivation, explain_causality)
            variables: Dict of variable name -> value for template injection

        Returns:
            Formatted prompt string
        """
        template_file = os.path.join(self.PROMPTS_DIR, f"{task}.txt")
        if not os.path.exists(template_file):
            return f"Task: {task}\nVariables: {variables}"

        with open(template_file, "r", encoding="utf-8") as f:
            prompt = f.read()

        # Inject variables into template
        for key, value in variables.items():
            placeholder = "{" + key + "}"
            prompt = prompt.replace(placeholder, str(value))

        return prompt

    def _parse_output(self, raw: str) -> dict:
        """Parse and validate LLM JSON output.

        Args:
            raw: Raw string output from LLM

        Returns:
            Dict with parsed data or error info
        """
        # Clean up raw output
        raw = raw.strip()

        # Try to extract JSON from markdown code blocks
        if "```json" in raw:
            start = raw.index("```json") + 7
            end = raw.index("```", start)
            raw = raw[start:end].strip()
        elif "```" in raw:
            start = raw.index("```") + 3
            end = raw.index("```", start)
            raw = raw[start:end].strip()

        # Parse JSON
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as e:
            return {"error": f"JSON parse error: {str(e)}"}

        # Validate required keys
        required_keys = ["reasoning", "confidence", "evidence"]
        missing = [k for k in required_keys if k not in data]
        if missing:
            return {"error": f"Missing required keys: {missing}"}

        return data

    def generate(self, task: str, variables: dict) -> "LLMOutput":
        """Generate LLM output for given task.

        Args:
            task: Task name
            variables: Template variables

        Returns:
            LLMOutput with success or failure info
        """
        from app.world_model.m2_11.models import LLMOutput, LLMUsage

        prompt = self._build_prompt(task, variables)
        start_time = time.time()

        # Attempt LLM call with retries
        for attempt in range(self.max_retries + 1):
            try:
                if self.provider is None:
                    raise RuntimeError("No LLM provider configured")

                raw_output = self.provider.generate(prompt)
                duration_ms = int((time.time() - start_time) * 1000)

                # Parse output
                parsed = self._parse_output(raw_output)

                if "error" in parsed:
                    return LLMOutput(
                        task=task,
                        output=raw_output,
                        model=self.model,
                        duration_ms=duration_ms,
                        usage=LLMUsage(),
                        success=False,
                        metadata={"error": parsed["error"]},
                    )

                return LLMOutput(
                    task=task,
                    output=raw_output,
                    model=self.model,
                    duration_ms=duration_ms,
                    usage=LLMUsage(),
                    confidence=parsed.get("confidence"),
                    metadata={
                        "reasoning": parsed.get("reasoning"),
                        "evidence": parsed.get("evidence"),
                        "parsed": parsed,
                    },
                )

            except Exception as e:
                if attempt == self.max_retries:
                    duration_ms = int((time.time() - start_time) * 1000)
                    return LLMOutput(
                        task=task,
                        output="",
                        model=self.model,
                        duration_ms=duration_ms,
                        usage=LLMUsage(),
                        success=False,
                        metadata={"error": f"{type(e).__name__}: {str(e)}"},
                    )
                # Wait before retry
                time.sleep(0.1 * (attempt + 1))

        # Should not reach here, but safety fallback
        duration_ms = int((time.time() - start_time) * 1000)
        return LLMOutput(
            task=task,
            output="",
            model=self.model,
            duration_ms=duration_ms,
            usage=LLMUsage(),
            success=False,
            metadata={"error": "Max retries exceeded"},
        )

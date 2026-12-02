"""Async LLM client with Ollama and OpenAI-compatible API support."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

from app.reader_v2.infra.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_PROVIDER, OLLAMA_BASE_URL, OLLAMA_MODEL

if TYPE_CHECKING:
    from app.reader_v2.infra.anthropic_client import AnthropicClient
    from app.reader_v2.infra.openai_client import OpenAICompatibleClient

logger = logging.getLogger(__name__)


@dataclass
class LlmUsage:
    """Token usage from an LLM call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class ToolCall:
    """A single tool invocation requested by the model."""

    name: str
    arguments: dict = field(default_factory=dict)


# Global semaphore to serialize Ollama calls (single GPU processes one request at a time).
# Without this, concurrent novel analyses cause timeout cascades.
_llm_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    """Lazily create semaphore in the running event loop."""
    global _llm_semaphore
    if _llm_semaphore is None:
        _llm_semaphore = asyncio.Semaphore(1)
    return _llm_semaphore


class LLMError(Exception):
    """Base exception for LLM client errors."""


class LLMTimeoutError(LLMError):
    """Raised when LLM request times out."""


class LLMParseError(LLMError):
    """Raised when JSON parsing of LLM response fails."""


def _strip_thinking(text: str) -> str:
    """Strip <think>...</think> blocks, including unclosed ones (truncated responses)."""
    # First strip closed <think>...</think> blocks
    result = re.sub(r"<think>[\s\S]*?</think>", "", text)
    # Then strip unclosed <think> blocks (response truncated before </think>)
    result = re.sub(r"<think>[\s\S]*$", "", result)
    return result


def _extract_json(text: str) -> dict:
    """Try to extract JSON from text that may contain markdown fences or extra text."""
    # Strip <think>...</think> blocks (reasoning/thinking mode output from some LLMs)
    cleaned = _strip_thinking(text)
    # Strip markdown code fences
    cleaned = re.sub(r"```(?:json)?\s*", "", cleaned)
    cleaned = cleaned.strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.debug("[llm_client] Suppressed: %s", exc)

    # Try to find JSON object {...} or array [{...}]
    for pattern in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
        match = re.search(pattern, cleaned)
        if match:
            try:
                parsed = json.loads(match.group())
                # If LLM returned array, extract first dict element
                if isinstance(parsed, list):
                    dicts = [x for x in parsed if isinstance(x, dict)]
                    if dicts:
                        return dicts[0]
                return parsed
            except json.JSONDecodeError:
                continue

    # Try to repair truncated JSON (output hit max_tokens limit)
    # Find the last valid JSON object by progressively closing brackets
    if cleaned.startswith("{") or cleaned.startswith("["):
        repair_text = cleaned
        for attempt in range(10):
            # Count unclosed brackets and try to close them
            opens = repair_text.count("{") - repair_text.count("}")
            open_arr = repair_text.count("[") - repair_text.count("]")
            suffix = "]" * max(open_arr, 0) + "}" * max(opens, 0)
            if not suffix:
                break
            try:
                repaired = json.loads(repair_text + suffix)
                logger.warning("Repaired truncated JSON (added %d closing brackets, attempt %d)", len(suffix), attempt)
                if isinstance(repaired, list):
                    dicts = [x for x in repaired if isinstance(x, dict)]
                    if dicts:
                        return dicts[0]
                return repaired
            except json.JSONDecodeError:
                # Remove trailing partial value and retry
                repair_text = repair_text.rsplit(",", 1)[0] if "," in repair_text else repair_text[:-1]
                continue

        # Last resort: find the largest parseable JSON object substring
        # Scan for balanced { ... } blocks from the start
        brace_depth = 0
        last_valid_end = -1
        for i, c in enumerate(cleaned):
            if c == "{":
                brace_depth += 1
            elif c == "}":
                brace_depth -= 1
                if brace_depth == 0:
                    last_valid_end = i + 1
                    break  # Found first complete top-level object
        if last_valid_end > 0:
            try:
                result = json.loads(cleaned[:last_valid_end])
                logger.warning("Extracted first complete JSON object (%d chars)", last_valid_end)
                if isinstance(result, list):
                    dicts = [x for x in result if isinstance(x, dict)]
                    if dicts:
                        return dicts[0]
                return result
            except json.JSONDecodeError as exc:
                logger.debug("[llm_client] Suppressed: %s", exc)

    # Show cleaned text in error (not raw <think> output which is useless noise)
    raise LLMParseError(f"Failed to extract JSON from LLM response: {cleaned[:200]}...")


class LLMClient:
    """Async client for Ollama API with structured output support."""

    def __init__(
        self,
        base_url: str = OLLAMA_BASE_URL,
        model: str = OLLAMA_MODEL,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model

    async def generate(
        self,
        system: str,
        prompt: str,
        format: dict | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: int = 120,
        num_ctx: int | None = None,
    ) -> tuple[str | dict, LlmUsage]:
        """Call LLM via the unified llm_helper gateway (AGENTS.md 规则 C).

        Returns (content, usage) tuple. Content is dict when format is given
        (JSON parsed via gateway), str otherwise.
        """
        from app.reader_v2.llm_gateway import reader_generate

        return await reader_generate(
            system, prompt, format=format,
            temperature=temperature, max_tokens=max_tokens,
            timeout=timeout, num_ctx=num_ctx,
        )

    async def generate_stream(
        self,
        system: str,
        prompt: str,
        timeout: int = 180,
    ) -> AsyncIterator[str]:
        """Stream tokens from the unified llm_helper gateway.

        NOTE: This method does NOT acquire the LLM semaphore. Chat/QA streaming
        must remain responsive even when analysis is running. Ollama handles
        concurrent request queueing internally — the chat request will wait in
        Ollama's queue until the current analysis chunk finishes, then stream
        immediately. This avoids indefinite Python-level blocking.
        """
        from app.reader_v2.llm_gateway import reader_generate_stream

        async for token in reader_generate_stream(system, prompt, timeout=timeout):
            yield token

    async def generate_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> tuple[str | None, list[ToolCall]]:
        """Ollama does not support agent tool calling here — weak local models
        produce unreliable tool calls, so agent QA falls back to the RAG
        pipeline (agent_qa_service catches NotImplementedError)."""
        raise NotImplementedError("Ollama provider does not support tool calling")


# Module-level singleton
_client: LLMClient | OpenAICompatibleClient | AnthropicClient | None = None


def get_llm_client() -> LLMClient | OpenAICompatibleClient | AnthropicClient:
    """Return module-level singleton LLM client based on LLM_PROVIDER config.

    Always reads config.* dynamically — never uses module-level imports of
    LLM_PROVIDER / LLM_API_KEY / etc., which are frozen snapshots from import
    time and do NOT reflect runtime hot-switches via update_cloud_config().
    """
    global _client
    if _client is None:
        from app.reader_v2.infra import config as _cfg  # dynamic read every time
        if _cfg.LLM_PROVIDER == "openai":
            if not _cfg.LLM_API_KEY:
                raise ValueError("LLM_API_KEY is required when LLM_PROVIDER=openai")
            if not _cfg.LLM_BASE_URL:
                raise ValueError("LLM_BASE_URL is required when LLM_PROVIDER=openai")
            if _cfg.LLM_PROVIDER_FORMAT == "anthropic":
                from app.reader_v2.infra.anthropic_client import AnthropicClient
                _client = AnthropicClient(
                    base_url=_cfg.LLM_BASE_URL,
                    api_key=_cfg.LLM_API_KEY,
                    model=_cfg.LLM_MODEL or "claude-sonnet-4-6",
                )
            else:
                from app.reader_v2.infra.openai_client import OpenAICompatibleClient
                _client = OpenAICompatibleClient(
                    base_url=_cfg.LLM_BASE_URL,
                    api_key=_cfg.LLM_API_KEY,
                    model=_cfg.LLM_MODEL or "gpt-4o",
                )
        else:
            _client = LLMClient(
                base_url=_cfg.OLLAMA_BASE_URL,
                model=_cfg.OLLAMA_MODEL,
            )
    return _client

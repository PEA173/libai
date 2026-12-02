"""Async client for Anthropic Claude API.

Anthropic uses a different protocol from OpenAI:
  - Auth:     x-api-key + anthropic-version headers (not Bearer)
  - Endpoint: POST /v1/messages (not /chat/completions)
  - System:   top-level "system" field (not a message role)
  - Response: content[0].text (not choices[0].message.content)
  - Tokens:   usage.input_tokens / output_tokens (not prompt/completion)
  - Stream:   typed SSE events (content_block_delta, message_stop)

Interface is intentionally identical to OpenAICompatibleClient so the
factory in llm_client.py can swap it in transparently.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

import httpx

from app.reader_v2.infra.llm_client import LLMError, LLMTimeoutError, LlmUsage, ToolCall, _extract_json
from app.reader_v2.infra.openai_client import _repair_truncated_json

logger = logging.getLogger(__name__)

# Anthropic API version header (required by the API)
_ANTHROPIC_VERSION = "2023-06-01"

# Reuse the cloud semaphore from openai_client (3 concurrent cloud calls)
from app.reader_v2.infra.openai_client import _get_cloud_semaphore  # noqa: E402


class AnthropicClient:
    """Async client for Anthropic Claude API."""

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": _ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def _make_client(self, timeout: float | httpx.Timeout) -> httpx.AsyncClient:
        """Create httpx client honoring env proxy (required for geo-restricted regions)."""
        return httpx.AsyncClient(trust_env=True, timeout=timeout)

    async def generate(
        self,
        system: str,
        prompt: str,
        format: dict | None = None,  # noqa: A002
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: int = 120,
        num_ctx: int | None = None,  # ignored — Anthropic manages context internally
    ) -> tuple[str | dict, LlmUsage]:
        """Call LLM via the unified llm_helper gateway (AGENTS.md 规则 C).

        Returns (content, usage) tuple. Content is dict when format is given
        (JSON parsed via gateway), str otherwise.
        Note: Anthropic protocol is routed through llm_helper which handles
        the /v1/messages system-prompt array format internally.
        """
        from app.reader_v2.llm_gateway import reader_generate

        return await reader_generate(
            system, prompt, format=format,
            temperature=temperature, max_tokens=max_tokens,
            timeout=timeout, num_ctx=num_ctx,
        )

    async def generate_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        timeout: int = 120,
    ) -> tuple[str | None, list[ToolCall]]:
        """Tool-use 调用默认回退 RAG（AGENTS.md 规则 C）。"""
        raise NotImplementedError("Reader tool-calling is not routed through llm_helper; use RAG QA mode")

    async def generate_stream(
        self,
        system: str,
        prompt: str,
        timeout: int = 180,
    ) -> AsyncIterator[str]:
        """Stream tokens via the unified llm_helper gateway."""
        from app.reader_v2.llm_gateway import reader_generate_stream

        async for token in reader_generate_stream(system, prompt, timeout=timeout):
            yield token

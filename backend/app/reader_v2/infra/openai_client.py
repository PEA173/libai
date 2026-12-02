"""Async client for OpenAI-compatible APIs (Kimi, DeepSeek, Qwen Cloud, etc.)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

import httpx

from app.reader_v2.infra.llm_client import LLMError, LLMTimeoutError, LlmUsage, ToolCall, _extract_json

logger = logging.getLogger(__name__)


def _repair_truncated_json(text: str) -> str:
    """Attempt to repair truncated JSON by closing open brackets/braces.

    When the API hits max_tokens, the JSON output is cut mid-stream.
    Strategy: find the last position that ends a complete JSON value at the
    array/object element level (i.e. after `}`, `]`, a quoted string value,
    number, true/false/null that follows a `:`), trim there, close brackets.
    """
    text = text.rstrip()

    # Scan the string to find "safe cut points" — positions after which we
    # could trim and still have all preceding elements be complete.
    # A safe cut point is right after a complete value that is an element in
    # an array or the value side of a key-value pair in an object.
    safe_cuts: list[int] = []
    stack: list[str] = []  # '{' or '['
    in_string = False
    escape = False
    after_colon = False  # True when we've seen ':' and awaiting value

    i = 0
    while i < len(text):
        ch = text[i]
        if escape:
            escape = False
            i += 1
            continue
        if ch == "\\" and in_string:
            escape = True
            i += 1
            continue
        if ch == '"':
            if in_string:
                in_string = False
                if after_colon or (stack and stack[-1] == "["):
                    safe_cuts.append(i + 1)
                    after_colon = False
            else:
                in_string = True
            i += 1
            continue
        if in_string:
            i += 1
            continue

        # Skip whitespace outside strings
        if ch in (" ", "\n", "\r", "\t"):
            i += 1
            continue

        if ch in ("{", "["):
            stack.append(ch)
            after_colon = False
        elif ch == "}":
            if stack and stack[-1] == "{":
                stack.pop()
            safe_cuts.append(i + 1)
            after_colon = False
        elif ch == "]":
            if stack and stack[-1] == "[":
                stack.pop()
            safe_cuts.append(i + 1)
            after_colon = False
        elif ch == ":":
            after_colon = True
        elif ch == ",":
            after_colon = False
        elif after_colon or (stack and stack[-1] == "["):
            # Numbers, true, false, null
            j = i
            while j < len(text) and text[j] not in (",", "}", "]", " ", "\n", "\r", "\t"):
                j += 1
            safe_cuts.append(j)
            after_colon = False
            i = j
            continue
        i += 1

    # Pick the last safe cut point
    if safe_cuts:
        text = text[:safe_cuts[-1]]

    # Remove trailing comma
    text = text.rstrip().rstrip(",")

    # Remove trailing incomplete primitive values (e.g. "fal" from "false")
    # by checking if text ends with a non-quoted non-bracket token
    stripped = text.rstrip()
    if stripped and stripped[-1] not in ('"', '}', ']', '{', '['):
        # Might be a truncated number/literal — check if it's valid
        # Find start of the trailing token
        j = len(stripped) - 1
        while j > 0 and stripped[j - 1] not in (':', ',', '[', '{', ' ', '\n'):
            j -= 1
        trailing = stripped[j:]
        # Valid primitives: true, false, null, or a complete number
        valid_primitives = {"true", "false", "null"}
        try:
            float(trailing)
            is_valid = True
        except ValueError:
            is_valid = trailing in valid_primitives
        if not is_valid:
            # Remove the incomplete primitive and the preceding ':'
            text = stripped[:j].rstrip().rstrip(":").rstrip().rstrip(",")

    # Remove trailing orphaned key (key without value)
    # Patterns: ..., "key" or ..., "key": or ...{"key" or ...{"key":
    import re
    # Remove ,"key": or ,"key" at end
    text = re.sub(r',\s*"[^"]*"\s*:?\s*$', '', text)
    # Remove orphaned key right after opening brace: {"key": → {
    text = re.sub(r'(\{)\s*"[^"]*"\s*:?\s*$', r'\1', text)
    text = text.rstrip().rstrip(",")

    # Re-scan to find unclosed brackets
    stack = []
    in_string = False
    escape = False
    for ch in text:
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch in ("{", "["):
            stack.append(ch)
        elif ch == "}":
            if stack and stack[-1] == "{":
                stack.pop()
        elif ch == "]":
            if stack and stack[-1] == "[":
                stack.pop()

    closers = ""
    for opener in reversed(stack):
        closers += "]" if opener == "[" else "}"

    repaired = text + closers
    logger.info("Repaired truncated JSON: trimmed to %d chars, added %d closers",
                len(text), len(closers))
    return repaired


# Cloud APIs can handle parallel requests — allow up to 3 concurrent calls.
_cloud_semaphore: asyncio.Semaphore | None = None


def _get_cloud_semaphore() -> asyncio.Semaphore:
    """Lazily create semaphore in the running event loop."""
    global _cloud_semaphore
    if _cloud_semaphore is None:
        _cloud_semaphore = asyncio.Semaphore(3)
    return _cloud_semaphore


class OpenAICompatibleClient:
    """Async client for OpenAI-compatible APIs."""

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _make_client(self, timeout: float | httpx.Timeout) -> httpx.AsyncClient:
        """Create httpx client honoring system proxy env vars.

        trust_env=True is required for users in geo-restricted regions who
        reach Anthropic/OpenAI via Clash/V2Ray. If proxy is down, requests
        fail with a clear ConnectError (preferable to silent 403 geo-block).
        """
        return httpx.AsyncClient(trust_env=True, timeout=timeout)

    def _is_local_server(self) -> bool:
        return any(host in self.base_url for host in ("localhost", "127.0.0.1", "0.0.0.0"))

    async def generate(
        self,
        system: str,
        prompt: str,
        format: dict | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: int = 120,
        num_ctx: int | None = None,  # ignored, Ollama-only
    ) -> tuple[str | dict, LlmUsage]:
        """Call cloud LLM via the unified llm_helper gateway (AGENTS.md 规则 C).

        Returns (content, usage) tuple. Content is dict when format is given
        (JSON parsed via gateway), str otherwise.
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
        """Tool-use 调用默认回退 RAG（AGENTS.md 规则 C）。

        llm_helper 统一网关不转发裸工具调用协议；QA_MODE 默认 rag，
        agent 模式回退由 agent_qa_service 调用方捕获 NotImplementedError 处理。
        """
        raise NotImplementedError("Reader tool-calling is not routed through llm_helper; use RAG QA mode")

    async def generate_stream(
        self,
        system: str,
        prompt: str,
        timeout: int = 180,
    ) -> AsyncIterator[str]:
        """Stream tokens via the unified llm_helper gateway.

        Does NOT acquire the semaphore (same rationale as Ollama streaming).
        """
        from app.reader_v2.llm_gateway import reader_generate_stream

        async for token in reader_generate_stream(system, prompt, timeout=timeout):
            yield token

"""
AI-Reader LLM 网关适配层（AGENTS.md 规则 C 红线）。

所有 LLM 调用必须通过 app.core.llm_helper，禁止直连 API。
本模块把 AI-Reader-V2 的 LLMClient.generate / generate_stream 接口
转发到 llm_helper.call_llm / stream_* 实现：

  - 非流式:   call_llm(messages=..., model=..., provider=..., api_key=..., base_url=...)
  - 流式:     stream_ollama_native / stream_openai_compatible（SSE 帧解析为纯 token）

模型配置跟随 reader_v2.infra.config（Ollama 本地 + 云端双轨），
显式传入 api_key/base_url 跳过全局白名单改写，保证 AI-Reader 提取链路
使用其自有的模型配置（决定性的分析质量），同时满足"统一网关"红线。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

logger = logging.getLogger(__name__)

_READER_FEATURE_DOMAIN = "reader_analysis"

# Ollama 可用模型探测缓存：{model: bool} 或 None（未探测）
# V22.25: 配置的模型在本机不存在时自动兜底到第一个可用模型，
# 否则分析任务会在 ollama 404 中静默失败（用户看到"无内容"）。
_ollama_available_cache: dict[str, list[str]] | None = None


async def _ollama_installed_models() -> list[str] | None:
    """探测本机 Ollama 已安装模型（进程级缓存，探测失败返回 None）。

    None = 探测失败（Ollama 未运行/网络不通）→ 调用方应信任配置值。
    """
    global _ollama_available_cache
    if _ollama_available_cache is not None:
        return _ollama_available_cache
    import httpx

    base_url = _cfg_ollama_base()
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base_url}/api/tags")
            if resp.status_code == 200:
                data = resp.json()
                models = [m.get("name", "") for m in data.get("models", [])]
                _ollama_available_cache = models
                return models
    except Exception as e:
        logger.warning(f"[ReaderLLM] Ollama 模型探测失败，使用配置模型: {e}")
    _ollama_available_cache = []
    return None


def _cfg_ollama_base() -> str:
    from app.reader_v2.infra import config as _cfg

    return _cfg.OLLAMA_BASE_URL


def _resolve_llm_route() -> tuple[str, str, str, str]:
    """返回 (llm_helper_provider, model, api_key, base_url)。"""
    from app.reader_v2.infra import config as _cfg

    # 1. 优先使用用户选择的全局激活模型或具体已配置模型
    if _cfg.READER_MODEL_MODE == "global" or (_cfg.READER_MODEL_MODE not in ("ollama", "") and _cfg.READER_SELECTED_MODEL_ID):
        m = _cfg.get_global_active_model()
        if m and m.get("modelId"):
            return m["provider"], m["modelId"], m["apiKey"], m["baseUrl"]

    # 2. 若显式配置了 reader 自身 cloud openai
    if _cfg.LLM_PROVIDER == "openai":
        model = _cfg.LLM_MODEL or ""
        api_key = _cfg.LLM_API_KEY or ""
        base_url = _cfg.LLM_BASE_URL or ""
        if _cfg.LLM_PROVIDER_FORMAT == "anthropic":
            return "anthropic", model, api_key, base_url
        return "openai", model, api_key, base_url

    # 3. 默认本地 Ollama
    return "ollama", _cfg.OLLAMA_MODEL, "ollama", _cfg.OLLAMA_BASE_URL


async def reader_generate(
    system: str,
    prompt: str,
    format: dict | None = None,  # noqa: A002  # 仅影响返回类型，不传递原生 schema
    temperature: float = 0.1,
    max_tokens: int = 4096,
    timeout: int = 120,
    num_ctx: int | None = None,  # noqa: ARG001  # llm_helper 内部自行管理上下文窗口
) -> tuple[str | dict, Any]:
    """AI-Reader 非流式 LLM 调用统一出口。

    Returns (content, usage) — content 为 dict 当 format 给定（JSON 解析兜底），
    否则为 str。usage 为 llm_helper 侧用量统计容器。
    """
    from app.core.llm_helper import call_llm
    from app.reader_v2.infra.llm_client import LlmUsage, _extract_json

    provider, model, api_key, base_url = _resolve_llm_route()

    # V22.25: Ollama 配置模型不存在时兜底到第一个可用模型，
    # 避免分析任务因 404 静默失败（表现为工具页"无内容"）。
    if provider == "ollama" and model:
        installed = await _ollama_installed_models()
        if installed and model not in installed:
            matched = any(
                model.split(":")[0] == m.split(":")[0] for m in installed
            )
            if not matched:
                fallback = installed[0]
                logger.warning(
                    f"[ReaderLLM] 配置模型 {model} 本机不存在，兜底使用 {fallback}（可用: {installed}）"
                )
                model = fallback

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]

    # AGENTS 规则 C:所有 LLM 调用走 llm_helper。这里显式传 api_key/base_url
    # 跳过白名单改写与 VRAM 自动降级,让 AI-Reader 用自己配置的模型,
    # 保证分析结果确定性。
    # 当调用方传 format(JSON schema)时,启用 Ollama 原生结构化输出约束
    # (grammar 强制 JSON 合法性),避免小模型回 prose 导致 JSON 解析失败。
    # 同时在 schema 模式下抬高 predict_cap,使 schema 输出不被 2048 token 截断。
    #
    # provider=="ollama" 时降级为宽松 "json" 字符串模式而非完整 schema dict:
    #   完整 schema grammar 在 ≤3B 小模型上倾向退化为"全空合规 JSON"(最简合法对象),
    #   实测江贺/白鹤/山顶等真实实体全被丢弃。schema 文本已嵌入 system_prompt,
    #   grammar 只需保证合法 JSON,模型仍按 prompt 指令抽取完整内容。
    #   provider 为云/OpenAI 兼容时保持 schema dict 透传(若将来 llm_helper 支持)。
    if isinstance(format, dict):
        schema_for_ollama = "json" if provider == "ollama" else format
    elif isinstance(format, str):
        schema_for_ollama = format
    else:
        schema_for_ollama = None
    predict_cap = max(max_tokens, 4096) if schema_for_ollama is not None else None
    content: str = await call_llm(
        messages=messages,
        model=model,
        provider=provider,
        temperature=temperature,
        max_tokens=max_tokens,
        api_key=api_key,
        base_url=base_url,
        skip_auto_injection=True,
        feature_domain=_READER_FEATURE_DOMAIN,
        session_type="main",
        json_schema=schema_for_ollama,
        predict_cap=predict_cap,
    )

    usage = LlmUsage(
        prompt_tokens=0,
        completion_tokens=len(content) // 2,
        total_tokens=len(content) // 2,
    )

    if format is not None:
        try:
            return json.loads(content), usage
        except json.JSONDecodeError:
            try:
                return _extract_json(content), usage
            except Exception as exc:  # 解析失败仍返回原文，交由调用方校验
                logger.warning("[ReaderGateway] JSON 提取失败: %s", exc)
                return content, usage
    return content, usage


async def reader_generate_stream(
    system: str,
    prompt: str,
    timeout: int = 180,
) -> AsyncIterator[str]:
    """AI-Reader 流式 LLM 调用统一出口。

    转发到 llm_helper 的流式生成器（Ollama 原生 / OpenAI 兼容 / Anthropic），
    将 SSE 帧解析为纯 token 字符串序列。
    """
    from app.reader_v2.infra import config as _cfg

    provider, model, api_key, base_url = _resolve_llm_route()
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]

    if provider == "anthropic":
        async for token in _stream_anthropic(base_url, api_key, model, messages, timeout):
            yield token
    elif provider == "ollama":
        async for token in _stream_ollama(base_url, model, messages):
            yield token
    else:
        async for token in _stream_openai_compat(base_url, api_key, model, messages):
            yield token


async def _stream_ollama(
    base_url: str,
    model: str,
    messages: list[dict],
) -> AsyncIterator[str]:
    """Ollama 原生流式：解析 SSE 帧 data:{...} 提取 type=content token。"""
    from app.core.llm_helper import stream_ollama_native

    async for frame in stream_ollama_native(base_url, model, messages, temperature=0.1):
        token = _parse_sse_content(frame)
        if token:
            yield token


async def _stream_openai_compat(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
) -> AsyncIterator[str]:
    """OpenAI 兼容流式：解析 SSE 帧 data:{...} 提取 type=content token。"""
    from app.core.llm_helper import stream_openai_compatible

    async for frame in stream_openai_compatible(
        api_key, base_url, model, messages, temperature=0.1
    ):
        token = _parse_sse_content(frame)
        if token:
            yield token


async def _stream_anthropic(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    timeout: int,
) -> AsyncIterator[str]:
    """Anthropic 协议软流式（通过 llm_helper.call_llm 统一网关）。

    llm_helper 内部以 Anthropic Messages 协议（/v1/messages + content array）
    处理 provider="anthropic" 的非流式调用，这里拿全文后按句切分 yield，
    保证所有 LLM 调用仍然统一经由 llm_helper（AGENTS.md 规则 C）。
    """
    from app.core.llm_helper import call_llm

    content: str = await call_llm(
        messages=messages,
        model=model,
        provider="anthropic",
        temperature=0.1,
        max_tokens=4096,
        api_key=api_key,
        base_url=base_url,
        skip_auto_injection=True,
        feature_domain=_READER_FEATURE_DOMAIN,
        session_type="main",
    )
    # 软流式：按标点/换行切分，保留流式打字机体验
    import re as _re

    parts = _re.split(r"(?<=[。！？.!?；;：:\n])", content)
    for part in parts:
        if part:
            yield part


def _parse_sse_content(frame: str) -> str:
    """解析 llm_helper 流式 SSE 帧 'data: {...}\\n\\n' 提取 content 字段。"""
    try:
        line = frame.strip()
        if not line.startswith("data:"):
            return ""
        payload = json.loads(line[len("data:"):].strip())
        if payload.get("type") == "content":
            return payload.get("content", "")
    except json.JSONDecodeError as exc:
        logger.debug("[llm_gateway] Suppressed: %s", exc)
    return ""
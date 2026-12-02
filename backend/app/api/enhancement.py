# -*- coding: utf-8 -*-
"""
P0-4 AI 增强策略系统：唯一增强端点 POST /api/ai/enhance/run（SSE）。

唯一链路（用户冻结基线，纪律一）：
  ChapterEditor → useEnhancement → /api/ai/enhance/run → StrategyResolver →
  ContextBuilder → PromptComposer → call_llm（流式）→ Validator → SegmentDiff → 用户 Accept → TipTap

帧序：plan（程序化「为什么这样改」）→ content（流式正文）→ validator（首轮校验）
  → （段落 fail 时）二次定向 LLM 请求（按段落画像重新分段）→ validator2 → done。

P0-4-A 最高安全门：
  - 锁定 span 被破坏 → 本轮输出作废，直接 error 帧（正文保持原文，绝不出可用结果）；
  - 模型失败/流中断 → error 帧；
  - 前端只在用户 Accept 时才写正文（本端点永远不代写正文）。
"""
import json as _json
import logging
import asyncio
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai")

MAX_TARGET_CHARS = 12000
MAX_REVISE_ROUNDS = 1  # 段落定向修正最多 1 轮（v2 冻结：ParagraphStreamMonitor 仅监控，修正走第二次 LLM 请求）

from app.core.llm_helper import (
    PROVIDER_DEFAULT_MODELS, DEFAULT_MODEL,
    load_model_config, get_model_credentials,
    OPENAI_COMPATIBLE_PROVIDERS, refresh_credentials,
    _stream_with_key_rotation, stream_ollama_native,
)


# ---------------- 请求模型 ----------------

class EnhanceRunRequest(BaseModel):
    novel_id: str = ""
    chapter_id: str = ""
    chapter_number: int = 0
    # 目标文本（前端从 TipTap 选区/段落/整章提取）
    target_text: str = ""
    mode: str = "selection"  # selection | paragraph | chapter
    # 作者点选策略（见 enhancement_strategy.EnhancementStrategy.to_dict）
    strategy: Dict[str, Any] = {}
    model: str = ""
    provider: str = ""
    api_key: str = ""
    base_url: str = ""
    temperature: float = 0.7


# ---------------- 模型解析（复用 ai.py write/stream 逻辑） ----------------

def _ollama_base_url() -> str:
    from app.api.ollama import _ollama_base_url as _url
    return _url()


async def _resolve_ollama_model_name(requested: str) -> Optional[str]:
    """把 ollama 风格模型 id（ollama- 前缀或 name:tag）还原为 ollama 服务真实模型名。"""
    if not requested:
        return None
    import httpx
    from app.api.ollama import normalize_model_name
    candidate = requested[len("ollama-"):] if requested.startswith("ollama-") else requested
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.get(f"{_ollama_base_url().rstrip('/')}/api/tags")
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return None
    want = normalize_model_name(candidate)
    for m in data.get("models", []):
        name = m.get("name", "")
        if name and normalize_model_name(name) == want:
            return name
    return None


def _model_error_stream(msg: str):
    async def gen():
        yield f"data: {_json.dumps({'type': 'error', 'content': msg}, ensure_ascii=False)}\n\n"
        yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


async def _resolve_model(req: EnhanceRunRequest) -> Dict[str, Any]:
    """复用 ai.py write/stream 的模型解析（含 ollama 路由修复）。"""
    refresh_credentials()
    provider = req.provider or ""
    model = req.model or ""
    api_key = req.api_key or ""
    base_url = req.base_url or ""

    if not provider:
        config = load_model_config()
        default_id = config.get("defaultModelId", "")
        for m in config.get("models", []):
            if m.get("id") == default_id or (not default_id and m.get("isDefault")):
                provider = m.get("provider", "deepseek")
                model = m.get("modelId", model or PROVIDER_DEFAULT_MODELS.get(provider, DEFAULT_MODEL))
                if not api_key:
                    api_key = m.get("apiKey", "")
                if not base_url:
                    base_url = m.get("baseUrl", "")
                break
        if not provider:
            provider = "deepseek"
            resolved_model = model or default_id
            if resolved_model and (resolved_model.startswith("ollama-") or ":" in resolved_model):
                ollama_name = await _resolve_ollama_model_name(resolved_model)
                if ollama_name:
                    provider = "ollama"
                    model = ollama_name
                    base_url = base_url or _ollama_base_url()
                    api_key = api_key or "ollama"
        if not model:
            model = PROVIDER_DEFAULT_MODELS.get(provider, DEFAULT_MODEL)
    else:
        config = load_model_config()
        matched = False
        for m in config.get("models", []):
            if m.get("id") == model or m.get("modelId") == model:
                provider = m.get("provider", provider)
                if not api_key:
                    api_key = m.get("apiKey", "")
                if not base_url:
                    base_url = m.get("baseUrl", "")
                matched = True
                break
        if not matched and model and (model.startswith("ollama-") or ":" in model):
            ollama_name = await _resolve_ollama_model_name(model)
            if ollama_name:
                provider = "ollama"
                model = ollama_name
                base_url = base_url or _ollama_base_url()
                api_key = api_key or "ollama"

    actual_key, actual_url, actual_model = get_model_credentials(provider, model)
    if api_key:
        actual_key = api_key
    if base_url:
        actual_url = base_url

    return {
        "provider": provider, "model": actual_model,
        "api_key": actual_key, "base_url": actual_url,
    }


# ---------------- 流式生成 ----------------

async def _stream_generate(model_cfg: Dict[str, Any], messages: List[Dict[str, str]], temperature: float) -> Any:
    """返回 SSE 块生成器（复用 llm_helper 流式函数）。"""
    provider = model_cfg["provider"]
    if provider == "ollama":
        return stream_ollama_native(model_cfg["base_url"], model_cfg["model"], messages, temperature, max_tokens=2000)
    if provider in OPENAI_COMPATIBLE_PROVIDERS:
        return _stream_with_key_rotation(
            model_cfg["api_key"], model_cfg["base_url"], model_cfg["model"],
            messages, temperature,
            enable_thinking=False,
        )
    raise RuntimeError(f"提供商 {provider} 暂不支持流式响应")


async def _collect_stream(gen) -> Tuple[str, Dict[str, Any]]:
    """消费流，返回 (累积正文, usage)。"""
    accumulated = ""
    usage: Dict[str, Any] = {}
    async for chunk in gen:
        if not chunk.startswith("data: "):
            continue
        try:
            data = _json.loads(chunk[6:])
        except _json.JSONDecodeError:
            continue
        ctype = data.get("type")
        if ctype == "content":
            accumulated += data.get("content", "")
        elif ctype == "done":
            for k in ("prompt_tokens", "completion_tokens", "cached_tokens"):
                if data.get(k):
                    usage[k] = usage.get(k, 0) + int(data[k])
    return accumulated, usage


# ---------------- 主端点 ----------------

@router.post("/enhance/run")
async def enhance_run(request: Request):
    try:
        body = await request.json()
    except Exception:
        return _model_error_stream("请求体不是合法 JSON")

    req = EnhanceRunRequest(**{k: body.get(k) for k in EnhanceRunRequest.__fields__ if k in body})
    target_text = (req.target_text or "").strip()
    if not target_text:
        return _model_error_stream("目标文本为空")
    if len(target_text) > MAX_TARGET_CHARS:
        return _model_error_stream(f"目标文本过长（>{MAX_TARGET_CHARS} 字），请分段增强")

    # ---- 1) 策略解析（StrategyResolver） ----
    try:
        from app.core.enhancement_strategy import EnhancementStrategy, StrategyResolver, ENHANCEMENT_INTENSITIES
        strategy = EnhancementStrategy.from_dict(req.strategy)
    except Exception as e:
        logger.warning(f"[Enhance] 策略解析失败: {e}")
        return _model_error_stream(f"策略解析失败: {e}")

    err = strategy.validate()
    if err:
        return _model_error_stream(f"策略不合法: {err}")

    # ---- 2) 程序化「为什么这样改」（analyze_issues）→ plan 帧 ----
    from app.core.enhancement_context import build_enhancement_context
    from app.core.enhancement_validator import analyze_issues, validate_output

    ctx = await build_enhancement_context(
        str(req.novel_id), req.chapter_number,
        strategy.context_sources, strategy.locked_spans,
    )
    known_names = _extract_known_names(ctx.get("chars_text", ""))
    issues = analyze_issues(
        target_text, ctx.get("para_profile"), known_names,
        paragraph_policy=strategy.paragraph_policy,
    )

    # 自适应模式动态定档（按 issues 数）
    try:
        resolved = StrategyResolver.resolve(
            strategy,
            issue_count=len([i for i in issues if i.get("severity") == "high"]) or len(issues),
        )
    except ValueError as e:
        return _model_error_stream(f"策略不合法: {e}")

    # ---- 3) 上下文装配 + Prompt 组装 ----
    from app.core.enhancement_prompts import compose_enhancement_messages
    messages = compose_enhancement_messages(resolved, ctx, target_text, req.mode)

    # ---- 4) 模型解析 ----
    model_cfg = await _resolve_model(req)
    if not model_cfg["api_key"] and model_cfg["provider"] not in ("ollama", "local-engine", "local", "lmstudio", "llama_server"):
        return _model_error_stream(f"未找到 {model_cfg['provider']}/{model_cfg['model']} 的 API Key")

    # logger 证据（真实链路）
    logger.info(
        f"[Enhance] 链路证据 engine=enhance/run mode={req.mode} goals={strategy.goals} "
        f"intensity={resolved.effective_intensity} boundaries={strategy.boundaries} "
        f"ctx_sources={strategy.context_sources} paragraph_policy={resolved.paragraph_policy} "
        f"locked_spans={len(strategy.locked_spans)} issues={len(issues)} "
        f"provider={model_cfg['provider']} model={model_cfg['model']}"
    )

    async def _stream():
        # 二次定向修正会重绑定 messages（闭包外部变量）
        nonlocal messages
        # 帧 1: plan（为什么这样改）
        yield f"data: {_json.dumps({'type': 'plan', 'issues': issues, 'resolved': resolved.to_dict()}, ensure_ascii=False)}\n\n"

        # 帧 2..n: 流式正文（首轮自由增强）
        gen = await _stream_generate(model_cfg, messages, req.temperature)
        accumulated, usage = await _collect_stream(gen)

        if not accumulated.strip():
            yield f"data: {_json.dumps({'type': 'error', 'content': '模型未返回内容，请重试'}, ensure_ascii=False)}\n\n"
            yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
            return

        # 流式逐块转发（供前端打字机效果；此处已整段收集，简化为一帧）
        yield f"data: {_json.dumps({'type': 'content', 'content': accumulated}, ensure_ascii=False)}\n\n"

        round_report = None

        for round_no in range(MAX_REVISE_ROUNDS + 1):
            # ---- 5) Validator（首轮/修正轮；V2 段落节奏档随策略） ----
            report = validate_output(
                target_text, accumulated,
                locked_spans=strategy.locked_spans,
                profile=ctx.get("para_profile"),
                known_names=known_names,
                change_limit=resolved.change_limit if hasattr(resolved, "change_limit") else 0.35,
                paragraph_policy=resolved.paragraph_policy if hasattr(resolved, "paragraph_policy") else "smart",
            )
            round_report = report

            # P0-4-A: 锁定破坏 → 输出作废，不提供任何可采纳结果
            if not report["gates"]["locked"]["ok"]:
                yield f"data: {_json.dumps({'type': 'validator', 'report': report, 'round': round_no}, ensure_ascii=False)}\n\n"
                yield f"data: {_json.dumps({'type': 'error', 'content': 'AI 输出破坏了作者锁定内容，已丢弃该结果。正文保持原文未变。'}, ensure_ascii=False)}\n\n"
                yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
                return

            # V2 §10: 完整性 / Prompt 泄漏 / 异常格式 → 输出作废（不进入段落二次修正）
            hard_fail = None
            for gate_key, msg_template in (
                ("completeness", "AI 输出疑似截断或为空（内容不完整），已丢弃该结果。正文保持原文未变。"),
                ("prompt_leak", "AI 输出疑似包含提示词泄漏（寒暄/元话语），已丢弃该结果。正文保持原文未变。"),
                ("format", "AI 输出包含 Markdown/JSON 等异常格式，已丢弃该结果。正文保持原文未变。"),
            ):
                gate = report["gates"].get(gate_key) or {}
                if not gate.get("ok"):
                    hard_fail = gate.get("message") or gate_key
                    yield f"data: {_json.dumps({'type': 'validator', 'report': report, 'round': round_no}, ensure_ascii=False)}\n\n"
                    yield f"data: {_json.dumps({'type': 'error', 'content': msg_template}, ensure_ascii=False)}\n\n"
                    yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
                    return
            if hard_fail:
                return

            para = report["gates"].get("paragraph") or {}
            if para.get("checked") and para.get("verdict") == "fail" and round_no < MAX_REVISE_ROUNDS:
                # 二次定向修正（段落结构）：ParagraphStreamMonitor 仅监控，修正必须由第二次 LLM 请求完成
                revise_msg = (
                    f"上一版输出存在段落结构问题：{'；'.join(para.get('issues', [])[:2])}。"
                    "请保留全部内容与剧情事实，仅重新分段：动作、对话、心理、环境各自独立成段，"
                    "情绪转折处换段，段落长度贴合本书习惯，禁止机械按字数切段。"
                )
                messages = messages + [
                    {"role": "assistant", "content": accumulated},
                    {"role": "user", "content": revise_msg},
                ]
                yield f"data: {_json.dumps({'type': 'revise', 'content': revise_msg}, ensure_ascii=False)}\n\n"
                gen2 = await _stream_generate(model_cfg, messages, req.temperature)
                accumulated2, usage2 = await _collect_stream(gen2)
                if accumulated2.strip():
                    accumulated = accumulated2
                    for k, v in usage2.items():
                        usage[k] = usage.get(k, 0) + int(v)
                    yield f"data: {_json.dumps({'type': 'content', 'content': accumulated}, ensure_ascii=False)}\n\n"
                continue

            # ---- 最终校验帧 ----
            yield f"data: {_json.dumps({'type': 'validator', 'report': round_report, 'round': round_no}, ensure_ascii=False)}\n\n"
            break

        # ---- done 帧（携带完整报告，前端据此渲染 Segment Diff） ----
        done_data = _json.dumps({
            'type': 'done',
            'original': target_text,
            'revised': accumulated,
            'report': round_report,
            'usage': usage,
        }, ensure_ascii=False)
        yield f"data: {done_data}\n\n"

    return StreamingResponse(_stream(), media_type="text/event-stream")


def _extract_known_names(chars_text: str) -> List[str]:
    import re
    names: List[str] = []
    for line in (chars_text or "").splitlines():
        if not line.strip():
            continue
        name = re.split(r"[（｜：]", line, maxsplit=1)[0].strip()
        if 2 <= len(name) <= 8:
            names.append(name)
    return names


# ---------------- 诊断端点（供前端展示策略解析结果，不调用 LLM） ----------------

class EnhanceDiagnoseRequest(BaseModel):
    target_text: str = ""
    strategy: Dict[str, Any] = {}


@router.post("/enhance/diagnose")
async def enhance_diagnose(req: EnhanceDiagnoseRequest):
    """纯程序诊断（为什么这样改 + 策略解析），不发 LLM。"""
    from app.core.enhancement_strategy import EnhancementStrategy, StrategyResolver
    from app.core.enhancement_validator import analyze_issues

    strategy = EnhancementStrategy.from_dict(req.strategy)
    err = strategy.validate()
    if err:
        return {"ok": False, "error": err}

    issues = analyze_issues(req.target_text or "", None, [])
    try:
        resolved = StrategyResolver.resolve(strategy, issue_count=len(issues))
        resolved_dict = resolved.to_dict()
    except ValueError as e:
        return {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "issues": issues,
        "resolved": resolved_dict,
        "strategy": strategy.to_dict(),
    }
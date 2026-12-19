"""T-420：模型「测试/诊断」的结构化归因 + 一句可执行建议。

这个模块只负责两件事，不碰任何界面：
1. 把**一次真实 HTTP 往返**（成功响应、失败响应或网络异常）翻译成结构化结论：
   `reason`（哪一步失败）+ `advice`（下一步怎么办，一句话可执行）。
2. 保证返回的字段**只有真值**：拿不到就 `None`，绝不填 `-`，绝不编造数字。

调用路径（唯一）：`app/api/ai.py` 的 `POST /model-config/diagnose` 与
`POST /model-config/test`。

归因证据（2026 实机抓取，见 docs/T-420-诊断面板取证.md）：
- `nvidia/nemotron-3-super-120b-a12b` → HTTP 404，
  body `{"status":404,"title":"Not Found","detail":"Function 'ac74…': Not found for account 'Z6xT…'"}`
  → 模型在目录里，但**当前账户没有开通**，换模型才有用，改 Base URL 没用。
- `vendor-unlisted-model-9000` → HTTP 404，body `404 page not found`（网关纯文本）
  → 这是**路径**没命中，才该去查 Base URL。
两条都叫 404，处置完全不同，所以必须分开归因。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional, Set

import httpx

# ---------- 归因码（六步失败 + 四种服务端状况） ----------
REASON_OK = "ok"
REASON_ADDRESS = "address"            # 地址本身不成立（协议/格式）
REASON_DNS = "dns"                    # 域名解析不出来
REASON_CONNECT = "connect"            # 连不上（拒绝/网络不通/证书）
REASON_AUTH = "auth"                  # 密钥无效或没权限
REASON_MODEL_MISSING = "model_missing"        # 这家提供商没有这个模型
REASON_MODEL_NOT_ENTITLED = "model_not_entitled"  # 模型存在，当前账户没开通
REASON_MODEL_RETIRED = "model_retired"        # 模型已被服务商下线（HTTP 410 / EOL）
REASON_ENDPOINT_MISSING = "endpoint_missing"  # 地址里的路径没命中
REASON_TIMEOUT = "timeout"            # 超时
REASON_BAD_RESPONSE = "bad_response"  # 返回格式不对
REASON_BAD_REQUEST = "bad_request"    # 参数被拒（模型名之外的原因）
REASON_QUOTA = "quota"                # 余额/额度
REASON_RATE_LIMIT = "rate_limit"      # 限流
REASON_SERVER = "server"              # 服务商 5xx

# ---------- 中性文案：只说哪一步、下一步做什么 ----------
# 用词纪律：不出现 provider 代号、端点路径、堆栈、英文错误码。
_STEP_LABEL = {
    REASON_OK: "请求成功",
    REASON_ADDRESS: "地址格式不对",
    REASON_DNS: "域名解析失败",
    REASON_CONNECT: "连不上服务商",
    REASON_AUTH: "密钥没有通过验证",
    REASON_MODEL_MISSING: "这家提供商没有这个模型",
    REASON_MODEL_NOT_ENTITLED: "这个模型当前账户用不了",
    REASON_MODEL_RETIRED: "该模型已被服务商下线",
    REASON_ENDPOINT_MISSING: "地址里的路径不存在",
    REASON_TIMEOUT: "等太久没有响应",
    REASON_BAD_RESPONSE: "返回内容不是预期的格式",
    REASON_BAD_REQUEST: "请求被服务商拒绝了",
    REASON_QUOTA: "账户余额或额度不够",
    REASON_RATE_LIMIT: "请求太频繁被限流",
    REASON_SERVER: "服务商那边出错了",
}

_ADVICE = {
    REASON_OK: "不用改，直接用。",
    REASON_ADDRESS: "检查地址是否以 https:// 开头，并保留结尾的 /v1。",
    REASON_DNS: "检查网络或代理设置，确认这台电脑能打开该服务商的官网。",
    REASON_CONNECT: "检查网络或代理设置；本地引擎请先确认它已经启动。",
    REASON_AUTH: "密钥无效或已失效，去提供商那里更新密钥。",
    REASON_MODEL_MISSING: "这家提供商没有这个模型，去模型目录里换一个能用的。",
    REASON_MODEL_NOT_ENTITLED: "换一个模型；要用这个就在服务商后台为当前账户开通它。",
    REASON_MODEL_RETIRED: "这个模型已停止服务，请从模型列表里换一个仍在运行的模型。",
    REASON_ENDPOINT_MISSING: "地址里的路径不对，检查 Base URL 是否以 /v1 结尾、有没有多余斜杠。",
    REASON_TIMEOUT: "稍后再试，或换一个更轻量的模型。",
    REASON_BAD_RESPONSE: "确认这家提供商的接口是标准格式，或换一个模型再试。",
    REASON_BAD_REQUEST: "检查模型名与参数量设置，再试一次。",
    REASON_QUOTA: "去服务商后台充值后再试。",
    REASON_RATE_LIMIT: "等一会儿再试，或降低同时发送的请求数。",
    REASON_SERVER: "这是服务商那边的问题，稍后重试。",
}

# 请求 ID 的常见响应头（有就给，没有就不给）
_REQUEST_ID_HEADERS = ("nvcf-reqid", "x-request-id", "request-id", "x-amzn-requestid", "cf-ray")

# 密钥形状：复制诊断信息时必须脱敏
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{6,}"),
    re.compile(r"nvapi-[A-Za-z0-9_\-]{6,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{6,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9_\-.=]{6,}", re.IGNORECASE),
    re.compile(r"(?i)(api[_-]?key|token|secret)\s*[=:]\s*[A-Za-z0-9_\-.=]{6,}"),
    re.compile(r"[?&]key=[A-Za-z0-9_\-]{6,}"),
)
_REDACTED = "***"


def reason_label(reason: Optional[str]) -> str:
    """归因码 → 中性的一句话（界面上第一条结论）。"""
    return _STEP_LABEL.get(reason or "", "没能判断出原因")


def advice_for(reason: Optional[str]) -> str:
    """归因码 → 一句话可执行的下一步。"""
    return _ADVICE.get(reason or "", "把下面这段诊断信息发给我，我来看。")


def redact(text: Any, secret: str = "") -> Optional[str]:
    """去掉密钥明文。传入本次真实密钥时按值整体替换，兜底再按形状替换。"""
    if text is None:
        return None
    out = str(text)
    if secret and len(secret) >= 8:
        out = out.replace(secret, _REDACTED)
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(_REDACTED, out)
    return out


def _header_first(headers: Any, names) -> Optional[str]:
    """从响应头里取第一个非空的请求 ID。headers 可以是 httpx.Headers 或 dict。"""
    if not headers:
        return None
    try:
        items = headers.items()
    except AttributeError:
        return None
    lowered = {str(k).lower(): v for k, v in items}
    for name in names:
        value = lowered.get(name)
        if value:
            return str(value)
    return None


def _json_body(body: Optional[str]) -> Any:
    if not body:
        return None
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return None


def _provider_message(body: Optional[str]) -> Optional[str]:
    """从业者返回体里抽出最有用的一句人话（不含密钥）。"""
    data = _json_body(body)
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
        if isinstance(err, str) and err:
            return err
        for key in ("detail", "message", "msg", "title"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    if isinstance(data, list) and data and isinstance(data[0], dict):
        for key in ("message", "detail"):
            if isinstance(data[0].get(key), str):
                return data[0][key]
    if body and len(body.strip()) <= 300 and "<html" not in body.lower():
        return body.strip()
    return None


def _looks_like_html(body: Optional[str]) -> bool:
    if not body:
        return False
    head = body[:400].lower()
    return "<html" in head or "<!doctype" in head


# 实机取证确认已被官方永久下线（HTTP 410 EOL）的模型，拉取列表时直接自动清洗
KNOWN_RETIRED_MODELS: dict[str, set[str]] = {
    "nvidia": {
        "deepseek-ai/deepseek-v4.1-flash",
        "z-ai/glm-5.3",
    },
}

# 无别名映射依据、禁止猜改名的模型：同族 z-ai/glm-5.3 已实测 410 下线，
# 但 glm-5.3-flash 没有实测证据证明它对应哪个可用上游名 —— 不往
# llm_helper._MODEL_ALIASES 里编造映射，只在诊断时登记提示，让用户换
# 目录里当前账户已开通的模型。
UNVERIFIED_MODEL_ALIASES: dict[str, dict[str, str]] = {
    "nvidia": {
        "z-ai/glm-5.3-flash": (
            "该模型名没有可核实的别名映射（同族 glm-5.3 已下线），"
            "不要改名猜测；请从模型目录里换一个当前账户已开通的模型。"
        ),
    },
}


def unverified_model_alias_hint(provider: str = "", model_id: str = "") -> str:
    """命中无依据别名登记表时返回诊断提示，否则空串。"""
    pid = (provider or "").strip().lower()
    mid = (model_id or "").strip().lower()
    return UNVERIFIED_MODEL_ALIASES.get(pid, {}).get(mid, "")


def _retired_cache_path() -> Path:
    from app.core.paths import DATA_DIR

    return Path(DATA_DIR) / "retired_models.json"


def _retired_scope_key(provider: str = "", base_url: str = "") -> str:
    pid = (provider or "").strip().lower()
    if pid and pid != "custom":
        return f"provider:{pid}"
    base = (base_url or "").strip().rstrip("/").lower()
    return f"url:{base}" if base else ""


def record_retired_model(provider: str, base_url: str, model_id: str) -> None:
    """将实测确认已下线（HTTP 410 / EOL）的模型记入本地清洗账本，下次拉取列表自动过滤。"""
    mid = (model_id or "").strip().lower()
    scope = _retired_scope_key(provider, base_url)
    if not mid or not scope:
        return
    try:
        path = _retired_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, list[str]] = {}
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = {str(k): list(v) for k, v in raw.items() if isinstance(v, list)}
        items = data.setdefault(scope, [])
        if mid not in items:
            items.append(mid)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        # 清洗账本属于增强项，读写失败绝不影响主诊断链路
        return


def load_retired_models(provider: str = "", base_url: str = "") -> Set[str]:
    """返回某服务商/端点已知已下线的模型 ID 集合（小写）。"""
    out: Set[str] = set()
    pid = (provider or "").strip().lower()
    if pid in KNOWN_RETIRED_MODELS:
        out.update(m.lower() for m in KNOWN_RETIRED_MODELS[pid])
    scope = _retired_scope_key(provider, base_url)
    if not scope:
        return out
    try:
        path = _retired_cache_path()
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get(scope), list):
                out.update(str(m).strip().lower() for m in raw[scope] if str(m).strip())
    except Exception:
        return out
    return out


def classify_failure(
    status: int,
    headers: Any = None,
    body: Optional[str] = None,
    *,
    provider: str = "",
    base_url: str = "",
    model_id: str = "",
    secret: str = "",
) -> dict:
    """把一次非 2xx 响应归因成 {reason, httpStatus, requestId, providerMessage}。

    404 必须分开看（实机证据见模块头）：
      - 说「某账户下没找到这个功能/模型」→ 账户没开通，换模型；
      - 纯文本 / HTML 的 404 → 路径没命中，才去查 Base URL；
      - 标准 error.message 说模型不存在 → 模型名写错了。
    """
    text = (body or "").lower()
    err_msg = (_provider_message(body) or "").lower()

    reason: str
    if status in (401, 403):
        reason = REASON_AUTH
    elif status == 402:
        reason = REASON_QUOTA
    elif any(k in err_msg for k in ("insufficient", "quota", "balance", "credit")):
        reason = REASON_QUOTA
    elif status == 429:
        reason = REASON_RATE_LIMIT
    elif status == 410 or any(
        k in err_msg
        for k in ("end of life", "no longer available", "has been deprecated", "is deprecated", "model_deprecated")
    ):
        reason = REASON_MODEL_RETIRED
    elif status == 404:
        if "not found for account" in text or ("function" in text and "not found" in text):
            reason = REASON_MODEL_NOT_ENTITLED
        elif _looks_like_html(body) or text.strip() in ("404 page not found", "not found") or not text.strip():
            reason = REASON_ENDPOINT_MISSING
        elif "model" in err_msg and any(k in err_msg for k in ("not found", "does not exist", "unknown", "not exist")):
            reason = REASON_MODEL_MISSING
        elif model_id and model_id.lower() in text and ("not found" in text or "not exist" in text):
            reason = REASON_MODEL_MISSING
        else:
            reason = REASON_ENDPOINT_MISSING
    elif status == 400 or status == 422:
        if "api key" in err_msg or "unauthorized" in err_msg or "authentication" in err_msg:
            reason = REASON_AUTH
        elif "model" in err_msg and any(k in err_msg for k in ("not found", "not exist", "unknown", "does not exist")):
            reason = REASON_MODEL_MISSING
        else:
            reason = REASON_BAD_REQUEST
    elif status >= 500:
        reason = REASON_SERVER
    elif "invalid api key" in err_msg or "unauthorized" in err_msg:
        reason = REASON_AUTH
    else:
        reason = REASON_BAD_REQUEST

    if reason == REASON_MODEL_RETIRED and model_id:
        record_retired_model(provider, base_url, model_id)

    advice = advice_for(reason)
    _alias_hint = unverified_model_alias_hint(provider, model_id)
    if _alias_hint and reason in (
        REASON_MODEL_MISSING,
        REASON_MODEL_NOT_ENTITLED,
        REASON_MODEL_RETIRED,
    ):
        advice = f"{advice}{_alias_hint}"
    return {
        "reason": reason,
        "reasonLabel": reason_label(reason),
        "advice": advice,
        "httpStatus": int(status),
        "requestId": _header_first(headers, _REQUEST_ID_HEADERS),
        "providerMessage": redact(_provider_message(body), secret),
    }


def classify_exception(exc: BaseException, *, provider: str = "", secret: str = "") -> dict:
    """把网络异常归因成 {reason, advice, detail}。DNS / 连不上 / 超时 / 地址格式要分开。"""
    raw = str(exc)
    text = raw.lower()

    if isinstance(exc, httpx.InvalidURL) or "invalid url" in text or "missing schema" in text:
        reason = REASON_ADDRESS
    elif any(k in text for k in ("getaddrinfo", "name resolution", "nodename nor servname", "no address associated", "dns")):
        reason = REASON_DNS
    elif isinstance(exc, httpx.TimeoutException) or "timed out" in text or "timeout" in text:
        reason = REASON_TIMEOUT
    elif any(k in text for k in ("connection refused", "connect call failed", "connection reset", "ssl", "certificate", "connect")):
        reason = REASON_CONNECT
    elif isinstance(exc, ValueError) and ("json" in text or "decode" in text):
        reason = REASON_BAD_RESPONSE
    else:
        reason = REASON_CONNECT

    return {
        "reason": reason,
        "reasonLabel": reason_label(reason),
        "advice": advice_for(reason),
        "detail": redact(raw, secret),
    }


def _usage_openai(usage: Any) -> Optional[dict]:
    if not isinstance(usage, dict) or not usage:
        return None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    if prompt is None and completion is None and total is None:
        return None
    return {"promptTokens": prompt, "completionTokens": completion, "totalTokens": total}


def _usage_anthropic(usage: Any) -> Optional[dict]:
    if not isinstance(usage, dict) or not usage:
        return None
    prompt = usage.get("input_tokens")
    completion = usage.get("output_tokens")
    if prompt is None and completion is None:
        return None
    total = None
    if prompt is not None and completion is not None:
        total = prompt + completion
    return {"promptTokens": prompt, "completionTokens": completion, "totalTokens": total}


def _usage_gemini(meta: Any) -> Optional[dict]:
    if not isinstance(meta, dict) or not meta:
        return None
    prompt = meta.get("promptTokenCount")
    completion = meta.get("candidatesTokenCount")
    total = meta.get("totalTokenCount")
    if prompt is None and completion is None and total is None:
        return None
    return {"promptTokens": prompt, "completionTokens": completion, "totalTokens": total}


def _first_choice_text(data: dict) -> Optional[str]:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str) and content:
            return content[:200]
    text = choices[0].get("text") if isinstance(choices[0], dict) else None
    if isinstance(text, str) and text:
        return text[:200]
    return None


def normalize_success(
    data: Any,
    *,
    protocol: str,
    model_id: str,
    headers: Any = None,
    latency_ms: Optional[int] = None,
) -> dict:
    """2xx 响应 → 只填真值字段。格式不对就归因为 bad_response，而不是编一个模型名。"""
    if not isinstance(data, dict):
        return {
            "ok": False,
            "reason": REASON_BAD_RESPONSE,
            "reasonLabel": reason_label(REASON_BAD_RESPONSE),
            "advice": advice_for(REASON_BAD_RESPONSE),
        }

    out: dict = {
        "ok": True,
        "reason": REASON_OK,
        "reasonLabel": reason_label(REASON_OK),
        "advice": advice_for(REASON_OK),
        "actualModel": None,
        "requestId": _header_first(headers, _REQUEST_ID_HEADERS),
        "usage": None,
        "responseContent": None,
        "reasoningContent": None,
    }
    if latency_ms is not None:
        out["latencyMs"] = int(latency_ms)

    if protocol == "anthropic":
        model = data.get("model")
        out["actualModel"] = model if isinstance(model, str) and model else None
        if not out["requestId"]:
            rid = data.get("id")
            out["requestId"] = rid if isinstance(rid, str) and rid else None
        out["usage"] = _usage_anthropic(data.get("usage"))
        content = data.get("content")
        if isinstance(content, list) and content and isinstance(content[0], dict):
            text = content[0].get("text")
            if isinstance(text, str) and text:
                out["responseContent"] = text[:200]
        if not out["actualModel"] and not out["responseContent"]:
            return {**out, "ok": False, "reason": REASON_BAD_RESPONSE,
                    "reasonLabel": reason_label(REASON_BAD_RESPONSE), "advice": advice_for(REASON_BAD_RESPONSE)}
        return out

    if protocol == "gemini":
        model = data.get("modelVersion") or data.get("model")
        out["actualModel"] = model if isinstance(model, str) and model else None
        out["usage"] = _usage_gemini(data.get("usageMetadata"))
        candidates = data.get("candidates")
        if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
            parts = (candidates[0].get("content") or {}).get("parts")
            if isinstance(parts, list) and parts and isinstance(parts[0], dict):
                text = parts[0].get("text")
                if isinstance(text, str) and text:
                    out["responseContent"] = text[:200]
        if not out["actualModel"] and not out["responseContent"]:
            return {**out, "ok": False, "reason": REASON_BAD_RESPONSE,
                    "reasonLabel": reason_label(REASON_BAD_RESPONSE), "advice": advice_for(REASON_BAD_RESPONSE)}
        return out

    if protocol == "image":
        model = data.get("model")
        out["actualModel"] = model if isinstance(model, str) and model else None
        if not out["requestId"]:
            rid = data.get("id")
            out["requestId"] = rid if isinstance(rid, str) and rid else None
        items = data.get("data")
        if isinstance(items, list) and items:
            out["responseContent"] = "已返回图片数据"
        if not out["actualModel"] and not out["responseContent"]:
            out["actualModel"] = None  # 生图端点常常不回模型名，这不是格式错误
        return out

    # 默认：OpenAI 兼容
    model = data.get("model")
    out["actualModel"] = model if isinstance(model, str) and model else None
    if not out["requestId"]:
        rid = data.get("id")
        out["requestId"] = rid if isinstance(rid, str) and rid else None
    out["usage"] = _usage_openai(data.get("usage"))
    out["responseContent"] = _first_choice_text(data)
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message")
        if isinstance(message, dict):
            reasoning = message.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                out["reasoningContent"] = reasoning[:500]
    # 200 但没有 choices、没有模型名 → 这家返回的不是聊天补全
    if not isinstance(choices, list) and not out["actualModel"]:
        return {**out, "ok": False, "reason": REASON_BAD_RESPONSE,
                "reasonLabel": reason_label(REASON_BAD_RESPONSE), "advice": advice_for(REASON_BAD_RESPONSE)}
    return out


def redact_model_row(row: dict, secret: str = "") -> dict:
    """整条诊断结果过一遍脱敏（复制诊断信息前调用）。"""
    clean = {}
    for key, value in row.items():
        clean[key] = redact(value, secret) if isinstance(value, str) else value
    return clean

# ---------- 真发请求：一次诊断 = 一次真实往返 ----------
# 测试用桩：`set_transport_for_tests(httpx.MockTransport(...))` 让诊断走假 HTTP，
# 不碰网络也不改调用方代码。
_TRANSPORT: Optional[httpx.AsyncBaseTransport] = None


def set_transport_for_tests(transport: Optional[httpx.AsyncBaseTransport]) -> None:
    """测试专用：注入假 HTTP 传输层。传 None 恢复正常联网。"""
    global _TRANSPORT
    _TRANSPORT = transport


def _build_request(provider: str, base_url: str, model_id: str, test_prompt: str, kind: str) -> dict:
    """决定打哪个地址、带什么头、发什么包。只做路由，不发请求。"""
    from app.core.llm_helper import PROVIDER_BASE_URLS, PROVIDER_DEFAULT_MODELS
    from app.core.model_provider_store import canonical_provider_id

    raw_provider = provider or "deepseek"
    provider = canonical_provider_id(raw_provider, base_url) or raw_provider

    if provider == "anthropic":
        url = f"{(base_url or PROVIDER_BASE_URLS['anthropic']).rstrip('/')}/messages"
        return {
            "protocol": "anthropic",
            "url": url,
            "headers": {"anthropic-version": "2023-06-01", "Content-Type": "application/json"},
            "payload": {
                "model": model_id or PROVIDER_DEFAULT_MODELS["anthropic"],
                "messages": [{"role": "user", "content": test_prompt}],
                "max_tokens": 100,
            },
            "timeout": 60.0,
        }

    if provider == "google":
        g_base = (base_url or PROVIDER_BASE_URLS["google"]).rstrip("/")
        if "/openai" in g_base.lower():
            return {
                "protocol": "openai",
                "url": f"{g_base}/chat/completions",
                "headers": {"Content-Type": "application/json"},
                "payload": {
                    "model": model_id or PROVIDER_DEFAULT_MODELS["google"],
                    "messages": [{"role": "user", "content": test_prompt}],
                    "max_tokens": 100,
                },
                "timeout": 60.0,
            }
        g_model = model_id or PROVIDER_DEFAULT_MODELS["google"]
        if g_model.startswith("models/"):
            g_model = g_model[7:]
        return {
            "protocol": "gemini",
            "url": f"{g_base}/models/{g_model}:generateContent",
            "headers": {"Content-Type": "application/json"},
            "payload": {
                "contents": [{"role": "user", "parts": [{"text": test_prompt}]}],
                "generationConfig": {"maxOutputTokens": 100},
            },
            "timeout": 60.0,
        }

    base = (base_url or PROVIDER_BASE_URLS.get(provider, "https://api.openai.com/v1")).rstrip("/")
    if provider == "ollama" and "/v1" not in base:
        base = f"{base}/v1"
    model = model_id or PROVIDER_DEFAULT_MODELS.get(provider, "gpt-4o-mini")
    timeout = 120.0 if provider == "ollama" else 60.0
    headers = {"Content-Type": "application/json"}

    if kind == "image":
        payload = {"model": model, "prompt": test_prompt, "size": "256x256", "n": 1}
        if "agnes" in provider or "agnes-image" in model:
            payload["extra_body"] = {"response_format": "b64_json"}
        return {"protocol": "image", "url": f"{base}/images/generations",
                "headers": headers, "payload": payload, "timeout": 30.0}

    if kind == "video":
        return {"protocol": "video", "url": f"{base}/videos/generations",
                "headers": headers, "payload": {"model": model, "prompt": test_prompt},
                "timeout": timeout}

    return {"protocol": "openai", "url": f"{base}/chat/completions",
            "headers": headers,
            "payload": {"model": model,
                        "messages": [{"role": "user", "content": test_prompt}],
                        "max_tokens": 100},
            "timeout": timeout}


def _blank_result(provider: str, model_id: str) -> dict:
    """诊断结果的完整骨架：拿不到的字段一律 None（界面整行不显示），绝不写 "-"。"""
    return {
        "status": "error",
        "message": "",
        "provider": provider,
        "requestedModel": model_id,
        "actualModel": None,
        "requestId": None,
        "latencyMs": None,
        "usage": None,
        "reasoningContent": None,
        "responseContent": None,
        "rawResponse": None,
        "errorDetail": None,
        "diagnostics": None,
        "reason": None,
        "reasonLabel": None,
        "advice": None,
        "httpStatus": None,
        "providerMessage": None,
    }


async def run_diagnosis(
    *,
    provider: str,
    base_url: str,
    model_id: str,
    api_key: str,
    test_prompt: str = "Ping",
    kind: str = "chat",
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> dict:
    """真发一次请求，返回结构化诊断结果（含 reason + advice + 真值字段）。

    失败时**不填伪造值**：actualModel / requestId / usage / httpStatus 老老实实是 None。
    """
    import time

    plan = _build_request(provider, base_url, model_id, test_prompt, kind)
    protocol = plan["protocol"]
    headers = dict(plan["headers"])
    if protocol == "anthropic":
        headers["x-api-key"] = api_key
    elif protocol == "gemini":
        # Gemini 原生把密钥放查询串；错误信息里不能带出去，所以只在 URL 上用，记日志前先脱敏
        plan["url"] = f"{plan['url']}?key={api_key}"
    else:
        headers["Authorization"] = f"Bearer {api_key}"

    result = _blank_result(provider, model_id or plan["payload"].get("model", ""))
    effective_transport = transport if transport is not None else _TRANSPORT
    started = time.time()

    try:
        async with httpx.AsyncClient(
            timeout=plan["timeout"],
            trust_env=True,
            transport=effective_transport,
        ) as client:
            resp = await client.post(plan["url"], headers=headers, json=plan["payload"])
            latency_ms = int((time.time() - started) * 1000)
            result["latencyMs"] = latency_ms
            body_text = resp.text or ""

            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError:
                    data = None
                normalized = normalize_success(
                    data,
                    protocol=protocol,
                    model_id=result["requestedModel"],
                    headers=resp.headers,
                    latency_ms=latency_ms,
                )
                result["httpStatus"] = 200
                result["requestId"] = normalized.get("requestId")
                if normalized.get("ok"):
                    result["status"] = "connected"
                    result["message"] = "连接成功"
                    result["reason"] = REASON_OK
                    result["reasonLabel"] = reason_label(REASON_OK)
                    result["advice"] = advice_for(REASON_OK)
                    result["actualModel"] = normalized.get("actualModel")
                    result["usage"] = normalized.get("usage")
                    result["responseContent"] = normalized.get("responseContent")
                    result["reasoningContent"] = normalized.get("reasoningContent")
                    return result

                reason = normalized.get("reason") or REASON_BAD_RESPONSE
                result["reason"] = reason
                result["reasonLabel"] = reason_label(reason)
                result["advice"] = advice_for(reason)
                result["message"] = reason_label(reason)
                result["errorDetail"] = redact(body_text[:500], api_key)
                result["rawResponse"] = redact(body_text[:1000], api_key)
                return result

            # 非 2xx：先归因，再决定要不要回退验证
            failure = classify_failure(
                resp.status_code,
                resp.headers,
                body_text,
                provider=provider,
                base_url=base_url,
                model_id=result["requestedModel"],
                secret=api_key,
            )
            result.update({
                "reason": failure["reason"],
                "reasonLabel": failure["reasonLabel"],
                "advice": failure["advice"],
                "httpStatus": failure["httpStatus"],
                "requestId": failure["requestId"] or result["requestId"],
                "providerMessage": failure["providerMessage"],
                "message": failure["reasonLabel"],
                "errorDetail": redact(body_text[:500], api_key),
                "rawResponse": redact(body_text[:1000], api_key),
            })
            return result

    except Exception as exc:  # noqa: BLE001 - 归因函数负责分类，这里不吞错
        result["latencyMs"] = int((time.time() - started) * 1000)
        failure = classify_exception(exc, provider=provider, secret=api_key)
        result.update({
            "reason": failure["reason"],
            "reasonLabel": failure["reasonLabel"],
            "advice": failure["advice"],
            "message": failure["reasonLabel"],
            "errorDetail": failure["detail"],
        })
        return result


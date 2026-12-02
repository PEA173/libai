"""T-371/T-423：按服务商适配「获取可用模型」（一个 provider → 一个 fetch+parse 适配器）。

**先问内置目录（T-423），问不到才联网** —— 这是本体 `discovery.ts` 的口径：
catalog 里有的提供商直接从 DSH 自带目录回答（条数/名称与 DSH 完全一致，且**不发任何
网络请求**）；只有它不认识的路线（自定义网关 / 自托管 / 用户把内置商指到了别的地址）
才走下面的联网适配器。目录数据在 `app/core/model_catalog.py`（快照 + 版本自检）。

联网适配器的选择只看 provider id，**不靠 URL 猜**：

| provider id | 接口 | 认证 | 解析 |
|---|---|---|---|
| google | GET {base}/models | x-goog-api-key | models[]，模型名去掉 "models/" 前缀 |
| anthropic | GET {base}/models?limit=1000 | x-api-key + anthropic-version | data[] |
| ollama | GET {base}/api/tags | 无 | models[].name |
| 其余（含 custom / 未知 id） | GET {base}/models | Authorization: Bearer | data[]，兼容 models[] |
| cloudflare | — | — | 不支持自动获取（地址里带 {account_id}，拼不出列表端点） |

失败一律归一成 `reason` ∈ {auth, unsupported, network, empty, other}；
上游原文 / URL / 堆栈只进 logger，绝不回显界面。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from app.core import model_catalog
from app.core.model_diagnose import load_retired_models

logger = logging.getLogger(__name__)

# 内置目录适配器名：命中它就意味着「这次一次网络请求都没发」
CATALOG_ADAPTER = "catalog"

REASON_AUTH = "auth"
REASON_UNSUPPORTED = "unsupported"
REASON_NETWORK = "network"
REASON_EMPTY = "empty"
REASON_OTHER = "other"

# 界面只认这几句中性人话（与 ui-frontend plainCopy.ts 一一对应）；
# 细节（状态码、上游 body、URL）一律走 logger。
NEUTRAL_MESSAGE: dict[str, str] = {
    REASON_AUTH: "这个密钥不能用，请检查是否填对",
    REASON_UNSUPPORTED: "这个服务商不能自动获取模型，请手动填写模型名",
    REASON_NETWORK: "连接不上这个服务商，请检查网络后重试",
    REASON_EMPTY: "没有取到模型，请手动填写",
    REASON_OTHER: "获取失败，请稍后再试",
}

ANTHROPIC_VERSION = "2023-06-01"
TIMEOUT_SECONDS = 15.0

# provider id → 适配器名
_ADAPTER_BY_PROVIDER: dict[str, str] = {
    "google": "gemini",
    "anthropic": "anthropic",
    "ollama": "ollama",
    "ollama-cloud": "ollama-cloud",
    "cloudflare": "unsupported",
}
_FALLBACK_ADAPTER = "openai"


@dataclass
class ListResult:
    """一次拉取的结果：reason 为空 = 成功；models 已归一成
    {id,name,owned_by,context_length,max_output_tokens,input_modalities}。

    `from_catalog=True` = 这份列表来自 DSH 内置目录（T-423），全程没有联网；
    `catalog` 带快照版本自检结果（source / stale / verified / hint），由端点如实带出去。
    """

    reason: str | None = None
    models: list[dict[str, Any]] = field(default_factory=list)
    adapter: str = _FALLBACK_ADAPTER
    from_catalog: bool = False
    catalog: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.reason is None

    @property
    def message(self) -> str:
        return NEUTRAL_MESSAGE.get(self.reason or "", "")


def adapter_name(provider: str) -> str:
    """provider id → 适配器名（大小写/空白无关）。未知 id 走 OpenAI 兼容兜底。"""
    pid = (provider or "").strip().lower()
    return _ADAPTER_BY_PROVIDER.get(pid, _FALLBACK_ADAPTER)


def _row(model_id: Any, name: Any = None, owned_by: Any = "", context_length: Any = None) -> dict[str, Any]:
    mid = str(model_id or "").strip()
    display = str(name or "").strip() or mid
    ctx: int | None = None
    try:
        raw = int(context_length) if context_length else 0
        ctx = raw if raw > 0 else None
    except (TypeError, ValueError):
        ctx = None
    return {"id": mid, "name": display, "owned_by": str(owned_by or ""), "context_length": ctx}


def _rows_of(payload: Any, key: str) -> list[Any]:
    if not isinstance(payload, dict):
        return []
    rows = payload.get(key)
    return rows if isinstance(rows, list) else []


def _classify_status(status: int, body_text: str) -> str:
    """HTTP 状态码 → reason。body 只用来认「密钥坏了」，从不外传。"""
    if status in (401, 403):
        return REASON_AUTH
    if status in (404, 405):
        return REASON_UNSUPPORTED
    low = (body_text or "").lower()
    if status == 400 and any(k in low for k in ("api key", "api_key", "apikey", "key not valid", "invalid_argument")):
        # Gemini 对无效 key 给的就是 400 + API_KEY_INVALID
        return REASON_AUTH
    return REASON_OTHER


def _log_failure(adapter: str, url: str, status: int | None, body: str, reason: str) -> None:
    logger.warning(
        "[T-371] 拉取模型列表失败 adapter=%s reason=%s status=%s url=%s body=%s",
        adapter, reason, status, url, (body or "")[:400],
    )


def _from_status(adapter: str, url: str, status: int, body: str) -> ListResult:
    reason = _classify_status(status, body)
    _log_failure(adapter, url, status, body, reason)
    return ListResult(reason=reason, adapter=adapter)


def _safe_json(resp: Any) -> Any:
    try:
        return resp.json()
    except Exception:
        return None


_RETIRED_STATUS_VALUES = frozenset({
    "deprecated", "retired", "eol", "end_of_life", "end-of-life",
    "discontinued", "inactive", "disabled", "sunset", "archived", "unavailable",
})


def _is_past_iso_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if not raw or len(raw) < 10:
        return False
    try:
        iso = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt <= datetime.now(timezone.utc)
    except ValueError:
        return False


def _is_retired_metadata(row: dict[str, Any]) -> bool:
    """识别服务商 /models 原始条目里明确标注为已下线/弃用/停用的模型。"""
    if row.get("deprecated") is True or row.get("is_deprecated") is True:
        return True
    if row.get("active") is False or row.get("enabled") is False or row.get("available") is False:
        return True
    for key in ("status", "state", "lifecycle"):
        val = str(row.get(key) or "").strip().lower()
        if val in _RETIRED_STATUS_VALUES:
            return True
    for key in ("end_of_life", "eol_date", "deprecation_date", "sunset_date"):
        if _is_past_iso_date(row.get(key)):
            return True
    return False


def _clean_retired_models(
    models: list[dict[str, Any]], provider: str, base_url: str
) -> list[dict[str, Any]]:
    """按本地已下线账本清洗仍在运行的可用模型列表。"""
    retired = load_retired_models(provider, base_url)
    if not retired or not models:
        return models
    return [m for m in models if str(m.get("id") or "").strip().lower() not in retired]


# ---------------------------------------------------------------- 适配器本体
async def fetch_openai_compatible(client: httpx.AsyncClient, base_url: str, api_key: str, adapter: str = _FALLBACK_ADAPTER) -> ListResult:
    url = f"{base_url}/models"
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    resp = await client.get(url, headers=headers)
    if resp.status_code != 200:
        return _from_status(adapter, url, resp.status_code, getattr(resp, "text", "") or "")
    payload = _safe_json(resp)
    rows = _rows_of(payload, "data")
    if not rows:
        # 兜底：服务商其实是 Gemini 形状（models[]）也认，免得未知 id 一律空手而归
        rows = _rows_of(payload, "models")
        if rows:
            return ListResult(reason=None, models=_parse_gemini_rows(rows), adapter=adapter)
    models = [
        _row(
            m.get("id") or m.get("name"),
            m.get("name") or m.get("id"),
            m.get("owned_by", ""),
            m.get("context_length") or m.get("max_context_length") or m.get("max_model_len"),
        )
        for m in rows
        if isinstance(m, dict) and not _is_retired_metadata(m)
    ]
    models = [m for m in models if m["id"]]
    return ListResult(reason=None if models else REASON_EMPTY, models=models, adapter=adapter)


def _parse_gemini_rows(rows: list[Any]) -> list[dict[str, Any]]:
    """Gemini: name 形如 "models/gemini-2.5-flash" → 去掉前缀；displayName 作展示名。"""
    out: list[dict[str, Any]] = []
    for m in rows:
        if not isinstance(m, dict):
            continue
        raw = str(m.get("name") or "")
        mid = raw[len("models/"):] if raw.startswith("models/") else raw
        if not mid:
            continue
        out.append(_row(mid, m.get("displayName") or mid, "", m.get("inputTokenLimit")))
    return out


async def fetch_google_gemini(client: httpx.AsyncClient, base_url: str, api_key: str, adapter: str = "gemini") -> ListResult:
    url = f"{base_url}/models"
    # 官方两种都收；用头传，密钥不进 URL（避免被日志/历史记录带出去）
    headers = {"x-goog-api-key": api_key} if api_key else {}
    resp = await client.get(url, headers=headers)
    if resp.status_code != 200:
        return _from_status(adapter, url, resp.status_code, getattr(resp, "text", "") or "")
    models = _parse_gemini_rows(_rows_of(_safe_json(resp), "models"))
    return ListResult(reason=None if models else REASON_EMPTY, models=models, adapter=adapter)


async def fetch_anthropic(client: httpx.AsyncClient, base_url: str, api_key: str, adapter: str = "anthropic") -> ListResult:
    # 默认分页 20 条，显式放大一页拿全
    url = f"{base_url}/models?limit=1000"
    headers = {"anthropic-version": ANTHROPIC_VERSION}
    if api_key:
        headers["x-api-key"] = api_key
    resp = await client.get(url, headers=headers)
    if resp.status_code != 200:
        return _from_status(adapter, url, resp.status_code, getattr(resp, "text", "") or "")
    rows = _rows_of(_safe_json(resp), "data")
    models = [
        _row(m.get("id"), m.get("display_name") or m.get("name") or m.get("id"))
        for m in rows
        if isinstance(m, dict)
    ]
    models = [m for m in models if m["id"]]
    return ListResult(reason=None if models else REASON_EMPTY, models=models, adapter=adapter)


async def fetch_ollama(client: httpx.AsyncClient, base_url: str, api_key: str, adapter: str = "ollama") -> ListResult:
    # Ollama 原生在根上：GET {base}/api/tags → {models:[{name}]}
    url = f"{base_url}/api/tags"
    resp = await client.get(url, headers={})
    if resp.status_code != 200:
        return _from_status(adapter, url, resp.status_code, getattr(resp, "text", "") or "")
    rows = _rows_of(_safe_json(resp), "models")
    models = [
        _row(m.get("model") or m.get("name"), m.get("name") or m.get("model"))
        for m in rows
        if isinstance(m, dict)
    ]
    models = [m for m in models if m["id"]]
    return ListResult(reason=None if models else REASON_EMPTY, models=models, adapter=adapter)


async def fetch_ollama_cloud(
    client: httpx.AsyncClient, base_url: str, api_key: str, adapter: str = "ollama-cloud"
) -> ListResult:
    """Ollama Cloud：优先走 OpenAI 兼容 /v1/models，若不支持或为空则回退根路径 /api/tags（带 Bearer 鉴权）。"""
    res = await fetch_openai_compatible(client, base_url, api_key, adapter=adapter)
    if res.reason is None and res.models:
        return res
    root_base = base_url.rstrip("/")
    if root_base.endswith("/v1"):
        root_base = root_base[:-3].rstrip("/")
    tags_url = f"{root_base}/api/tags"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resp = await client.get(tags_url, headers=headers)
    if resp.status_code != 200:
        # 若 /api/tags 也失败，返回原 OpenAI 兼容端点结果以便诊断鉴权问题
        return res if res.reason else _from_status(adapter, tags_url, resp.status_code, getattr(resp, "text", "") or "")
    rows = _rows_of(_safe_json(resp), "models")
    models = [
        _row(m.get("model") or m.get("name"), m.get("name") or m.get("model"))
        for m in rows
        if isinstance(m, dict)
    ]
    models = [m for m in models if m["id"]]
    return ListResult(reason=None if models else REASON_EMPTY, models=models, adapter=adapter)


_ADAPTERS = {
    "openai": fetch_openai_compatible,
    "gemini": fetch_google_gemini,
    "anthropic": fetch_anthropic,
    "ollama": fetch_ollama,
    "ollama-cloud": fetch_ollama_cloud,
}


def _catalog_result(provider: str, base_url: str) -> ListResult | None:
    """内置目录能回答就返回结果（不联网），回答不了返回 None。

    目录自检（ensure_fresh）出任何问题都只记日志：**拉取不能被自检拖死**。
    """
    try:
        fresh = model_catalog.ensure_fresh()
        rows = model_catalog.resolve_route(provider, base_url)
    except Exception as exc:  # noqa: BLE001 - 目录坏了就退回联网，不许把拉取链路带崩
        logger.warning("[T-423] 内置目录不可用，退回联网查询 provider=%s err=%r", provider, exc)
        return None
    if rows is None:
        return None

    meta = model_catalog.meta()
    catalog = {
        "source": "builtin",
        "schema_version": meta.get("schema_version"),
        "generated_at": meta.get("generated_at") or "",
        "pi_ai_version": meta.get("pi_ai_version") or "",
        "dsh_version": meta.get("dsh_version") or "",
        "catalog_generated_at": meta.get("catalog_generated_at") or "",
        "stale": bool(fresh.get("stale")),
        "verified": bool(fresh.get("verified")),
        "reason": fresh.get("reason"),
        "hint": fresh.get("hint"),
    }
    if fresh.get("stale"):
        logger.warning(
            "[T-423] 内置目录与线上不一致但没能更新 reason=%s provider=%s",
            fresh.get("reason"), provider,
        )
    logger.info(
        "[T-423] 内置目录命中 provider=%s count=%s dsh=%s pi-ai=%s",
        provider, len(rows), catalog["dsh_version"], catalog["pi_ai_version"],
    )
    return ListResult(reason=None, models=rows, adapter=CATALOG_ADAPTER, from_catalog=True, catalog=catalog)


async def fetch_provider_models(
    provider: str, base_url: str, api_key: str = "", *, use_catalog: bool = True
) -> ListResult:
    """拉模型列表：内置目录优先（不联网），否则按 provider id 挑联网适配器。

    任何异常都收敛成 reason，不向外抛。`use_catalog=False` 只给「专门测联网适配器
    线形」的用例用（正常调用一律走目录优先）。
    """
    if use_catalog:
        hit = _catalog_result(provider, base_url)
        if hit is not None:
            cleaned = _clean_retired_models(hit.models, provider, base_url)
            hit.models = cleaned
            return hit

    adapter = adapter_name(provider)
    if adapter == "unsupported":
        logger.info("[T-371] provider=%s 不支持自动获取模型列表（无列表端点）", provider)
        return ListResult(reason=REASON_UNSUPPORTED, adapter=adapter)

    base = (base_url or "").strip().rstrip("/")
    if not base:
        return ListResult(reason=REASON_OTHER, adapter=adapter)

    fn = _ADAPTERS[adapter]
    try:
        # 用模块属性 httpx.AsyncClient（测试可整体替换）
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            res = await fn(client, base, (api_key or "").strip(), adapter)
            if res.ok and res.models:
                res.models = _clean_retired_models(res.models, provider, base)
                if not res.models:
                    res.reason = REASON_EMPTY
            return res
    except httpx.TimeoutException as exc:
        logger.warning("[T-371] 拉取模型列表超时 adapter=%s base=%s err=%s", adapter, base, exc)
        return ListResult(reason=REASON_NETWORK, adapter=adapter)
    except httpx.HTTPError as exc:
        logger.warning("[T-371] 拉取模型列表网络失败 adapter=%s base=%s err=%s", adapter, base, exc)
        return ListResult(reason=REASON_NETWORK, adapter=adapter)
    except Exception as exc:  # noqa: BLE001 - 解析/未知错误统一兜底，细节进日志
        logger.warning("[T-371] 拉取模型列表失败 adapter=%s base=%s err=%r", adapter, base, exc)
        return ListResult(reason=REASON_OTHER, adapter=adapter)

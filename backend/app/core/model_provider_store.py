# -*- coding: utf-8 -*-
"""T-384 · 提供商账本（provider route 是一等配置对象）。

治的病：扁平 `models[]` 里 provider 只是模型上的一个字符串，于是 `baseUrl` + `apiKeys`
被复制到每条模型行（同一把 Key 跨 3 行重复）。这里把 provider 升格为账本条目：

    providers: [{id, name, baseUrl, protocol, apiKeys[], enabled}]
    models:    [{id, name, modelId, providerId, contextWindow, maxTokens,
                 inputTypes, reasoningEfforts, enabled, ...}]

三条硬约束（本模块就是这三条的实现）：

1. **向后兼容**：`load_model_config()` 在磁盘形态（账本形态）上调用
   `hydrate_models()`，把 provider 投影回模型行（`provider`/`baseUrl`/`apiKeys`/`protocol`），
   所有既有读取点（llm_helper 路由表、封面视觉、密钥轮换、前端旧弹窗）**一行不改**照旧工作。
2. **幂等**：`migrate_config()` 对同一份配置连跑两次，输出逐字节相同（只按 keyId 归并、
   已存在就跳过、字段顺序稳定）。
3. **可回滚**：模型行留 `legacy: {provider, baseUrl}`（一个版本周期后删），
   账本不动模型目录之外的任何顶层字段；回滚靠 `model_config.json.bak-<时间戳>`。

协议只允许 openai / gemini / anthropic / ollama 四种；`protocol` 是**描述**，
路由字符串仍是模型行的 `provider`（llm_helper 的分支依据），两者由 `hydrate_models()` 对齐。
"""

from __future__ import annotations

import logging
import os
import uuid
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PROVIDERS_KEY = "providers"
LEGACY_KEY = "legacy"

#: 协议只允许这四种（校验见 validate_provider）
PROTOCOLS: Tuple[str, ...] = ("openai", "gemini", "anthropic", "ollama")
DEFAULT_PROTOCOL = "openai"

#: 本机视觉引擎（llama-server on 8090）的固定 provider id
LOCAL_ENGINE_ID = "local-engine"
LOCAL_ENGINE_PORT = 8090
OLLAMA_CLOUD_ID = "ollama-cloud"
OLLAMA_LOCAL_ID = "ollama"
OLLAMA_LOCAL_PORT = 11434

#: 模型行保留字段（本单口径）
MODEL_CORE_FIELDS: Tuple[str, ...] = (
    "id", "name", "modelId", "providerId", "contextWindow", "maxTokens",
    "inputTypes", "reasoningEfforts", "enabled",
)

#: 额外保留字段：能力标签（封面生图/视觉筛选读它）、默认标记、采样参数（llm_helper 读它）。
#: 这些是**模型自己的属性**（本体 catalogModel 同样把 input/maxTokens 放在模型层），
#: 不搬到 provider 上；搬了反而丢失语义。
MODEL_EXTRA_FIELDS: Tuple[str, ...] = (
    "capabilities", "isDefault", "temperature", "topP",
    "frequencyPenalty", "presencePenalty",
)

#: 「不是一个有意义的 provider 名」的占位值——这类才按 baseUrl 反推 id
GENERIC_PROVIDERS = frozenset(
    {"", "custom", "custom-openai", "openai-compatible", "openai_compatible", "new", "unknown"}
)

#: 本地家族：服务端永远在「这台机器 / 这台机器的内网」上，**永远不需要密钥**（T-426）
LOCAL_PROVIDER_FAMILY = frozenset({"local-engine", "ollama", "local", "llama_server", "strata"})

#: 本地引擎账本行的展示名（界面显示「本地引擎」，不再是「自定义」）
LOCAL_ENGINE_NAME = "本地引擎"
#: 历史展示名：只在迁移时替换，用户的其它自定义命名不覆盖
LOCAL_ENGINE_LEGACY_NAME = "本机视觉引擎"

#: 回环 / 本机通配地址
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "0.0.0.0", "::1"})


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _norm_url(url: Any) -> str:
    return str(url or "").strip().rstrip("/")


def _host_port(url: str) -> Tuple[str, Optional[int]]:
    try:
        parsed = urlparse(url if "//" in url else "//" + url)
        return (parsed.hostname or "").lower(), parsed.port
    except ValueError:
        return "", None


def _catalog_name(provider_id: str) -> str:
    try:
        from app.core.provider_catalog import get_provider

        entry = get_provider(provider_id)
        return (entry.name or "") if entry else ""
    except Exception:  # 目录不可用不影响账本
        return ""


def _catalog_id(provider: str) -> str:
    try:
        from app.core.provider_catalog import get_provider

        entry = get_provider(provider)
        return entry.id if entry else ""
    except Exception:
        return ""


def _slug(text: str) -> str:
    out = []
    for ch in text.lower():
        if ch.isalnum():
            out.append(ch)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")


def slug_from_url(base_url: str) -> str:
    """baseUrl → provider id（本机端口/ollama.com/主机名三条规则）。"""
    host, port = _host_port(base_url)
    if not host:
        return ""
    if host in ("127.0.0.1", "localhost", "::1"):
        if port == LOCAL_ENGINE_PORT:
            return LOCAL_ENGINE_ID
        ollama_ports = {OLLAMA_LOCAL_PORT, 11435}
        raw_env_port = (os.environ.get("LIZUI_OLLAMA_PORT") or "").strip()
        if raw_env_port.isdigit():
            env_port = int(raw_env_port)
            if 1 <= env_port <= 65535:
                ollama_ports.add(env_port)
        if port in ollama_ports:
            return OLLAMA_LOCAL_ID
        return "local-" + str(port) if port else "local"
    if host == "ollama.com" or host.endswith(".ollama.com"):
        return OLLAMA_CLOUD_ID
    labels = [part for part in host.split(".") if part]
    if labels and labels[0] in ("api", "www", "open", "gateway"):
        labels = labels[1:]
    if not labels:
        return ""
    return _slug(labels[0])


def canonical_provider_id(provider: Any, base_url: Any = "") -> str:
    """模型行的 (provider 字符串, baseUrl) → 账本 provider id（归并键）。"""
    pid = str(provider or "").strip().lower()
    url = _norm_url(base_url)
    if pid and pid not in GENERIC_PROVIDERS:
        return _catalog_id(pid) or pid
    return slug_from_url(url) or _slug(pid) or "custom"


def _is_private_host(host: str) -> bool:
    """私网段（RFC1918）：10/8、172.16-31、192.168/16 —— 内网服务同样不该要 Key。"""
    parts = host.split(".")
    if len(parts) != 4:
        return False
    try:
        first, second = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    if first == 10 or (first == 192 and second == 168):
        return True
    return first == 172 and 16 <= second <= 31


def is_local_endpoint(base_url: Any = "", provider: Any = "") -> bool:
    """baseUrl + provider → 是不是本地端点（回环 / 内网）。

    **这是「本地 vs 云端」的唯一判据（T-426）**，界面与接口都只读它，不许各自再判一遍：
      · provider 属于本地家族（local-engine / ollama / local / llama_server / strata）⇒ 本地
      · host 是回环（127.0.0.1 / localhost / 0.0.0.0 / ::1 / 127.x）或私网段 ⇒ 本地
      · 其余 ⇒ 云端（要密钥、做 HTTP 探测）

    云端与本地是两套口径：本地端点**永远不需要密钥**，状态只看「引擎是否在跑」。
    """
    pid = str(provider or "").strip().lower()
    if pid in LOCAL_PROVIDER_FAMILY:
        return True
    host, _ = _host_port(_norm_url(base_url))
    host = (host or "").strip().lower().strip("[]")
    if not host:
        return False
    if host in LOOPBACK_HOSTS or host.startswith("127."):
        return True
    return _is_private_host(host)


def is_local_model(model: Mapping[str, Any]) -> bool:
    """一条模型配置（账本投影后的模型行）是不是本地模型。"""
    if not isinstance(model, Mapping):
        return False
    legacy = model.get(LEGACY_KEY) if isinstance(model.get(LEGACY_KEY), Mapping) else {}
    for candidate in (model.get("providerId"), model.get("provider"), legacy.get("provider")):
        if str(candidate or "").strip().lower() in LOCAL_PROVIDER_FAMILY:
            return True
    return is_local_endpoint(
        model.get("baseUrl") or legacy.get("baseUrl") or "",
        model.get("provider") or "",
    )


def protocol_for(provider_id: str, base_url: Any = "") -> str:
    pid = str(provider_id or "").strip().lower()
    url = _norm_url(base_url).lower()
    if pid == OLLAMA_LOCAL_ID:
        return "ollama"
    if pid in ("google", "gemini") or "generativelanguage.googleapis.com" in url:
        return "gemini"
    if pid in ("anthropic", "claude") or "api.anthropic.com" in url:
        return "anthropic"
    return DEFAULT_PROTOCOL


def provider_display_name(provider_id: str, base_url: Any = "") -> str:
    pid = str(provider_id or "").strip()
    if pid == LOCAL_ENGINE_ID:
        return LOCAL_ENGINE_NAME
    if pid == OLLAMA_CLOUD_ID:
        return "Ollama Cloud"
    if pid == OLLAMA_LOCAL_ID:
        return "Ollama (本地)"
    name = _catalog_name(pid)
    if name:
        return name
    host, _ = _host_port(_norm_url(base_url))
    return pid or host


# --------------------------------------------------------------------------
# 密钥池：清洗 + 按 keyId 归并
# --------------------------------------------------------------------------
def _clean_label(label: Any, provider_name: str) -> str:
    """乱码 label 归零：只剩问号/替换符的 label 用「<provider> 密钥」取代。"""
    text = str(label or "").strip()
    stripped = text.replace("\ufffd", "").replace("?", "").strip()
    if not stripped:
        return (provider_name or "").strip() + " 密钥" if provider_name else "密钥"
    return text


def _key_identity(entry: Mapping[str, Any]) -> str:
    key_id = str(entry.get("keyId") or "").strip()
    if key_id:
        return "id:" + key_id
    return "key:" + str(entry.get("key") or "") + "|" + str(entry.get("label") or "")


def merge_keys(dest: List[dict], src: Iterable[Any], provider_name: str = "") -> int:
    """把 src 的密钥按 keyId（无 keyId 时按密文+label）并入 dest；返回新增条数。"""
    seen = {_key_identity(e) for e in dest if isinstance(e, dict)}
    added = 0
    for entry in src or []:
        if not isinstance(entry, dict) or not entry.get("key"):
            continue
        entry = dict(entry)
        entry["label"] = _clean_label(entry.get("label"), provider_name)
        ident = _key_identity(entry)
        if ident in seen:
            continue
        dest.append(entry)
        seen.add(ident)
        added += 1
    return added


def sync_keys(pool: List[dict], model_keys: Iterable[Any], provider_name: str = "") -> List[dict]:
    """根据提交的 model_keys 增量同步 provider 的 apiKeys 池（支持新增、更新、清空与删除）。

    去重口径（T-384 修复）：**同一明文密钥只允许一条**。
    前端在多模型行上重复提交同一把 key（`keyId: "new"`）时，如果每次都生成新 UUID，
    同一条提供商账本会堆积出 N 份同值密钥；这里按密钥内容归并，新条目优先复用
    池里/本次提交里已有的 keyId，避免重复。若同值条目出现过「一条禁用、一条启用」，
    归并结果按启用处理（只要还有一份启用，这把 key 就应该可轮换）。
    """
    if not model_keys:
        return []
    existing_by_id = {
        e.get("keyId"): e
        for e in pool
        if isinstance(e, dict) and e.get("keyId")
    }
    existing_by_value = {
        str(e.get("key") or ""): e
        for e in pool
        if isinstance(e, dict) and e.get("key")
    }
    result: List[dict] = []
    seen_ids = set()
    value_index: Dict[str, int] = {}

    def _merge_same_value(value: str, entry: Mapping[str, Any]) -> bool:
        """同值密钥已存在 → 合并启用状态/label，返回 True。"""
        index = value_index.get(value)
        if index is None:
            return False
        current = result[index]
        if entry.get("enabled") is not False:
            current["enabled"] = True
        if "label" in entry:
            current["label"] = _clean_label(entry.get("label"), provider_name)
        return True

    for entry in model_keys:
        if not isinstance(entry, dict) or entry.get("delete"):
            continue
        kid = entry.get("keyId")
        if kid and kid != "new" and kid in existing_by_id:
            old = existing_by_id[kid]
            new_key = str(entry.get("key") or "").strip()
            if entry.get("replace") and not new_key:
                continue
            item = dict(old)
            old_key = str(old.get("key") or "")
            # 只有密钥值真的变了才清 encrypted 标记；同值同步必须保留，
            # 否则 migrate(expand_back(x)) 的往返会丢字段（T-384 h 用例）。
            if new_key and new_key != old_key:
                item["key"] = new_key
                item.pop("encrypted", None)
            elif new_key:
                item["key"] = new_key
            if "label" in entry:
                item["label"] = _clean_label(entry.get("label"), provider_name)
            if "enabled" in entry:
                item["enabled"] = bool(entry.get("enabled"))
            key_value = str(item.get("key") or "")
            if _merge_same_value(key_value, item):
                seen_ids.add(kid)
                continue
            result.append(item)
            value_index[key_value] = len(result) - 1
            seen_ids.add(kid)
        else:
            k = str(entry.get("key") or "").strip()
            if not k:
                continue
            if _merge_same_value(k, entry):
                continue
            same_in_pool = existing_by_value.get(k)
            new_id = kid if (kid and kid != "new") else ""
            if not new_id and same_in_pool and same_in_pool.get("keyId"):
                new_id = str(same_in_pool.get("keyId"))
            if not new_id or new_id in seen_ids:
                new_id = str(uuid.uuid4())
            item = {
                "keyId": new_id,
                "key": k,
                "label": _clean_label(entry.get("label"), provider_name),
                "enabled": entry.get("enabled", True),
            }
            if entry.get("encrypted"):
                item["encrypted"] = True
            result.append(item)
            value_index[k] = len(result) - 1
            seen_ids.add(new_id)
    return result


def iter_key_pools(config: Mapping[str, Any]) -> Iterable[List[dict]]:
    """配置里的全部密钥池：模型行（旧形态）+ 提供商账本（新形态）。"""
    if not isinstance(config, Mapping):
        return
    for model in config.get("models") or []:
        if isinstance(model, dict) and isinstance(model.get("apiKeys"), list):
            yield model["apiKeys"]
    for provider in provider_list(config):
        if isinstance(provider.get("apiKeys"), list):
            yield provider["apiKeys"]


# --------------------------------------------------------------------------
# 账本读写
# --------------------------------------------------------------------------
def provider_list(config: Mapping[str, Any]) -> List[dict]:
    """`providers` 段的规范化视图（兼容 dict 形态：id → 条目）。"""
    if not isinstance(config, Mapping):
        return []
    raw = config.get(PROVIDERS_KEY)
    if isinstance(raw, dict):
        items: List[dict] = []
        for pid, entry in raw.items():
            if isinstance(entry, dict):
                item = dict(entry)
                item.setdefault("id", str(pid))
                items.append(item)
        return items
    if isinstance(raw, list):
        return [dict(e) for e in raw if isinstance(e, dict)]
    return []


def provider_map(config: Mapping[str, Any]) -> Dict[str, dict]:
    return {str(p.get("id") or ""): p for p in provider_list(config) if p.get("id")}


def _new_provider(pid: str, base_url: str, provider_name: str = "") -> dict:
    return {
        "id": pid,
        "name": provider_display_name(pid, base_url),
        "baseUrl": _norm_url(base_url),
        "protocol": protocol_for(pid, base_url),
        "apiKeys": [],
        "enabled": True,
        "legacy": {"source": provider_name} if provider_name else {},
    }


def validate_provider(provider: Mapping[str, Any]) -> List[str]:
    """一条 provider 账单的字段校验（返回问题列表，空=通过）。"""
    problems: List[str] = []
    pid = str(provider.get("id") or "").strip()
    if not pid:
        problems.append("缺少 id")
    protocol = str(provider.get("protocol") or "")
    if protocol not in PROTOCOLS:
        problems.append("protocol 只能是 " + "/".join(PROTOCOLS) + "，收到 " + repr(protocol))
    if "baseUrl" in provider and provider.get("baseUrl") is not None:
        if not isinstance(provider.get("baseUrl"), str):
            problems.append("baseUrl 必须是字符串")
    if "apiKeys" in provider and not isinstance(provider.get("apiKeys"), list):
        problems.append("apiKeys 必须是数组")
    return problems


# --------------------------------------------------------------------------
# 迁移（幂等）
# --------------------------------------------------------------------------
def migrate_config(config: dict, *, logger_: Any = None) -> dict:
    """把「扁平 models[]」迁成「providers 账本 + 精简 models[]」，就地改写。

    幂等：已是账本形态的配置再跑一次，返回 changed=False 且内容不变。
    返回报告 {changed, created, keys_moved, labels_cleaned, models, providers}。
    """
    report = {
        "changed": False,
        "created": [],
        "keys_moved": 0,
        "models": 0,
        "providers": 0,
        # T-426：本地家族的模型行路由从占位值（custom）改成账本 id 的条数
        "routes_fixed": 0,
    }
    if not isinstance(config, dict):
        return report

    providers = _ensure_provider_list(config)
    report["changed"] = providers["changed"]
    items = providers["items"]
    by_id: Dict[str, dict] = {str(p.get("id")): p for p in items if p.get("id")}

    for model in config.get("models") or []:
        if not isinstance(model, dict):
            continue
        report["models"] += 1
        legacy = model.get(LEGACY_KEY) if isinstance(model.get(LEGACY_KEY), dict) else {}
        route = str(model.get("provider") or legacy.get("provider") or "").strip()
        base = _norm_url(model.get("baseUrl") or legacy.get("baseUrl") or "")
        pid = str(model.get("providerId") or "").strip()
        if not pid:
            pid = canonical_provider_id(route, base)
            model["providerId"] = pid
            report["changed"] = True
        provider = by_id.get(pid)
        if provider is None:
            provider = _new_provider(pid, base, route)
            items.append(provider)
            by_id[pid] = provider
            report["created"].append(pid)
            report["changed"] = True
        custom_prov_name = str(model.pop("providerName", None) or "").strip()
        if custom_prov_name:
            report["changed"] = True
        if not custom_prov_name and route.lower() in GENERIC_PROVIDERS and " · " in str(model.get("name") or ""):
            custom_prov_name = str(model.get("name") or "").split(" · ", 1)[0].strip()
        if base and not _norm_url(provider.get("baseUrl")):
            provider["baseUrl"] = base
            report["changed"] = True
        if custom_prov_name and route.lower() in GENERIC_PROVIDERS and str(provider.get("name") or "").strip() in ("", pid):
            provider["name"] = custom_prov_name
            report["changed"] = True
        elif not provider.get("name"):
            provider["name"] = provider_display_name(pid, provider.get("baseUrl") or base)
            report["changed"] = True
        if not provider.get("protocol"):
            provider["protocol"] = protocol_for(pid, provider.get("baseUrl") or base)
            report["changed"] = True
        if "enabled" not in provider:
            provider["enabled"] = True
            report["changed"] = True
        # T-426：本地引擎的展示名统一成「本地引擎」（只改历史默认名，用户自命名不动）
        if pid == LOCAL_ENGINE_ID and str(provider.get("name") or "").strip() in ("", LOCAL_ENGINE_LEGACY_NAME):
            provider["name"] = LOCAL_ENGINE_NAME
            report["changed"] = True
        # T-426：本地家族的账本条目不该记着云端占位来源（custom）——记着它，
        # expand_back → migrate 的往返就会和磁盘形态差一个字段（T-384 的幂等前提）。
        if pid in LOCAL_PROVIDER_FAMILY:
            legacy_src = provider.get("legacy") if isinstance(provider.get("legacy"), dict) else {}
            if str(legacy_src.get("source") or "").strip().lower() in GENERIC_PROVIDERS and pid:
                provider["legacy"] = dict(legacy_src, source=pid)
                report["changed"] = True
        # ---- 密钥上移（同一把 Key 只留一份）----
        model_keys = model.get("apiKeys")
        if isinstance(model_keys, list):
            pool = provider.setdefault("apiKeys", [])
            if not isinstance(pool, list):
                pool = provider["apiKeys"] = []
            provider["apiKeys"] = sync_keys(pool, model_keys, str(provider.get("name") or pid))
            report["keys_moved"] += len(provider["apiKeys"])
            model.pop("apiKeys", None)   # 空数组也清掉：读视图投影出来的空池不该落盘
            report["changed"] = True
        # ---- 兼容镜像：provider / baseUrl 留在模型行上（一个版本周期）----
        # 读原始文件的消费方（dsh_bridge / dsh_profile 直接 json.loads 配置）只认这两个键，
        # 而它们**不是密钥**：地址的真源仍是账本，写盘时按账本覆盖（防止旧值漂移）。
        route = route or str(provider.get("legacy", {}).get("source") or "") or pid
        # T-426：本地家族的模型行不该挂着云端占位路由（custom）——那会让界面按云端判据
        # 要密钥、做鉴权探测。云端模型（含指向公网的 custom）**保持原样**：那是有效的
        # OpenAI 兼容路由，改成账本 id 反而会被 llm_helper 判成「不支持的 provider」。
        if pid in LOCAL_PROVIDER_FAMILY and route.strip().lower() in GENERIC_PROVIDERS:
            route = pid
            report["routes_fixed"] += 1
        if route and model.get("provider") != route:
            model["provider"] = route
            report["changed"] = True
        canonical_base = _norm_url(provider.get("baseUrl")) or base
        if canonical_base and _norm_url(model.get("baseUrl")) != canonical_base:
            model["baseUrl"] = canonical_base
            report["changed"] = True
        if model.pop("apiKey", None) is not None:
            report["changed"] = True
        if model.pop(LEGACY_KEY, None) is not None:
            report["changed"] = True
        # ---- 本体字段 inputTypes（由 capabilities 派生，缺失才补）----
        if not model.get("inputTypes"):
            model["inputTypes"] = model_input_types(model)
            report["changed"] = True

    report["providers"] = len(items)
    if report["changed"] and logger_ is not None:
        logger_.info(
            "[T-384] 提供商账本迁移：models=%s providers=%s created=%s keys_moved=%s",
            report["models"], report["providers"], report["created"], report["keys_moved"],
        )
    return report


def _ensure_provider_list(config: dict) -> Dict[str, Any]:
    """把 `providers` 归一成 list 形态（dict 形态就地转换，报告是否变更）。"""
    raw = config.get(PROVIDERS_KEY)
    if isinstance(raw, list):
        return {"items": raw, "changed": False}
    if isinstance(raw, dict):
        items = provider_list(config)
        config[PROVIDERS_KEY] = items
        return {"items": items, "changed": True}
    config[PROVIDERS_KEY] = []
    return {"items": config[PROVIDERS_KEY], "changed": True}


def model_input_types(model: Mapping[str, Any]) -> List[str]:
    """capabilities → 本体口径 inputTypes（text + image）。"""
    caps = [str(c) for c in (model.get("capabilities") or [])]
    types = ["text"]
    if "vision" in caps or "image_input" in caps:
        types.append("image")
    return types


# --------------------------------------------------------------------------
# 读视图投影：账本 → 模型行（所有既有读取点靠它继续工作）
# --------------------------------------------------------------------------
def hydrate_models(config: dict) -> dict:
    """把 provider 账本投影回模型行（只影响内存读视图，不落盘）。

    投影字段：provider（路由字符串，原样保留 legacy 值）、providerId、providerName、
    baseUrl、protocol、apiKeys（**副本**，避免消费方就地改写账本）。
    """
    report = {"hydrated": 0}
    if not isinstance(config, dict):
        return report
    by_id = provider_map(config)
    for model in config.get("models") or []:
        if not isinstance(model, dict):
            continue
        legacy = model.get(LEGACY_KEY) if isinstance(model.get(LEGACY_KEY), dict) else {}
        pid = str(model.get("providerId") or "").strip()
        if not pid:
            pid = canonical_provider_id(
                model.get("provider") or legacy.get("provider"),
                model.get("baseUrl") or legacy.get("baseUrl"),
            )
        provider = by_id.get(pid) or {}
        route = str(
            model.get("provider")
            or (provider.get("legacy") or {}).get("source")
            or (legacy.get("provider") if isinstance(legacy, dict) else "")
            or provider.get("id")
            or pid
        )
        # T-426：本地家族的路由就是账本 id（模型行上残留的 custom 是历史脏值）
        if pid in LOCAL_PROVIDER_FAMILY and route.strip().lower() in GENERIC_PROVIDERS:
            route = str(provider.get("id") or pid)
        model["providerId"] = provider.get("id") or pid
        model["provider"] = route
        model["providerName"] = provider.get("name") or provider_display_name(pid)
        model["baseUrl"] = _norm_url(provider.get("baseUrl") or legacy.get("baseUrl") or "")
        model["protocol"] = provider.get("protocol") or protocol_for(pid, model["baseUrl"])
        model["apiKeys"] = [dict(e) for e in (provider.get("apiKeys") or []) if isinstance(e, dict)]
        # T-426：本地/云端口径（界面读这两个字段，不再自己按 provider 字符串猜）
        local = is_local_model(model)
        model["localEndpoint"] = local
        model["localNoKey"] = local
        report["hydrated"] += 1
    return report


def route_for_model(model: Mapping[str, Any], config: Optional[Mapping[str, Any]] = None) -> dict:
    """单条模型的路由三元组（provider route / baseUrl / protocol）。

    未传 config 时按模型行自带的投影字段回答（hydrate 后即为账本值）。
    """
    if not isinstance(model, Mapping):
        return {}
    pid = str(model.get("providerId") or "").strip()
    route = str(model.get("provider") or "").strip()
    if config is not None and pid:
        provider = provider_map(config).get(pid)
        if provider:
            route = route or str((provider.get("legacy") or {}).get("source") or pid)
            return {
                "providerId": pid,
                "provider": route,
                "baseUrl": _norm_url(provider.get("baseUrl")),
                "protocol": provider.get("protocol") or protocol_for(pid, provider.get("baseUrl")),
                "apiKeys": [dict(e) for e in (provider.get("apiKeys") or []) if isinstance(e, Mapping)],
            }
    return {
        "providerId": pid or canonical_provider_id(route, model.get("baseUrl")),
        "provider": route or pid,
        "baseUrl": _norm_url(model.get("baseUrl")),
        "protocol": str(model.get("protocol") or protocol_for(pid, model.get("baseUrl"))),
        "apiKeys": [dict(e) for e in (model.get("apiKeys") or []) if isinstance(e, Mapping)],
    }


def resolve_route(provider_id: str, config: Optional[Mapping[str, Any]] = None, base_url: str = "") -> dict:
    """providerId（或旧 route 字符串）→ {providerId, baseUrl, protocol, apiKeys, enabled}。

    这是「providerId → baseUrl/protocol」的唯一解析入口（llm_helper 的既有读取点
    经 hydrate 拿到同一份结果，保证迁移前后逐个相等）。

    base_url：旧 route 字符串（如 "custom"）可能对应多个账本条目（多个自定义端点）。
    传入模型地址时按 baseUrl 精确反查，避免拿到同 route 下第一个提供商的密钥。
    """
    key = str(provider_id or "").strip()
    if not key:
        return {}
    if config is None:
        try:
            from app.core.llm_helper import load_model_config

            config = load_model_config()
        except Exception:  # 配置不可读时不编默认值
            config = {}
    by_id = provider_map(config)
    provider = by_id.get(key)
    if provider is None:
        # 旧 route 字符串（如 "custom"）：按模型行的 provider 反查账本条目
        candidates: List[tuple[dict, str]] = []
        target_base = _norm_url(base_url)
        for model in (config.get("models") or []):
            if not isinstance(model, Mapping):
                continue
            legacy = model.get(LEGACY_KEY) if isinstance(model.get(LEGACY_KEY), Mapping) else {}
            route = str(model.get("provider") or legacy.get("provider") or "")
            if route != key:
                continue
            candidate = by_id.get(str(model.get("providerId") or ""))
            if not candidate:
                continue
            candidate_base = _norm_url(model.get("baseUrl")) or _norm_url(candidate.get("baseUrl"))
            if target_base and candidate_base == target_base:
                provider = candidate
                break
            candidates.append((candidate, candidate_base))
        if provider is None and candidates:
            provider = candidates[0][0]
    if provider is None:
        return {}
    pid = str(provider.get("id") or key)
    base_url = _norm_url(provider.get("baseUrl"))
    return {
        "providerId": pid,
        "name": provider.get("name") or provider_display_name(pid, base_url),
        "baseUrl": base_url,
        "protocol": provider.get("protocol") or protocol_for(pid, base_url),
        "apiKeys": [dict(e) for e in (provider.get("apiKeys") or []) if isinstance(e, Mapping)],
        "enabled": bool(provider.get("enabled", True)),
    }


# --------------------------------------------------------------------------
# 对外视图（HTTP 层用；绝不带明文 key）
# --------------------------------------------------------------------------
def masked_provider_keys(provider: Mapping[str, Any]) -> List[dict]:
    """provider 的密钥视图：只有 keyId / maskedKey / label / enabled / encrypted。"""
    from app.core.key_rotator import mask_key

    out = []
    for entry in provider.get("apiKeys") or []:
        if not isinstance(entry, Mapping):
            continue
        out.append({
            "keyId": entry.get("keyId", ""),
            "maskedKey": mask_key(str(entry.get("key") or "")),
            "label": entry.get("label", ""),
            "enabled": entry.get("enabled", True),
        })
    return out


def provider_summary(config: Mapping[str, Any]) -> List[dict]:
    """提供商列表视图：每行带模型数 / 密钥数（前端「提供商」列表直接用）。"""
    models = [m for m in (config.get("models") or []) if isinstance(m, Mapping)]
    count: Dict[str, int] = {}
    members: Dict[str, List[dict]] = {}
    for model in models:
        pid = str(model.get("providerId") or "")
        if not pid:
            legacy = model.get(LEGACY_KEY) if isinstance(model.get(LEGACY_KEY), Mapping) else {}
            pid = canonical_provider_id(
                model.get("provider") or legacy.get("provider"),
                model.get("baseUrl") or legacy.get("baseUrl"),
            )
        count[pid] = count.get(pid, 0) + 1
        members.setdefault(pid, []).append({
            "id": model.get("id", ""),
            "modelId": model.get("modelId", ""),
            "name": model.get("name", ""),
            "enabled": bool(model.get("enabled", True)),
        })
    rows = []
    for provider in provider_list(config):
        pid = str(provider.get("id") or "")
        base_url = _norm_url(provider.get("baseUrl"))
        rows.append({
            "id": pid,
            "name": provider.get("name") or provider_display_name(pid, base_url),
            "baseUrl": base_url,
            "protocol": provider.get("protocol") or protocol_for(pid, base_url),
            "enabled": bool(provider.get("enabled", True)),
            "modelCount": count.get(pid, 0),
            "keyCount": len([e for e in (provider.get("apiKeys") or []) if isinstance(e, Mapping)]),
            "apiKeys": masked_provider_keys(provider),
            "models": members.get(pid, []),
        })
    return rows


def upsert_provider(config: dict, payload: Mapping[str, Any], *, merge_api_keys_fn=None) -> dict:
    """写入一条 provider（模型编辑弹窗只改地址/协议时走这里）。

    apiKeys 的增量语义沿用模型侧的 new/keep/delete/replace（merge_api_keys_fn 由调用方注入，
    避免本模块依赖 HTTP 层）。
    """
    if not isinstance(config, dict) or not isinstance(payload, Mapping):
        raise ValueError("provider payload 必须是对象")
    pid = str(payload.get("id") or "").strip()
    if not pid:
        raise ValueError("缺少 id")
    items = _ensure_provider_list(config)["items"]
    by_id = {str(p.get("id")): p for p in items if p.get("id")}
    provider = by_id.get(pid) or _new_provider(pid, str(payload.get("baseUrl") or ""))
    if pid not in by_id:
        items.append(provider)
    for field in ("name", "baseUrl", "protocol", "enabled"):
        if field in payload and payload.get(field) is not None:
            provider[field] = _norm_url(payload[field]) if field == "baseUrl" else payload[field]
    if "protocol" not in payload or not provider.get("protocol"):
        provider["protocol"] = protocol_for(pid, provider.get("baseUrl"))
    if "apiKeys" in payload:
        if merge_api_keys_fn is not None:
            provider["apiKeys"] = merge_api_keys_fn(provider, {"apiKeys": payload.get("apiKeys")})
        else:
            provider["apiKeys"] = [
                dict(e) for e in (payload.get("apiKeys") or []) if isinstance(e, Mapping)
            ]
    problems = validate_provider(provider)
    if problems:
        raise ValueError("；".join(problems))
    return provider


# --------------------------------------------------------------------------
# 回滚：账本 → 旧的扁平形态（.bak 丢失时的重建路径，脚本 --expand-back 调它）
# --------------------------------------------------------------------------
def expand_back(config: Mapping[str, Any], *, drop_providers: bool = True) -> dict:
    """把账本形态展开回旧的扁平 models[]（provider/baseUrl/apiKeys 重回模型行）。

    与 migrate_config 互为逆运算：migrate(expand_back(x)) == x（字段级相等，
    由 tests/test_t384_provider_ledger.py 的往返用例逐项断言）。
    """
    import copy

    out = copy.deepcopy(dict(config))
    by_id = provider_map(out)
    for model in out.get("models") or []:
        if not isinstance(model, dict):
            continue
        legacy = model.get(LEGACY_KEY) if isinstance(model.get(LEGACY_KEY), dict) else {}
        provider = by_id.get(str(model.get("providerId") or "")) or {}
        route = (
            model.get("provider")
            or legacy.get("provider")
            or (provider.get("legacy") or {}).get("source")
            or provider.get("id")
            or ""
        )
        if route:
            model["provider"] = route
        base = _norm_url(provider.get("baseUrl") or model.get("baseUrl") or legacy.get("baseUrl"))
        if base:
            model["baseUrl"] = base
        keys = provider.get("apiKeys") or []
        if keys:
            model["apiKeys"] = [copy.deepcopy(e) for e in keys]
        model.pop(LEGACY_KEY, None)
        model.pop("providerId", None)
    if drop_providers:
        out.pop(PROVIDERS_KEY, None)
    return out


def backup_config(path, *, suffix: str = "") -> Any:
    """迁移前备份：<file>.bak-<时间戳>（已存在同名则顺延序号）。返回备份路径。

    读时迁移同样调用它——「第一次改写配置前必有一份可回滚的备份」是本单的硬约束。
    """
    import shutil
    import time
    from pathlib import Path

    src = Path(path)
    if not src.is_file():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = (suffix or "").strip()
    base = src.with_name(src.name + ".bak-" + (tag + "-" if tag else "") + stamp)
    candidate = base
    index = 1
    while candidate.exists():
        candidate = base.with_name(base.name + "-" + str(index))
        index += 1
    shutil.copy2(src, candidate)
    return candidate


def provider_of_model(model: Mapping[str, Any], config: Optional[Mapping[str, Any]] = None) -> dict:
    """模型 → 所属 provider 账单（找不到返回 {}）。"""
    route = route_for_model(model, config)
    pid = str(route.get("providerId") or "")
    if config is not None and pid:
        return provider_map(config).get(pid) or {}
    if pid:
        return {"id": pid, "baseUrl": route.get("baseUrl", ""), "protocol": route.get("protocol", ""),
                "apiKeys": route.get("apiKeys", [])}
    return {}

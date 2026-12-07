"""上下文窗口的目录层（T-219 第二级 / 第三级兜底）。

口径（延续 T-214：认不到就如实说未知，绝不编数字）：
  · ① 模型自己声明 contextWindow —— backend/config/model_config.json，权威且可编辑；
  · ② models.dev 目录 —— /api/ai/models/context-catalog 拉取后缓存在内存里的那份数据，
        这里只读缓存，不联网（缓存没到位就等于没有这一级，不会把预算卡住）；
  · ③ 内置目录 —— 与前端 ui-frontend/src/data/providerPresets.ts 的 MODEL_PRESETS
        逐条同值（前后端一致性由 tests/test_context_catalog_t219.py 遍历比对）；
  · ④ 都查不到 ⇒ (0, "unknown")，界面显示未知。

为什么内置目录要抄一份到后端：预算条与压缩器都在后端算，前端那 71 条真值在后端读不到；
把这张表放后端，界面上的数字才和预算上限是同一个数。**唯一真源仍是前端文件**，
本模块的表由它生成，测试 file:providerPresets.ts 是防漂移闸门。

provider 的别名表与前端 lib/contextCatalog.ts 的 PROVIDER_ALIASES 同口径（见测试）。
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# 来源标记（与 app.core.context_limits 拼成 "catalog:<源>"）
MODELS_DEV_SOURCE = "models.dev"
BUILTIN_SOURCE = "builtin"

#: 我们的 provider id → models.dev 规范 provider id（与前端 contextCatalog.ts 同一张表）
PROVIDER_ALIASES: Dict[str, tuple] = {
    "deepseek": ("deepseek",),
    "openai": ("openai",),
    "anthropic": ("anthropic",),
    "google": ("google", "google-vertex"),
    "zhipu": ("zhipuai", "zai"),
    "kimi": ("moonshotai", "moonshot"),
    "qianwen": ("alibaba", "qwen", "dashscope"),
    "doubao": ("bytedance", "volcengine", "doubao"),
    "nvidia": ("nvidia",),
    "openrouter": ("openrouter",),
    "ollama": ("ollama",),
    "local": ("ollama", "lmstudio"),
    "groq": ("groq",),
    "mistral": ("mistral",),
    "cohere": ("cohere",),
    "xai": ("xai",),
    "grok": ("xai",),
    "minimax": ("minimax",),
    "stepfun": ("stepfun",),
    "wenxin": ("baidu",),
    "hunyuan": ("tencent", "hunyuan"),
    "spark": ("iflytek", "spark"),
    "01-ai": ("zero-one-ai",),
    "baichuan": ("baichuan",),
    "agnes": ("agnes",),
}

#: 内置模型目录：provider id → {model id: 上下文窗口}（逐条与前端 MODEL_PRESETS[*].contextWindow 同值）
BUILTIN_CONTEXT_WINDOWS: Dict[str, Dict[str, int]] = {
    "deepseek": {
        "deepseek-chat": 65536,
        "deepseek-reasoner": 65536,
    },
    "anthropic": {
        "claude-3-7-sonnet-20250219": 200000,
        "claude-3-5-sonnet-20241022": 200000,
        "claude-3-5-haiku-20241022": 200000,
    },
    "openai": {
        "gpt-4o": 128000,
        "gpt-4o-mini": 128000,
        "o3-mini": 200000,
        "o1": 200000,
    },
    "google": {
        "gemini-2.5-flash": 1048576,
        "gemini-2.5-pro": 2097152,
    },
    "openrouter": {
        "deepseek/deepseek-r1": 128000,
        "anthropic/claude-3.5-sonnet": 200000,
        "google/gemini-2.5-flash": 1000000,
    },
    "groq": {
        "llama-3.3-70b-versatile": 131072,
        "deepseek-r1-distill-llama-70b": 131072,
    },
    "xai": {
        "grok-2-latest": 131072,
        "grok-beta": 131072,
    },
    "mistral": {
        "mistral-large-latest": 128000,
        "codestral-latest": 256000,
    },
    "together": {
        "meta-llama/Llama-3.3-70B-Instruct-Turbo": 131072,
        "deepseek-ai/DeepSeek-R1": 131072,
    },
    "fireworks": {
        "accounts/fireworks/models/llama-v3p3-70b-instruct": 131072,
        "accounts/fireworks/models/deepseek-r1": 131072,
    },
    "cerebras": {
        "llama3.3-70b": 131072,
        "llama3.1-8b": 131072,
    },
    "perplexity": {
        "sonar-pro": 200000,
        "sonar": 128000,
    },
    "deepinfra": {
        "meta-llama/Llama-3.3-70B-Instruct": 131072,
        "deepseek-ai/DeepSeek-R1": 131072,
    },
    "cloudflare": {
        "@cf/deepseek-ai/deepseek-r1-distill-qwen-32b": 65536,
    },
    "cohere": {
        "command-r-plus": 128000,
        "command-r": 128000,
    },
    "siliconflow": {
        "deepseek-ai/DeepSeek-V3": 65536,
        "deepseek-ai/DeepSeek-R1": 65536,
        "Qwen/Qwen2.5-72B-Instruct": 65536,
        "black-forest-labs/FLUX.1-schnell": 4096,
    },
    "zhipu": {
        "glm-4-flash": 128000,
        "glm-4-plus": 128000,
        "glm-zero-preview": 128000,
        "cogview-3-plus": 4096,
    },
    "kimi": {
        "moonshot-v1-8k": 8192,
        "moonshot-v1-32k": 32768,
        "moonshot-v1-128k": 128000,
    },
    "qianwen": {
        "qwen-turbo": 131072,
        "qwen-plus": 131072,
        "qwen-max": 32768,
        "qwq-32b-preview": 32768,
        "wanx-v1": 4096,
    },
    "doubao": {
        "doubao-pro-32k": 32768,
        "doubao-lite-32k": 32768,
    },
    "minimax": {
        "abab6.5s-chat": 245760,
    },
    "stepfun": {
        "step-2-16k": 16384,
        "step-1-8k": 8192,
    },
    "wenxin": {
        "ernie-4.0-8k-latest": 8192,
        "ernie-speed-128k": 128000,
    },
    "hunyuan": {
        "hunyuan-pro": 32768,
        "hunyuan-turbo": 32768,
    },
    "yi": {
        "yi-large": 32768,
        "yi-medium": 16384,
    },
    "baichuan": {
        "Baichuan4-Turbo": 32768,
        "Baichuan4-Air": 32768,
    },
    "mimo": {
        "mimo-v2.5-pro": 65536,
    },
    "agnes": {
        "agnes-3.0-flash": 512000,
        "agnes-2.5-flash": 512000,
        "agnes-2.0-flash": 512000,
        "agnes-image-2.5-flash": 8192,
    },
    "nvidia": {
        "nvidia/nemotron-3.5-lightning-30b-a3b": 131072,
        "deepseek-ai/deepseek-v4-flash-0731": 131072,
        "nvidia/nemotron-3-super-120b-a12b": 131072,
    },
    "ollama": {
        "qwen2.5:7b": 32768,
        "deepseek-r1:8b": 32768,
        "qwen2.5:14b": 32768,
    },
}


def tail_of(model_id: str) -> str:
    """取 '/' 末段：兼容 nvidia / ollama-cloud 这类带命名空间前缀的 id 变体。"""
    text = str(model_id or "").strip()
    return text.split("/")[-1] if text else ""


def lookup_builtin_context_window(provider: Optional[str], model_id: Optional[str]) -> Optional[int]:
    """内置目录查询：只在本 provider 的表里找（与前端 lookupPresetContextWindow 同口径）。

    先精确 id，再按 '/' 末段匹配；查不到返回 None（由上层继续往「未知」走）。
    """
    mid = str(model_id or "").strip()
    if not mid:
        return None
    table = BUILTIN_CONTEXT_WINDOWS.get(str(provider or "").strip())
    if not table:
        return None
    if mid in table:
        return table[mid]
    tail = tail_of(mid)
    for key, window in table.items():
        if tail_of(key) == tail:
            return window
    return None


#: 跨中转站 / 自定义提供商的知名模型家族窗口映射（仅匹配明确发布的模型家族，未知名称仍返回 None）
_KNOWN_FAMILY_WINDOWS: tuple[tuple[str, int], ...] = (
    ("gemini-2.5-pro", 2_097_152),
    ("gemini-1.5-pro", 2_097_152),
    ("gemini-3", 1_048_576),
    ("gemini-2.5", 1_048_576),
    ("gemini-2.0", 1_048_576),
    ("gemini-1.5", 1_048_576),
    ("claude-opus-4", 200_000),
    ("claude-sonnet-4", 200_000),
    ("claude-haiku-4", 200_000),
    ("claude-4", 200_000),
    ("claude-3-7", 200_000),
    ("claude-3-5", 200_000),
    ("claude-3.7", 200_000),
    ("claude-3.5", 200_000),
    ("gpt-4.1", 1_047_576),
    ("gpt-5", 400_000),
    ("gpt-4o", 128_000),
    ("gpt-4-turbo", 128_000),
    ("o4-mini", 200_000),
    ("o3", 200_000),
    ("o1", 200_000),
    ("deepseek-v3", 131_072),
    ("deepseek-r1", 131_072),
    ("deepseek-chat", 65_536),
    ("deepseek-reasoner", 65_536),
    ("qwen3", 131_072),
    ("qwen2.5", 131_072),
    ("qwen-plus", 131_072),
    ("qwen-turbo", 131_072),
    ("glm-5", 128_000),
    ("glm-4", 128_000),
    ("kimi-k2", 131_072),
    ("moonshot-v1-128k", 128_000),
    ("doubao-1.5", 128_000),
    ("doubao-seed", 128_000),
    ("grok-4", 256_000),
    ("grok-3", 131_072),
    ("agnes-image-", 8_192),
    ("agnes-", 512_000),
    ("mimo-", 65_536),
)


def lookup_family_context_window(model_id: Optional[str]) -> Optional[int]:
    """跨提供商兜底：针对自定义/中转站（custom）下未手填 contextWindow 的主流模型名，
    先在内置目录全表做精确/末段匹配，再按知名模型家族前缀匹配。未知模型名仍返回 None。
    """
    mid = str(model_id or "").strip()
    if not mid:
        return None
    tail = tail_of(mid)
    # 1) 全内置目录跨 provider 精确 / 末段匹配
    for pmap in BUILTIN_CONTEXT_WINDOWS.values():
        if mid in pmap:
            return pmap[mid]
        for key, window in pmap.items():
            if tail_of(key) == tail:
                return window
    # 2) 知名模型家族前缀匹配（兼容 gemini-3.8-flash / claude-sonnet-4 / gpt-4.1 等新版与中转命名）
    lower = tail.lower()
    # 去掉中转站常见渠道前缀（如 "77625 · gemini-3.8-flash" 或 "[pro] gemini-..."）
    if "·" in lower:
        lower = lower.split("·")[-1].strip()
    for prefix, window in _KNOWN_FAMILY_WINDOWS:
        if lower.startswith(prefix):
            return window
    return None


def models_dev_catalog() -> Dict[str, Dict[str, dict]]:
    """models.dev 目录的当前内存快照（没有就是空表，绝不在这里联网）。"""
    try:
        from app.api import ai as ai_module  # 局部导入：避免 api ↔ services 的导入环

        cache = getattr(ai_module, "_context_catalog_cache", None) or {}
        data = cache.get("data")
        return data if isinstance(data, dict) else {}
    except Exception as e:  # pragma: no cover - 只有模块装配异常会走到
        logger.debug("[ContextCatalog] 读取 models.dev 缓存失败: %s", e)
        return {}


def _provider_candidates(provider: str, catalog: Dict[str, dict]) -> list:
    base = str(provider or "").strip().lower()
    candidates = [base, *PROVIDER_ALIASES.get(base, ())]
    if base:
        # 模糊补位：models.dev 的 provider id 与我们的 id 互相包含即视为候选
        for pid in catalog:
            lowered = str(pid).lower()
            if (base in lowered or lowered in base) and pid not in candidates:
                candidates.append(pid)
    return candidates


def lookup_modelsdev_context_window(provider: Optional[str], model_id: Optional[str]) -> Optional[int]:
    """models.dev 目录查询（与前端 lookupModelsDevContext 同口径）。

    顺序：候选 provider 内精确 id → 候选内 '/' 末段 → 全目录 '/' 末段兜底。
    缓存没到位或查不到返回 None —— 这一级「没有」不等于「未知」，还要往内置目录走。
    """
    mid = str(model_id or "").strip()
    if not mid:
        return None
    catalog = models_dev_catalog()
    if not catalog:
        return None
    tail = tail_of(mid)

    def _window(entry) -> Optional[int]:
        ctx = entry.get("context") if isinstance(entry, dict) else None
        return int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None

    for pid in _provider_candidates(provider or "", catalog):
        pmap = catalog.get(pid)
        if not isinstance(pmap, dict):
            continue
        if mid in pmap:
            found = _window(pmap[mid])
            if found:
                return found
        for key, entry in pmap.items():
            if tail_of(key) == tail:
                found = _window(entry)
                if found:
                    return found
    for pmap in catalog.values():
        if not isinstance(pmap, dict):
            continue
        for key, entry in pmap.items():
            if tail_of(key) == tail:
                found = _window(entry)
                if found:
                    return found
    return None

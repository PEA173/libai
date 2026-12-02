import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# 数据目录 = 软件目录内的 backend/data（即 app.core.paths.DATA_DIR），
# 独立文件 reader.db / reader-chroma / reader-geonames，避免与 app.db 表冲突。
#
# T-184 = T-171 阶段 1（审计 A2）：删掉 Path.home() / ".ai-reader-v2" 兜底 ——
# 落点解析见 get_data_dir()，宁可按本文件位置锚定软件目录，也绝不写进用户 home。
# 回滚开关 AI_READER_DATA_DIR 保留；所有落点必须经 get_*() **调用时**解析
# （禁止 from-import 常量，否则环境变量与 monkeypatch 都不生效）。
_PKG_FALLBACK_DATA_DIR = Path(__file__).resolve().parents[3] / "data"


def _software_data_dir() -> Path:
    """软件目录内的数据目录（调用时取 app.core.paths 的 module 属性）。"""
    try:
        from app.core import paths as _paths

        return Path(_paths.ai_reader_data_dir())
    except Exception:  # 独立运行（AI-Reader-V2 sidecar 模式）时核心模块不可用
        return _PKG_FALLBACK_DATA_DIR


def get_data_dir() -> Path:
    """数据目录唯一入口：AI_READER_DATA_DIR 优先，其次软件目录。"""
    override = (os.environ.get("AI_READER_DATA_DIR") or "").strip()
    if override:
        return Path(override)
    return _software_data_dir()


def get_db_path() -> Path:
    return get_data_dir() / "reader.db"


def get_chroma_dir() -> Path:
    return get_data_dir() / "reader-chroma"


def get_geonames_dir() -> Path:
    return get_data_dir() / "reader-geonames"


# 默认值快照（仅为兼容既有引用；新代码一律调用上面的 get_*()）
DATA_DIR = get_data_dir()
DB_PATH = DATA_DIR / "reader.db"
CHROMA_DIR = DATA_DIR / "reader-chroma"
GEONAMES_DIR = DATA_DIR / "reader-geonames"

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-base-zh-v1.5")

# LLM Provider: "ollama" (default, local) or "openai" (cloud, OpenAI-compatible)
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "ollama")

# Cloud LLM settings (used when LLM_PROVIDER="openai")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "16384"))

# API protocol format for cloud providers: "openai" (default) | "anthropic"
# Separate from LLM_PROVIDER so users can use Anthropic-compatible proxies
LLM_PROVIDER_FORMAT: str = "openai"

# QA mode: "rag" (default, fixed retrieval pipeline) | "agent" (tool-use loop,
# requires a cloud provider with tool calling; Ollama always falls back to rag)
QA_MODE: str = os.environ.get("QA_MODE", "rag")

# Sidecar API 访问令牌（V-01 修复）：Tauri 宿主每次启动 sidecar 时随机生成，
# 经 AI_READER_SIDECAR_TOKEN 环境变量传入。为空 = 不启用鉴权（web 直跑/开发模式）。
SIDECAR_TOKEN: str = os.environ.get("AI_READER_SIDECAR_TOKEN", "")

# Preserve .env initial values as fallback for mode switching
_ENV_LLM_API_KEY = LLM_API_KEY
_ENV_LLM_BASE_URL = LLM_BASE_URL
_ENV_LLM_MODEL = LLM_MODEL


# VoT (Visualization-of-Thought) spatial reasoning guide injection.
# When True, a spatial reasoning guide is injected into the extraction prompt
# to improve spatial relationship extraction quality.
VOT_SPATIAL_ENABLED: bool = True

# LLM quality review for aggregated entity profiles (Phase 2).
# When True, a single LLM call reviews top entities after aggregation.
LLM_QUALITY_REVIEW: bool = False

# Context window size (tokens). Auto-detected at startup; 8192 = conservative default.
CONTEXT_WINDOW_SIZE: int = 8192


def update_context_window(size: int) -> None:
    """Update CONTEXT_WINDOW_SIZE at runtime (called after detection)."""
    global CONTEXT_WINDOW_SIZE  # noqa: PLW0603
    CONTEXT_WINDOW_SIZE = size


def get_model_name() -> str:
    """Return the active model name based on current provider or global active model."""
    if READER_MODEL_MODE == "global":
        m = get_global_active_model()
        if m:
            return m["name"]
    elif READER_MODEL_MODE not in ("ollama", "") and READER_SELECTED_MODEL_ID:
        m = get_global_active_model()
        if m:
            return m["name"]
    if LLM_PROVIDER == "openai":
        return LLM_MODEL or "unknown"
    return OLLAMA_MODEL
# Mode of model selection: "global" (default), "ollama", or a specific config id from model_config.json
READER_MODEL_MODE: str = os.environ.get("READER_MODEL_MODE", "global")
READER_SELECTED_MODEL_ID: str = os.environ.get("READER_SELECTED_MODEL_ID", "")


def get_global_active_model() -> dict | None:
    """Fetch active model info from the main software model_config.json (supports V2 providers[].apiKeys)."""
    try:
        from app.core.llm_helper import load_model_config, get_model_credentials, get_active_model_id
        cfg = load_model_config()
        active_id = get_active_model_id() or cfg.get("activeModelId") or cfg.get("defaultModelId")
        models = cfg.get("models", [])
        target_id = READER_SELECTED_MODEL_ID if (READER_MODEL_MODE not in ("global", "ollama", "") and READER_SELECTED_MODEL_ID) else active_id
        for m in models:
            if m.get("id") == target_id:
                raw_provider = m.get("provider") or "openai"
                p = m.get("protocol") or raw_provider or "openai"
                if p == "custom":
                    p = "openai"
                cred_key, cred_url, cred_model = get_model_credentials(raw_provider, m.get("id") or m.get("modelId", ""))
                keys = [k.get("key") for k in m.get("apiKeys", []) if k.get("enabled") and k.get("key")]
                api_key = cred_key or (keys[0] if keys else "") or m.get("apiKey", "")
                return {
                    "id": m.get("id"),
                    "name": m.get("name") or m.get("modelId"),
                    "modelId": cred_model or m.get("modelId") or m.get("name"),
                    "provider": p,
                    "baseUrl": m.get("baseUrl") or cred_url or "",
                    "apiKey": api_key,
                }
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Failed to load global active model: {e}")
    return None


def select_model(mode: str, model_id: str = "") -> None:
    """Hot-switch analysis model mode."""
    global READER_MODEL_MODE, READER_SELECTED_MODEL_ID, LLM_PROVIDER, OLLAMA_MODEL, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
    READER_MODEL_MODE = mode
    READER_SELECTED_MODEL_ID = model_id
    if mode == "ollama":
        LLM_PROVIDER = "ollama"
        if model_id and not model_id.startswith("ollama:"):
            OLLAMA_MODEL = model_id
        elif model_id and ":" in model_id:
            OLLAMA_MODEL = model_id.split(":", 1)[1]
    else:
        LLM_PROVIDER = "openai"
        active_info = get_global_active_model()
        if active_info:
            if active_info.get("apiKey"):
                LLM_API_KEY = active_info["apiKey"]
            if active_info.get("baseUrl"):
                LLM_BASE_URL = active_info["baseUrl"]
            if active_info.get("modelId"):
                LLM_MODEL = active_info["modelId"]
    _reset_llm_client()



def update_cloud_config(
    provider: str,
    api_key: str,
    base_url: str,
    model: str,
) -> None:
    """Hot-update cloud LLM config at runtime (no restart needed).

    Falls back to .env initial values when DB-provided values are empty.
    """
    global LLM_PROVIDER, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_PROVIDER_FORMAT  # noqa: PLW0603

    LLM_PROVIDER = provider
    LLM_API_KEY = api_key or _ENV_LLM_API_KEY
    LLM_BASE_URL = base_url or _ENV_LLM_BASE_URL
    LLM_MODEL = model or _ENV_LLM_MODEL
    # Detect API format from provider id or base_url
    LLM_PROVIDER_FORMAT = "anthropic" if (
        provider == "anthropic" or "anthropic.com" in (base_url or "")
    ) else "openai"

    _reset_llm_client()


def switch_to_ollama(model: str = "qwen3:8b") -> None:
    """Hot-switch back to local Ollama mode."""
    global LLM_PROVIDER, OLLAMA_MODEL, LLM_PROVIDER_FORMAT  # noqa: PLW0603

    LLM_PROVIDER = "ollama"
    OLLAMA_MODEL = model
    LLM_PROVIDER_FORMAT = "openai"

    _reset_llm_client()


def _reset_llm_client() -> None:
    """Reset cached LLM client and notify AnalysisService singleton."""
    from app.reader_v2.infra import llm_client

    llm_client._client = None

    # Also refresh the AnalysisService singleton so new tasks use the new client
    from app.reader_v2.services.analysis_service import refresh_service_clients

    refresh_service_clients()


def update_max_tokens(max_tokens: int) -> None:
    """Update LLM_MAX_TOKENS at runtime."""
    global LLM_MAX_TOKENS  # noqa: PLW0603

    LLM_MAX_TOKENS = max_tokens


def ensure_data_dir() -> None:
    get_data_dir().mkdir(parents=True, exist_ok=True)
    get_chroma_dir().mkdir(parents=True, exist_ok=True)
    get_geonames_dir().mkdir(parents=True, exist_ok=True)

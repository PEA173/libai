"""DSH 协议与数据结构契约定义。

从 dsh_bridge 巨石中提炼的基础层，包含：
- 数据结构：DshResult, DshAttempt, DshFallbackPolicy, GateProbe, DshCapability
- 常量定义：状态码、环境变量名、Provider Key 路由映射、错误分类常量
- 脱敏与安全工具函数：_redact, _mask, _redact_env
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------- 默认配置（均可用环境变量覆盖） ----------
# 与 dsh_bridge.DEFAULT_CLI_ENTRY 保持一致：严禁硬编码开发机 G: 绝对路径，
# 运行时统一由 _cli_entry() 自动探测打包内 _internal/dsh/cli 或 backend/dsh-runtime。
DEFAULT_CLI_ENTRY = ""
DEFAULT_PROFILE = "lzh-brain-full"
DEFAULT_NODE = "node"
DEFAULT_MODEL_ID = "agnes-2.5-flash"

# ---------- 权限与沙箱环境变量 ----------
WORKSPACE_ROOT_ENV = "LZH_DSH_WORKSPACE"
PERMISSION_MODE_ENV = "DSH_PERMISSION_MODE"
ASSISTANT_PERMISSION_MODE = "workspace-write"

KERNEL_SANDBOX_ENV = "LZH_DSH_KERNEL_SANDBOX"
KERNEL_SANDBOX_MODES = frozenset({"read-only", "workspace-write", "danger-full-access"})
KERNEL_SANDBOX_FOR_ACCESS_MODE: dict[str, str] = {
    "read_only": "workspace-write",
    "workspace_write": "workspace-write",
    "auto": "danger-full-access",
    "full": "danger-full-access",
}

APPROVAL_POLICY_ENV = "LZH_APPROVAL_POLICY"
APPROVAL_OVERRIDE_ENV = "LZH_DSH_KERNEL_APPROVAL"
KERNEL_APPROVAL_POLICIES = frozenset({"ask", "never"})

# ---------- provider -> DSH 真正读取的环境变量 ----------
PROVIDER_KEY_ENV: dict[str, str] = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "moonshot": "MOONSHOT_API_KEY",
    "moonshotai": "MOONSHOT_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "groq": "GROQ_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "google": "GEMINI_API_KEY",
    "xai": "XAI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "zai": "ZAI_API_KEY",
    "together": "TOGETHER_API_KEY",
    "fireworks": "FIREWORKS_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "azure": "AZURE_OPENAI_API_KEY",
}

PROFILE_KEY_ENV = "LZH_LLM_KEY"
ROUTE_DECLARED_KEY_ENV: dict[str, str] = {
    "agnes": PROFILE_KEY_ENV,
    "custom": PROFILE_KEY_ENV,
}
PROVIDER_BASE_URL_ENV: dict[str, str] = {"deepseek": "DEEPSEEK_BASE_URL"}

NO_KEY_PROVIDERS = frozenset({"ollama"})
PLACEHOLDER_KEY_ENV: dict[str, str] = {
    name: name.upper().replace("-", "_") + "_API_KEY" for name in NO_KEY_PROVIDERS
}
PLACEHOLDER_KEY_VALUE = "local-no-key"

_ALL_KEY_ENV_NAMES = frozenset(PROVIDER_KEY_ENV.values()) | frozenset(ROUTE_DECLARED_KEY_ENV.values())
KEY_ENV_NAME = PROFILE_KEY_ENV

# ---------- status 状态取值 ----------
STATUS_OK = "ok"
STATUS_TIMEOUT = "timeout"
STATUS_NONZERO_EXIT = "nonzero_exit"
STATUS_NOT_CONFIGURED = "not_configured"
STATUS_SPAWN_ERROR = "spawn_error"
STATUS_GATE_UNREACHABLE = "gate_unreachable"
STATUS_PROVIDER_ERROR = "provider_error"
STATUS_CAPABILITY_GAP = "capability_gap"
STATUS_EMPTY_REPLY = "empty_reply"
STATUS_ALL_MODELS_FAILED = "all_models_failed"

# ---------- 错误分类与失败种类 ----------
FAILURE_KIND_OTHER = "other"
FAILURE_KIND_TOOL_DENIED = "tool_denied"
FAILURE_KIND_QUOTA = "quota_exceeded"
FAILURE_KIND_INVALID_KEY = "invalid_key"

# ---------- 回退链环境变量与默认上限 ----------
FALLBACK_ENABLED_ENV = "DSH_FALLBACK_ENABLED"
FALLBACK_MAX_CANDIDATES_ENV = "DSH_FALLBACK_MAX_CANDIDATES"
FALLBACK_BUDGET_ENV = "DSH_FALLBACK_BUDGET_S"
DEFAULT_MAX_CANDIDATES = 5
DEFAULT_FALLBACK_BUDGET_S = 240.0
_MIN_ATTEMPT_BUDGET_S = 5.0
_ATTEMPT_REASON_LIMIT = 240

RETRYABLE_KINDS = frozenset(
    {
        "model_unavailable",
        "invalid_model",
        "rate_limited",
        "upstream_server",
        "timeout",
        "network",
    }
)
NON_RETRYABLE_KINDS = frozenset(
    {
        "success",
        "business_refusal",
        "aborted",
        "empty_prompt",
        "empty_reply",
        "capability_gap",
        "config_error",
        "other",
    }
)

_STDERR_TAIL_LIMIT = 4000
_REDACTED = "***"
_SK_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{4,}")
_FERNET_PREFIX_HINT = "gAAAAA"


def _redact(text: str, secret: str = "") -> str:
    """把已知密钥原文与 sk- 形态串替换为 ***。"""
    if not text:
        return ""
    if secret and len(secret) >= 4:
        text = text.replace(secret, _REDACTED)
    return _SK_PATTERN.sub(_REDACTED, text)


def _mask(key: str) -> str:
    """复用 crypto.mask_api_key；延迟导入，避免模块级拉起配置。"""
    try:
        from app.core.crypto import mask_api_key
    except Exception as exc:  # noqa: BLE001 - 打码失败也不能让注入中断
        logger.warning("[dsh] 无法导入 mask_api_key（%s），按全掩码处理", type(exc).__name__)
        return "****"
    return mask_api_key(key)


def _redact_env(text: str, env: dict[str, str]) -> str:
    """把所有可能是密钥的注入变量值从文本里抹掉（不依赖具体变量名）。"""
    for name in _ALL_KEY_ENV_NAMES:
        value = (env.get(name) or "").strip()
        if value:
            text = _redact(text, value)
    return _redact(text)


@dataclass(frozen=True)
class DshResult:
    """一次 headless 调用的结果。不含任何凭证字段。"""

    ok: bool
    status: str
    text: str = ""
    exit_code: int | None = None
    elapsed_s: float = 0.0
    stderr_tail: str = ""
    reason: str = ""
    capabilities: tuple = ()
    attempts: tuple = ()
    gate_url: str = ""
    gate_reached: bool | None = None
    gate_detail: str = ""
    # 实际应答候选与请求首选不一致时给出可展示、可审计的路由信息；未切换为 None。
    model_fallback: dict | None = None
    # P1-1：真实计数。None = unknown（裸 spawn 路径拿不到），不许填 0 冒充。
    tool_calls: int | None = None
    tokens_used: int | None = None
    # step usage 明细 {prompt_tokens, completion_tokens, cached_tokens, total_tokens}；
    # None = 本轮没拿到（裸 spawn），不填 0 冒充。
    usage: dict | None = None
    # 本轮续接/新建的内核 session id（非流式与流式同一份落盘复用）。
    session_id: str = ""


    def __bool__(self) -> bool:
        return self.ok

    def __repr__(self) -> str:
        return (
            f"DshResult(ok={self.ok!r}, status={self.status!r}, "
            f"exit_code={self.exit_code!r}, elapsed_s={round(self.elapsed_s, 3)!r}, "
            f"text={_redact(self.text)[:200]!r}, "
            f"stderr_tail={_redact(self.stderr_tail)[:200]!r}, "
            f"reason={_redact(self.reason)[:200]!r})"
        )


@dataclass(frozen=True)
class DshAttempt:
    """一次候选尝试的留痕。"""

    index: int
    provider: str
    model_id: str
    base_url: str
    source: str
    status: str
    kind: str
    reason: str
    elapsed_s: float
    retryable: bool

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "provider": self.provider,
            "model_id": self.model_id,
            "base_url": self.base_url,
            "source": self.source,
            "status": self.status,
            "kind": self.kind,
            "reason": self.reason,
            "elapsed_s": self.elapsed_s,
            "retryable": self.retryable,
        }


@dataclass(frozen=True)
class DshFallbackPolicy:
    """回退链的三个上限（都可配：环境变量 > model_config.json 的 fallbackConfig > 默认）。"""

    enabled: bool
    max_candidates: int
    total_budget_s: float


@dataclass(frozen=True)
class GateProbe:
    """门禁自检结果：地址 + 地址来源 + 是否可达 + 内部原因。"""

    url: str
    base_url: str
    source: str
    reached: bool
    detail: str


@dataclass(frozen=True)
class DshCapability:
    """一项「切内核之前必须先接通」的能力。ok=False 时 evidence 必须点明缺在哪。"""

    key: str
    label: str
    ok: bool
    evidence: str

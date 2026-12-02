"""上下文窗口的唯一真源。

口径（T-214，2026-10-27 用户原话：「上下文 0% (2k/1M) —— 这个上限会影响当前模型自身吗？」）：
  · 预算 = 当前模型**真实窗口** − 输出预留(reserved)，窗口只认模型自己声明的 contextWindow；
  · 认不到窗口就返回 (0, "unknown")，由界面显示「未知（未识别到模型窗口）」——
    绝不回落成 1M 之类兜底数字冒充真实上限；
  · DEFAULT_CONTEXT_WINDOW 仍然存在，但只作为**内部计算的安全兜底**（压缩器四层阈值、
    Agent 迭代预算），不得再被当作界面展示的窗口上限。

历史：2026-10-20 曾把两处硬编码的 128000 收敛到这里，但当时的做法是「拿不到就报 1M」，
于是界面一直显示「上限 100 万」——那是个没人声明过的数字。本轮只改口径，不改压缩算法。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# 内部计算的安全兜底（压缩器 / Agent 迭代预算）。
# **不是**界面展示的窗口上限：界面只认模型声明的窗口，认不到就显示「未知」。
DEFAULT_CONTEXT_WINDOW = 1_000_000
# 历史默认值：仅用于识别「旧配置遗留」并做兼容判断
LEGACY_CONTEXT_WINDOW = 128_000
# 未识别到模型窗口（沿用 assistant_tool_loop 的既有约定：0 = 未知）
UNKNOWN_CONTEXT_WINDOW = 0
# 输出预留：留给模型回复的额度。窗口扣掉它才是「这一轮真正能用的上限」。
DEFAULT_RESERVED_TOKENS = 8_000
# 声明窗口的合法区间（T-219）：界面按同一区间校验，超出区间视为没声明（继续往目录走）
MIN_DECLARED_CONTEXT_WINDOW = 1_000
MAX_DECLARED_CONTEXT_WINDOW = 10_000_000


def _model_window(entry: dict) -> int:
    """从一条模型配置里取 contextWindow（兼容 camelCase / snake_case）。"""
    if not isinstance(entry, dict):
        return 0
    for key in ("contextWindow", "context_window", "contextLength", "context_length"):
        value = entry.get(key)
        if value:
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                continue
            if MIN_DECLARED_CONTEXT_WINDOW <= parsed <= MAX_DECLARED_CONTEXT_WINDOW:
                return parsed
    return 0


def resolve_context_window(
    model_id: Optional[str] = None,
    provider: Optional[str] = None,
) -> Tuple[int, str]:
    """解析当前生效的上下文窗口（T-219 四级兜底，先准的、后旁的、都没有才说未知）。

    返回 (窗口大小, 来源标记)。来源用于让前端/日志能说清「这个数字从哪来」：
      (128000, "model:<id>")        —— ① 模型配置里自己声明的 contextWindow（最权威）
      (512000, "catalog:models.dev") —— ② models.dev 目录（联网metadata，本地缓存里那份）
      (512000, "catalog:builtin")    —— ③ 内置模型目录（与前端 providerPresets 同值）
      (0, "unknown")                —— ④ 都没查到：如实说未知，绝不回落成 1M 之类
    """
    target = str(model_id or "").strip()
    entry: Optional[dict] = None
    provider_id = str(provider or "").strip()

    try:
        from app.core.llm_helper import load_model_config, get_active_model_id

        config = load_model_config() or {}
        models = {str(m.get("id")): m for m in (config.get("models") or []) if isinstance(m, dict)}
        target = target or str(get_active_model_id() or "") or str(config.get("defaultModelId") or "")
        entry = models.get(target)
        # ① 模型自己声明（配置里可能用配置项 id 索引、模型标识放在 model/name 上）
        window = _model_window(entry) if entry else 0
        if window:
            return window, f"model:{target}"
        if entry:
            provider_id = provider_id or str(entry.get("provider") or "")
    except Exception as e:
        # 读取失败不阻断预算展示，但也不能编个窗口出来：交给上层继续按目录查
        logger.debug("[ContextLimits] 读取模型 contextWindow 失败: %s", e)

    # 目录查询用的「模型标识」：配置实体上的 model（否则 name，再否则就是传进来的 id）
    model_name = ""
    if entry:
        model_name = str(entry.get("model") or entry.get("name") or target or "").strip()
    model_name = model_name or target

    try:
        from app.services import model_context_catalog as catalog

        # ② models.dev 目录（只读本地缓存，不联网、不会阻塞预算展示）
        window = catalog.lookup_modelsdev_context_window(provider_id, model_name)
        if window:
            return window, f"catalog:{catalog.MODELS_DEV_SOURCE}"
        # ③ 内置模型目录
        window = catalog.lookup_builtin_context_window(provider_id, model_name)
        if window:
            return window, f"catalog:{catalog.BUILTIN_SOURCE}"
        # ③.5 自定义/中转站常见主流模型家族识别（如 custom 提供商下的 gemini-3.8-flash）
        window = catalog.lookup_family_context_window(model_name)
        if window:
            return window, f"catalog:{catalog.BUILTIN_SOURCE}"
    except Exception as e:
        logger.debug("[ContextLimits] 目录查询失败，按未知处理: %s", e)

    # ④ 都查不到：未知（保持 T-214 行为，不编数字）
    return UNKNOWN_CONTEXT_WINDOW, "unknown"


def resolve_reserved_tokens() -> int:
    """输出预留额度：模型配置里可覆盖，读不到就用经验值 8k。"""
    reserved = DEFAULT_RESERVED_TOKENS
    try:
        from app.core.llm_helper import load_model_config

        cfg = load_model_config() or {}
        reserved = int((cfg.get("fallbackConfig") or {}).get("reserved_tokens", DEFAULT_RESERVED_TOKENS))
    except Exception as e:
        logger.debug("[ContextLimits] 读取输出预留失败，使用默认 %d: %s", DEFAULT_RESERVED_TOKENS, e)
    return max(0, reserved)


def usage_percent(used: int, limit: Optional[int]) -> Optional[int]:
    """已用 / 可用上限 的百分比。

    上限认不出来时返回 None —— 界面据此显示「未知」，而不是画一个 0%。
    """
    if not limit or limit <= 0:
        return None
    # 四舍五入（半值进位）= 前端 Math.round 的同口径；Python round() 是银行家舍入，会差 1
    return min(100, int(max(0, used) / limit * 100 + 0.5))


@dataclass(frozen=True)
class ContextWindowBudget:
    """一条预算口径：窗口、预留、可用上限与来源，四者同进同出。

    window / limit 为 None 表示「未识别到模型窗口」，此时任何数字都不可展示。
    """

    window: Optional[int]
    reserved: int
    limit: Optional[int]
    source: str

    @property
    def known(self) -> bool:
        return self.window is not None and self.limit is not None

    def percent(self, used: int) -> Optional[int]:
        return usage_percent(used, self.limit) if self.known else None


def resolve_context_budget(
    model_id: Optional[str] = None,
    reserved: Optional[int] = None,
    provider: Optional[str] = None,
) -> ContextWindowBudget:
    """把「模型窗口 − 输出预留」算成一条可用上限（T-214 的唯一算法，T-219 换窗口来源）。"""
    window, source = resolve_context_window(model_id, provider)
    reserved_tokens = max(0, int(reserved if reserved is not None else resolve_reserved_tokens()))
    if not window:
        return ContextWindowBudget(window=None, reserved=reserved_tokens, limit=None, source=source)
    return ContextWindowBudget(
        window=window,
        reserved=reserved_tokens,
        limit=max(0, window - reserved_tokens),
        source=source,
    )

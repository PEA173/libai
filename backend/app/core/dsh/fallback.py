"""DSH 回退链、失败分类与候选冷却机制。

从 dsh_bridge 巨石中剥离的容灾与回退核心模块，包含：
- classify_dsh_failure: 依据上游错误/状态码判断重试与归类
- failure_reason_kind / failure_suggestion / failure_frame: 面向界面的中性人话与错误结构化
- fallback_policy / fallback_candidates: 候选模型队列组装与上限裁定
- record_candidate_failure / cooldown_remaining / order_candidates_for_attempt: 进程内候选冷却
- _attempt_reason / _attempts_summary: 审计留痕与尝试记录
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import TYPE_CHECKING

from app.core.dsh.protocols import (
    DEFAULT_FALLBACK_BUDGET_S,
    DEFAULT_MAX_CANDIDATES,
    DEFAULT_MODEL_ID,
    FALLBACK_BUDGET_ENV,
    FALLBACK_ENABLED_ENV,
    FALLBACK_MAX_CANDIDATES_ENV,
    FAILURE_KIND_INVALID_KEY,
    FAILURE_KIND_OTHER,
    FAILURE_KIND_QUOTA,
    FAILURE_KIND_TOOL_DENIED,
    NON_RETRYABLE_KINDS,
    RETRYABLE_KINDS,
    STATUS_CAPABILITY_GAP,
    STATUS_EMPTY_REPLY,
    STATUS_NOT_CONFIGURED,
    STATUS_OK,
    STATUS_SPAWN_ERROR,
    STATUS_TIMEOUT,
    DshAttempt,
    DshFallbackPolicy,
    DshResult,
    _ATTEMPT_REASON_LIMIT,
    _MIN_ATTEMPT_BUDGET_S,
    _redact,
)

logger = logging.getLogger(__name__)

# ---- 失败分类正则表达式 ----
_BUSINESS_REFUSAL_PATTERN = re.compile(
    r"门禁|未执行|被权限档拒绝|allowed\s*[:=]\s*false|\bnot_allowed\b|deny\(gate\)|\bauthorize\b",
    re.IGNORECASE,
)
_ABORT_PATTERN = re.compile(r"\babort(?:ed)?\b|\bcancel(?:l)?ed\b|用户(?:取消|中止)|已取消", re.IGNORECASE)
_EOL_PATTERN = re.compile(
    r"end[-\s]?of[-\s]?life|reached its end|decommission|has been retired|has been deprecated"
    r"|model[_\s-]?not[_\s-]?found|no such model|model not found",
    re.IGNORECASE,
)
_INVALID_MODEL_PATTERN = re.compile(
    r"invalid[_\s-]?model|not a valid model|unknown model|unsupported model|unrecognized model",
    re.IGNORECASE,
)
_NETWORK_PATTERN = re.compile(
    r"econn[a-z]+|etimedout|enotfound|eai_again|getaddrinfo|socket hang up|fetch failed"
    r"|connection (?:reset|refused|closed)|premature close|\btransport\b|\bnetwork\b"
    r"|网络|连接超时",
    re.IGNORECASE,
)
_TIMEOUT_PATTERN = re.compile(r"\btime(?:d)?\s*out\b|\btimeout\b|超时", re.IGNORECASE)
_UPSTREAM_5XX_PATTERN = re.compile(r"\b(?:500|502|503|504|529)\b")
_AUTH_EVIDENCE_PATTERN = re.compile(
    r"\b(?:401|403)\b|unauthor|invalid[_\s-]?api[_\s-]?key|\bauthenticat", re.IGNORECASE
)
_SALIENT_LINE_PATTERN = re.compile(
    r"PI_AI_ERROR|error|失败|拒绝|未执行|\b(?:410|429|40[0-9]|5\d\d)\b|timed?\s*out|超时",
    re.IGNORECASE,
)

_FAILURE_SUGGESTIONS = {
    "model_unavailable": "换一个模型再试",
    "invalid_model": "换一个模型再试",
    "rate_limited": "等一分钟再试",
    "upstream_server": "稍后再试",
    "network": "检查网络后重试",
    "config_error": "去模型设置里换一个连接信息正确的模型",
    "not_configured": "去模型设置里选一个能用的模型",
    "gate_unreachable": "稍后再试或换一个模型",
    "capability_gap": "换一个模型再试",
    "empty_prompt": "写点内容再发",
    "empty_reply": "换个模型再试",
    "timeout": "换个模型再试",
    "business_refusal": "换个说法再试",
    "aborted": "可以重新发一次",
    "resident_error": "换个模型再试",
    "all_models_failed": "去模型设置里检查这几条模型的配置",
    "tool_denied": "把要改的文件放进当前工作区，或去权限设置里放开这一档",
    "quota_exceeded": "换一个模型，或给这个模型充值额度",
    "invalid_key": "去模型设置里重新填写这个模型的密钥",
    "other": "稍后再试",
}

GATE_DENIAL_MARK = "没有通过检查"

# ---------- 候选冷却设置 ----------
COOLDOWN_ENABLED_ENV = "DSH_COOLDOWN_ENABLED"
COOLDOWN_TTL_S: dict[str, float] = {
    "rate_limited": 120.0,
    "auth": 300.0,
    "model_gone": 900.0,
    "upstream_server": 120.0,
    "timeout": 60.0,
    "network": 60.0,
    "resident_error": 300.0,
}
_COOLDOWN_CLASS_BY_KIND = {
    "rate_limited": "rate_limited",
    "quota_exceeded": "rate_limited",
    "model_unavailable": "model_gone",
    "invalid_model": "model_gone",
    "upstream_server": "upstream_server",
    "timeout": "timeout",
    "network": "network",
    "resident_error": "resident_error",
}
_COOLDOWN_UNTIL: dict[tuple[str, str], tuple[float, str]] = {}

ASSISTANT_TOOL_LOOP_TIMEOUT_S = 240.0
_ASSISTANT_TIMEOUT_FLOOR_TRIGGER_S = 100.0


def classify_dsh_failure(
    status: str, *, reason: str = "", stderr_tail: str = "", text: str = ""
) -> tuple[bool, str]:
    """一次失败值不值得换下一条模型：返回 (retryable, kind)。"""
    haystack = "\n".join(x for x in (status, reason, stderr_tail, text) if x)

    if "prompt 为空" in (reason or ""):
        return False, "empty_prompt"
    if status == STATUS_CAPABILITY_GAP:
        return False, "capability_gap"
    if status == STATUS_EMPTY_REPLY:
        return False, "empty_reply"
    if _BUSINESS_REFUSAL_PATTERN.search(haystack):
        return False, "business_refusal"
    if _ABORT_PATTERN.search(haystack):
        return False, "aborted"
    if status == STATUS_OK:
        return False, "empty_reply"
    if status in (STATUS_NOT_CONFIGURED, STATUS_SPAWN_ERROR):
        return False, "config_error"

    lowered = haystack.lower()
    if (
        re.search(r"pi_ai_error:\s*402", lowered)
        or re.search(r"[\"']code[\"']\s*:\s*402", lowered)
        or "积分不足" in haystack
        or "余额不足" in haystack
        or "额度不足" in haystack
        or "insufficient_quota" in lowered
        or "insufficient quota" in lowered
    ):
        return True, FAILURE_KIND_QUOTA
    if re.search(r"\b410\b", haystack) or _EOL_PATTERN.search(haystack):
        return True, "model_unavailable"
    if (
        re.search(r"\b429\b", haystack)
        or "rate_limit" in lowered
        or "rate limit" in lowered
        or "quota_exceeded" in lowered
        or "quota exceeded" in lowered
        or "too many requests" in lowered
    ):
        return True, "rate_limited"
    if re.search(r"\b400\b", haystack) and "model" in lowered:
        return True, "invalid_model"
    if _INVALID_MODEL_PATTERN.search(haystack):
        return True, "invalid_model"
    if _UPSTREAM_5XX_PATTERN.search(haystack):
        return True, "upstream_server"
    if status == STATUS_TIMEOUT or _TIMEOUT_PATTERN.search(haystack):
        return True, "timeout"
    if _NETWORK_PATTERN.search(haystack):
        return True, "network"
    if re.search(r"\b(?:401|403)\b", haystack) or "auth" in lowered:
        return False, "config_error"
    return False, "other"


def failure_reason_kind(status: str, reason: str = "") -> tuple[bool, str]:
    """失败 -> (换模型还有没有救, reason_kind)。"""
    import sys
    mod = sys.modules.get("app.core.dsh_bridge")
    classifier = getattr(mod, "classify_dsh_failure", classify_dsh_failure)
    retryable, kind = classifier(status, reason=reason)
    return bool(retryable), str(kind or FAILURE_KIND_OTHER)


def failure_suggestion(kind: str) -> str:
    """reason_kind -> 一句「下一步做什么」人话。"""
    return _FAILURE_SUGGESTIONS.get(str(kind or ""), _FAILURE_SUGGESTIONS[FAILURE_KIND_OTHER])


def failure_frame(
    status: str,
    reason: str,
    *,
    kind: str = "",
    interim: bool = False,
    attempt_index: int = 0,
    attempts_total: int = 0,
    **extra,
) -> dict:
    """失败帧的唯一构造口（T-451）。"""
    resolved = str(kind or "") or failure_reason_kind(status, reason)[1]
    frame: dict = {
        "type": "error",
        "status": str(status or ""),
        "reason": str(reason or ""),
        "reason_kind": resolved,
        "suggestion": failure_suggestion(resolved),
    }
    if interim:
        frame["interim"] = True
        if attempt_index:
            frame["attempt_index"] = attempt_index
        if attempts_total:
            frame["attempts_total"] = attempts_total
    frame.update(extra)
    return frame


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    value = str(raw).strip().lower()
    if value in ("0", "false", "no", "off"):
        return False
    if value in ("1", "true", "yes", "on"):
        return True
    logger.warning("[dsh] %s=%r 无法解析，按默认 %s 处理", name, raw, default)
    return default


def _env_number(name: str, default: float, *, low: float, high: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("[dsh] %s=%r 不是数字，按默认 %s 处理", name, raw, default)
        return default
    return min(max(value, low), high)


def _read_model_config() -> dict:
    """读模型配置（失败返回空 dict：调用方按「没有候选」降级，绝不抛）。"""
    import sys
    mod = sys.modules.get("app.core.dsh_bridge")
    # dsh_bridge 若已加载，优先走它的兼容投影（按 providerId 精确找账本，
    # 且单测可以 monkeypatch 掉它来验证「投影是唯一的密钥来源」）。
    project = getattr(mod, "_project_provider_keys", None) if mod else None
    if callable(project):
        hook = getattr(mod, "_read_model_config", None)
        if hook and hook is not _read_model_config:
            return hook()
    elif mod:
        hook = getattr(mod, "_read_model_config", None)
        if hook and hook is not _read_model_config:
            return hook()

    from app.core.paths import model_config_path

    path = model_config_path()
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("[dsh] 回退链读不到模型配置（%s）：%s", type(exc).__name__, path)
        return {}
    if isinstance(cfg, dict):
        if mod is not None:
            # dsh_bridge 已加载：投影只由它负责。它被显式禁用（测试）时也不许
            # 在这里偷偷补一遍，否则「投影是唯一密钥来源」的钉子就失效了。
            if callable(project):
                try:
                    project(cfg)
                except Exception as exc:
                    logger.warning("[dsh] 提供商密钥投影失败（%s）", type(exc).__name__)
            return cfg
        providers = {
            str(p.get("id") or ""): p for p in (cfg.get("providers") or []) if isinstance(p, dict)
        }
        if providers:
            for model in (cfg.get("models") or []):
                if isinstance(model, dict) and not model.get("apiKeys"):
                    pid = str(model.get("providerId") or model.get("provider") or "").strip()
                    p = providers.get(pid)
                    if p and p.get("apiKeys"):
                        model["apiKeys"] = p["apiKeys"]
        return cfg
    return {}


def fallback_policy(cfg: dict | None = None) -> DshFallbackPolicy:
    """回退链开关与上限：环境变量 > fallbackConfig > 默认。"""
    block = {}
    if isinstance(cfg, dict):
        raw_block = cfg.get("fallbackConfig")
        if isinstance(raw_block, dict):
            block = raw_block
    enabled = _env_flag(FALLBACK_ENABLED_ENV, bool(block.get("enabled", True)))
    default_candidates = block.get("maxCandidates", DEFAULT_MAX_CANDIDATES)
    try:
        default_candidates = int(default_candidates)
    except (TypeError, ValueError):
        default_candidates = DEFAULT_MAX_CANDIDATES
    max_candidates = int(
        _env_number(
            FALLBACK_MAX_CANDIDATES_ENV,
            float(default_candidates),
            low=1.0,
            high=8.0,
        )
    )
    default_budget = block.get("totalBudgetSeconds", DEFAULT_FALLBACK_BUDGET_S)
    try:
        default_budget = float(default_budget)
    except (TypeError, ValueError):
        default_budget = DEFAULT_FALLBACK_BUDGET_S
    total_budget_s = _env_number(
        FALLBACK_BUDGET_ENV, default_budget, low=_MIN_ATTEMPT_BUDGET_S, high=900.0
    )
    return DshFallbackPolicy(
        enabled=enabled, max_candidates=max(1, max_candidates), total_budget_s=total_budget_s
    )


def _candidate(model: dict, source: str) -> dict | None:
    """一条模型配置/链路条目 -> 内核路由需要的三个键（provider / modelId / baseUrl）。"""
    if not isinstance(model, dict):
        return None
    provider = str(model.get("provider") or "").strip().lower()
    model_id = str(model.get("modelId") or model.get("id") or "").strip()
    if not provider or not model_id:
        return None
    return {
        "provider": provider,
        "modelId": model_id,
        "baseUrl": str(model.get("baseUrl") or "").strip(),
        "source": source,
    }


def _candidate_key(cand: dict) -> tuple[str, str]:
    return (cand["provider"], cand["modelId"])


def fallback_candidates(
    cfg: dict | None = None,
    policy: DshFallbackPolicy | None = None,
    model_id: str | None = None,
    provider: str | None = None,
) -> list[dict]:
    """候选序列 = 当前选中模型（第一优先）+ fallbackChain，按 (provider, modelId) 去重。"""
    from app.core import dsh_bridge

    cfg = _read_model_config() if cfg is None else cfg
    policy = policy or fallback_policy(cfg)
    limit = policy.max_candidates if policy.enabled else 1
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]

    candidates: list[dict] = []
    seen: set[tuple[str, str]] = set()
    picked = dsh_bridge._pick_model(cfg, model_id=model_id, provider=provider) if models else None
    first = _candidate(picked, "selected") if picked else None
    if first:
        candidates.append(first)
        seen.add(_candidate_key(first))
    for entry in cfg.get("fallbackChain") or []:
        cand = _candidate(entry, "fallback")
        if cand is None or _candidate_key(cand) in seen:
            continue
        candidates.append(cand)
        seen.add(_candidate_key(cand))
        if len(candidates) >= limit:
            break

    if policy.enabled and len(candidates) < limit:
        for m in models:
            if m.get("enabled") is False:
                continue
            caps = m.get("capabilities")
            if isinstance(caps, list) and caps and "chat" not in [str(c).lower() for c in caps]:
                continue
            cand = _candidate(m, "config_models")
            if cand is None or _candidate_key(cand) in seen:
                continue
            candidates.append(cand)
            seen.add(_candidate_key(cand))
            if len(candidates) >= limit:
                break

    return candidates[:limit]


def _cooldown_enabled() -> bool:
    return _env_flag(COOLDOWN_ENABLED_ENV, True)


def cooldown_class(kind: str, reason: str = "") -> str:
    """失败分类 -> 冷却分类；"" 表示不冷却。"""
    if kind in _COOLDOWN_CLASS_BY_KIND:
        return _COOLDOWN_CLASS_BY_KIND[kind]
    if kind == "config_error" and _AUTH_EVIDENCE_PATTERN.search(reason or ""):
        return "auth"
    return ""


def record_candidate_failure(
    cand: dict | None,
    *,
    kind: str,
    reason: str = "",
    now: float | None = None,
    floor_s: float = 0.0,
) -> float:
    """记一条候选失败，返回本次给的冷却时长（0.0 = 不冷却）。"""
    if not isinstance(cand, dict):
        return 0.0
    klass = cooldown_class(kind, reason)
    ttl = COOLDOWN_TTL_S.get(klass, 0.0) if klass else 0.0
    if ttl > 0 and floor_s > 0:
        ttl = max(ttl, float(floor_s))
    if ttl <= 0:
        return 0.0
    at = time.monotonic() if now is None else float(now)
    _COOLDOWN_UNTIL[_candidate_key(cand)] = (at + ttl, klass)
    logger.info(
        "[dsh] 候选 %s/%s 进入冷却 %.0fs（分类=%s：%s）",
        cand.get("provider"),
        cand.get("modelId"),
        ttl,
        klass,
        _one_line(reason, 120),
    )
    return ttl


def cooldown_remaining(cand: dict | None, *, now: float | None = None) -> float:
    """这条候选还要冷却多久（0.0 = 现在可用）。"""
    if not isinstance(cand, dict):
        return 0.0
    key = _candidate_key(cand)
    entry = _COOLDOWN_UNTIL.get(key)
    if not entry:
        return 0.0
    at = time.monotonic() if now is None else float(now)
    remaining = entry[0] - at
    if remaining <= 0:
        _COOLDOWN_UNTIL.pop(key, None)
        return 0.0
    return remaining


def order_candidates_for_attempt(
    candidates: list[dict] | None = None, *, now: float | None = None
) -> list[dict]:
    """把冷却中的候选沉到最后（稳定分区，一条都不删）。"""
    items = [c for c in (candidates or []) if isinstance(c, dict)]
    if len(items) < 2 or not _cooldown_enabled():
        return items
    warm: list[dict] = []
    cooling: list[tuple[float, dict]] = []
    for cand in items:
        remaining = cooldown_remaining(cand, now=now)
        if remaining > 0:
            cooling.append((remaining, cand))
        else:
            warm.append(cand)
    if not cooling:
        return items
    cooling.sort(key=lambda pair: -pair[0])
    logger.info(
        "[dsh] 冷却生效：%d 条沉底（%s），仍保留全部 %d 条候选",
        len(cooling),
        "，".join(f"{c['provider']}/{c['modelId']} 剩 {r:.0f}s" for r, c in cooling),
        len(items),
    )
    return warm + [cand for _, cand in cooling]


def reset_cooldowns() -> None:
    """清空冷却状态。"""
    _COOLDOWN_UNTIL.clear()


def cooldown_snapshot(*, now: float | None = None) -> dict[str, float]:
    """当前仍在冷却的候选与剩余秒数。"""
    return {
        f"{provider}/{model_id}": cooldown_remaining(
            {"provider": provider, "modelId": model_id}, now=now
        )
        for (provider, model_id) in list(_COOLDOWN_UNTIL)
    }


def _one_line(text: str, limit: int = _ATTEMPT_REASON_LIMIT) -> str:
    """压成单行并截断。"""
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _salient_line(text: str, limit: int = 200) -> str:
    """从整段 stderr 里挑出最像病灶的那一行。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        if _SALIENT_LINE_PATTERN.search(line):
            return _one_line(line, limit)
    return ""


def _attempt_reason(result: DshResult) -> str:
    """这一条为什么失败：可读原因 + stderr 里那一行病灶。"""
    parts: list[str] = []
    if result.reason.strip():
        parts.append(_one_line(result.reason, 120))
    evidence = _salient_line(_redact(result.stderr_tail or ""))
    if evidence:
        parts.append("stderr：" + evidence)
    if not parts:
        tail = _one_line(_redact((result.stderr_tail or "").strip()), 160)
        if tail:
            parts.append("stderr：" + tail)
    if not parts and result.text.strip():
        parts.append("stdout：" + _one_line(result.text.strip(), 160))
    return "；".join(parts) or "无更多信息"


def _attempts_summary(attempts: tuple) -> str:
    """「试过哪几条、各自为什么失败」—— 给 engine.reason 用。"""
    if not attempts:
        return "没有可用的候选模型"
    return " | ".join(
        f"#{a.index} {a.provider}/{a.model_id} status={a.status} kind={a.kind}{'' if a.retryable else '（不重试）'}：{a.reason}"
        for a in attempts
    )


def _restore_selected_routes(profile_name: str) -> tuple[bool, str]:
    """把受管路由段还原成「模型管理里选中的那条」。"""
    from app.core import dsh_bridge

    ok, why = dsh_bridge._sync_profile_routes(profile_name)
    if not ok:
        logger.error("[dsh] 回退链收尾：还原选中模型的路由失败：%s", why)
    return ok, why

"""T-358 按模型分流（方案 C）：最小成本探针 —— 这个模型的低 / 中 / 高到底有没有可分辨差别。

背景（docs/T-355-思考强度界限.md，实测不再重复）：档位字段链路是通的，但不少模型是
**二值可靠**：thinking 开 / 关是硬差别，低/中/高之间只在噪声里浮沉。所以界面不该一律
摆四档（那是假档位），也不该一律砍成两档（会误伤真支持多档的模型）。做法：每个模型
先花一次很小的成本测一次，按结论决定界面显示几档。

三种结论（verdict）：
    binary  —— 只支持「想 / 不想」两档（界面：关闭 / 想 / 自动）
    multi   —— 低 / 中 / 高确实有可分辨差别（界面：关闭 / 低 / 中 / 高 / 自动）
    unknown —— 没探过 / 缺字段 / 探针本身失败（界面按模型声明渲染，并提示可以检测一次）

判定规则（实现在 judge_samples，逐条对应）：
    R1 缺字段：三档里任意一档拿不到数字型 reasoning_tokens → unknown（不猜）
    R2 multi：median(high) > 0 且 median(high) >= median(low) × 1.3 且 min(high) >= max(low)
              —— 中位数要显著更高，且两档区间不重叠（重叠就是噪声，T-355 见过）
    R3 binary：其余情况（三档同量级、0 vs 0、高档反而不更高）

成本上限：整次探针（三档各一次）共享一个 PROBE_TIMEOUT_S = 90s 的预算，超了就按
binary（保守：宁可按两档显示，也不宣称没测到的差别）并记 probe_timeout。

缓存：结果按 `provider/model` 落文件（backend/data/effort_probe_cache.json），
带 probed_at / verdict / 原始数字。缓存命中直接读，绝不每次发消息都探。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import threading
import time
from typing import Awaitable, Callable, Dict, List, Optional

LOGGER = logging.getLogger(__name__)

PROBE_VERDICT_BINARY = "binary"
PROBE_VERDICT_MULTI = "multi"
PROBE_VERDICT_UNKNOWN = "unknown"
PROBE_VERDICTS = (PROBE_VERDICT_BINARY, PROBE_VERDICT_MULTI, PROBE_VERDICT_UNKNOWN)

#: 探针只跑这三档（「中」由规则 R2 的区间比较覆盖，不必单独花一次成本）
PROBE_LEVELS = ("off", "low", "high")
_LEVEL_THINKING = {"off": False, "low": True, "high": True}
_LEVEL_EFFORT = {"off": "", "low": "low", "high": "high"}

#: 固定小题：与 T-355 实测同一道，结论可比（docs/T-355-思考强度界限.md §3）
PROBE_QUESTION = "请用三句话解释：为什么 0.999...（无限循环的 9）等于 1？"
PROBE_TEMPERATURE = 0.2
PROBE_MAX_TOKENS = 3000

#: 单模型探针总耗时上限（超时 → binary + probe_timeout）
PROBE_TIMEOUT_S = 90.0
#: 高档中位数至少是低档的这个倍数，才算「有可分辨差别」
PROBE_MULTI_RATIO = 1.3

#: 计数口径：缺字段判定要用数字，bool 不算数字（True 会被当 1）
_REASONING_TOKENS_FIELD = "reasoning_tokens"

CACHE_PATH = pathlib.Path(__file__).resolve().parents[2] / "data" / "effort_probe_cache.json"
_CACHE_LOCK = threading.Lock()


# ── 判定（纯函数，测试只喂数字）────────────────────────────────────────────


def _numbers(rows, field: str) -> Optional[List[float]]:
    """取一档里某个字段的数字序列；任意一行缺字段 / 非数字 → None（R1 不猜）。"""
    values: List[float] = []
    for row in rows or []:
        if not isinstance(row, dict):
            return None
        if field not in row:
            return None
        value = row.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        values.append(float(value))
    return values or None


def _median(values: List[float]) -> float:
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _summary(rows, field: str) -> dict:
    values = _numbers(rows, field)
    if values is None:
        return {"median": None, "min": None, "max": None}
    return {"median": _median(values), "min": min(values), "max": max(values)}


def judge_samples(samples: dict) -> dict:
    """三档样本 → verdict。规则就是模块 docstring 的 R1/R2/R3。

    samples 形如 {"off": [row, ...], "low": [...], "high": [...]}，
    每行至少要有数字型 reasoning_tokens（探针自己写的就是这个字段）。
    返回 {"verdict", "reason", "rule", "metrics"}；metrics 只用于留痕与文档。
    """
    if not isinstance(samples, dict):
        return {"verdict": PROBE_VERDICT_UNKNOWN, "reason": "missing_samples", "rule": "R1", "metrics": {}}

    for level in PROBE_LEVELS:
        rows = samples.get(level)
        if not isinstance(rows, (list, tuple)) or not rows:
            return {
                "verdict": PROBE_VERDICT_UNKNOWN,
                "reason": "missing_samples:" + level,
                "rule": "R1",
                "metrics": {},
            }

    low = _numbers(samples.get("low"), _REASONING_TOKENS_FIELD)
    high = _numbers(samples.get("high"), _REASONING_TOKENS_FIELD)
    if low is None or high is None:
        return {
            "verdict": PROBE_VERDICT_UNKNOWN,
            "reason": "missing_field:" + _REASONING_TOKENS_FIELD,
            "rule": "R1",
            "metrics": {},
        }

    median_low = _median(low)
    median_high = _median(high)
    metrics = {
        level: {
            _REASONING_TOKENS_FIELD: _summary(samples.get(level), _REASONING_TOKENS_FIELD),
            "elapsed_s": _summary(samples.get(level), "elapsed_s"),
            "output_chars": _summary(samples.get(level), "output_chars"),
        }
        for level in PROBE_LEVELS
    }

    separated = min(high) >= max(low)
    ratio = PROBE_MULTI_RATIO
    if median_high > 0 and median_high >= median_low * ratio and separated:
        return {
            "verdict": PROBE_VERDICT_MULTI,
            "reason": "high_median_is_%.1fx_low_and_ranges_do_not_overlap" % (median_high / median_low if median_low else 0.0),
            "rule": "R2",
            "metrics": metrics,
        }

    if not separated:
        reason = "ranges_overlap"
    elif median_high <= median_low:
        reason = "high_not_above_low"
    else:
        reason = "ratio_below_%.1f" % ratio
    return {"verdict": PROBE_VERDICT_BINARY, "reason": reason, "rule": "R3", "metrics": metrics}


# ── 缓存（按 provider/model 落文件）────────────────────────────────────────


def cache_key(model: str, provider: str = "") -> str:
    return "%s/%s" % (str(provider or "").strip().lower(), str(model or "").strip())


def load_cache(path: Optional[pathlib.Path] = None) -> dict:
    target = pathlib.Path(path) if path is not None else CACHE_PATH
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:  # 文件坏了当作没有缓存，绝不因此让聊天报错
        LOGGER.warning("[EffortProbe] 缓存文件不可读，按空缓存处理: %s", exc)
        return {}
    return raw if isinstance(raw, dict) else {}


def save_cache(cache: dict, path: Optional[pathlib.Path] = None) -> None:
    target = pathlib.Path(path) if path is not None else CACHE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(cache, ensure_ascii=False, indent=1)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)


def get_cached(model: str, provider: str = "", path: Optional[pathlib.Path] = None) -> Optional[dict]:
    record = load_cache(path).get(cache_key(model, provider))
    return record if isinstance(record, dict) and record.get("verdict") in PROBE_VERDICTS else None


def put_cached(record: dict, path: Optional[pathlib.Path] = None) -> None:
    if not isinstance(record, dict):
        return
    key = record.get("key") or cache_key(record.get("model", ""), record.get("provider", ""))
    with _CACHE_LOCK:
        cache = load_cache(path)
        cache[str(key)] = record
        save_cache(cache, path)


def unknown_record(model: str, provider: str = "", reason: str = "not_probed") -> dict:
    """没有缓存时给前端的形状与缓存记录一致，前端只需看 verdict。"""
    return {
        "key": cache_key(model, provider),
        "model": str(model or ""),
        "provider": str(provider or ""),
        "verdict": PROBE_VERDICT_UNKNOWN,
        "reason": reason,
        "rule": "",
        "probed_at": None,
        "probe_timeout": False,
        "cached": False,
        "samples": {},
        "metrics": {},
    }


# ── 真跑（三档各一次，共享一个总预算）──────────────────────────────────────


class _ProbeTimeout(Exception):
    """内部信号：总预算用完（对外记 probe_timeout，不抛给调用方）。"""


async def _default_run_one(model: str, provider: str, level: str, timeout_s: float) -> dict:
    """跑一档：走 llm_helper.call_llm（规则 C，不直连），拿上游 usage 里的思考量。"""
    from app.core import llm_helper

    messages = [{"role": "user", "content": PROBE_QUESTION}]
    usage: dict = {}
    started = time.perf_counter()
    content = await llm_helper.call_llm(
        messages,
        model=model,
        provider=provider,
        temperature=PROBE_TEMPERATURE,
        max_tokens=PROBE_MAX_TOKENS,
        enable_thinking=_LEVEL_THINKING[level],
        reasoning_effort=_LEVEL_EFFORT[level],
        skip_auto_injection=True,
        no_fallback=True,
        timeout_seconds=max(1.0, float(timeout_s)),
        usage_out=usage,
    )
    elapsed = time.perf_counter() - started
    details = (usage or {}).get("completion_tokens_details") or {}
    reasoning_tokens = details.get("reasoning_tokens")
    completion_tokens = (usage or {}).get("completion_tokens")
    # 删失标记：thinking 档常常把 max_tokens 吃满（T-358 真跑 high=3000 触顶），
    # 那时 reasoning_tokens 是**下界**而不是真值。判 multi 只用到"≥ 低档 × 1.3"，
    # 下界已足够；但这个标记必须如实留在记录里，免得事后把触顶数字当成真值读。
    truncated = (
        isinstance(completion_tokens, (int, float))
        and not isinstance(completion_tokens, bool)
        and float(completion_tokens) >= float(PROBE_MAX_TOKENS)
    )
    return {
        "level": level,
        "reasoning_tokens": reasoning_tokens,
        "completion_tokens": completion_tokens,
        "output_chars": len(content or ""),
        "elapsed_s": round(elapsed, 3),
        "truncated": bool(truncated),
    }


RunOne = Callable[[str, str, str, float], Awaitable[dict]]


async def _collect_samples(model: str, provider: str, run_one: RunOne, timeout_s: float) -> Dict[str, list]:
    """三档各一次；整个循环共享 timeout_s 预算，剩余时间不够就抛 _ProbeTimeout。"""
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    samples: Dict[str, list] = {}
    for level in PROBE_LEVELS:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _ProbeTimeout()
        try:
            row = await asyncio.wait_for(run_one(model, provider, level, remaining), timeout=remaining)
        except asyncio.TimeoutError as exc:  # 3.11+ 即 builtins.TimeoutError
            raise _ProbeTimeout() from exc
        samples[level] = [row]
    return samples


def _record(model: str, provider: str, verdict: str, reason: str, rule: str, samples, metrics,
            probed_at: float, elapsed_s: float, probe_timeout: bool, cached: bool = False) -> dict:
    return {
        "key": cache_key(model, provider),
        "model": str(model or ""),
        "provider": str(provider or ""),
        "verdict": verdict,
        "reason": reason,
        "rule": rule,
        "probed_at": probed_at,
        "elapsed_s": round(float(elapsed_s), 2),
        "probe_timeout": bool(probe_timeout),
        "samples": samples or {},
        "metrics": metrics or {},
        "cached": bool(cached),
    }


async def probe_model(
    model: str,
    provider: str = "",
    *,
    run_one: Optional[RunOne] = None,
    timeout_s: float = PROBE_TIMEOUT_S,
    cache_path: Optional[pathlib.Path] = None,
    force: bool = False,
    now: Optional[float] = None,
) -> dict:
    """探一次（或读缓存）。

    run_one / timeout_s / cache_path / now 都是注入点：测试用桩跑，绝不等真的 90 秒。
    结论写入缓存；超时按 binary 并记 probe_timeout（宁可按两档显示，也不宣称没测到的差别）。
    """
    started = time.monotonic()
    if not force:
        cached = get_cached(model, provider, cache_path)
        if cached is not None:
            cached = dict(cached)
            cached["cached"] = True
            return cached

    runner: RunOne = run_one or _default_run_one
    probed_at = float(now) if now is not None else time.time()
    try:
        samples = await _collect_samples(model, provider, runner, timeout_s)
    except _ProbeTimeout:
        record = _record(
            model, provider, PROBE_VERDICT_BINARY, "probe_timeout", "R4",
            {}, {}, probed_at, time.monotonic() - started, True,
        )
        LOGGER.warning("[EffortProbe] 探针超时（%.0fs），按二值处理: %s", timeout_s, record["key"])
        put_cached(record, cache_path)
        return record
    except Exception as exc:  # 上游报错 / 没凭据：不猜结论，留 unknown 待重测
        LOGGER.warning("[EffortProbe] 探针失败，按未检测处理: %s (%s)", cache_key(model, provider), exc)
        record = _record(
            model, provider, PROBE_VERDICT_UNKNOWN, "probe_error", "",
            {}, {}, probed_at, time.monotonic() - started, False,
        )
        put_cached(record, cache_path)
        return record

    verdict = judge_samples(samples)
    record = _record(
        model, provider, verdict["verdict"], verdict["reason"], verdict["rule"],
        samples, verdict["metrics"], probed_at, time.monotonic() - started, False,
    )
    put_cached(record, cache_path)
    return record

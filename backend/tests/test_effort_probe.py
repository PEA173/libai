"""T-358 方案 C：思考强度探针（按模型分流）的单测。

覆盖任务书 a / b / c 三条：
a. judge_samples 三态判定（multi / binary / unknown，参数化）；
b. 超时 → binary + probe_timeout（用桩跑，绝不等真的 90 秒）；
c. 缓存命中不重复探（断言 run_one 调用次数），外加落盘与按 provider/model 建键。

纪律：全程不联网、不读真实 model_config、不写真实缓存文件（cache_path 一律 tmp_path）。
"""

import asyncio
import json
import pathlib
import time

import pytest

from app.core import effort_probe as probe


def _rows(values, field="reasoning_tokens"):
    return [{field: v, "elapsed_s": 1.0, "output_chars": 120} for v in values]


def _samples(off, low, high, field="reasoning_tokens"):
    return {
        "off": _rows(off, field),
        "low": _rows(low, field),
        "high": _rows(high, field),
    }


# ── a) 判定函数 ────────────────────────────────────────────────────────────


def test_judge_multi_when_high_is_clearly_higher():
    """高档中位数 ≥ 低档 ×1.3 且区间不重叠 ⇒ multi（低中高确实有差别）。"""
    result = probe.judge_samples(_samples([0], [1000], [1500]))
    assert result["verdict"] == probe.PROBE_VERDICT_MULTI
    assert result["rule"] == "R2"
    assert result["metrics"]["high"]["reasoning_tokens"]["median"] == 1500
    assert result["metrics"]["low"]["reasoning_tokens"]["median"] == 1000


@pytest.mark.parametrize(
    "name,off,low,high",
    [
        ("三档同量级（区间重叠）", [0], [1200, 900], [1100, 1400]),
        ("只有开关、没有档位差别（0 vs 0）", [0], [0], [0]),
        ("高档反而不更高", [0], [2000], [1000]),
        ("高档略高但比例不足 1.3", [0], [1000], [1299]),
    ],
)
def test_judge_binary_cases(name, off, low, high):
    """T-355 实测那种"噪声里浮沉"的情形一律判二值：只支持想 / 不想。"""
    result = probe.judge_samples(_samples(off, low, high))
    assert result["verdict"] == probe.PROBE_VERDICT_BINARY, name
    assert result["rule"] == "R3"


def test_judge_multi_ratio_boundary_inclusive():
    """1.3 是含边界的：1299 不算，1300 算（规则写死在这里，避免以后悄悄改口径）。"""
    assert probe.judge_samples(_samples([0], [1000], [1299]))["verdict"] == probe.PROBE_VERDICT_BINARY
    assert probe.judge_samples(_samples([0], [1000], [1300]))["verdict"] == probe.PROBE_VERDICT_MULTI


@pytest.mark.parametrize(
    "name,samples",
    [
        ("高档缺字段", {"off": _rows([0]), "low": _rows([1000]), "high": [{"elapsed_s": 1}]}),
        ("低档缺字段", {"off": _rows([0]), "low": [{"output_chars": 1}], "high": _rows([1500])}),
        ("字段为 None", {"off": _rows([0]), "low": _rows([None]), "high": _rows([1500])}),
        ("字段是字符串", {"off": _rows([0]), "low": _rows(["1000"]), "high": _rows([1500])}),
        ("高档没有样本", {"off": _rows([0]), "low": _rows([1000]), "high": []}),
        ("整个 samples 不是 dict", None),
    ],
)
def test_judge_unknown_when_metric_missing(name, samples):
    """缺字段 / 缺样本 ⇒ unknown：不猜、不把缺失当成 0（否则会误判 multi）。"""
    result = probe.judge_samples(samples) if samples is not None else probe.judge_samples("bad")
    assert result["verdict"] == probe.PROBE_VERDICT_UNKNOWN, name
    assert result["rule"] == "R1"


# ── b) 超时 ────────────────────────────────────────────────────────────────


async def test_timeout_falls_back_to_binary_and_is_recorded(tmp_path):
    """超时 ⇒ binary + probe_timeout（桩跑 0.05s 预算，绝不等真的 90 秒）。"""
    calls = []

    async def slow_runner(model, provider, level, timeout_s):
        calls.append(level)
        await asyncio.sleep(0.5)  # 远超预算
        return {"level": level, "reasoning_tokens": 999}

    cache = tmp_path / "probe.json"
    started = time.monotonic()
    record = await probe.probe_model(
        "m-slow", "custom", run_one=slow_runner, timeout_s=0.05, cache_path=cache
    )
    elapsed = time.monotonic() - started

    assert record["verdict"] == probe.PROBE_VERDICT_BINARY
    assert record["probe_timeout"] is True
    assert record["reason"] == "probe_timeout"
    assert elapsed < 5, "超时判定必须是真超时，不许把整轮探针跑完"
    assert len(calls) == 1, "第一档就超预算：后两档不应再花钱"
    # 结论也落了缓存，下次读缓存不再探
    saved = json.loads(cache.read_text(encoding="utf-8"))
    assert saved["custom/m-slow"]["verdict"] == "binary"
    assert saved["custom/m-slow"]["probe_timeout"] is True


# ── c) 缓存 ────────────────────────────────────────────────────────────────


def _counting_runner(result_by_level):
    calls = []

    async def runner(model, provider, level, timeout_s):
        calls.append(level)
        return {"level": level, "elapsed_s": 1.0, "output_chars": 100,
                "reasoning_tokens": result_by_level[level]}

    return runner, calls


async def test_cache_hit_does_not_probe_twice(tmp_path):
    """同一个 provider/model 第二次只读缓存：run_one 调用次数停在 3。"""
    cache = tmp_path / "probe.json"
    runner, calls = _counting_runner({"off": 0, "low": 1000, "high": 1600})

    first = await probe.probe_model("m1", "nvidia", run_one=runner, timeout_s=90, cache_path=cache)
    assert first["verdict"] == probe.PROBE_VERDICT_MULTI
    assert calls == ["off", "low", "high"]
    assert first["cached"] is False

    async def exploding(model, provider, level, timeout_s):
        raise AssertionError("缓存命中却又探了一次")

    second = await probe.probe_model("m1", "nvidia", run_one=exploding, timeout_s=90, cache_path=cache)
    assert second["verdict"] == probe.PROBE_VERDICT_MULTI
    assert second["cached"] is True
    assert len(calls) == 3


async def test_force_reruns_probe(tmp_path):
    """用户手动点「重新检测」：force=True 必须真跑，不吃缓存。"""
    cache = tmp_path / "probe.json"
    runner, calls = _counting_runner({"off": 0, "low": 1000, "high": 1600})
    await probe.probe_model("m1", "nvidia", run_one=runner, timeout_s=90, cache_path=cache)
    await probe.probe_model("m1", "nvidia", run_one=runner, timeout_s=90, cache_path=cache, force=True)
    assert calls == ["off", "low", "high", "off", "low", "high"]


async def test_cache_is_keyed_by_provider_and_model(tmp_path):
    """provider 或 model 不同就是另一条记录（同名模型在两家路由上结论可能不同）。"""
    cache = tmp_path / "probe.json"
    runner, calls = _counting_runner({"off": 0, "low": 1000, "high": 1600})
    await probe.probe_model("m1", "nvidia", run_one=runner, timeout_s=90, cache_path=cache)
    record = await probe.probe_model("m1", "agnes", run_one=runner, timeout_s=90, cache_path=cache)
    assert record["cached"] is False
    assert len(calls) == 6
    saved = json.loads(cache.read_text(encoding="utf-8"))
    assert set(saved) == {"nvidia/m1", "agnes/m1"}


async def test_record_shape_and_roundtrip(tmp_path):
    """记录必须带 probed_at / verdict / 原始数字（文档与事后核对都靠它）。"""
    cache = tmp_path / "probe.json"
    runner, _ = _counting_runner({"off": 0, "low": 1000, "high": 1600})
    record = await probe.probe_model("m1", "nvidia", run_one=runner, timeout_s=90, cache_path=cache, now=1700000000.0)

    assert record["key"] == "nvidia/m1"
    assert record["verdict"] == "multi"
    assert record["probed_at"] == 1700000000.0
    assert record["samples"]["high"][0]["reasoning_tokens"] == 1600
    assert record["metrics"]["off"]["reasoning_tokens"]["median"] == 0

    loaded = probe.get_cached("m1", "nvidia", cache)
    assert loaded["verdict"] == "multi"
    assert loaded["probed_at"] == 1700000000.0


async def test_probe_error_is_unknown_not_a_guess(tmp_path):
    """上游报错 ⇒ unknown（不猜 multi/binary），并落缓存避免每条消息都重试。"""
    cache = tmp_path / "probe.json"

    async def broken(model, provider, level, timeout_s):
        raise RuntimeError("upstream 500")

    record = await probe.probe_model("m1", "custom", run_one=broken, timeout_s=90, cache_path=cache)
    assert record["verdict"] == probe.PROBE_VERDICT_UNKNOWN
    assert record["reason"] == "probe_error"
    assert probe.get_cached("m1", "custom", cache)["reason"] == "probe_error"


def test_unknown_record_shape_matches_cached_record(tmp_path):
    """没缓存时前端拿到的形状与缓存记录一致（前端只看 verdict / probed_at）。"""
    record = probe.unknown_record("m9", "custom")
    assert record["verdict"] == "unknown"
    assert record["probed_at"] is None
    assert record["key"] == "custom/m9"
    assert probe.get_cached("m9", "custom", tmp_path / "empty.json") is None

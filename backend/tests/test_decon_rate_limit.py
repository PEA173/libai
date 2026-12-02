"""拆书上游限流处置回归。

背景（09-23 实测）：agnes-2.0-flash 免费档约 60 秒只放行 1 次请求，与体积无关
（525 token 与 22,144 token 都作为「窗口内第一个请求」通过，紧随其后的请求 0.2 秒
内 429）。原先撞 429 会走 call_llm 的跨供应商回退级联，单段白烧 492 秒，最后还可能
由另一个模型产出结果；而流式正文尾 100 字被原样转发给前端，用户在详情抽屉里读到
一整屏章纲 JSON。
"""
import asyncio
import json
import time

import pytest

from app.services import deconstruct_engine as de


@pytest.fixture(autouse=True)
def _clean_rate_state():
    de._rate_state["penalized_until"] = 0.0
    de._rate_state["next_slot"] = 0.0
    yield
    de._rate_state["penalized_until"] = 0.0
    de._rate_state["next_slot"] = 0.0


def test_detects_rate_limit_wordings():
    assert de.is_rate_limit_error(Exception("Client error '429 Too Many Requests' for url ..."))
    assert de.is_rate_limit_error(Exception('{"message":"您已达到免费用户的 API 速率限制"}'))
    assert de.is_rate_limit_error(Exception("上游返回：请求过于频繁"))
    assert not de.is_rate_limit_error(Exception("JSON 解析失败 len=801"))
    # 别把「第 429 章」这类正文里的数字误判成限流
    assert not de.is_rate_limit_error(Exception('{"chapter_no": 4290}'))


async def test_slot_is_free_before_any_penalty(monkeypatch):
    monkeypatch.setattr(de, "DECON_RATE_COOLDOWN_S", 5.0)
    t0 = time.monotonic()
    await de._wait_rate_slot()
    assert time.monotonic() - t0 < 0.2, "未限流时不该排队"


async def test_first_call_after_penalty_also_waits(monkeypatch):
    """撞 429 = 这个窗口已被占用：紧跟着的第一次调用也必须等，否则只是白再吃一次 429。

    实弹探针（09-23 对 agnes 免费档）实证过这个坑：② 429 之后 ③ 0.1 秒直接失败。
    """
    monkeypatch.setattr(de, "DECON_RATE_COOLDOWN_S", 0.4)
    monkeypatch.setattr(de, "DECON_RATE_PENALTY_S", 30.0)
    de._note_rate_limited()

    t0 = time.monotonic()
    await de._wait_rate_slot()
    assert time.monotonic() - t0 >= 0.35, "限流后第一次调用没有等窗口"


async def test_penalized_calls_serialize(monkeypatch):
    monkeypatch.setattr(de, "DECON_RATE_COOLDOWN_S", 0.3)
    monkeypatch.setattr(de, "DECON_RATE_PENALTY_S", 30.0)
    de._note_rate_limited()

    t0 = time.monotonic()
    await asyncio.gather(*[de._wait_rate_slot() for _ in range(4)])
    elapsed = time.monotonic() - t0
    # 4 个并发调用被排成 0.3 / 0.6 / 0.9 / 1.2 秒
    assert elapsed >= 1.15, f"并发没有串行化，实测 {elapsed:.2f}s"
    assert elapsed < 2.2, f"排队超出必要长度，实测 {elapsed:.2f}s"


async def test_penalty_expires_and_unthrottles(monkeypatch):
    monkeypatch.setattr(de, "DECON_RATE_COOLDOWN_S", 0.3)
    monkeypatch.setattr(de, "DECON_RATE_PENALTY_S", 30.0)
    de._note_rate_limited()
    de._rate_state["penalized_until"] = time.monotonic() - 1  # 模拟惩罚期已过
    t0 = time.monotonic()
    await de._wait_rate_slot()
    assert time.monotonic() - t0 < 0.2, "惩罚期过后不该继续排队"


async def test_sync_call_opts_out_of_fallback_cascade(monkeypatch):
    captured = {}

    async def fake_call_llm(**kwargs):
        captured.update(kwargs)
        return "{}"

    monkeypatch.setattr(de, "call_llm", fake_call_llm)
    monkeypatch.setattr(
        de, "validate_and_resolve_model", lambda **_: ("agnes", "m1", "k1", "https://x/v1", "c")
    )

    await de.DeconstructEngine()._call_l2("sys", "user")
    assert captured.get("no_fallback") is True, "同步兜底仍会走跨供应商级联"


async def test_rate_limited_stream_does_not_burn_a_second_slot(monkeypatch):
    eng = de.DeconstructEngine()
    sync_calls = []

    async def stream_429(*a, **kw):
        raise Exception("Client error '429 Too Many Requests' for url 'https://api.agnes-ai.cn/v1'")

    async def sync_call(*a, **kw):
        sync_calls.append(1)
        return "{}"

    monkeypatch.setattr(eng, "_call_l2_stream", stream_429)
    monkeypatch.setattr(eng, "_call_l2", sync_call)

    with pytest.raises(Exception):
        await eng._call_json("sys", "user")
    assert not sync_calls, "限流后又发了一次同步调用，白占一个请求窗口"
    assert de._rate_state["penalized_until"] > time.monotonic(), "限流没有登记进节流状态"


async def test_other_stream_failure_still_falls_back(monkeypatch):
    eng = de.DeconstructEngine()
    calls = []

    async def stream_broken(*a, **kw):
        raise RuntimeError("流式调用未返回正文")

    async def sync_ok(*a, **kw):
        calls.append(1)
        return json.dumps({"chapters": []})

    monkeypatch.setattr(eng, "_call_l2_stream", stream_broken)
    monkeypatch.setattr(eng, "_call_l2", sync_ok)

    data = await eng._call_json("sys", "user")
    assert calls == [1], "非限流的流式异常应继续回退同步"
    assert data == {"chapters": []}


async def test_content_stream_reports_progress_not_raw_json(monkeypatch):
    """详情抽屉里不该出现裸 JSON：正文流按「已产出 N 章」汇报。"""
    raw = json.dumps(
        {
            "chapters": [
                {"chapter_no": 1, "title": "嘉豪成神系统", "summary": "陆明在军训场上觉醒系统"},
                {"chapter_no": 2, "title": "雨中舞剑", "summary": "陆明在操场上舞剑开天门"},
            ]
        },
        ensure_ascii=False,
    )
    seen = []
    text = await _drain_stream(monkeypatch, [raw], seen)

    assert text == raw, "整块正文没被原样重组"
    assert seen == ["章纲输出中 · 已产出 2 章"], f"进度文案不对: {seen}"


async def test_fragmented_stream_never_leaks_json_chunks(monkeypatch):
    """分片边界会切断 JSON —— 原实现把尾部 100 字直接吐给用户，前端就是一屏碎片。"""
    raw = json.dumps(
        {"chapters": [{"chapter_no": i, "title": f"第{i}章", "summary": "陆明舞剑" * 6} for i in range(1, 6)]},
        ensure_ascii=False,
    )
    pieces = [raw[i:i + 17] for i in range(0, len(raw), 17)]
    seen = []
    text = await _drain_stream(monkeypatch, pieces, seen)

    assert json.loads(text) == json.loads(raw), "分片重组丢了内容"
    assert seen, "没有任何进度回调"
    assert all('"chapter_no"' not in s for s in seen), f"进度里仍有裸 JSON: {seen}"
    assert all(s.startswith("章纲输出中") or s.startswith("模型输出中") for s in seen), seen


async def _drain_stream(monkeypatch, pieces, seen):
    """用给定分片喂满 _call_l2_stream，返回重组正文（进度收进 seen）。

    回调有 2 秒节流闸门，所以只在第一片触发一次——这已足够判定「转发的是原文还是进度」。
    """
    async def fake_stream(api_key, base_url, model_id, messages, temperature, max_tokens=16384):
        for p in pieces:
            yield "data: " + json.dumps({"type": "content", "content": p}, ensure_ascii=False)
        yield "data: " + json.dumps({"type": "done"})

    monkeypatch.setattr(de, "_stream_with_key_rotation", fake_stream)
    monkeypatch.setattr(
        de, "validate_and_resolve_model", lambda **_: ("agnes", "m1", "k1", "https://x/v1", "c")
    )
    return await de.DeconstructEngine()._call_l2_stream("sys", "user", on_thinking=seen.append)

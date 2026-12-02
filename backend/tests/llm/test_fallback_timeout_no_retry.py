"""回退级联：一个 provider 超时之后，不许再对它重试一次

为什么钉这条（2026-09-26 跑孵化矩阵实测）：
- 单格 AI 生成实测两个量级差 40 倍：agnes 正常时 5–31 秒；
- agnes 一 429 就往下走 nvidia，而 nvidia 那个端点是**整段超时**：
  日志里连着两次 `timed out after 120s` 才切到下一个模型，
  一次生成就白烧 4 分钟；最坏一次 429 → 120s → 120s → 503 接近 8 分钟。
- 超时和 429/5xx 不是一类失败：429 退避两秒再试同一家用得上（它活着，只是限流），
  超时说明这一路根本没在响应，再等一个完整 timeout 只会把等待翻倍。
"""
import asyncio

import pytest

from app.core import llm_helper


def _pool_manager_stub():
    """get_pool 是 async：桩必须也是协程，否则 await None 直接炸"""
    class M:
        @staticmethod
        async def get_pool(*a, **k):
            return None
    return lambda: M()


@pytest.mark.asyncio
async def test_timed_out_provider_is_not_retried(monkeypatch):
    calls = []

    async def fake_inner(provider, key, base_url, model, *args, **kwargs):
        calls.append(model)
        if model in ("ghost-model", "dead-endpoint"):
            raise asyncio.TimeoutError()
        return "OK"

    monkeypatch.setattr(llm_helper, "_call_llm_inner", fake_inner)
    monkeypatch.setattr(
        llm_helper,
        "_load_fallback_config",
        lambda: {
            "enabled": True,
            "timeoutSeconds": 0.05,
            "maxRetriesPerProvider": 3,
            "backoffBaseSeconds": 0,
            "backoffMaxSeconds": 0,
            "backoffJitter": 0,
            "recognizeAsRetryable": [429, 500, 502, 503, 504],
        },
    )
    monkeypatch.setattr(
        llm_helper,
        "_load_fallback_chain",
        lambda: [
            {"provider": "p1", "apiKey": "k", "baseUrl": "http://a", "modelId": "dead-endpoint"},
            {"provider": "p2", "apiKey": "k", "baseUrl": "http://b", "modelId": "live-endpoint"},
        ],
    )
    monkeypatch.setattr(llm_helper, "_get_provider_semaphore", lambda p: asyncio.Semaphore(1))
    # 密钥轮换与本判定无关：桩成"单密钥无池"，走原单 Key 重试逻辑
    monkeypatch.setattr("app.core.key_rotator.get_key_pool_manager", _pool_manager_stub())

    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}],
        model="ghost-model",
        provider="ghost",
        api_key="k",
        base_url="http://primary",
    )

    assert result == "OK"
    assert calls == ["ghost-model", "dead-endpoint", "live-endpoint"], (
        f"级联顺序不对：{calls}"
    )
    assert calls.count("dead-endpoint") == 1, (
        f"超时的 provider 被重试了 {calls.count('dead-endpoint')} 次，"
        f"每次都要等满 timeout：{calls}"
    )
    assert calls[-1] == "live-endpoint"


@pytest.mark.asyncio
async def test_rate_limited_provider_still_gets_its_backoff_retry(monkeypatch):
    """429 是可恢复失败，退避后重试同一家是设计意图——不能被超时规则一起砍掉"""
    calls = []

    class Err429(Exception):
        status_code = 429

    async def fake_inner(provider, key, base_url, model, *args, **kwargs):
        calls.append(model)
        if len(calls) < 2:
            raise Err429("429 Too Many Requests")
        return "OK"

    monkeypatch.setattr(llm_helper, "_call_llm_inner", fake_inner)
    monkeypatch.setattr(
        llm_helper,
        "_load_fallback_config",
        lambda: {
            "enabled": True,
            "timeoutSeconds": 5,
            "maxRetriesPerProvider": 2,
            "backoffBaseSeconds": 0,
            "backoffMaxSeconds": 0,
            "backoffJitter": 0,
            "recognizeAsRetryable": [429],
        },
    )
    monkeypatch.setattr(llm_helper, "_load_fallback_chain", lambda: [
        {"provider": "p1", "apiKey": "k", "baseUrl": "http://a", "modelId": "m1"},
    ])
    monkeypatch.setattr(llm_helper, "_get_provider_semaphore", lambda p: asyncio.Semaphore(1))
    monkeypatch.setattr("app.core.key_rotator.get_key_pool_manager", _pool_manager_stub())

    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}],
        model="ghost-model", provider="ghost", api_key="k", base_url="http://primary",
    )
    assert result == "OK"
    assert len(calls) == 2, f"429 应当退避重试同一 provider：{calls}"

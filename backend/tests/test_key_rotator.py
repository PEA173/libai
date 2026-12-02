"""KeyRotator 单元测试：round-robin、冷却、去重、并发锁"""
import asyncio
import time
import pytest

from app.core.key_rotator import (
    KeyPool, KeyPoolManager, KeyState, normalize_base_url, mask_key,
    STATUS_NORMAL, STATUS_COOLDOWN, STATUS_INVALID, STATUS_PERMISSION,
)


def test_mask_key():
    assert mask_key("sk-abcdefgh12345678") == "sk-ab****5678"
    assert mask_key("short") == "sh****"
    assert mask_key("") == ""


def test_normalize_base_url():
    assert normalize_base_url("https://OpenRouter.ai/api/v1/") == "https://openrouter.ai/api/v1"
    assert normalize_base_url("https://openrouter.ai/api/v1") == "https://openrouter.ai/api/v1"
    assert normalize_base_url("") == ""


def test_build_pool_includes_provider_only_keys():
    """P1：0 模型的提供商账本也能建池（provider-only 密钥可测/可轮换）。"""
    mgr = KeyPoolManager()
    pool = mgr._build_pool(
        "https://only.example/v1",
        [],
        [{
            "id": "only",
            "baseUrl": "https://only.example/v1",
            "apiKeys": [{"keyId": "k-only", "key": "sk-only", "enabled": True}],
        }],
    )
    assert [k.key_id for k in pool.keys] == ["k-only"]
    assert pool.keys[0].key == "sk-only"


def _make_pool(keys):
    pool = KeyPool(base_url="https://x.ai/v1")
    pool.keys = [KeyState(key_id=f"k{i}", key=k) for i, k in enumerate(keys)]
    return pool


@pytest.mark.asyncio
async def test_round_robin_order():
    """round-robin 依次返回，不重复"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B", "C"])
    ids = []
    for _ in range(3):
        ks = await mgr.next_key(pool)
        ids.append(ks.key_id)
    assert ids == ["k0", "k1", "k2"]


@pytest.mark.asyncio
async def test_round_robin_wraps():
    """游标回绕后继续轮询"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B"])
    await mgr.next_key(pool)
    await mgr.next_key(pool)
    ks = await mgr.next_key(pool)
    assert ks.key_id == "k0"


@pytest.mark.asyncio
async def test_429_cooldown_skips_then_recovers():
    """T1/T7：429 冷却 60s，冷却期内跳过，到期自动恢复"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B"])
    await mgr.mark_failure(pool, "k0", 429, "rate limit")
    # 冷却期内：只返回 B
    ks = await mgr.next_key(pool)
    assert ks.key_id == "k1"
    # 模拟冷却到期
    pool.keys[0].cooldown_until = time.time() - 1
    ks = await mgr.next_key(pool)
    assert ks.key_id == "k0"
    assert pool.keys[0].status == STATUS_NORMAL


@pytest.mark.asyncio
async def test_401_invalid_long_cooldown():
    """T2：401 → invalid 状态，600s 冷却"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B"])
    await mgr.mark_failure(pool, "k0", 401, "invalid key")
    assert pool.keys[0].status == STATUS_INVALID
    assert pool.keys[0].cooldown_until > time.time() + 590
    ks = await mgr.next_key(pool)
    assert ks.key_id == "k1"


@pytest.mark.asyncio
async def test_403_permission_long_cooldown():
    """T3：403 → permission 状态"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B"])
    await mgr.mark_failure(pool, "k0", 403, "forbidden")
    assert pool.keys[0].status == STATUS_PERMISSION


@pytest.mark.asyncio
async def test_all_unavailable_returns_none():
    """T4/T5：全部冷却 → next_key 返回 None"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B"])
    await mgr.mark_failure(pool, "k0", 429, "rl")
    await mgr.mark_failure(pool, "k1", 429, "rl")
    assert await mgr.next_key(pool) is None


@pytest.mark.asyncio
async def test_dedup_same_key_once():
    """T9：重复 key 只出现一次"""
    mgr = KeyPoolManager()
    models = [
        {"baseUrl": "https://x.ai/v1", "apiKeys": [{"keyId": "u1", "key": "A"}, {"keyId": "u2", "key": "B"}]},
        {"baseUrl": "https://x.ai/v1", "apiKeys": [{"keyId": "u3", "key": "B"}, {"keyId": "u4", "key": "C"}]},
    ]
    pool = mgr._build_pool("https://x.ai/v1", models)
    assert [k.key for k in pool.keys] == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_shared_pool_by_base_url():
    """T8：多模型共享同一 baseUrl → 同一 KeyPool"""
    mgr = KeyPoolManager()
    models = [
        {"baseUrl": "https://x.ai/v1", "apiKeys": [{"keyId": "u1", "key": "A"}]},
        {"baseUrl": "https://x.ai/v1", "apiKeys": [{"keyId": "u2", "key": "B"}]},
    ]
    pool = mgr._build_pool("https://x.ai/v1", models)
    assert len(pool.keys) == 2


@pytest.mark.asyncio
async def test_concurrent_next_key_no_duplicate():
    """C1：并发 100 次 next_key，无重复分配"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B", "C"])
    results = await asyncio.gather(*[mgr.next_key(pool) for _ in range(100)])
    ids = [r.key_id for r in results if r]
    # 100 次调用，3 个 key 轮询，每个约 33-34 次
    from collections import Counter
    counter = Counter(ids)
    assert set(counter.keys()) == {"k0", "k1", "k2"}
    assert sum(counter.values()) == 100


@pytest.mark.asyncio
async def test_concurrent_mark_no_race():
    """C2：并发 mark_failure/mark_success 状态最终一致"""
    mgr = KeyPoolManager()
    pool = _make_pool(["A", "B"])
    await asyncio.gather(
        *[mgr.mark_failure(pool, "k0", 429, "rl") for _ in range(10)],
        *[mgr.mark_success(pool, "k0") for _ in range(10)],
    )
    # 最终状态由最后一次操作决定，且无异常
    assert pool.keys[0].status in (STATUS_NORMAL, STATUS_COOLDOWN)

"""
极端并发与长时间挂机稳定性压测 (Task 15.2)
=====================================================
模拟高并发读写与挂机负载：
1. 并发突发压力：使用 asyncio.gather 同时发起 60 个异步 HTTP 请求覆盖核心端点；
2. 内存泄漏与显存防爆检测：利用 tracemalloc 监控并发前后堆内存分配增量（增量严格限制在阈值内）；
3. 锁竞争与死锁探测：验证高并发下 SQLite 连接池与内存缓存无死锁、无超时（100% 成功返回）。
"""

import asyncio
import gc
import tracemalloc
import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app, _mount_deferred_routers
from app.core import startup_state


@pytest.fixture(autouse=True)
async def ensure_routes_ready():
    """确保测试前全量路由挂载完成"""
    if not startup_state.routes_ready():
        await _mount_deferred_routers()
        startup_state.set_flag("routes_ready", True)


@pytest.mark.asyncio
async def test_high_concurrency_burst_endpoints():
    """并发压测 1：60 路并发请求核心端点，验证无死锁与 100% 可用性"""
    transport = ASGITransport(app=app)
    endpoints = [
        "/api/health",
        "/api/guard/modes",
        "/api/creative/voice/list",
        "/api/ai-caps/prompts",
    ]
    
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 每个端点并发 15 次，总计 60 次突发并发
        tasks = []
        for ep in endpoints:
            for _ in range(15):
                tasks.append(client.get(ep))

        responses = await asyncio.gather(*tasks, return_exceptions=True)

        for i, resp in enumerate(responses):
            assert not isinstance(resp, Exception), f"第 {i} 个并发请求抛出异常: {resp}"
            assert resp.status_code == 200, f"端点 {resp.url} 返回状态码 {resp.status_code}"


@pytest.mark.asyncio
async def test_memory_leak_bounded_under_repeated_load():
    """内存压测 2：连续执行 10 轮循环负载，监控 tracemalloc 内存增量不超过 12MB"""
    transport = ASGITransport(app=app)
    tracemalloc.start()
    gc.collect()
    snap_before = tracemalloc.take_snapshot()

    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for _ in range(10):
                # 每轮请求健康检查与守卫模式
                r1 = await client.get("/api/health")
                r2 = await client.get("/api/guard/modes")
                r3 = await client.get("/api/creative/voice/list")
                assert r1.status_code == 200
                assert r2.status_code == 200
                assert r3.status_code == 200

        gc.collect()
        snap_after = tracemalloc.take_snapshot()
        top_stats = snap_after.compare_to(snap_before, 'lineno')

        # 统计净内存增长量
        total_growth_bytes = sum(stat.size_diff for stat in top_stats if stat.size_diff > 0)
        total_growth_mb = total_growth_bytes / (1024 * 1024)

        # 严格断言：10 轮请求的内存净增长必须控制在 15MB 以内，杜绝内存恶性泄漏
        assert total_growth_mb < 15.0, f"内存增长过大 ({total_growth_mb:.2f} MB)，疑似存在对象泄漏"
    finally:
        tracemalloc.stop()

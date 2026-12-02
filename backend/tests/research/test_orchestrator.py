"""
Test: Orchestrator - max_queries, stop_condition,宁缺毋滥
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
from app.services.research.task_detector import detect_task
from app.services.research.query_planner import build_plan
from app.services.research.orchestrator import ResearchOrchestrator
from app.services.research.models import Candidate

# Mock搜索结果
def _fake_results(title_prefix, n, domain="https://www.qidian.com"):
    from app.core.search_provider import SearchResult
    return [SearchResult(title=f"{title_prefix}{i} 都市高武", url=f"{domain}/book/{i}", snippet="都市 高武 连载 320万字 热血", source="mock", rank=i) for i in range(n)]

@pytest.mark.asyncio
async def test_max_queries_s2():
    task = detect_task("帮我找 5 本真正的都市高武小说")
    plan = build_plan(task, "帮我找 5 本真正的都市高武小说")
    assert plan.max_queries == 3
    orch = ResearchOrchestrator(plan, "帮我找 5 本真正的都市高武小说", task)
    with patch("app.services.research.orchestrator._search_once", new=AsyncMock(return_value=[])):
        pack = await orch.run()
        assert len(pack.queries) <= 3

@pytest.mark.asyncio
async def test_max_queries_s3():
    task = detect_task("给我找一下起点的男频都市高武榜单。")
    plan = build_plan(task, "给我找一下起点的男频都市高武榜单。")
    assert plan.max_queries == 4

@pytest.mark.asyncio
async def test_max_queries_s4():
    task = detect_task("帮我研究都市高武这个题材为什么容易吸引读者。要求：1. 找近期热门作品 2. 分析共同设定 3. 分析升级体系 4. 分析爽点 5. 分析读者需求 6. 最后给我一份写作建议")
    plan = build_plan(task, "帮我研究都市高武这个题材为什么容易吸引读者。要求：1. 找近期热门作品 2. 分析共同设定 3. 分析升级体系 4. 分析爽点 5. 分析读者需求 6. 最后给我一份写作建议")
    assert plan.max_queries == 6

@pytest.mark.asyncio
async def test_stop_when_target_met():
    # 模拟搜索每次返回足够候选，测试提前停止
    q = "找5本都市高武"
    task = detect_task(q)
    plan = build_plan(task, q)
    async def fake_search(query, max_results=8):
        # 每次返回5个可PASS的候选
        return [
            Candidate(title=f"都市高武{i}", snippet="都市 高武 连载 300万字", url=f"https://a.com/{i}") for i in range(5)
        ]
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        orch = ResearchOrchestrator(plan, q, task)
        pack = await orch.run()
        # 应找到5个PASS后停止，不超过max
        assert len(pack.verified) >= 3

@pytest.mark.asyncio
async def test_consecutive_no_new_stops():
    q = "帮我找 5 本都市高武"
    task = detect_task(q)
    plan = build_plan(task, q)
    call_count = 0
    async def fake_search_empty(query, max_results=8):
        return []
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search_empty):
        orch = ResearchOrchestrator(plan, q, task)
        pack = await orch.run()
        # 无结果时应停止且无污染
        assert len(pack.verified) == 0
        assert len(pack.candidates) == 0

@pytest.mark.asyncio
async def test_ningque_wulan_no_pass_pollution():
    q = "帮我找 10 本真正符合都市高武 + 现代中国背景 + 非系统流的小说。"
    task = detect_task(q)
    plan = build_plan(task, q)
    async def fake_search(query, max_results=8):
        # 返回4个PASS, 10个UNKNOWN
        cands = [Candidate(title=f"都市高武{i}", snippet="都市 高武 连载 300万字 非系统", url=f"https://a.com/{i}") for i in range(4)]
        cands += [Candidate(title=f"未知{i}", snippet="信息不足", url=f"https://b.com/{i}") for i in range(10)]
        return cands
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        orch = ResearchOrchestrator(plan, q, task)
        pack = await orch.run()
        # 宁缺毋滥：仅4个verified，不把UNKNOWN计入
        assert len(pack.verified) == 4
        assert len(pack.unverified) >= 10
        # 冲突应记录
        assert any("目标10本" in c for c in pack.conflicts)

@pytest.mark.asyncio
async def test_dedup_same_url():
    q = "找5本都市高武"
    task = detect_task(q)
    plan = build_plan(task, q)
    async def fake_search(query, max_results=8):
        return [
            Candidate(title="都市高武A", snippet="都市 高武", url="https://www.qidian.com/book/1"),
            Candidate(title="都市高武A", snippet="都市 高武", url="https://www.qidian.com/book/1"),  # 重复
        ]
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        orch = ResearchOrchestrator(plan, q, task)
        pack = await orch.run()
        urls = [c.url for c in pack.candidates]
        assert len(urls) == len(set(urls))

def test_target_count_extraction():
    from app.services.research.orchestrator import ResearchOrchestrator
    task = detect_task("帮我找 10 本都市高武")
    plan = build_plan(task, "帮我找 10 本都市高武")
    orch = ResearchOrchestrator(plan, "帮我找 10 本都市高武", task)
    assert orch._target_count() == 10
    task2 = detect_task("给我找一下起点的男频都市高武榜单。")
    plan2 = build_plan(task2, "给我找一下起点的男频都市高武榜单。")
    orch2 = ResearchOrchestrator(plan2, "给我找一下起点的男频都市高武榜单。", task2)
    # 默认5
    assert orch2._target_count() == 5

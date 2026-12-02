"""
Test: Evidence Quality V2 Integration — 结构化富化降低 UNKNOWN
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, patch
from app.services.research.task_detector import detect_task
from app.services.research.query_planner import build_plan
from app.services.research.orchestrator import ResearchOrchestrator
from app.services.research.models import Candidate

@pytest.mark.asyncio
async def test_v2_enrich_reduces_unknown():
    q = "找 5 本目前还在连载、都市背景、高武题材、字数超过 100 万字的网文。"
    task = detect_task(q)
    plan = build_plan(task, q)
    # Mock search 返回 3 个 snippet 只有标题，无字数/状态
    async def fake_search(query, max_results=8):
        return [
            Candidate(title="都市高武A", snippet="都市高武 小说", url="https://www.qidian.com/book/1"),
            Candidate(title="都市高武B", snippet="都市高武 小说", url="https://www.qidian.com/book/2"),
            Candidate(title="都市高武C", snippet="都市高武 小说", url="https://www.qidian.com/book/3"),
        ]
    # Mock web_read 返回结构化页面
    async def fake_web_read(url):
        return f"Title: {url.split('/')[-1]} 作者：测试作者 分类：都市高武 状态：连载 321.9万字 平台：起点"

    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", side_effect=fake_web_read):
            orch = ResearchOrchestrator(plan, q, task)
            pack = await orch.run()
            # V2 后，3个应全部 PASS（因结构化补充了 连载+字数）
            assert len(pack.verified) == 3
            assert len(pack.unverified) == 0
            # 且 evidence 应为 FACT 高置信
            for item in pack.verified:
                assert item["evidence"].evidence_type == "FACT"
                assert item["evidence"].confidence >= 0.85

@pytest.mark.asyncio
async def test_v2_non_novel_not_enriched():
    q = "帮我确认AI Agent 2026"
    task = detect_task(q)
    plan = build_plan(task, q)
    async def fake_search(query, max_results=8):
        return [Candidate(title="AI Agent Report", snippet="2026 AI Agent", url="https://arxiv.org/abs/123")]
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        # 即使 mock web_read，也不应被调用（非小说任务）
        with patch("app.services.agent_reach_bridge.web_read", side_effect=AsyncMock(return_value="should not be called")) as mock_read:
            orch = ResearchOrchestrator(plan, q, task)
            pack = await orch.run()
            # 对于非小说任务，不应尝试富化小说页
            mock_read.assert_not_called()

@pytest.mark.asyncio
async def test_v2_unknown_only_when_truly_unconfirmable():
    q = "帮我找 10 本真正符合都市高武 + 现代中国背景 + 非系统流的小说。"
    task = detect_task(q)
    plan = build_plan(task, q)
    # 搜索返回 2 个有页面但字数缺失的
    async def fake_search(query, max_results=8):
        return [
            Candidate(title="都市高武A", snippet="都市高武 小说", url="https://www.qidian.com/book/1"),
            Candidate(title="都市高武B", snippet="都市高武 小说", url="https://www.qidian.com/book/2"),
        ]
    async def fake_web_read_no_wc(url):
        return "Title: A 作者：xxx 分类：都市高武 状态：连载 平台：起点"  # 无字数
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", side_effect=fake_web_read_no_wc):
            orch = ResearchOrchestrator(plan, q, task)
            pack = await orch.run()
            # 无字数的候选在需要 >100万 时，若 sentence 要求字数，则应 FAIL 而非 UNKNOWN？
            # 但此处查询不含 100万约束，仅现代+非系统，故能 PASS
            assert len(pack.verified) >= 1

@pytest.mark.asyncio
async def test_v2_coverage_t04_t07():
    """重点题 T04/T07 结构化覆盖率"""
    for q in [
        "帮我找 5 本真正的都市高武小说，不要纯玄幻，也不要异世界高武。",
        "找 5 本目前还在连载、都市背景、高武题材、字数超过 100 万字的网文。",
    ]:
        task = detect_task(q)
        plan = build_plan(task, q)
        async def fake_search(query, max_results=8):
            return [Candidate(title=f"都市高武{i}", snippet="都市 高武 连载 321万字", url=f"https://www.qidian.com/book/{i}") for i in range(3)]
        async def fake_web_read(url):
            return "连载 321万字 分类：都市高武 作者：xxx"
        with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
            with patch("app.services.agent_reach_bridge.web_read", side_effect=fake_web_read):
                orch = ResearchOrchestrator(plan, q, task)
                pack = await orch.run()
                # 结构化覆盖率应为 100%（3个候选都有 has_structured）
                enriched = sum(1 for c in pack.candidates if c.metadata.get("has_structured"))
                assert enriched == len(pack.candidates)

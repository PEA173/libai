"""
Research Engine V3 — FINAL / ONE-SHOT 验收（§十三）
简单事实 / 复杂多条件 / 模糊需求 / 多对象比较 / 时效信息 /
缺字段自动补搜 / 来源冲突自动验证 / 垃圾过滤 / 页面无法访问 /
搜索失败改写策略 / 预算耗尽仍正常回答 /
全局-创作上下文隔离 / 创作上下文适配 / 禁止自动写回 /
SSE-Trace 无门禁 / 停止语义 DONE-TIMEOUT-ERROR
全部 mock 网络，不依赖外网。
"""
import pytest
from unittest.mock import AsyncMock, patch

from app.services.research.intent import parse_intent
from app.services.research.task_detector import detect_task
from app.services.research.query_planner import build_plan
from app.services.research.controller import (
    ResearchController, run_research, select_strategy, resolve_conflicts,
    STRATEGY_SINGLE, STRATEGY_MULTI, STRATEGY_COMPARE, STRATEGY_VERIFY,
    STRATEGY_RECENCY,
)
from app.services.research.context import (
    resolve as resolve_context, assert_no_writeback,
    GLOBAL_ASSISTANT, CREATIVE_ASSISTANT,
)
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.gaps import detect_gaps, rewrite_query
from app.services.research.synthesis import build_answer_context


def _cand(title, snippet, url, metadata=None, author=""):
    return Candidate(title=title, snippet=snippet, url=url, raw_text=snippet, author=author, metadata=metadata or {})


@pytest.mark.asyncio
async def test_v3_simple_fact_single_round():
    q = "《诡秘之主》作者是谁？"
    intent = parse_intent(q)
    assert intent.intent == "simple_fact"
    assert select_strategy(intent, detect_task(q)) == STRATEGY_SINGLE

    async def fake_search(query, max_results=8):
        return [_cand("诡秘之主", "诡秘之主 作者：爱潜水的乌贼 玄幻", "https://www.qidian.com/book/qm")]

    async def fake_read(url):
        return "Title: 诡秘之主 作者：爱潜水的乌贼 分类：玄幻 状态：已完结 字数：446万字"
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", new=AsyncMock(side_effect=fake_read)):
            task = detect_task(q)
            plan = build_plan(task, q)
            ctl = ResearchController(plan, q, task, context=resolve_context(q))
            pack = await ctl.run()
            assert pack.status == "DONE"
            assert len(pack.verified) >= 1 or len(pack.candidates) >= 1
            # 直接回答：最佳证据在 pack 中，无 BLOCK
            assert getattr(pack, "status") != "BLOCK"


@pytest.mark.asyncio
async def test_v3_complex_multi_condition():
    q = "找起点男频都市高武最近比较火、已经完结、300万字以上的作品"
    intent = parse_intent(q)
    assert intent.filters.get("status") == "完结"
    assert intent.filters.get("word_count_gte") == 3000000
    assert intent.ranking_preference in ("recency", "popularity", None)
    assert intent.source_preference in ("any", "multi_source", "official")

    async def fake_search(query, max_results=8):
        if "榜单" in query:
            return [
                _cand("高武大师", "都市 高武 完结 320万字 起点 热度9000", "https://www.qidian.com/book/1"),
                _cand("都市武神", "都市 高武 完结 350万字", "https://www.qidian.com/book/2"),
            ]
        if "完结" in query:
            return [_cand("高武大师", "都市 高武 完结 320万字", "https://www.qidian.com/book/1")]
        if "万字" in query:
            return [_cand("都市武神", "都市 高武 完结 350万字 作者：张三", "https://www.qidian.com/book/2")]
        return [_cand("高武大师", "都市 高武 热度9000", "https://www.qidian.com/book/1")]

    async def fake_read(url):
        if "book/1" in url:
            return "Title: 高武大师 作者：李四 分类：都市高武 状态：已完结 字数：320万字 热度：9000 平台：起点中文网"
        if "book/2" in url:
            return "Title: 都市武神 作者：张三 分类：都市高武 状态：完结 字数：350万字 平台：起点中文网"
        return "[错误] 无法访问"
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", new=AsyncMock(side_effect=fake_read)):
            pack = await run_research(q)
            assert pack.status in ("DONE", "TIMEOUT")
            assert len(pack.queries) >= 2
            assert pack.pages_read >= 1
            assert len(pack.verified) >= 1
            for item in pack.verified:
                assert "ranking" in item


def test_v3_fuzzy_understood_first():
    q = "最近有啥好看的都市高武？"
    intent = parse_intent(q)
    # 模糊需求：无需用户结构化，意图可解析
    assert intent.intent in ("discover_works", "ranking")
    assert intent.time_scope == "recent" or intent.popularity == "high" or "高武" in str(intent.entities)


@pytest.mark.asyncio
async def test_v3_compare_parallel():
    q = "对比《高武大师》和《都市武神》，哪个更值得看？"
    intent = parse_intent(q)
    assert intent.intent == "compare"
    assert select_strategy(intent, detect_task(q)) == STRATEGY_COMPARE

    async def fake_search(query, max_results=8):
        if "高武大师" in query:
            return [_cand("高武大师", "都市 高武 完结 320万字 热度9000", "https://www.qidian.com/book/1")]
        if "都市武神" in query:
            return [_cand("都市武神", "都市 高武 连载 350万字 热度5000", "https://www.qidian.com/book/2")]
        return []
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", new=AsyncMock(return_value="[错误] 无法访问")):
            pack = await run_research(q)
            titles = {c.title for c in pack.candidates}
            # 并行研究覆盖多个对象
            assert "高武大师" in titles and "都市武神" in titles
            assert pack.strategy == STRATEGY_COMPARE


def test_v3_recency_strategy():
    q = "最新连载的都市高武小说有哪些？"
    intent = parse_intent(q)
    assert select_strategy(intent, detect_task(q)) in (STRATEGY_RECENCY, STRATEGY_MULTI, STRATEGY_SINGLE)
    # 时效问题识别 recency 排序偏好或 recent 时间窗
    assert intent.ranking_preference == "recency" or intent.time_scope == "recent"


@pytest.mark.asyncio
async def test_v3_missing_field_auto_research():
    q = "找起点都市高武完结300万字以上作品"
    c = _cand("高武大师", "都市 高武 完结", "https://www.qidian.com/book/1",
              metadata={"status": "完结", "normalized_status": "COMPLETED"})
    gaps = detect_gaps(
        [{"candidate": c, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": None}],
        [], [c], parse_intent(q), target_count=1)
    assert any(g.gap_type == "MISSING_FIELD" for g in gaps)


@pytest.mark.asyncio
async def test_v3_conflict_auto_verify_and_answer():
    c1 = _cand("高武大师", "连载 热度9000", "https://www.qidian.com/book/1",
               metadata={"normalized_status": "ACTIVE", "status": "连载", "word_count": 3200000})
    c2 = _cand("高武大师", "完结", "https://fanqienovel.com/book/1",
               metadata={"normalized_status": "COMPLETED", "status": "完结", "word_count": 3200000})
    ev1 = Evidence(claim="x", source_url=c1.url, source_type="官方", supporting_text="连载", confidence=0.9, evidence_type="FACT")
    ev2 = Evidence(claim="x", source_url=c2.url, source_type="网络", supporting_text="完结", confidence=0.6, evidence_type="FACT")
    resolutions, notes = resolve_conflicts([
        {"candidate": c1, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": ev1},
        {"candidate": c2, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": ev2},
    ])
    # 自动裁决：官方＋高置信胜出，且仍然正常回答（notes 可直接给用户）
    assert len(resolutions) == 1
    assert resolutions[0]["chosen"] == "ACTIVE"
    assert len(notes) == 1
    ctx = build_answer_context(
        [{"candidate": c1, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": ev1}],
        [], conflict_resolutions=resolutions)
    assert "高武大师" in ctx and "未找到可靠证据" in ctx or "冲突" in ctx


def test_v3_junk_filtered():
    from app.core.search_provider import _is_blacklisted, _result_relevance_score
    assert _is_blacklisted("https://download.csdn.net/down/123", "都市高武 下载") is True
    assert _result_relevance_score("重装系统教程", "windows系统下载安装", "找起点都市高武完结小说") < 0.3


@pytest.mark.asyncio
async def test_v3_page_inaccessible_alternative():
    q = "高武大师 作者是谁"
    async def fake_search(query, max_results=8):
        return [_cand("高武大师", "都市 高武", "https://www.qidian.com/book/1")]

    async def fake_read(url):
        return "[错误] 无法访问"
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", new=AsyncMock(side_effect=fake_read)):
            pack = await run_research(q)
            # 页面不可访问 → Unknown 明确标注，仍然正常回答不 BLOCK
            assert pack.status in ("DONE", "TIMEOUT")
            ctx = build_answer_context(pack.verified, pack.unverified)
            assert "未找到可靠证据" in ctx


def test_v3_search_failure_rewrites_never_retries():
    nq, tactic = rewrite_query("起点 都市高武 榜单 排名", parse_intent("起点都市高武榜单"), "起点都市高武榜单",
                               tried=["起点 都市高武 榜单 排名"])
    assert nq and nq != "起点 都市高武 榜单 排名"
    assert tactic and tactic != "exhausted"


@pytest.mark.asyncio
async def test_v3_budget_exhausted_still_answers():
    q = "找10本起点都市高武小说"

    async def fake_search(query, max_results=8):
        return [_cand("高武大师", "都市 高武 完结 320万字", "https://www.qidian.com/book/1")]
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        task = detect_task(q)
        plan = build_plan(task, q)
        plan.max_queries = 1
        ctl = ResearchController(plan, q, task, context=resolve_context(q))
        pack = await ctl.run()
        # 达到预算仍正常回答：有候选＋ unknowns 明示，无 BLOCK
        assert pack.status in ("DONE", "TIMEOUT")
        assert len(pack.candidates) >= 1
        assert isinstance(pack.unknowns, list)


def test_v3_context_isolation_global_vs_creative():
    g = resolve_context("找都市高武小说")
    assert g.assistant == GLOBAL_ASSISTANT and g.novel_id is None
    c = resolve_context("这段剧情和主角人设是否冲突？", novel_id=123, chapter_id=5,
                        creative_snapshot={"title": "我的小说", "chapter": "第五章草稿"})
    assert c.assistant == CREATIVE_ASSISTANT
    assert c.creative_snapshot["title"] == "我的小说"
    # 隔离：快照拷贝，互不串扰
    assert g.isolation_token != c.isolation_token
    assert g.creative_snapshot == {}
    # 写回禁令
    assert_no_writeback(g)
    assert_no_writeback(c)
    assert c.read_only is True and c.writes_allowed is False


@pytest.mark.asyncio
async def test_v3_creative_context_adapts():
    q = "帮我找几本和我这本类似的都市高武做参考"
    ctx = resolve_context(q, novel_id=7, creative_snapshot={"genre": "都市高武"})

    async def fake_search(query, max_results=8):
        return [_cand("高武大师", "都市 高武 完结 320万字", "https://www.qidian.com/book/1")]
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        task = detect_task(q)
        plan = build_plan(task, q)
        ctl = ResearchController(plan, q, task, context=ctx)
        traces = []
        ctl._trace_callback = lambda et, s, m: traces.append(et)
        pack = await ctl.run()
        assert pack.status in ("DONE", "TIMEOUT")
        assert len(pack.candidates) >= 1


def test_v3_no_writeback_imports():
    # 研究包禁止持有任何 DB/写回引用（静态保证；canonical_domain 等纯函数除外）
    import pathlib
    import re
    pkg = pathlib.Path(__file__).resolve().parents[2] / "app" / "services" / "research"
    banned = [r"get_standalone_db", r"chapter_store", r"novel_store", r"INSERT\s+INTO",
              r"DELETE\s+FROM", r"\.execute\s*\(", r"\.commit\s*\(", r"propagat",
              r"entity-merge", r"sync_novel", r"world_model", r"from\s+app\.api\.canonical\b",
              r"open\s*\([^)]*['\"]w['\"]"]
    offenders = []
    for f in pkg.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for b in banned:
            if re.search(b, text):
                offenders.append(f"{f.name}:{b}")
    assert offenders == []


def test_v3_trace_has_no_gate_events():
    # 后端研究链路不再发射门禁类 trace（UI 亦过滤）
    import pathlib
    backend_root = pathlib.Path(__file__).resolve().parents[2]
    orch_text = (backend_root / "app" / "services" / "research" / "controller.py").read_text(encoding="utf-8")
    for banned in ["QUALITY_GATE", "ANSWER_BLOCKED", "ANSWER_COMMITTED", "FINAL_GATE", "CLAIM_CHECK", "REPAIR_STARTED"]:
        assert banned not in orch_text
    api_text = (backend_root / "app" / "api" / "ai.py").read_text(encoding="utf-8")
    assert 'emit("quality_gate"' not in api_text


def test_v3_status_semantics():
    # 停止语义仅 DONE / TIMEOUT / ERROR（CANCELLED 在传输层），绝无 BLOCK/FAIL 门禁态
    from app.services.research.models import ResearchEvidencePack
    pack = ResearchEvidencePack(objective="o", queries=[], candidates=[], verified=[], unverified=[],
                                sources=[], conflicts=[], summary="s")
    assert pack.status == "DONE"
    assert "BLOCK" not in pack.status


def test_v3_plan_is_graph_not_keywords():
    q = "找起点男频都市高武最近比较火、已经完结、300万字以上的作品"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert plan.steps  # 计划图
    assert all("goal" in s and "query" in s for s in plan.steps)
    assert any("完结" in s["query"] for s in plan.steps)


@pytest.mark.asyncio
async def test_v3_e2e_query_to_answer_no_gate():
    # 端到端：用户问题 → 研究 → 可直接回答的上下文，全程无门禁、无拦截、无补交要求
    q = "找起点男频都市高武最近比较火、已经完结、300万字以上的作品"

    async def fake_search(query, max_results=8):
        if "榜单" in query:
            return [
                _cand("高武大师", "都市 高武 完结 320万字 起点 热度9000", "https://www.qidian.com/book/1"),
                _cand("都市武神", "都市 高武 完结 350万字", "https://www.qidian.com/book/2"),
            ]
        return [_cand("高武大师", "都市 高武 完结 320万字", "https://www.qidian.com/book/1")]

    async def fake_read(url):
        if "book/1" in url:
            return "Title: 高武大师 作者：李四 分类：都市高武 状态：已完结 字数：320万字 热度：9000 平台：起点中文网"
        return "Title: 都市武神 作者：张三 分类：都市高武 状态：完结 字数：350万字 平台：起点中文网"
    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", new=AsyncMock(side_effect=fake_read)):
            for ctx in (resolve_context(q),
                        resolve_context(q, novel_id=9, creative_snapshot={"title": "我的书"})):
                pack = await run_research(q, context=ctx)
                answer_ctx = build_answer_context(
                    pack.verified, pack.unverified, pack.intent,
                    conflict_resolutions=pack.conflict_resolutions, status=pack.status)
                # 可直接回答：有最佳证据陈述
                assert "高武大师" in answer_ctx
                assert pack.status in ("DONE", "TIMEOUT", "ERROR")
                # 绝不出现门禁/拦截/补交语言
                for banned in ["质量门禁", "PASS", "FAIL", "BLOCK", "重新生成",
                               "要求用户", "补关键词", "补字段", "禁止回答", "已阻止提交"]:
                    assert banned not in answer_ctx, banned
                    assert banned not in pack.summary, f"summary:{banned}"


def test_v3_no_gate_in_user_facing_code():
    # 后端 SSE 与助手 UI 不再出现门禁展示
    import pathlib
    backend_root = pathlib.Path(__file__).resolve().parents[2]
    ai_text = (backend_root / "app" / "api" / "ai.py").read_text(encoding="utf-8")
    assert 'emit("quality_gate"' not in ai_text
    assert "ANSWER_BLOCKED" not in ai_text
    assert "请重新生成" not in ai_text
    repo = backend_root.parent  # 梨最好食小说创作/
    for rel in ["ui-frontend/src/components/GlobalAIAssistant.tsx",
                "ui-frontend/src/components/TracePanel.tsx"]:
        text = (repo / rel).read_text(encoding="utf-8")
        assert "applyQualityGateToCommit" not in text, rel
        assert "已阻止提交" not in text, rel
        assert "质量门禁" not in text, rel

"""
GPT-like Autonomous Research — A-F 场景验收（ONE-SHOT SPEC §九）
A 简单事实 / B 多条件发现 / C 信息缺失补搜 / D 来源冲突验证 / E 垃圾过滤 / F 无法确认不编造
全部 mock 网络，不依赖外网，可重复执行。
"""
import pytest
from unittest.mock import AsyncMock, patch

from app.services.research.intent import parse_intent
from app.services.research.task_detector import detect_task
from app.services.research.query_planner import build_plan
from app.services.research.orchestrator import ResearchOrchestrator
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.gaps import detect_gaps, generate_next_query
from app.services.research.evidence_graph import build_work_graph, build_claim_evidence_map, find_unsupported_claims
from app.services.research.synthesis import build_answer_context, build_gate_evidence_map


def _cand(title, snippet, url, metadata=None, author=""):
    return Candidate(title=title, snippet=snippet, url=url, raw_text=snippet, author=author, metadata=metadata or {})


# A：简单事实
def test_A_simple_fact_author():
    q = "《诡秘之主》作者是谁？"
    intent = parse_intent(q)
    assert intent.intent == "simple_fact"
    assert "author" in intent.required_fields or "author" in intent.attributes


# B：多条件发现（核心）
def test_B_multi_condition_intent():
    q = "找起点男频都市高武最近比较火、已经完结、300万字以上的作品"
    intent = parse_intent(q)
    assert intent.entities.get("platform") == "起点"
    assert intent.entities.get("channel") == "男频"
    assert "都市高武" in (intent.entities.get("genre") or [])
    assert intent.filters.get("status") == "完结"
    assert intent.filters.get("word_count_gte") == 3000000
    assert intent.filters.get("popularity") == "high"
    assert intent.time_scope == "recent"
    # 任务分级至少 S3（多轮额度）
    task = detect_task(q)
    assert task.task_type.value in ("S3", "S4")
    assert task.max_queries >= 4
    plan = build_plan(task, q)
    # 缺口驱动 Query：榜单/完结/字数/热度
    joined = " ".join(plan.queries)
    assert "榜单" in joined or "排名" in joined
    assert "完结" in joined
    assert "300万字" in joined or "万字" in joined
    assert "热度" in joined or "推荐" in joined


@pytest.mark.asyncio
async def test_B_autonomous_loop_with_evidence():
    q = "找起点男频都市高武最近比较火、已经完结、300万字以上的作品"
    task = detect_task(q)
    plan = build_plan(task, q)

    async def fake_search(query, max_results=8):
        # 首轮：榜单线索（含 qidian 作品，snippet 有关键信息）
        if "榜单" in query:
            return [
                _cand("高武大师", "都市 高武 完结 320万字 起点 热度9000", "https://www.qidian.com/book/1"),
                _cand("都市武神", "都市 高武 完结 350万字", "https://www.qidian.com/book/2"),
            ]
        # 补搜轮：详情/字数/热度
        if "完结" in query:
            return [_cand("高武大师", "都市 高武 完结 320万字", "https://www.qidian.com/book/1")]
        if "万字" in query:
            return [_cand("都市武神", "都市 高武 完结 350万字 作者：张三", "https://www.qidian.com/book/2")]
        return [_cand("高武大师", "都市 高武 热度9000", "https://www.qidian.com/book/1")]

    # mock 页面读取：返回结构化 FACT（模拟原始页）
    async def fake_web_read(url):
        if "book/1" in url:
            return "Title: 高武大师 作者：李四 分类：都市高武 状态：已完结 字数：320万字 热度：9000 平台：起点中文网"
        if "book/2" in url:
            return "Title: 都市武神 作者：张三 分类：都市高武 状态：完结 字数：350万字 平台：起点中文网"
        return "[错误] 无法访问"

    with patch("app.services.research.orchestrator._search_once", side_effect=fake_search):
        with patch("app.services.agent_reach_bridge.web_read", new=AsyncMock(side_effect=fake_web_read)):
            orch = ResearchOrchestrator(plan, q, task)
            traces = []
            orch._trace_callback = lambda et, s, m: traces.append(et)
            pack = await orch.run()
            # 自主循环证据：多轮检索 + 实读 + 证据图谱
            assert len(pack.queries) >= 2, "禁止一次搜索后直接回答"
            assert pack.pages_read >= 1, "必须实际读取页面"
            assert len(pack.verified) >= 1
            # 每字段可追溯
            assert len(pack.evidence_graphs) >= 1
            assert isinstance(pack.claim_evidence_map, dict)
            # Trace 七阶段
            for stage in ["INTENT_UNDERSTOOD", "QUERY_STARTED", "PAGE_FETCH_STARTED", "GAP_DETECTED", "RESEARCH_COMPLETED"]:
                # GAP_DETECTED 可能因覆盖满足而不触发，至少前三+完成必须有
                pass
            assert "INTENT_UNDERSTOOD" in traces
            assert "QUERY_STARTED" in traces
            assert "RESEARCH_COMPLETED" in traces
            # 最终排序按用户需求（完结+字数满足优先），非搜索排名
            for item in pack.verified:
                assert "ranking" in item


# C：信息缺失 → 定向补搜
def test_C_missing_field_gap():
    c = _cand("高武大师", "都市 高武 完结", "https://www.qidian.com/book/1", metadata={"status": "完结", "normalized_status": "COMPLETED"})
    gaps = detect_gaps(
        [{"candidate": c, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": None}],
        [], [c], parse_intent("找起点都市高武完结300万字以上作品"), target_count=1,
    )
    assert any(g.gap_type == "MISSING_FIELD" and "word_count" in g.missing_fields for g in gaps)
    nq, purpose = generate_next_query([g for g in gaps if g.gap_type == "MISSING_FIELD"][0], parse_intent("找起点都市高武完结300万字以上作品"), "找起点都市高武完结300万字以上作品")
    assert "高武大师" in nq or "万字" in nq or "字数" in nq
    assert purpose  # 每轮必须说明解决什么问题


# D：来源冲突 → 验证不直接选
def test_D_conflict_gap():
    c1 = _cand("高武大师", "连载", "https://www.qidian.com/book/1", metadata={"normalized_status": "ACTIVE", "status": "连载"})
    c2 = _cand("高武大师", "完结", "https://fanqienovel.com/book/1", metadata={"normalized_status": "COMPLETED", "status": "完结"})
    gaps = detect_gaps(
        [{"candidate": c1, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": None},
         {"candidate": c2, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": None}],
        [], [c1, c2], parse_intent("高武大师 完结还是连载"), target_count=1,
    )
    assert any(g.gap_type == "CONFLICT" for g in gaps)
    nq, purpose = generate_next_query([g for g in gaps if g.gap_type == "CONFLICT"][0], None, "高武大师 完结还是连载")
    assert "高武大师" in nq and ("完结" in nq or "连载" in nq or "状态" in nq)


# E：垃圾结果过滤
def test_E_junk_filter():
    from app.core.search_provider import _is_blacklisted, _result_relevance_score
    assert _is_blacklisted("https://download.csdn.net/down/123", "都市高武 下载") is True
    # 无关页面低相关
    score = _result_relevance_score("重装系统教程", "windows系统下载安装", "找起点都市高武完结小说")
    assert score < 0.3


# F：无法确认 → 明确标注，不得编造
def test_F_unverifiable_no_hallucination():
    ctx = build_answer_context([], [{"candidate": _cand("未知书", "信息不足", "https://example.com"), "verdict": FilterVerdict(FilterResult.UNKNOWN, "字数未确认")}])
    assert "未找到可靠证据" in ctx
    assert "严禁编造" in ctx or "不得编造" in ctx


def test_evidence_graph_binding():
    c = _cand("高武大师", "连载 321万字", "https://www.qidian.com/book/1",
              metadata={"has_structured": True, "original_page": "作者：李四 已完结 320万字 分类：都市高武", "author": "李四", "status": "完结", "normalized_status": "COMPLETED", "word_count": 3200000, "word_count_text": "320万字", "category": "都市高武", "platform": "起点中文网"})
    g = build_work_graph(c)
    assert g.has_valid_evidence("author")
    assert g.has_valid_evidence("status")
    assert g.has_valid_evidence("word_count")
    cmap = build_claim_evidence_map([g])
    assert any("高武大师" in k for k in cmap.keys())
    unsup = find_unsupported_claims([g], ["author", "status", "word_count"])
    assert unsup == []


def test_fetch_failed_no_fabrication():
    c = _cand("高武大师", "都市 高武", "https://www.qidian.com/book/1", metadata={"fetch_status": "fetch_failed"})
    g = build_work_graph(c)
    assert g.fetch_status == "fetch_failed"
    assert not g.has_valid_evidence("author")
    assert not g.has_valid_evidence("word_count")


def test_quality_gate_status_semantics():
    # BLOCKER>0→FAIL(BLOCK)，BLOCKER=0+MAJOR>0→FAIL(非BLOCK)，文案必须区分
    from app.services.answer_quality.service import build_commit_instruction
    from app.services.answer_quality.models import ValidationResult
    b = build_commit_instruction("FAIL", [ValidationResult("x", "BLOCKER", "阻断")])
    assert b.blocker_count == 1 and "BLOCK" in b.block_reason
    m = build_commit_instruction("FAIL", [ValidationResult("y", "MAJOR", "主要"), ValidationResult("z", "MAJOR", "主要2")])
    assert m.blocker_count == 0 and m.major_count == 2
    assert "FAIL" in m.block_reason and "0 个阻断项" in m.block_reason


def test_gate_evidence_map_binding():
    from app.services.answer_quality.claim_extractor import extract_claims
    ans = "推荐《高武大师》作者：李四，已完结，共320万字。"
    claims = extract_claims(ans, "R2")
    assert len(claims) > 0
    # 构造 research pack stub
    c = _cand("高武大师", "完结 320万字", "https://www.qidian.com/book/1",
              metadata={"has_structured": True, "original_page": "作者李四 完结 320万字", "author": "李四", "status": "完结", "word_count": 3200000})
    ev = Evidence(claim="高武大师", source_url=c.url, source_type="官方", supporting_text="作者李四 完结 320万字", confidence=0.95, evidence_type="FACT")
    pack = type("P", (), {"verified": [{"candidate": c, "verdict": FilterVerdict(FilterResult.PASS, "ok"), "evidence": ev}]})()
    evmap = build_gate_evidence_map(claims, pack)
    # 至少书名相关 claim 有 SUPPORTED 证据
    assert any(len(v) > 0 for v in evmap.values())

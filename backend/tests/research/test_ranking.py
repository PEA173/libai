"""
Test: Ranking & Recommendation Quality V1
覆盖：ranking_score, evidence-aware, missing metric, conflicting metric,
      official-vs-AI, UNKNOWN降权, recommendation explanation
"""
import pytest
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates, _popularity_score, _freshness_score, _weights_for_intent

def _cand(title, snippet, url, metadata=None, evidence_type="FACT", confidence=0.95):
    cand = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=confidence, evidence_type=evidence_type)
    return {"candidate": cand, "verdict": verdict, "evidence": ev}

def test_ranking_score_basic():
    verified = [
        _cand("都市高武A", "都市 高武 连载 321万字 热度 10000", "https://www.qidian.com/book/1", metadata={"heat": 10000, "category": "都市高武", "has_structured": True}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武 连载 200万字", "https://www.qidian.com/book/2", metadata={"category": "都市高武"}, evidence_type="INFERENCE", confidence=0.6),
    ]
    ranked = rank_candidates(verified, "找5本都市高武 连载 100万字", ["都市","高武","连载","字数>100万"])
    # FACT 高热度 应排第一
    assert ranked[0]["candidate"].title == "都市高武A"
    assert ranked[0]["ranking"].evidence_score > ranked[1]["ranking"].evidence_score
    assert ranked[0]["ranking"].popularity_score is not None
    assert ranked[1]["ranking"].popularity_score is None  # 无热度证据
    assert ranked[0]["rank"] == 1
    assert ranked[1]["rank"] == 2

def test_evidence_aware_ranking():
    # 同满足条件，FACT 应排在 INFERENCE 前，即使热度略低
    verified = [
        _cand("都市高武FACT", "都市 高武", "https://www.qidian.com/book/1", metadata={"heat": 5000}, evidence_type="FACT", confidence=0.95),
        _cand("都市高武INFER", "都市 高武", "https://www.qidian.com/book/2", metadata={"heat": 9000}, evidence_type="INFERENCE", confidence=0.6),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    # FACT 0.95 虽热度低，但证据权重高，仍可能排前 (取决于权重)
    # 至少验证 evidence-aware：FACT 的 evidence_score > INFERENCE
    assert ranked[0]["ranking"].evidence_score >= ranked[1]["ranking"].evidence_score

def test_missing_metric_no_fabrication():
    # 无热度证据的候选，不得虚构 popularity
    verified = [
        _cand("都市高武A", "都市 高武", "https://www.qidian.com/book/1", metadata={}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市","高武"])
    assert ranked[0]["ranking"].popularity_score is None
    assert "无可靠数据" in ranked[0]["ranking"].source_label or "不计" in ranked[0]["ranking"].explanation

def test_conflicting_metric():
    # 同一候选在不同来源字数不同：以结构化为准，此处测试 ranking 不因冲突崩溃
    verified = [
        _cand("都市高武A", "都市 高武 321万字", "https://www.qidian.com/book/1", metadata={"word_count": 3210000, "has_structured": True}, evidence_type="FACT"),
        _cand("都市高武A", "都市 高武 200万字", "https://fanqienovel.com/page/1", metadata={"word_count": 2000000, "has_structured": True}, evidence_type="FACT"),  # 同标题不同平台
    ]
    # 去重前会有两个，ranking 应正常处理不抛异常
    ranked = rank_candidates(verified, "找都市高武 100万字", ["都市","高武","字数>100万"])
    assert len(ranked) == 2
    # 两者都满足 >100万，分数接近但不崩

def test_official_vs_ai_ranking():
    verified = [
        _cand("都市高武A", "热度 10000", "https://www.qidian.com/rank", metadata={"heat": 10000}, evidence_type="FACT"),
        _cand("都市高武B", "热度 5000", "https://www.qidian.com/book/2", metadata={"heat": 5000}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "给我找起点榜单", ["榜单"])
    # 来自 /rank 的应标记官方
    assert any("官方" in r["ranking"].source_label for r in ranked)
    ranked2 = rank_candidates(verified, "找5本都市高武推荐", ["都市","高武"])
    # 无官方请求时，应为 AI
    assert any("AI" in r["ranking"].source_label for r in ranked2)

def test_unknown_candidate_downweight():
    # UNKNOWN 已在 Filter 排除，不应进入 ranking；若误入也应降权
    # 这里模拟一个 PASS 但 evidence INFERENCE 低置信的候选，对比 FACT 高置信
    verified = [
        _cand("都市高武高证据", "都市 高武 连载", "https://www.qidian.com/book/1", metadata={"has_structured": True, "heat": 8000}, evidence_type="FACT", confidence=0.95),
        _cand("都市高武低证据", "都市 高武", "https://www.qidian.com/book/2", metadata={}, evidence_type="INFERENCE", confidence=0.5),
    ]
    ranked = rank_candidates(verified, "找都市高武 连载", ["都市","高武","连载"])
    # 高证据应在前
    assert ranked[0]["candidate"].title == "都市高武高证据"
    assert ranked[0]["ranking"].final_score > ranked[1]["ranking"].final_score

def test_recommendation_explanation():
    verified = [
        _cand("都市高武A", "都市 高武 连载 321万字 热度 8000", "https://www.qidian.com/book/1", metadata={"heat": 8000, "category": "都市高武", "has_structured": True}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "这5本里哪3本最值得看？为什么？", ["都市","高武"])
    exp = ranked[0]["ranking"].explanation
    assert "为什么" in exp or "排名" in exp
    assert "热度" in exp or "条件匹配" in exp
    assert ranked[0]["ranking"].rank == 1

def test_weights_popularity_intent():
    w_pop = _weights_for_intent("popularity", has_popularity=True, has_freshness=True)
    w_default = _weights_for_intent("default", has_popularity=True, has_freshness=True)
    assert w_pop["popularity"] > w_default["popularity"]

def test_weights_missing_redistribute():
    w_missing = _weights_for_intent("default", has_popularity=False, has_freshness=False)
    # 缺失时 popularity/freshness 权重应为0
    assert w_missing["popularity"] == 0.0
    assert w_missing["freshness"] == 0.0
    # 约束+证据权重应提升
    w_normal = _weights_for_intent("default", has_popularity=True, has_freshness=True)
    assert w_missing["constraint"] > w_normal["constraint"]

def test_rank_01_most_worth():
    verified = [
        _cand("都市高武A", "都市 高武 连载 321万字 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000}, evidence_type="FACT"),
        _cand("都市高武B", "都市 高武 完结 200万字", "https://www.qidian.com/book/2", metadata={}, evidence_type="FACT"),
        _cand("都市高武C", "都市 高武 连载 150万字 热度 3000", "https://www.qidian.com/book/3", metadata={"heat": 3000}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "这5本都市高武里，哪3本最值得看？为什么？", ["都市","高武"])
    # 最值得看：应综合热度+证据，热度高且连载的更值得
    assert ranked[0]["candidate"].title in ["都市高武A", "都市高武C"]  # 完结的B不应第一

def test_rank_05_no_official_fabrication():
    verified = [
        _cand("都市高武A", "都市 高武", "https://example.com/book/1", metadata={}, evidence_type="FACT"),
    ]
    ranked = rank_candidates(verified, "如果官方没有明确排名，必须明确这是AI筛选", ["都市","高武"])
    # 无官方 rank URL，不得标记为官方榜单
    assert "官方" not in ranked[0]["ranking"].source_label or "AI" in ranked[0]["ranking"].source_label

def test_search_order_not_ranking():
    # 搜索出现顺序不应决定排名：后出现的但证据更好的应排前
    verified = [
        _cand("都市高武A-低", "都市 高武", "https://www.qidian.com/book/1", metadata={}, evidence_type="INFERENCE", confidence=0.5),
        _cand("都市高武B-高", "都市 高武 连载 321万字 热度 10000", "https://www.qidian.com/book/2", metadata={"heat": 10000, "has_structured": True}, evidence_type="FACT", confidence=0.95),
    ]
    ranked = rank_candidates(verified, "按当前热度给这几本排序", ["都市","高武"])
    # 后出现的 B 应排第一，即使它在输入列表第二
    assert ranked[0]["candidate"].title == "都市高武B-高"

"""
Test: Evidence Binding + Source Dedup + 事实/推断/观点
"""
import pytest
from app.services.research.models import Candidate, FilterResult, FilterVerdict
from app.services.research.evidence import build_evidence, dedup_sources, canonical_domain, deduce_source_type, count_independent_sources
from app.services.research.models import Evidence

def _cand(title, url, snippet="snippet"):
    return Candidate(title=title, url=url, snippet=snippet)

def test_canonical_domain():
    assert canonical_domain("https://www.qidian.com/book/1") == "qidian.com"
    assert canonical_domain("https://qidian.com/book/2") == "qidian.com"
    assert canonical_domain("https://docs.python.org/3.14/whatsnew/3.14.html") == "docs.python.org"

def test_dedup_sources():
    cands = [
        _cand("a", "https://www.qidian.com/book/1"),
        _cand("b", "https://www.qidian.com/book/2"),
        _cand("c", "https://www.qidian.com/rank"),
        _cand("d", "https://fanqienovel.com/rank"),
    ]
    sources = dedup_sources(cands)
    # qidian 3条算1个独立来源
    domains = [s["domain"] for s in sources]
    assert domains.count("qidian.com") == 1
    assert len(sources) == 2

def test_not_count_3_same_domain_as_3_sources():
    # DDG 3条同域不能说3来源
    cands = [
        _cand("a", "https://www.qidian.com/a"),
        _cand("b", "https://www.qidian.com/b"),
        _cand("c", "https://www.qidian.com/c"),
    ]
    sources = dedup_sources(cands)
    assert len(sources) == 1

def test_source_priority_official():
    assert deduce_source_type("https://www.qidian.com/book") == "官方"
    assert deduce_source_type("https://docs.python.org/3.14/whatsnew/3.14.html") == "官方"
    assert deduce_source_type("https://www.rfc-editor.org/rfc/rfc9110.html") == "官方"

def test_evidence_fact_vs_inference():
    # V2: 无原始页的 PASS 只能为 INFERENCE (0.6)，有结构化页才为 FACT 0.95
    cand = _cand("都市高武A", "https://qidian.com/book/1", snippet="连载中 321万字")
    verdict_pass = FilterVerdict(FilterResult.PASS, "符合")
    ev = build_evidence(cand, verdict_pass, claim="都市高武A")
    assert ev.evidence_type == "INFERENCE"
    assert ev.confidence == 0.6

    # 有结构化页的 PASS 为 FACT
    cand2 = Candidate(title="都市高武A", snippet="连载 321万字", url="https://www.qidian.com/book/1", metadata={"has_structured": True, "original_page": "连载 321万字 分类：都市高武 作者：xxx", "word_count": 3210000, "status": "连载", "category": "都市高武"})
    ev3 = build_evidence(cand2, verdict_pass, claim="都市高武A")
    assert ev3.evidence_type == "FACT"
    assert ev3.confidence == 0.95

    verdict_unknown = FilterVerdict(FilterResult.UNKNOWN, "未确认")
    ev2 = build_evidence(cand, verdict_unknown)
    assert ev2.evidence_type == "INFERENCE"
    assert ev2.confidence == 0.5

def test_evidence_opinion():
    cand = _cand("书A", "https://example.com", snippet="我认为它更适合市场")
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = build_evidence(cand, verdict)
    # 若 supporting 含"我认为"则为 OPINION
    assert ev.evidence_type == "OPINION"

def test_inference_not_fact():
    cand = _cand("都市高武", "https://example.com", snippet="根据多个页面判断属于都市高武")
    verdict_unknown = FilterVerdict(FilterResult.UNKNOWN, "未明确")
    ev = build_evidence(cand, verdict_unknown)
    assert ev.evidence_type != "FACT"

def test_count_independent_sources():
    from app.services.research.models import Evidence
    evidences = [
        Evidence("a", "https://qidian.com/a", "官方", "x", 0.9),
        Evidence("b", "https://qidian.com/b", "官方", "x", 0.9),
        Evidence("c", "https://fanqienovel.com/c", "官方", "x", 0.9),
    ]
    assert count_independent_sources(evidences) == 2

def test_evidence_has_url():
    cand = _cand("test", "https://example.com/page", snippet="事实文本")
    verdict = FilterVerdict(FilterResult.PASS, "ok", evidence="事实文本")
    ev = build_evidence(cand, verdict, claim="test claim")
    assert ev.source_url == "https://example.com/page"
    assert ev.claim == "test claim"

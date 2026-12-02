"""
Test: Structured Extractor V2 — title/author/platform/category/status/word_count
"""
import pytest
from app.services.research.structured_extractor import (
    extract_word_count, extract_status, extract_author, extract_category,
    extract_structured_metadata, canonical_platform, is_novel_task, is_novel_url
)

def test_word_count_extract():
    wc, txt = extract_word_count("本书 321.9万字 连载 都市")
    assert wc == 3219000
    assert "万字" in txt
    wc2, _ = extract_word_count("45.68万字")
    assert wc2 == 456800
    wc3, _ = extract_word_count("已完结 320万字")
    assert wc3 == 3200000

def test_word_count_none():
    wc, _ = extract_word_count("暂无信息")
    assert wc is None

def test_status_extract():
    assert extract_status("连载 ·  무료 321万字") == "连载"
    assert extract_status("完结 321万字") == "完结"
    assert extract_status("已完本") == "完结"
    assert extract_status("暂无") is None

def test_author_extract():
    assert extract_author("作者：不吃鱼粥") == "不吃鱼粥"
    assert extract_author("作者：辰东 更新") == "辰东"
    assert extract_author("无作者信息") is None

def test_category_extract():
    assert extract_category("分类：都市高武 小说") == "都市高武"
    assert extract_category("都市异能 文") == "都市异能"
    assert extract_category("高武世界 文") == "高武世界"

def test_platform():
    assert "起点" in canonical_platform("https://www.qidian.com/book/1")
    assert "番茄" in canonical_platform("https://fanqienovel.com/page/123")
    assert "起点" in canonical_platform("https://m.qidian.com/book/123")
    assert "七猫" in canonical_platform("https://www.qimao.com/shuku/1")

def test_structured_metadata_qidian():
    content = """
Title: 高武：肝成宇宙之主 小说在线阅读-首发起点中文网
作者：妖娆呀
分类：玄幻 · 高武世界
状态：完本
321.73 万字
连载 信息
"""
    meta = extract_structured_metadata("https://www.qidian.com/book/123", content, "高武：肝成宇宙之主")
    assert meta["word_count"] == 3217300
    assert meta["status"] == "完结" or meta["status"] == "连载"  # 文中同时出现，以最后为准
    assert meta["author"] == "妖娆呀"
    assert "起点" in meta["platform"]

def test_structured_metadata_fanqie():
    content = "Title: 都市高武世界 作者：欢喜人间 字数：194.69万字 状态：完结 分类：都市高武"
    meta = extract_structured_metadata("https://fanqienovel.com/page/123", content, "都市高武世界")
    assert meta["word_count"] == 1946900
    assert meta["status"] == "完结"
    assert "番茄" in meta["platform"]

def test_is_novel_task():
    assert is_novel_task("帮我找 5 本都市高武小说") is True
    assert is_novel_task("给我找起点榜单") is True
    assert is_novel_task("帮我确认AI Agent 2026") is False
    assert is_novel_task("比较 GPT Claude") is False
    assert is_novel_task("帮我查番茄小说男频都市") is True

def test_is_novel_url():
    assert is_novel_url("https://www.qidian.com/book/1") is True
    assert is_novel_url("https://fanqienovel.com/rank") is True
    assert is_novel_url("https://arxiv.org/abs/123") is False

def test_snippet_not_high_confidence_without_page():
    from app.services.research.models import Candidate, FilterResult, FilterVerdict
    from app.services.research.evidence import build_evidence
    cand = Candidate(title="都市高武A", snippet="连载 321万字", url="https://www.qidian.com/book/1")
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = build_evidence(cand, verdict)
    # 无原始页的 PASS 只能为 INFERENCE 0.6
    assert ev.evidence_type == "INFERENCE"
    assert ev.confidence == 0.6

def test_fact_with_structured_page():
    from app.services.research.models import Candidate, FilterResult, FilterVerdict
    from app.services.research.evidence import build_evidence
    cand = Candidate(title="都市高武A", snippet="都市高武", url="https://www.qidian.com/book/1", metadata={"has_structured": True, "original_page": "连载 321.9万字 作者：xxx 都市高武", "word_count": 3219000, "status": "连载", "category": "都市高武"})
    verdict = FilterVerdict(FilterResult.PASS, "符合")
    ev = build_evidence(cand, verdict)
    assert ev.evidence_type == "FACT"
    assert ev.confidence == 0.95
    assert "万字" in ev.supporting_text or "连载" in ev.supporting_text

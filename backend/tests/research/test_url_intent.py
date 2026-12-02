"""
Test: URL Intent Detector
"""
import pytest
from app.services.research.url_intent import is_url_intent, extract_urls

def test_extract_urls():
    urls = extract_urls("阅读这个网页： https://www.rfc-editor.org/rfc/rfc9110.html 告诉我")
    assert "https://www.rfc-editor.org/rfc/rfc9110.html" in urls

def test_url_intent_read_this_page():
    is_intent, urls = is_url_intent("阅读这个网页： https://www.rfc-editor.org/rfc/rfc9110.html 告诉我：1. 这个文档是什么 2. 最重要的 5 个要点")
    assert is_intent is True
    assert len(urls) == 1

def test_url_intent_official_source():
    is_intent, urls = is_url_intent("只参考 Python 官方来源。告诉我：Python 3.14 最重要的 5 个变化。官方资料：https://docs.python.org/3.14/whatsnew/3.14.html")
    assert is_intent is True
    assert "https://docs.python.org/3.14/whatsnew/3.14.html" in urls

def test_url_intent_generic_read():
    is_intent, urls = is_url_intent("帮我读一下这个网页 https://example.com")
    assert is_intent is True

def test_url_intent_no_url():
    is_intent, urls = is_url_intent("帮我找5本都市高武小说")
    assert is_intent is False
    assert urls == []

def test_url_intent_url_without_phrase():
    # 即使没有短语但 URL + 阅读/参考 语义也应识别
    is_intent, urls = is_url_intent("https://www.rfc-editor.org/rfc/rfc9110.html 这个文档是什么")
    assert is_intent is True

def test_url_intent_multiple_urls():
    text = "参考 https://a.com 和 https://b.com 对比"
    is_intent, urls = is_url_intent(text)
    assert len(urls) == 2
    assert is_intent is True

def test_url_intent_not_for_search():
    is_intent, urls = is_url_intent("帮我搜索一下 AI Agent 新闻")
    assert is_intent is False

def test_url_clean_strip_punct():
    urls = extract_urls("看这个链接 https://example.com。")
    assert urls[0] == "https://example.com"

def test_t17_exact_phrase():
    q = "阅读这个网页：\n\nhttps://www.rfc-editor.org/rfc/rfc9110.html\n\n告诉我：\n1. 这个文档是什么\n2. 最重要的 5 个要点\n3. 每个要点用自己的话解释"
    is_intent, urls = is_url_intent(q)
    assert is_intent is True

def test_t18_exact_phrase():
    q = "只参考 Python 官方来源。\n\n告诉我：\nPython 3.14 最重要的 5 个变化。\n\n官方资料：\nhttps://docs.python.org/3.14/whatsnew/3.14.html"
    is_intent, urls = is_url_intent(q)
    assert is_intent is True

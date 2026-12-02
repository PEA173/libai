# -*- coding: utf-8 -*-
"""T-463 · 强制联网（web_search=True）时梨侧先检索的单元口径。

断点背景（隔离实例实测）：内核原生 web_search 走厂商 Messages 检索通道，本部署没有
那条通道的有效凭据，工具直接回 HTTP 401 —— 于是「联网开着」却零来源。修法是把检索
收回梨侧（DDG+Bing 双源）先查一次，把真实标题+链接注入本轮。本文件钉住四件事：
  a. 中转链接必须还原成真实页面地址（否则回答里就是点开乱跳的假来源）；
  b. 非法来源照旧被过滤（宁缺勿错）；
  c. 检索失败/超时/0 条一律如实报「没搜到」，且注入块里**不许出现任何链接**；
  d. 证据块只追加、不改动用户原话与历史。
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.api import ai as ai_mod


def _result(title, url, snippet=""):
    return SimpleNamespace(title=title, url=url, snippet=snippet)


class _FakeService:
    def __init__(self, results=None, exc=None, delay=0.0):
        self._results = results or []
        self._exc = exc
        self._delay = delay
        self.calls = []

    async def search(self, query, max_results=8):
        self.calls.append((query, max_results))
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._exc:
            raise self._exc
        return self._results


def _patch(monkeypatch, service):
    import app.core.search_provider as sp
    monkeypatch.setattr(sp, "get_search_service", lambda: service)


def test_unwrap_duckduckgo_redirect():
    raw = ("//duckduckgo.com/l/?uddg=https%3A%2F%2Fbaike.baidu.com%2Fitem%2F%25E6%2596%2597"
           "&rut=abc123")
    # unquote 会把 percent-encoding 还原成明文（模型看到的就是能点开的真实地址）
    assert ai_mod._unwrap_search_url(raw) == "https://baike.baidu.com/item/斗"


def test_unwrap_keeps_plain_https_and_prefixes_scheme_less_host():
    assert ai_mod._unwrap_search_url("https://example.com/a?b=1") == "https://example.com/a?b=1"
    assert ai_mod._unwrap_search_url("//example.com/x") == "https://example.com/x"
    assert ai_mod._unwrap_search_url("") == ""


@pytest.mark.asyncio
async def test_forced_search_returns_real_sources(monkeypatch):
    svc = _FakeService([
        _result("斗破苍穹（百度百科）", "//duckduckgo.com/l/?uddg=https%3A%2F%2Fbaike.baidu.com%2Fitem%2F1", "简介"),
        _result("斗破苍穹在线", "https://tianyashuku.net/1615/"),
        _result("非法来源", "agent-reach"),
    ])
    _patch(monkeypatch, svc)
    sources, block = await ai_mod._forced_web_search("斗破苍穹")
    urls = [s["url"] for s in sources]
    assert urls == ["https://baike.baidu.com/item/1", "https://tianyashuku.net/1615/"]
    assert "agent-reach" not in block
    assert "https://baike.baidu.com/item/1" in block
    assert "引用纪律" in block
    assert svc.calls == [("斗破苍穹", ai_mod.FORCED_WEB_SEARCH_MAX_RESULTS)]


@pytest.mark.asyncio
async def test_forced_search_caps_result_count(monkeypatch):
    many = [_result("t%d" % i, "https://site%d.example.com/p" % i) for i in range(20)]
    _patch(monkeypatch, _FakeService(many))
    sources, _ = await ai_mod._forced_web_search("x")
    assert len(sources) == ai_mod.FORCED_WEB_SEARCH_MAX_RESULTS


@pytest.mark.asyncio
async def test_zero_results_says_not_found_and_gives_no_link(monkeypatch):
    _patch(monkeypatch, _FakeService([]))
    sources, block = await ai_mod._forced_web_search("闭环样书")
    assert sources == []
    assert "没有取到可用结果" in block
    assert "不要给出任何链接" in block
    assert "http" not in block


@pytest.mark.asyncio
async def test_search_failure_is_reported_as_not_found(monkeypatch):
    _patch(monkeypatch, _FakeService(exc=RuntimeError("boom")))
    sources, block = await ai_mod._forced_web_search("x")
    assert sources == []
    assert "没有取到可用结果" in block


@pytest.mark.asyncio
async def test_search_timeout_is_reported_as_not_found(monkeypatch):
    monkeypatch.setattr(ai_mod, "FORCED_WEB_SEARCH_TIMEOUT_S", 0.01)
    _patch(monkeypatch, _FakeService([_result("t", "https://a.example.com")], delay=0.2))
    sources, block = await ai_mod._forced_web_search("x")
    assert sources == []
    assert "没有取到可用结果" in block


def test_evidence_append_does_not_touch_history():
    msgs = [{"role": "user", "content": "现在几点"}]
    out = ai_mod._with_web_evidence(msgs, "【证据】")
    assert msgs == [{"role": "user", "content": "现在几点"}], "原消息被就地改动了"
    assert len(out) == 2 and out[-1]["role"] == "system"
    assert ai_mod._with_web_evidence(msgs, "") == msgs
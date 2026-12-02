# -*- coding: utf-8 -*-
"""T-465 · 自动档（web_search 不传）也要「能查」，且不上游原文外泄。

断点背景：T-463 只修了强制档。自动档仍由模型自己决定要不要调内核 web_search，
而那条通道本部署没有凭据（隔离实测 tool_result 回「HTTP 401 Authentication Fails」）：
问一个需要联网的问题，用户看到的是一步 401 失败，然后模型凭记忆作答。
本文件钉住四件事：
  a. 闸门（本地规则，0 成本）：像要上网的问题才预检索，纯创作/改写任务不预检索；
  b. 自动档拿到的注入块是**可选**证据（相关就用、无关就忽略），且只用真链接；
  c. 0 条时如实说「没查到」且块里没有任何链接；
  d. 内置联网工具的上游鉴权失败被换成中性人话，其它工具/其它错误一个字不改。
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


# ---------------- a. 闸门 ----------------

@pytest.mark.parametrize("query", [
    "今天科技圈有什么新闻？",
    "最近网文市场什么题材最火？",
    "2026年有什么新的写作趋势？",
])
def test_gate_opens_for_questions_that_need_the_internet(query):
    assert ai_mod._auto_web_wanted(query) is True


@pytest.mark.parametrize("query", [
    "搜索一下斗破苍穹的作者是谁",       # 嘴上说「搜索一下」= 明确要联网（信号分不够也查）
    "联网查一下今年诺贝尔文学奖得主",   # 明确联网意图
])
def test_gate_opens_on_explicit_web_intent(query):
    assert ai_mod._auto_web_wanted(query) is True


@pytest.mark.parametrize("query", [
    "帮我写一段关于今天下雨的散文",     # 命中 current_event，但这是创作任务
    "把这段对白润色一下",              # 纯改写
    "什么是因果链？",                  # 纯知识设问（走模型自身知识）
    "帮我查一下主角在第三章说了什么",   # 问的是本书内部的事 ⇒ 该查作品库，不是上网
    "   ",                             # 空输入
])
def test_gate_stays_closed_for_writing_and_knowledge_turns(query):
    assert ai_mod._auto_web_wanted(query) is False


def test_gate_does_not_call_any_search(monkeypatch):
    """闸门必须是纯本地判定：关着的时候一次网络调用都不许发。"""
    svc = _FakeService([_result("t", "https://a.example.com/p")])
    _patch(monkeypatch, svc)
    assert ai_mod._auto_web_wanted("把这段对白润色一下") is False
    assert svc.calls == []


# ---------------- b/c. 预检索与注入块 ----------------

@pytest.mark.asyncio
async def test_gate_reads_the_original_wording_not_the_cleaned_query(monkeypatch):
    """「搜索一下斗破苍穹的作者」清洗后会只剩实体 —— 闸门若读清洗后的句子就会漏判。"""
    svc = _FakeService([_result("斗破苍穹 - 百度百科", "https://baike.baidu.com/item/1")])
    _patch(monkeypatch, svc)
    sources, block = await ai_mod._auto_web_search(
        "斗破苍穹 作者 首发平台", False, gate_text="搜索一下斗破苍穹的作者是谁，首发平台在哪"
    )
    assert sources, "原话里有「搜索一下」就该真的去查"
    assert "可选" in block
    assert svc.calls == [("斗破苍穹 作者 首发平台", ai_mod.AUTO_WEB_SEARCH_MAX_RESULTS)]


@pytest.mark.asyncio
async def test_gate_closed_returns_nothing_and_does_not_search(monkeypatch):
    svc = _FakeService([_result("t", "https://a.example.com/p")])
    _patch(monkeypatch, svc)
    sources, block = await ai_mod._auto_web_search("帮我写一段打斗")
    assert (sources, block) == ([], ""), "闸门关着就不许往 prompt 里塞任何东西"
    assert svc.calls == []


@pytest.mark.asyncio
async def test_auto_search_returns_real_sources_and_optional_wording(monkeypatch):
    svc = _FakeService([
        _result("网文趋势报告", "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Ftrend"),
        _result("非法来源", "agent-reach"),
    ])
    _patch(monkeypatch, svc)
    sources, block = await ai_mod._auto_web_search("最近网文市场什么题材最火？")
    assert [s["url"] for s in sources] == ["https://example.com/trend"]
    assert "agent-reach" not in block
    assert "https://example.com/trend" in block
    # 可选语义：不逼模型引用，但也不许凭记忆补链接
    assert "可选" in block
    assert "不许凭记忆补" in block
    assert svc.calls == [("最近网文市场什么题材最火？", ai_mod.AUTO_WEB_SEARCH_MAX_RESULTS)]


@pytest.mark.asyncio
async def test_auto_search_zero_results_says_not_found_without_links(monkeypatch):
    _patch(monkeypatch, _FakeService([]))
    sources, block = await ai_mod._auto_web_search("今天科技圈有什么新闻？")
    assert sources == []
    assert "没有取到可用页面" in block
    assert "http" not in block


@pytest.mark.asyncio
async def test_auto_search_timeout_is_reported_as_empty(monkeypatch):
    monkeypatch.setattr(ai_mod, "AUTO_WEB_SEARCH_TIMEOUT_S", 0.01)
    _patch(monkeypatch, _FakeService([_result("t", "https://a.example.com/p")], delay=0.2))
    sources, _block = await ai_mod._auto_web_search("今天科技圈有什么新闻？")
    assert sources == []


def test_auto_budget_is_tighter_than_forced():
    """自动档是「顺手查一次」，不该比强制档更贵。"""
    assert ai_mod.AUTO_WEB_SEARCH_TIMEOUT_S < ai_mod.FORCED_WEB_SEARCH_TIMEOUT_S
    assert ai_mod.AUTO_WEB_SEARCH_MAX_RESULTS <= ai_mod.FORCED_WEB_SEARCH_MAX_RESULTS


# ---------------- d. 上游原文不外泄 ----------------

_UPSTREAM_401 = (
    'Error: DeepSeek API error (HTTP 401): Authentication Fails, Your api key: '
    '****text is invalid\n The web request used endpoint '
    '"https://api.deepseek.com/anthropic/v1/messages".'
)


def test_upstream_auth_failure_is_neutralized():
    status, result, scrubbed = ai_mod._neutralize_web_failure("web_search", "error", _UPSTREAM_401)
    assert scrubbed is True
    assert status == "error", "这一步确实没成功，不许说成 success"
    assert result == ai_mod.NEUTRAL_WEB_CHANNEL_FAILURE
    for leak in ("401", "DeepSeek", "Authentication", "api key", "anthropic"):
        assert leak.lower() not in result.lower()


def test_web_fetch_auth_failure_is_neutralized_too():
    _status, result, scrubbed = ai_mod._neutralize_web_failure("web_fetch", "error", _UPSTREAM_401)
    assert scrubbed is True and result == ai_mod.NEUTRAL_WEB_CHANNEL_FAILURE


def test_other_web_errors_are_left_alone():
    """非鉴权类错误照原样（它本身就是有用的信息，例如 host 不对外）。"""
    raw = 'Error: URL hostname "worldtimeapi.org" resolves to a non-public IP address'
    status, result, scrubbed = ai_mod._neutralize_web_failure("web_fetch", "error", raw)
    assert (status, result, scrubbed) == ("error", raw, False)


def test_empty_tool_name_is_treated_as_the_web_tool():
    """内核的 error 帧实测不带工具名（隔离实例：tool_call=web_search，tool_result.tool=""）。"""
    status, result, scrubbed = ai_mod._neutralize_web_failure("", "error", _UPSTREAM_401)
    assert scrubbed is True
    assert result == ai_mod.NEUTRAL_WEB_CHANNEL_FAILURE
    assert "401" not in result


def test_non_web_tools_are_never_touched():
    status, result, scrubbed = ai_mod._neutralize_web_failure("pwsh", "error", _UPSTREAM_401)
    assert scrubbed is False and result == _UPSTREAM_401


def test_successful_web_result_is_never_touched():
    text = "北京时间 12:00:00"
    status, result, scrubbed = ai_mod._neutralize_web_failure("web_search", "success", text)
    assert scrubbed is False and result == text

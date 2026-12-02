"""T-364：孵化对话的联网三态（自判 / 强制 / 关）—— 真的接到 prompt 上。

背景（用户原话）：「孵化和创作，没有联网功能吗？」核实到孵化面板那颗开关其实点了没用：
`AssistantRequest.web_search` 只有声明、全文件零引用，`web_evidence_block = ""` 写死。
本文件钉住修复后的三件事（真跑，不靠"源码看着像"）：

  ① 字段默认值 = None（自判），不是 False —— 否则「自判」被当成「关闭」；
  ② 强制档：本进程先检索，把**真实**来源（标题 + 链接）与引用要求拼进证据块；
  ③ 关闭档：给一条禁用联网的指令；检索失败/无结果时如实降级为空块，绝不编来源。

口径对齐全局：backend/app/api/ai.py:1889 web_flag（None / True / False）。
"""
import pytest


def test_web_search默认自判而不是关闭():
    from app.api.incubate import AssistantRequest

    req = AssistantRequest(stage="source", content="x", action="chat")
    # None = 自判（交给内核工具面），False = 明确关闭；两者绝不能混为一谈
    assert req.web_search is None


@pytest.mark.asyncio
async def test_强制档把真实来源拼进证据块(monkeypatch):
    from app.api import incubate as inc
    from app.services import local_browser_search as lbs

    async def fake_payload(query, **kwargs):
        assert query == "2026 年高武题材在榜趋势"
        assert kwargs.get("max_results") == 5
        return {
            "results": [
                {"title": "高武题材月度观察", "url": "https://example.com/a", "snippet": "本月新书 12 本"},
                {"title": "男频榜单说明", "url": "https://example.com/b", "snippet": "榜单口径"},
            ]
        }

    monkeypatch.setattr(lbs, "web_search_payload", fake_payload)

    block = await inc._forced_web_evidence("2026 年高武题材在榜趋势")

    assert "【联网检索结果】" in block
    assert "https://example.com/a" in block and "https://example.com/b" in block
    assert "高武题材月度观察" in block
    assert "必须引用" in block, "证据块要明确要求引用来源，否则模型会当参考悄悄用掉"
    assert block.count("https://") == 2


@pytest.mark.asyncio
async def test_检索无结果时不编来源(monkeypatch):
    from app.api import incubate as inc
    from app.services import local_browser_search as lbs

    async def empty_payload(query, **kwargs):
        return {"results": []}

    monkeypatch.setattr(lbs, "web_search_payload", empty_payload)
    assert await inc._forced_web_evidence("查不到的东西") == ""


@pytest.mark.asyncio
async def test_检索炸了也不影响这一轮对话(monkeypatch):
    from app.api import incubate as inc
    from app.services import local_browser_search as lbs

    async def boom(query, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(lbs, "web_search_payload", boom)
    # 降级成空块（不是抛出去）：检索挂了只该少一段来源，不该让整轮对话 502
    assert await inc._forced_web_evidence("随便问问") == ""


def test_关闭档的指令明确禁用联网工具():
    from app.api.incubate import _WEB_OFF_DIRECTIVE

    assert "【本轮联网已关闭】" in _WEB_OFF_DIRECTIVE
    for tool in ("web_search", "web_fetch", "reach_"):
        assert tool in _WEB_OFF_DIRECTIVE, "禁用的工具名要写全，模型才知道别去调"
    assert "不要编造来源" in _WEB_OFF_DIRECTIVE

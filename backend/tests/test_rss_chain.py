"""reach_rss_read 链路闭环回归 — feed_url 提取、序列化、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import rss_read
from app.api.ai import _is_minimal_context_request

def _extract_rss_url(msg: str) -> str:
    m = re.search(r'https?://\S+', msg)
    return m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_rss():
    assert _is_minimal_context_request("rss https://hnrss.org/frontpage") is True
    assert _is_minimal_context_request("读取 rss https://example.com/feed.xml") is True
    assert _is_minimal_context_request("订阅 rss https://example.com/rss") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，结合 rss") is False


def test_extract_rss_url():
    assert _extract_rss_url("rss https://hnrss.org/frontpage") == "https://hnrss.org/frontpage"
    assert _extract_rss_url("读取 rss https://example.com/feed.xml.") == "https://example.com/feed.xml"
    assert _extract_rss_url("rss 无链接") == ""


# ── rss_read 工具层 ─────────────────────────────────────

@pytest.mark.asyncio
async def test_rss_empty_url():
    result = await rss_read("")
    assert "[错误]" in result
    assert "不能为空" in result
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_rss_invalid_url():
    result = await rss_read("https://this-domain-should-not-exist-12345.invalid/rss")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 可能是错误或 feedparser 的无内容
    assert len(result) > 5


@pytest.mark.asyncio
async def test_rss_valid_feed():
    # 使用 HN RSS（稳定）
    result = await rss_read("https://hnrss.org/frontpage")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    if not result.startswith("[错误]"):
        # 成功时应含标题或链接
        assert "https://" in result or "http://" in result or "RSS源" in result


@pytest.mark.asyncio
async def test_rss_never_returns_empty_dict():
    for url in ["https://hnrss.org/frontpage", "https://example.com/feed.xml"]:
        res = await rss_read(url)
        assert res.strip() != "{}"
        assert res.strip() != ""


# ── 模拟 ai.py 流式 rss 分支序列化 ───────────────────────

@pytest.mark.asyncio
async def test_rss_branch_serialization_simulated():
    user_message = "rss https://hnrss.org/frontpage"
    m = re.search(r'https?://\S+', user_message)
    rss_url = m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""
    assert rss_url == "https://hnrss.org/frontpage"
    tool_start_args = {"feed_url": rss_url}
    assert tool_start_args["feed_url"] == "https://hnrss.org/frontpage"
    result = await rss_read(rss_url)
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": "rss_read", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": tool_start_args}
    assert tool_result["arguments"]["feed_url"] == rss_url
    if result and not result.startswith("[错误]"):
        kb_block = f"【RSS 内容】（来源: {rss_url}）\n{result[:12000]}"
        assert rss_url in kb_block
    else:
        kb_block = f"【RSS】（{result}）\n来源: {rss_url}\n（用户请求：“{user_message}”）"
        assert rss_url in kb_block
    source = {"type": "web", "url": rss_url, "title": "RSS"}
    assert source["type"] == "web"
    assert _is_minimal_context_request(user_message) is True
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out

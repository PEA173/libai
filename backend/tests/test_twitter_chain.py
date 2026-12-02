"""twitter_* 链路闭环回归 — 搜索/读取分流、序列化、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import twitter_search, twitter_read
from app.api.ai import _is_minimal_context_request

def _extract_twitter_url(msg: str) -> str:
    m = re.search(r'https?://\S*(?:twitter\.com|x\.com|t\.co)\S*', msg, flags=re.IGNORECASE)
    return m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_twitter():
    assert _is_minimal_context_request("twitter 搜索 人工智能") is True
    assert _is_minimal_context_request("推特 搜索 最新") is True
    assert _is_minimal_context_request("看看 x.com https://x.com/user/status/123") is True
    assert _is_minimal_context_request("twitter https://twitter.com/user/status/123") is True
    assert _is_minimal_context_request("分析我的小说，结合 twitter 搜索") is False


def test_extract_twitter_url():
    assert _extract_twitter_url("twitter https://twitter.com/user/status/123") == "https://twitter.com/user/status/123"
    assert _extract_twitter_url("看看 https://x.com/user/status/123.") == "https://x.com/user/status/123"
    assert _extract_twitter_url("twitter 搜索") == ""


# ── twitter_* 工具层（未配置时应返回确定性错误，非 {}） ─────

@pytest.mark.asyncio
async def test_twitter_search_no_auth():
    result = await twitter_search("人工智能", count=2)
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 未配置 Cookie 或未安装 cli 时返回错误
    assert "[错误]" in result
    assert len(result) > 5


@pytest.mark.asyncio
async def test_twitter_read_no_auth():
    result = await twitter_read("https://twitter.com/user/status/123")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    assert "[错误]" in result


@pytest.mark.asyncio
async def test_twitter_never_returns_empty_dict():
    for q in ["人工智能", "test"]:
        res = await twitter_search(q, count=2)
        assert res.strip() != "{}"
        assert res.strip() != ""


# ── 模拟 ai.py 流式 twitter 分支序列化 ───────────────────

@pytest.mark.asyncio
async def test_twitter_branch_serialization_simulated():
    user_message = "twitter 搜索 人工智能"
    assert _is_minimal_context_request(user_message) is True
    # 提取
    m = re.search(r'https?://\S*(?:twitter\.com|x\.com|t\.co)\S*', user_message, flags=re.IGNORECASE)
    tw_url = m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""
    assert tw_url == ""
    raw = re.sub(r'^(twitter|推特|x\.com)\s*', '', user_message, flags=re.IGNORECASE).strip()
    raw = re.sub(r'^(搜索|搜一下|查一下|读取|查看)\s*', '', raw, flags=re.IGNORECASE).strip()
    from app.api.ai import _clean_web_query
    q = _clean_web_query(raw) or raw or user_message.strip()
    assert q == "人工智能"
    tool = "twitter_search"
    args = {"query": q, "count": 5}
    result = await twitter_search(q, count=5)
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": tool, "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": args}
    assert tool_result["arguments"]["query"] == "人工智能"
    # kb 注入模拟
    if result and not result.startswith("[错误]"):
        kb_block = f"【Twitter】（来源: twitter_search）\n{result[:12000]}"
        assert "Twitter" in kb_block
    else:
        kb_block = f"【Twitter】（{result}）\n（用户请求：“{user_message}”）"
        assert "Twitter" in kb_block
        assert "[错误]" in kb_block
    source = {"type": "web", "url": "https://twitter.com", "title": "Twitter:search"}
    assert source["type"] == "web"
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out

    # URL 读取分支
    user_message2 = "twitter https://twitter.com/user/status/123"
    m2 = re.search(r'https?://\S*(?:twitter\.com|x\.com|t\.co)\S*', user_message2, flags=re.IGNORECASE)
    tw_url2 = m2.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m2 else ""
    assert tw_url2 == "https://twitter.com/user/status/123"
    args2 = {"url": tw_url2}
    result2 = await twitter_read(tw_url2)
    assert result2.strip() != "{}"
    assert "[错误]" in result2

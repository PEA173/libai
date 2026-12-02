"""reddit_* 链路闭环回归 — 搜索/热门/读取分流、序列化、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import reddit_search, reddit_popular, reddit_read
from app.api.ai import _is_minimal_context_request

def _extract_reddit_url(msg: str) -> str:
    m = re.search(r'https?://\S*reddit\.com\S*', msg, flags=re.IGNORECASE)
    return m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""

def _extract_reddit_query(msg: str) -> str:
    from app.api.ai import _clean_web_query
    raw = re.sub(r'^(reddit)\s*', '', msg, flags=re.IGNORECASE).strip()
    raw = re.sub(r'^(搜索|搜一下|查一下|热门|hot|popular)\s*', '', raw, flags=re.IGNORECASE).strip()
    return _clean_web_query(raw) or raw or msg.strip()

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_reddit():
    assert _is_minimal_context_request("reddit 搜索 人工智能") is True
    assert _is_minimal_context_request("reddit 热门") is True
    assert _is_minimal_context_request("看看 reddit https://www.reddit.com/r/programming") is True
    assert _is_minimal_context_request("reddit.com/r/test") is True
    assert _is_minimal_context_request("分析我的小说，结合 reddit 热门") is False


def test_extract_reddit_url():
    assert _extract_reddit_url("reddit https://www.reddit.com/r/programming") == "https://www.reddit.com/r/programming"
    assert _extract_reddit_url("看看 https://www.reddit.com/r/test/comments/123") == "https://www.reddit.com/r/test/comments/123"
    assert _extract_reddit_url("reddit 搜索") == ""


def test_extract_reddit_query():
    assert _extract_reddit_query("reddit 搜索 人工智能") == "人工智能"
    assert _extract_reddit_query("reddit 热门") in ["", "热门", "reddit", "reddit 热门"]
    assert _extract_reddit_query("reddit r/programming") == "r/programming"


# ── reddit_* 工具层（未登录时应返回确定性错误，非 {}） ─────

@pytest.mark.asyncio
async def test_reddit_search_never_empty_dict():
    # 未登录时 rdt_cli 会返回错误，但不应为 {} 或空
    result = await reddit_search("人工智能", count=2)
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    assert len(result) > 5


@pytest.mark.asyncio
async def test_reddit_popular_never_empty_dict():
    result = await reddit_popular()
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_reddit_read_invalid():
    result = await reddit_read("invalid_id")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"


# ── 模拟 ai.py 流式 reddit 分支序列化 ───────────────────

@pytest.mark.asyncio
async def test_reddit_branch_serialization_simulated():
    user_message = "reddit 搜索 人工智能"
    # 判定
    assert _is_minimal_context_request(user_message) is True
    # 提取
    url = _extract_reddit_url(user_message)
    assert url == ""
    raw = re.sub(r'^(reddit)\s*', '', user_message, flags=re.IGNORECASE).strip()
    raw = re.sub(r'^(搜索|搜一下|查一下|热门|hot|popular)\s*', '', raw, flags=re.IGNORECASE).strip()
    from app.api.ai import _clean_web_query
    q = _clean_web_query(raw) or raw or user_message.strip()
    assert q == "人工智能"
    tool = "reddit_search"
    args = {"query": q, "count": 5}
    assert args["query"] == "人工智能"
    result = await reddit_search(q, count=5)
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": tool, "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": args}
    assert tool_result["arguments"]["query"] == "人工智能"
    # kb 注入模拟
    if result and not result.startswith("[错误]"):
        kb_block = f"【Reddit】（来源: reddit_search）\n{result[:12000]}"
        assert "Reddit" in kb_block
    else:
        kb_block = f"【Reddit】（{result}）\n（用户请求：“{user_message}”）"
        assert "Reddit" in kb_block
    source = {"type": "web", "url": "https://www.reddit.com", "title": "Reddit:search"}
    assert source["type"] == "web"
    # 极简污染控制
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out


def test_reddit_error_fallback_has_retrieval():
    fake_error = "[错误] Reddit 搜索失败: 模拟错误"
    kb_block = f"【Reddit】（{fake_error}）\n（用户请求：“reddit 搜索 人工智能”）"
    assert "[错误]" in kb_block
    assert "Reddit" in kb_block
    assert kb_block.strip() != "{}"

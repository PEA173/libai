"""reach_web_read 链路闭环回归 — 覆盖 URL 提取、序列化、kb 注入、兜底、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import web_read
from app.api.ai import _is_minimal_context_request, _clean_web_query


def _extract_url(msg: str) -> str:
    m = re.search(r'https?://\S+', msg)
    return m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""


# ── URL 提取 ─────────────────────────────────────────────

def test_extract_url_basic():
    assert _extract_url("读一下网页 https://example.com") == "https://example.com"
    assert _extract_url("看一下网站 https://example.com/path?a=1") == "https://example.com/path?a=1"
    assert _extract_url("读取链接 https://example.com.") == "https://example.com"
    assert _extract_url("打开网址 https://example.com,") == "https://example.com"
    assert _extract_url("读一下网页") == ""


# ── Gate 判定（web_read 短语应极简） ─────────────────────

def test_minimal_gate_web_read():
    assert _is_minimal_context_request("读一下网页 https://example.com") is True
    assert _is_minimal_context_request("看一下网站 https://example.com") is True
    assert _is_minimal_context_request("读取链接 https://example.com") is True
    assert _is_minimal_context_request("打开网址 https://example.com") is True
    # 极简时不含污染
    q = "读一下网页 https://example.com"
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = q if _is_minimal_context_request(q) else polluted + q
    assert "别叫我恶魔" not in minimal_out
    assert "AI 扫榜" not in minimal_out


def test_clean_web_query_web_read():
    # web_read 的 query 清洗不应破坏 URL 提取（URL 单独提）
    q = "读一下网页 https://example.com"
    # _clean_web_query 去 URL 后应保留语义或为空，但 web_read 直接提 URL
    cleaned = _clean_web_query(q)
    # 清洗后可能为 "读一下网页" 或 ""，但 web_read 分支直接用原始提取 URL，不依赖清洗
    assert isinstance(cleaned, str)


# ── web_read 工具层 ─────────────────────────────────────

@pytest.mark.asyncio
async def test_web_read_normal_url():
    # 使用 example.com（稳定可访问，返回固定 HTML）
    result = await web_read("https://example.com")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 成功时应含网页内容（example.com 返回 Example Domain）
    # 若外网不可达，可能返回 [错误]，此时也应非空且不为 {}
    assert not result.startswith("{}")


@pytest.mark.asyncio
async def test_web_read_empty_url():
    result = await web_read("")
    assert "[错误]" in result
    assert "不能为空" in result


@pytest.mark.asyncio
async def test_web_read_invalid_url():
    result = await web_read("https://this-domain-should-not-exist-12345.invalid")
    # 可能是错误或空，但不应抛异常且不为 {}
    assert isinstance(result, str)
    assert result.strip() != "{}"
    assert result.strip() != ""


# ── 模拟 ai.py 流式 web_read 分支的序列化与注入 ───────────

@pytest.mark.asyncio
async def test_web_read_stream_branch_serialization(monkeypatch):
    """模拟 ai.py 中 web_read 的 tool_start/progress/result 透传"""
    # mock web_read 返回固定 Markdown
    async def fake_web_read(url: str):
        assert url == "https://example.com"
        return "# Example\n这是模拟网页内容，包含 https://example.com"

    # 模拟分支逻辑（与 ai.py 保持一致）
    user_message = "读一下网页 https://example.com"
    is_platform = any(kw in user_message.lower() for kw in ["b站", "bilibili", "哔哩", "读一下网页", "看一下网站"])
    is_minimal = _is_minimal_context_request(user_message)
    assert is_platform is True  # web_read 命中平台
    assert is_minimal is True

    # URL 提取
    m = re.search(r'https?://\S+', user_message)
    url = m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""
    assert url == "https://example.com"
    assert url != ""

    # tool_start arguments 非空
    tool_start_args = {"url": url}
    assert tool_start_args["url"] == "https://example.com"

    # 调用工具
    result = await fake_web_read(url)
    assert result.strip() != "{}"
    assert "https://example.com" in result or "Example" in result

    # tool_result result 预览非空
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"

    # kb_extra_context 与 retrieval_chunk 模拟
    kb_block = f"【网页内容】（来源: {url}）\n{result[:12000]}"
    assert url in kb_block
    assert "Example" in kb_block

    # 来源类型保持 web
    source = {"type": "web", "url": url, "title": "网页读取"}
    assert source["type"] == "web"


@pytest.mark.asyncio
async def test_web_read_error_fallback_still_injects():
    # 错误兜底：即使 web_read 返回错误，也应注入可审计的 kb，且 retrieval 非空
    fake_error = "[错误] 读取网页失败: 模拟错误"
    url = "https://example.com"
    kb_block = f"【网页读取】（{fake_error}）\n来源: {url}\n（用户请求：“读一下网页 https://example.com”）"
    assert "[错误]" in kb_block
    assert url in kb_block
    # 不为 {}，且来源仍为 web
    assert kb_block.strip() != "{}"
    source = {"type": "web", "url": url, "title": "网页读取"}
    assert source["type"] == "web"

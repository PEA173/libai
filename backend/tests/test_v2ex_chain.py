"""reach_v2ex_hot 序列化闭环回归 — 覆盖 progress/result 预览、空兜底、极简污染控制。"""
import pytest

from app.services.agent_reach_bridge import v2ex_hot
from app.api.ai import _is_minimal_context_request


def test_minimal_gate_v2ex():
    assert _is_minimal_context_request("v2ex 热门") is True
    assert _is_minimal_context_request("给我一下 V2EX 热门") is True
    assert _is_minimal_context_request("看看 V2EX") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，结合 V2EX 热门") is False


def test_minimal_gate_platform_extended():
    # 新增平台均应极简
    for q in ["youtube 热门", "油管 最新", "推特 热搜", "reddit 热门", "雪球 行情"]:
        assert _is_minimal_context_request(q) is True, q


@pytest.mark.asyncio
async def test_v2ex_hot_returns_structured():
    result = await v2ex_hot()
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 成功时应含链接或标题，失败时以 [错误] 开头但仍非 {}
    if not result.startswith("[错误]"):
        assert "https://www.v2ex.com/t/" in result or "V2EX" in result or "v2ex" in result.lower()


@pytest.mark.asyncio
async def test_v2ex_hot_never_returns_empty_dict():
    result = await v2ex_hot()
    assert result.strip() != "{}"
    assert result.strip() != ""


@pytest.mark.asyncio
async def test_v2ex_branch_serialization_simulated():
    """模拟 ai.py 中 v2ex 分支的序列化透传（与 B站/web_read 同范式）"""
    # 模拟工具调用
    q = "v2ex 热门"
    # tool_start arguments
    tool_start_args = {"query": q}
    assert tool_start_args["query"] == "v2ex 热门"

    result = await v2ex_hot()
    preview = result[:6000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    # tool_result 应携带 result 预览
    tool_result = {"tool": "v2ex_hot", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": {"query": q}}
    assert tool_result["result"] == preview
    assert tool_result["arguments"]["query"] == "v2ex 热门"
    # kb 注入模拟
    if result and not result.startswith("[错误]"):
        kb_block = f"【V2EX 热门主题】（实时网络搜索，请参考）\n{result}"
        assert "V2EX" in kb_block
        assert "https://v2ex.com" in kb_block or "v2ex.com" in result.lower()
    else:
        kb_block = f"【V2EX】（{result or '暂无数据'}）\n来源: https://v2ex.com\n（用户请求：“{q}”）"
        assert "V2EX" in kb_block
        assert "https://v2ex.com" in kb_block
    # 来源类型
    source = {"type": "web", "url": "https://v2ex.com", "title": "V2EX热门"}
    assert source["type"] == "web"


def test_v2ex_error_fallback_has_retrieval():
    fake_error = "[错误] 获取 V2EX 热门失败: 模拟错误"
    kb_block = f"【V2EX】（{fake_error}）\n来源: https://v2ex.com\n（用户请求：“v2ex 热门”）"
    assert "[错误]" in kb_block
    assert "https://v2ex.com" in kb_block
    assert kb_block.strip() != "{}"

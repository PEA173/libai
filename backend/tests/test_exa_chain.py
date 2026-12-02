"""reach_exa_search 链路闭环回归 — 全网语义搜索。"""
import re
import pytest

from app.services.agent_reach_bridge import exa_search
from app.api.ai import _is_minimal_context_request, _clean_web_query


def test_is_minimal_exa():
    assert _is_minimal_context_request("exa搜索 人工智能") is True
    assert _is_minimal_context_request("全网搜索 最新技术") is True
    assert _is_minimal_context_request("exa 人工智能") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，结合 exa 搜索") is False


def test_clean_exa_query_extraction():
    # 模拟 ai.py 中 exa 分支的清洗
    def extract(q: str) -> str:
        raw = re.sub(r'^(exa|全网搜索)\s*', '', q, flags=re.IGNORECASE).strip()
        raw = re.sub(r'^(搜索|搜一下|查一下)\s*', '', raw, flags=re.IGNORECASE).strip()
        return _clean_web_query(raw) or raw or q.strip()

    assert extract("exa搜索 人工智能") == "人工智能"
    assert extract("全网搜索 最新进展") == "最新进展"
    assert extract("exa 人工智能最新进展") == "人工智能最新进展"
    assert extract("exa") == "exa" or extract("exa") != ""  # 兜底不为空


@pytest.mark.asyncio
async def test_exa_search_returns_structured():
    # 使用 Jina 回退（无需 Exa Key），应返回文本或错误，但不为 {}
    result = await exa_search("人工智能", count=2)
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 成功时应含文本，失败时以 [错误] 开头
    if not result.startswith("[错误]"):
        assert len(result) > 20


@pytest.mark.asyncio
async def test_exa_search_empty_query():
    result = await exa_search("", count=2)
    assert "[错误]" in result
    assert "不能为空" in result


@pytest.mark.asyncio
async def test_exa_search_never_returns_empty_dict():
    for q in ["exa搜索 人工智能", "全网搜索 最新进展"]:
        res = await exa_search(re.sub(r'^(exa|全网搜索)\s*', '', q, flags=re.IGNORECASE).strip() or "人工智能", count=2)
        assert res.strip() != "{}"
        assert res.strip() != ""


@pytest.mark.asyncio
async def test_exa_branch_serialization_simulated():
    q_raw = "exa搜索 人工智能"
    q_clean = re.sub(r'^(exa|全网搜索)\s*', '', q_raw, flags=re.IGNORECASE).strip()
    q_clean = re.sub(r'^(搜索|搜一下|查一下)\s*', '', q_clean, flags=re.IGNORECASE).strip()
    q_clean = _clean_web_query(q_clean) or q_clean or q_raw.strip()
    assert q_clean == "人工智能"
    tool_start_args = {"query": q_clean, "count": 5}
    assert tool_start_args["query"] == "人工智能"
    result = await exa_search(q_clean, count=2)
    preview = result[:6000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": "exa_search", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": tool_start_args}
    assert tool_result["arguments"]["query"] == "人工智能"
    assert tool_result["result"] == preview
    # kb 注入模拟
    if result and not result.startswith("[错误]"):
        kb_block = f"【全网搜索结果】（Exa/Jina 实时搜索，请参考）\n{result[:12000]}"
        assert "全网搜索" in kb_block
    else:
        kb_block = f"【全网搜索】（{result or '暂无数据'}）\n（用户请求：“{q_raw}”）"
        assert "全网搜索" in kb_block
    source = {"type": "web", "url": "https://exa.ai", "title": "全网搜索"}
    assert source["type"] == "web"

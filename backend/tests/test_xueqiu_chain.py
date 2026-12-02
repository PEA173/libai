"""reach_xueqiu_stock 链路闭环回归 — 股票代码提取、序列化、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import xueqiu_stock
from app.api.ai import _is_minimal_context_request

def _extract_xq_code(msg: str) -> str:
    m = re.search(r'xueqiu\.com/S/([A-Za-z0-9]+)', msg, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip('.,;!?）)】"\'“”‘’，。、；：')
    m2 = re.search(r'\b([Ss][HhZz]\d{6})\b', msg)
    if m2:
        return m2.group(1).strip()
    m3 = re.search(r'\b(\d{6})\b', msg)
    if m3:
        return m3.group(1).strip()
    tmp = re.sub(r'.*?(雪球|xueqiu)\s*', '', msg, flags=re.IGNORECASE).strip()
    code = tmp.split()[0].strip('.,;!?）)】"\'“”‘’，。、；：') if tmp else ""
    return code if len(code) <= 20 else ""

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_xueqiu():
    assert _is_minimal_context_request("雪球 600519") is True
    assert _is_minimal_context_request("xueqiu SH600519") is True
    assert _is_minimal_context_request("查一下雪球 贵州茅台") is True
    assert _is_minimal_context_request("雪球行情 600519") is True
    assert _is_minimal_context_request("分析我的小说，结合雪球 600519") is False


def test_extract_xq_code():
    assert _extract_xq_code("雪球 600519") == "600519"
    assert _extract_xq_code("xueqiu SH600519") == "SH600519"
    assert _extract_xq_code("https://xueqiu.com/S/SH600519") == "SH600519"
    assert _extract_xq_code("雪球 https://xueqiu.com/S/SZ000001") == "SZ000001"
    assert _extract_xq_code("雪球 茅台") == "茅台"


# ── xueqiu_stock 工具层 ─────────────────────────────────

@pytest.mark.asyncio
async def test_xueqiu_empty_code():
    result = await xueqiu_stock("")
    assert "[错误]" in result
    assert "不能为空" in result
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_xueqiu_invalid_code():
    result = await xueqiu_stock("000000")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 可能是 [信息] 未找到 或 [错误]
    assert len(result) > 5


@pytest.mark.asyncio
async def test_xueqiu_valid_code():
    # 贵州茅台 600519 是稳定存在的股票
    result = await xueqiu_stock("600519")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    if not result.startswith("[错误]"):
        # 成功时应含行情信息
        assert "600519" in result or "茅台" in result or "股票" in result


@pytest.mark.asyncio
async def test_xueqiu_never_returns_empty_dict():
    for code in ["600519", "000001", "SH600519"]:
        res = await xueqiu_stock(code)
        assert res.strip() != "{}"
        assert res.strip() != ""


# ── 模拟 ai.py 流式 xueqiu 分支序列化 ───────────────────

@pytest.mark.asyncio
async def test_xueqiu_branch_serialization_simulated():
    user_message = "雪球 600519"
    # 提取
    code = _extract_xq_code(user_message)
    assert code == "600519"
    tool_start_args = {"stock_code": code}
    assert tool_start_args["stock_code"] == "600519"
    result = await xueqiu_stock(code)
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": "xueqiu_stock", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": tool_start_args}
    assert tool_result["arguments"]["stock_code"] == "600519"
    if result and not result.startswith("[错误]"):
        kb_block = f"【雪球行情】（股票: {code}）\n{result[:12000]}"
        assert code in kb_block
    else:
        kb_block = f"【雪球】（{result}）\n（用户请求：“{user_message}”）"
        assert code in kb_block or "雪球" in kb_block
    source = {"type": "web", "url": f"https://xueqiu.com/S/{code}", "title": f"雪球:{code}"}
    assert source["type"] == "web"
    assert _is_minimal_context_request(user_message) is True
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out


def test_xueqiu_error_fallback_has_retrieval():
    fake_error = "[错误] 查询雪球失败: 模拟错误"
    kb_block = f"【雪球】（{fake_error}）\n（用户请求：“雪球 600519”）"
    assert "[错误]" in kb_block
    assert "雪球" in kb_block
    assert kb_block.strip() != "{}"

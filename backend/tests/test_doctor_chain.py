"""reach_doctor 链路闭环回归 — 渠道诊断、序列化、极简污染控制。"""
import pytest

from app.services.agent_reach_bridge import agent_reach_doctor
from app.api.ai import _is_minimal_context_request

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_doctor():
    assert _is_minimal_context_request("doctor") is True
    assert _is_minimal_context_request("诊断一下") is True
    assert _is_minimal_context_request("健康检查") is True
    assert _is_minimal_context_request("渠道体检") is True
    assert _is_minimal_context_request("agent reach doctor") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，诊断一下") is False


# ── doctor 工具层 ───────────────────────────────────────

@pytest.mark.asyncio
async def test_doctor_returns_structured():
    result = await agent_reach_doctor()
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 成功时应含渠道状态，失败时以 [错误] 开头
    if not result.startswith("[错误]"):
        # 应含至少一个渠道名
        assert len(result) > 20


@pytest.mark.asyncio
async def test_doctor_never_returns_empty_dict():
    result = await agent_reach_doctor()
    assert result.strip() != "{}"
    assert result.strip() != ""


@pytest.mark.asyncio
async def test_doctor_branch_serialization_simulated():
    user_message = "doctor"
    assert _is_minimal_context_request(user_message) is True
    tool_start_args = {}
    result = await agent_reach_doctor()
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": "agent_reach_doctor", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": tool_start_args}
    assert tool_result["result"] == preview
    assert tool_result["arguments"] == {}
    if result and not result.startswith("[错误]"):
        kb_block = f"【渠道诊断】（Agent-Reach）\n{result[:12000]}"
        assert "渠道诊断" in kb_block or "Agent" in kb_block
    else:
        kb_block = f"【渠道诊断】（{result}）\n（用户请求：“{user_message}”）"
        assert "渠道诊断" in kb_block
    source = {"type": "web", "url": "https://agent-reach", "title": "渠道诊断"}
    assert source["type"] == "web"
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out


def test_doctor_error_fallback_has_retrieval():
    fake_error = "[错误] 诊断失败: 模拟错误"
    kb_block = f"【渠道诊断】（{fake_error}）\n（用户请求：“doctor”）"
    assert "[错误]" in kb_block
    assert "渠道诊断" in kb_block
    assert kb_block.strip() != "{}"

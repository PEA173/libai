"""
P1-1 子代理多轮通信与调用链实机存证测试用例
验证 _invoke_subagent 的多轮历史维持、调用链构建以及在 AgentAuditService 中的证据持久化。
"""
import pytest
from unittest.mock import AsyncMock, patch

from app.core.subagent_tools import _invoke_subagent, get_subagent_evidence_chain
from app.core.agent_audit import AgentAuditService


@pytest.fixture(autouse=True)
def clean_audit():
    AgentAuditService().clear()
    yield
    AgentAuditService().clear()


@pytest.mark.asyncio
async def test_subagent_single_turn_and_audit():
    """测试单轮子智能体调用及审计记录落地"""
    fake_reply = {"content": "去AI味审查通过，建议删减末段论文腔比喻。"}
    with patch("app.core.llm_helper.call_llm", new=AsyncMock(return_value=fake_reply)):
        res = await _invoke_subagent(
            role="review_de_ai",
            task="请检查这段文本的AI味",
            context="他蓦然回首，这不仅是一场胜利，更是灵魂的涤荡。",
            child_session_id="sub-test-01",
        )

        assert res["success"] is True
        assert res["subagent"] == "review_de_ai"
        assert res["child_session_id"] == "sub-test-01"
        assert "去AI味审查通过" in res["result"]
        assert res["turns"] == 1
        assert len(res["call_chain"]) == 2  # user + assistant

        # 验证审计证据链
        evidence = get_subagent_evidence_chain("sub-test-01")
        assert len(evidence) == 1
        record = evidence[0]
        assert record["event_type"] == "subagent_collaboration"
        assert record["command_type"] == "review_de_ai"
        assert record["command_id"] == "sub-test-01"
        assert record["success"] is True
        assert record["turns"] == 1
        assert len(record["extra"]["call_chain"]) == 2


@pytest.mark.asyncio
async def test_subagent_multi_turn_history_chain():
    """测试多轮子智能体对话链维持与累积"""
    fake_reply_1 = {"content": "角色人设初版：冷酷剑客，内心渴望亲情。"}
    fake_reply_2 = {"content": "补充细节：口头禅是'剑不染无名之血'，遇到小孩会别扭地送糖。"}

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=[fake_reply_1, fake_reply_2])):
        # 第一轮
        res1 = await _invoke_subagent(
            role="character_advisor",
            task="设计主角林寒的性格矛盾点",
            child_session_id="sub-chain-01",
        )
        assert res1["success"] is True
        assert res1["turns"] == 1

        # 第二轮：继承第一轮的 call_chain
        res2 = await _invoke_subagent(
            role="character_advisor",
            task="为这个性格增加两句具体的日常反差细节和口头禅",
            history=res1["call_chain"],
            child_session_id="sub-chain-01",
        )
        assert res2["success"] is True
        assert res2["turns"] == 2
        assert len(res2["call_chain"]) == 4  # 2 user + 2 assistant
        assert "补充细节" in res2["result"]

        # 验证证据链审计中保存了最新完整调用链
        evidence = get_subagent_evidence_chain("sub-chain-01")
        assert len(evidence) == 2
        # 最新的在最前
        latest_record = evidence[0]
        assert latest_record["turns"] == 2
        assert len(latest_record["extra"]["call_chain"]) == 4


@pytest.mark.asyncio
async def test_subagent_error_audit_recording():
    """测试子智能体执行异常时的审计捕获"""
    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=RuntimeError("网络连接超时"))):
        res = await _invoke_subagent(
            role="world_architect",
            task="推演战力等级自洽性",
            child_session_id="sub-err-01",
        )
        assert res["success"] is False
        assert "网络连接超时" in res["error"]

        evidence = get_subagent_evidence_chain("sub-err-01")
        assert len(evidence) == 1
        record = evidence[0]
        assert record["success"] is False
        assert "网络连接超时" in record["error"]

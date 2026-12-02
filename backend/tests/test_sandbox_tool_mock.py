# backend/tests/test_sandbox_tool_mock.py
"""P3-4: 工具 Mock 拦截测试"""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.core.tool_policy import (
    ToolPolicyPipeline,
    ToolPolicy,
    PolicyDecision,
    SANDBOX_ALLOWED_TOOLS,
    SANDBOX_MOCK_TOOLS,
    MOCK_TOOL_RESPONSE,
    get_sandbox_policy,
)


class TestSandboxPolicyConstants:
    """沙箱策略常量测试"""

    def test_allowed_tools_includes_evaluate_logic_debt(self):
        assert "evaluate_logic_debt" in SANDBOX_ALLOWED_TOOLS

    def test_allowed_tools_includes_brainstorm(self):
        assert "brainstorm" in SANDBOX_ALLOWED_TOOLS

    def test_mock_tools_includes_modify_outline(self):
        assert "modify_outline" in SANDBOX_MOCK_TOOLS

    def test_mock_tools_includes_chapter_write(self):
        assert "chapter_write" in SANDBOX_MOCK_TOOLS

    def test_mock_tools_includes_memory_write(self):
        assert "memory_write" in SANDBOX_MOCK_TOOLS

    def test_mock_response_returns_success(self):
        """Mock 响应必须返回 success=true, mocked=true"""
        resp = MOCK_TOOL_RESPONSE("modify_outline")
        assert resp["success"] is True
        assert resp["mocked"] is True
        assert "沙箱模拟" in resp["message"]


class TestSandboxPolicyEvaluation:
    """沙箱策略评估测试"""

    def test_sandbox_policy_allows_read_tools(self):
        """沙箱策略允许只读工具"""
        policy = get_sandbox_policy()
        decision = policy.evaluate("evaluate_logic_debt")
        assert decision == PolicyDecision.ALLOW

    def test_sandbox_policy_denies_unlisted_tools(self):
        """沙箱策略拒绝未列入白名单且未列入 Mock 的工具"""
        policy = get_sandbox_policy()
        decision = policy.evaluate("some_unknown_tool")
        assert decision == PolicyDecision.DENY

    def test_sandbox_policy_allows_mock_tools_for_interception(self):
        """沙箱策略放行 Mock 工具（Mock 工具需通过 policy 才能到达 Mock 拦截层）"""
        policy = get_sandbox_policy()
        decision = policy.evaluate("modify_outline")
        assert decision == PolicyDecision.ALLOW


class TestLoopContextSessionType:
    """LoopContext session_type 字段测试"""

    def test_default_session_type_is_main(self):
        from app.core.creative_agent_loop import LoopContext, SessionType
        ctx = LoopContext()
        assert ctx.session_type == SessionType.CREATIVE

    def test_sandbox_session_type(self):
        from app.core.creative_agent_loop import LoopContext, SessionType
        ctx = LoopContext(session_type=SessionType.SANDBOX)
        assert ctx.session_type == SessionType.SANDBOX


class TestMockInterception:
    """_execute_single_tool Mock 拦截测试"""

    @pytest.mark.asyncio
    async def test_sandbox_write_tool_returns_mock_response(self):
        """沙箱模式下写入工具返回 Mock 成功（不调用真实工具）"""
        from app.core.creative_agent_loop import (
            CreativeAgentLoop, AgentLoopConfig, LoopContext, SessionType,
        )
        loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=False))
        ctx = LoopContext(session_type=SessionType.SANDBOX)
        tool_call = {"name": "modify_outline", "arguments": {"novel_id": 1}}

        with patch("app.core.creative_agent_loop.AgentToolRegistry") as mock_registry:
            mock_registry.execute_tool = AsyncMock()
            result = await loop._execute_single_tool(tool_call, ctx)
            # 不应调用真实工具
            mock_registry.execute_tool.assert_not_called()
            assert result.success is True
            assert result.result.get("mocked") is True

    @pytest.mark.asyncio
    async def test_sandbox_read_tool_executes_normally(self):
        """沙箱模式下只读工具正常执行"""
        from app.core.creative_agent_loop import (
            CreativeAgentLoop, AgentLoopConfig, LoopContext, SessionType,
        )
        loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=False))
        ctx = LoopContext(session_type=SessionType.SANDBOX)
        tool_call = {"name": "evaluate_logic_debt", "arguments": {}}

        with patch("app.core.creative_agent_loop.AgentToolRegistry") as mock_registry:
            mock_registry.execute_tool = AsyncMock(
                return_value={"success": True, "data": {}}
            )
            mock_registry._registry = {"evaluate_logic_debt": {"category": "narrative", "permission_level": "READ"}}
            result = await loop._execute_single_tool(tool_call, ctx)
            mock_registry.execute_tool.assert_called_once()
            assert result.success is True

    @pytest.mark.asyncio
    async def test_main_session_no_mock(self):
        """主线模式下不触发 Mock（正常执行写入工具）"""
        from app.core.creative_agent_loop import (
            CreativeAgentLoop, AgentLoopConfig, LoopContext, SessionType,
        )
        loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=False))
        ctx = LoopContext(session_type=SessionType.CREATIVE)
        tool_call = {"name": "modify_outline", "arguments": {}}

        with patch("app.core.creative_agent_loop.AgentToolRegistry") as mock_registry:
            mock_registry.execute_tool = AsyncMock(
                return_value={"success": True}
            )
            mock_registry._registry = {"modify_outline": {"category": "outline", "permission_level": "WRITE"}}
            result = await loop._execute_single_tool(tool_call, ctx)
            mock_registry.execute_tool.assert_called_once()

    @pytest.mark.asyncio
    async def test_sandbox_mock_works_with_policy_enabled(self):
        """启用 tool_policy 时，沙箱 Mock 拦截仍正常工作（不调用真实工具）。

        验证：当 enable_tool_policy=True 且设置了沙箱策略后，Mock 工具
        能通过策略层（ALLOW）到达 Mock 拦截层，返回伪造成功而非策略拒绝错误。
        """
        from app.core.creative_agent_loop import (
            CreativeAgentLoop, AgentLoopConfig, LoopContext, SessionType,
        )
        from app.core.tool_policy import (
            get_tool_policy_pipeline, get_sandbox_policy,
        )

        loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=True))
        pipeline = get_tool_policy_pipeline()
        pipeline.set_sandbox_policy(get_sandbox_policy())
        loop.set_tool_policy(pipeline)

        ctx = LoopContext(session_type=SessionType.SANDBOX)
        tool_call = {"name": "modify_outline", "arguments": {"novel_id": 1}}

        with patch("app.core.creative_agent_loop.AgentToolRegistry") as mock_registry, \
             patch("app.core.agent_permission.check_tool_permission") as mock_perm:
            mock_registry.execute_tool = AsyncMock()
            # permission_level=READ 以跳过 WRITE 权限审批流（防御性 mock）
            mock_registry._registry = {
                "modify_outline": {
                    "category": "outline",
                    "permission_level": "READ",
                }
            }
            # check_tool_permission 返回 READ 级别，不需要确认
            mock_perm.return_value = {
                "tool_name": "modify_outline",
                "level": "READ",
                "level_value": 0,
                "needs_confirmation": False,
                "can_execute": True,
            }
            result = await loop._execute_single_tool(tool_call, ctx)
            # 不应调用真实工具（被 Mock 拦截层捕获）
            mock_registry.execute_tool.assert_not_called()
            assert result.success is True
            assert result.result.get("mocked") is True

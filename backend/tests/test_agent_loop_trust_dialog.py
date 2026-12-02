# backend/tests/test_agent_loop_trust_dialog.py
"""P1A-3: Agent Loop 接入 TrustDialog 审批流 — 单元测试

验证 AgentToolRegistry 的新增能力：
  1. register_tool 支持 permission_level 参数（READ/WRITE）
  2. execute_tool 支持 preview_mode 参数（仅对声明了 preview_mode 形参的工具生效）
  3. 正常执行路径不受 preview_mode 默认值影响
"""
import pytest
from unittest.mock import AsyncMock, patch
from app.core.trust_dialog import trust_dialog_manager, DialogState
from app.core.diff_generator import generate_diff


@pytest.mark.asyncio
async def test_write_tool_triggers_trust_dialog():
    """WRITE 级工具应触发审批流"""
    from app.core.agent_tool_registry import AgentToolRegistry

    async def mock_edit_tool(text, preview_mode=False):
        if preview_mode:
            return {"diff": generate_diff("old", "new", "测试修改").model_dump()}
        return {"applied": True}

    AgentToolRegistry.register_tool(
        name="test.edit",
        description="测试编辑工具",
        func=mock_edit_tool,
        schema={"type": "object", "properties": {"text": {"type": "string"}}},
        permission_level="WRITE",
    )

    # 验证工具注册正确
    assert AgentToolRegistry._registry["test.edit"]["permission_level"] == "WRITE"

    # 验证 preview 模式返回 diff
    result = await AgentToolRegistry.execute_tool("test.edit", {"text": "test"}, preview_mode=True)
    assert result["success"]
    assert "diff" in result["data"]


@pytest.mark.asyncio
async def test_read_tool_preview_mode_returns_error():
    """READ 级工具不支持预览模式"""
    from app.core.agent_tool_registry import AgentToolRegistry

    async def mock_read_tool(query):
        return {"result": "data"}

    AgentToolRegistry.register_tool(
        name="test.read",
        description="测试只读工具",
        func=mock_read_tool,
        schema={"type": "object", "properties": {"query": {"type": "string"}}},
        permission_level="READ",
    )

    # READ 工具没有 preview_mode 参数，应返回错误
    result = await AgentToolRegistry.execute_tool("test.read", {"query": "test"}, preview_mode=True)
    assert not result["success"]
    assert "预览" in result["error"]


@pytest.mark.asyncio
async def test_normal_execution_unaffected():
    """正常执行不受 preview_mode 影响"""
    from app.core.agent_tool_registry import AgentToolRegistry

    async def mock_simple_tool(text):
        return {"echo": text}

    AgentToolRegistry.register_tool(
        name="test.simple",
        description="简单工具",
        func=mock_simple_tool,
        schema={"type": "object", "properties": {"text": {"type": "string"}}},
    )

    # 默认 permission_level 应为 READ
    assert AgentToolRegistry._registry["test.simple"]["permission_level"] == "READ"

    # 正常调用
    result = await AgentToolRegistry.execute_tool("test.simple", {"text": "hello"})
    assert result["success"]
    assert result["data"]["echo"] == "hello"

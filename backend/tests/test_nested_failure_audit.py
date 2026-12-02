"""
测试统一工具失败语义提取与嵌套失败审计
验证：
1. extract_tool_failure 准确识别顶层、嵌套、虚假成功包装等多种失败形态
2. AgentToolRegistry.execute_tool 杜绝把底层失败包装为 top-level success=True
3. execute_and_audit 遇到底层/嵌套失败时，向 tool_audit_log 真实写入 success=False
4. 正常成功工具调用不受任何影响，保持原有 success=True 语义
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.agent_runtime import (
    extract_tool_failure,
    execute_and_audit,
    ToolCallResult,
    ToolExecutionStatus,
)
from app.core.agent_tool_registry import AgentToolRegistry


def test_extract_tool_failure_patterns():
    # 1. 非 dict 返回值
    assert extract_tool_failure(None) == (False, None)
    assert extract_tool_failure("success") == (False, None)
    assert extract_tool_failure([1, 2, 3]) == (False, None)

    # 2. 显式顶层失败
    is_f, err = extract_tool_failure({"success": False, "error": "操作失败"})
    assert is_f is True
    assert err == "操作失败"

    is_f, err = extract_tool_failure({"status": "failed", "message": "步骤超时"})
    assert is_f is True
    assert err == "步骤超时"

    is_f, err = extract_tool_failure({"status": "error", "error": "执行异常"})
    assert is_f is True
    assert err == "执行异常"

    is_f, err = extract_tool_failure({"code": 400, "message": "参数非法"})
    assert is_f is True
    assert err == "参数非法"

    # 3. 核心修复场景：外层包装 success=True，但内层 data 返回失败（历史 732-737 号记录根因）
    is_f, err = extract_tool_failure({
        "success": True,
        "data": {
            "success": False,
            "error": "当前无活动前端客户端连接，动作无法派发"
        }
    })
    assert is_f is True
    assert err == "当前无活动前端客户端连接，动作无法派发"

    # 4. 嵌套 payload 失败
    is_f, err = extract_tool_failure({
        "payload": {
            "status": "failed",
            "error": "载荷执行未通过"
        }
    })
    assert is_f is True
    assert err == "载荷执行未通过"

    # 5. 顶层有 error 且非 success=True
    is_f, err = extract_tool_failure({"error": "未授权访问"})
    assert is_f is True
    assert err == "未授权访问"

    # 6. 正常业务数据返回（绝对不误判为失败）
    assert extract_tool_failure({"success": True, "data": {"id": 1, "name": "林凡"}}) == (False, None)
    assert extract_tool_failure({"items": ["第一章", "第二章"], "total": 2}) == (False, None)
    assert extract_tool_failure({"characters": []}) == (False, None)


@pytest.mark.asyncio
async def test_agent_tool_registry_does_not_wrap_inner_failure():
    """验证：当底层工具函数返回失败字典时，execute_tool 不再虚假包裹为 success=True"""
    dummy_fail_tool = "test_dummy_failure_tool"
    dummy_success_tool = "test_dummy_success_tool"

    def fail_fn(**kwargs):
        return {"success": False, "error": "当前无活动前端客户端连接，动作无法派发"}

    def success_fn(**kwargs):
        return {"id": 101, "name": "测试角色"}

    AgentToolRegistry.register_tool(
        name=dummy_fail_tool,
        func=fail_fn,
        description="测试失败工具",
        schema={},
        category="test",
        permission_level="WRITE",
    )
    AgentToolRegistry.register_tool(
        name=dummy_success_tool,
        func=success_fn,
        description="测试成功工具",
        schema={},
        category="test",
        permission_level="WRITE",
    )

    try:
        # 1. 失败工具执行结果必须为 success=False
        res_fail = await AgentToolRegistry.execute_tool(dummy_fail_tool, {})
        assert res_fail.get("success") is False
        assert "无活动前端客户端连接" in res_fail.get("error", "")

        # 2. 成功工具执行结果必须为 success=True
        res_succ = await AgentToolRegistry.execute_tool(dummy_success_tool, {})
        assert res_succ.get("success") is True
        assert res_succ.get("data", {}).get("name") == "测试角色"
    finally:
        AgentToolRegistry._registry.pop(dummy_fail_tool, None)
        AgentToolRegistry._registry.pop(dummy_success_tool, None)


@pytest.mark.asyncio
async def test_execute_and_audit_records_nested_failure():
    """验证：execute_and_audit 在捕获到底层工具失败时，真实写入 success=False 审计"""
    mock_registry = MagicMock()
    # 模拟返回外层包装或内层失败的结果
    mock_registry.execute_tool = AsyncMock(return_value={
        "success": False,
        "error": "当前无活动前端客户端连接，动作无法派发",
        "tool": "ui.action"
    })

    ctx = MagicMock()
    ctx.tool_errors = 0
    ctx.session_id = "test_session_audit"
    ctx.novel_id = 99

    with patch("app.core.agent_runtime.audit_tool_call", new_callable=AsyncMock) as mock_audit:
        result: ToolCallResult = await execute_and_audit(
            tool_call={"name": "ui.action", "arguments": {"action": "click"}},
            ctx=ctx,
            registry=mock_registry,
            permission_level="WRITE",
        )

        # 断言 ToolCallResult 状态为显式失败
        assert result.success is False
        assert "无活动前端客户端连接" in result.error
        assert result.status == ToolExecutionStatus.COMPLETED

        # 断言审计调用真实记录了 success=False
        assert mock_audit.called
        call_kwargs = mock_audit.call_args.kwargs
        assert call_kwargs["tool_name"] == "ui.action"
        assert call_kwargs["success"] is False
        assert "无活动前端客户端连接" in call_kwargs["error"]


@pytest.mark.asyncio
async def test_execute_and_audit_records_success_for_valid_tool():
    """验证：execute_and_audit 正常调用工具时，真实写入 success=True 审计"""
    mock_registry = MagicMock()
    mock_registry.execute_tool = AsyncMock(return_value={
        "success": True,
        "data": {"id": 1, "name": "主角"}
    })

    ctx = MagicMock()
    ctx.tool_errors = 0
    ctx.session_id = "test_session_ok"
    ctx.novel_id = 1

    with patch("app.core.agent_runtime.audit_tool_call", new_callable=AsyncMock) as mock_audit:
        result: ToolCallResult = await execute_and_audit(
            tool_call={"name": "character.get", "arguments": {"id": 1}},
            ctx=ctx,
            registry=mock_registry,
            permission_level="READ",
        )

        assert result.success is True
        assert result.error is None
        assert mock_audit.called
        call_kwargs = mock_audit.call_args.kwargs
        assert call_kwargs["tool_name"] == "character.get"
        assert call_kwargs["success"] is True

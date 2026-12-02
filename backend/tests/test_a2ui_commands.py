# backend/tests/test_a2ui_commands.py
import pytest
from app.core.a2ui_commands import A2UIType, A2UICommand, a2ui_emit


def test_a2ui_type_enum():
    """应有 5 种 A2UI 命令类型"""
    assert len(A2UIType) == 5
    assert A2UIType.HIGHLIGHT_NODES in A2UIType
    assert A2UIType.DRAW_CONNECTION in A2UIType
    assert A2UIType.EXPAND_PANEL in A2UIType
    assert A2UIType.NAVIGATE_VIEW in A2UIType
    assert A2UIType.SHOW_NOTIFICATION in A2UIType


def test_a2ui_command_defaults():
    """A2UICommand 应有合理默认值"""
    cmd = A2UICommand(a2ui_type=A2UIType.HIGHLIGHT_NODES)
    assert cmd.node_ids == []
    assert cmd.color == "#f85149"
    assert cmd.duration_ms == 3000


def test_a2ui_command_serialization():
    """A2UICommand 应可序列化为 dict"""
    cmd = A2UICommand(
        a2ui_type=A2UIType.HIGHLIGHT_NODES,
        node_ids=[1, 3, 5],
        color="#7c5cfc",
        duration_ms=5000,
    )
    data = cmd.model_dump()
    assert data["a2ui_type"] == "highlight_nodes"
    assert data["node_ids"] == [1, 3, 5]
    assert data["color"] == "#7c5cfc"


@pytest.mark.asyncio
async def test_a2ui_emit_invalid_type():
    """无效 A2UI 类型应返回错误"""
    result = await a2ui_emit(a2ui_type="invalid_type")
    assert not result["success"]
    assert "未知" in result["error"]


@pytest.mark.asyncio
async def test_a2ui_emit_invalid_node_ids():
    """无效 node_ids 应返回错误"""
    result = await a2ui_emit(a2ui_type="highlight_nodes", node_ids="abc,def")
    assert not result["success"]
    assert "格式错误" in result["error"]


@pytest.mark.asyncio
async def test_a2ui_emit_valid_node_ids():
    """有效的 node_ids 应正确解析"""
    # 这个测试会尝试发送，可能失败（没有 WebSocket 连接），但 node_ids 解析应成功
    result = await a2ui_emit(a2ui_type="highlight_nodes", node_ids="1, 3, 5")
    # 成功或失败取决于 WebSocket 连接，但不应是 "格式错误"
    assert "格式错误" not in result.get("error", "")

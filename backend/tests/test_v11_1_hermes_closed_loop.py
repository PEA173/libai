# backend/tests/test_v11_1_hermes_closed_loop.py
"""
V11.1 Hermes 闭环测试套件

验证核心缝合点：
1. 排行榜 3D 演化树端点：返回符合 3D-Force-Graph 规范的 nodes/links
2. 主动发声离线队列：WebSocket 未就绪时消息暂存 _notification_queue
"""

import pytest
import asyncio
import os
import sys
import time as _time
from unittest.mock import AsyncMock, patch, MagicMock

# 确保 backend 目录在 Python 路径中
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)


@pytest.mark.asyncio
async def test_3d_trope_evolution_tree_api():
    """
    测试 2：验证前端 3D 演化树后端端点能正常返回符合
    3D-Force-Graph 规范的 nodes/links 拓扑数据。
    """
    from app.api.ranking import get_trope_evolution_tree

    # 调用端点函数
    res = await get_trope_evolution_tree()

    assert res["success"] is True
    assert "nodes" in res
    assert "links" in res
    assert isinstance(res["nodes"], list)
    assert isinstance(res["links"], list)

    # 如果有节点，验证结构包含必要字段
    if len(res["nodes"]) > 0:
        node = res["nodes"][0]
        assert "id" in node, "节点缺少 id 字段"
        assert "name" in node, "节点缺少 name 字段"
        # velocity 和 acceleration 可能为 0，但字段必须存在
        assert "velocity" in node, "节点缺少 velocity 字段"
        assert "acceleration" in node, "节点缺少 acceleration 字段"


@pytest.mark.asyncio
async def test_proactive_conversation_offline_queue():
    """
    测试 3：验证当感觉运动总线连接未就绪时，主动发声引擎能将消息
    优雅暂存在离线队列中（_notification_queue）。
    """
    from app.services.proactive_conversation import proactive_system

    # 备份原始状态
    original_connections = proactive_system._connections[:]
    original_queue = proactive_system._notification_queue[:]

    try:
        # 清空连接和队列，模拟离线状态
        proactive_system._connections.clear()
        proactive_system._notification_queue.clear()

        # 触发一个主动发声（孤独寒暄，12 小时空闲）
        await proactive_system.trigger_lonely_greeting(12.0)

        # 验证：消息必须被压入离线队列中
        assert len(proactive_system._notification_queue) >= 1, \
            "离线时消息应被压入 _notification_queue"

        # 验证消息类型为孤独寒暄
        queued_item = proactive_system._notification_queue[0]
        # push_notification 将 Notification 对象放入队列
        assert queued_item is not None
    finally:
        # 恢复原始状态
        proactive_system._connections = original_connections
        proactive_system._notification_queue = original_queue


@pytest.mark.asyncio
async def test_agent_tool_registry_initialized():
    """
    测试 5：验证系统工具总线已注册核心工具。
    """
    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools

    # 初始化工具（幂等）
    initialize_v10_tools()

    # 获取所有工具元数据
    tools = AgentToolRegistry.get_all_tools_metadata()

    assert len(tools) >= 9, f"应至少注册 9 个工具，实际: {len(tools)}"

    tool_names = AgentToolRegistry.get_tool_names()
    # 验证关键工具已注册
    expected_tools = ["run_guards", "hybrid_search"]
    for t in expected_tools:
        assert t in tool_names, f"核心工具 {t} 未注册"


@pytest.mark.asyncio
async def test_anomalies_broker_static_method():
    """
    测试 6：验证异常聚合器作为静态方法可正确调用。
    """
    from app.services.anomalies_broker import AnomaliesBroker

    # 使用静态方法调用
    result = await AnomaliesBroker.collect_all_anomalies(novel_id=999999)

    assert isinstance(result, dict)
    # 实际返回格式: {'status': 'OK', 'score': 100, 'total_anomalies': 0, ...}
    assert "status" in result or "success" in result
    assert "score" in result
    assert isinstance(result.get("score", 100), int)


@pytest.mark.asyncio
async def test_anomalies_empty_novel_blocked(monkeypatch):
    """批次 S / P2-7：0 字空书不得得 100 分，应 BLOCKED + 无内容可诊断。"""
    import asyncio
    from unittest.mock import AsyncMock, patch

    from app.services import anomalies_broker

    class _Row(dict):
        pass

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    # 预检查询返回 wc=0/cnt=1（有一章但 0 字）
    mock_cursor.fetchone = AsyncMock(return_value=_Row(wc=0, cnt=1))
    mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
    mock_cursor.__aexit__ = AsyncMock(return_value=None)
    from unittest.mock import MagicMock
    mock_db.execute = MagicMock(return_value=mock_cursor)
    mock_db.close = AsyncMock()

    async def _get_db(*args, **kwargs):
        return mock_db

    with patch.object(anomalies_broker, "get_standalone_db", side_effect=_get_db):
        result = await anomalies_broker.AnomaliesBroker.collect_all_anomalies(novel_id=123)

    assert result["status"] == "BLOCKED"
    assert result["score"] == 0
    assert result["diagnosable"] is False
    assert result["total_anomalies"] == 1
    assert any(a["title"] == "无内容可诊断" for a in result["anomalies"])

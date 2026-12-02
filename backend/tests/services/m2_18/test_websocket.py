# backend/tests/services/m2_18/test_websocket.py
"""
M2.18 T12 - WebSocket 进度推送管理器测试

验证 IntelligenceProgressManager：
1. connect: 接受 novel_id + websocket，建立连接
2. push_progress: 推送进度到指定 novel_id
3. 断开的 novel_id 不报错（静默忽略）
4. disconnect: 移除连接
5. broadcast: 广播到所有连接
6. 推送失败时自动清理连接
"""
import pytest
import pytest_asyncio
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, call

from app.services.m2_18.api.websocket import IntelligenceProgressManager


# ========== Fixtures ==========

@pytest.fixture
def progress_manager():
    """创建 IntelligenceProgressManager 实例"""
    return IntelligenceProgressManager()


@pytest.fixture
def mock_websocket():
    """创建模拟的 WebSocket 对象"""
    ws = AsyncMock()
    ws.accept = AsyncMock()
    ws.send_json = AsyncMock()
    return ws


@pytest.fixture
def mock_websocket_no_accept():
    """创建没有 accept 方法的模拟 WebSocket 对象"""
    ws = AsyncMock()
    # 移除 accept 属性
    del ws.accept
    ws.send_json = AsyncMock()
    return ws


# ========== connect 测试 ==========

class TestConnect:
    """connect 方法测试套件"""

    @pytest.mark.asyncio
    async def test_connect_accepts_websocket(self, progress_manager, mock_websocket):
        """connect 应该调用 websocket.accept()"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)
        mock_websocket.accept.assert_called_once()

    @pytest.mark.asyncio
    async def test_connect_stores_connection(self, progress_manager, mock_websocket):
        """connect 应该存储 websocket 连接"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)
        assert progress_manager.is_connected(novel_id)
        assert progress_manager.get_connection_count() == 1

    @pytest.mark.asyncio
    async def test_connect_without_accept_method(self, progress_manager, mock_websocket_no_accept):
        """connect 应该兼容没有 accept 方法的 websocket"""
        novel_id = "novel-001"
        # 不应该抛出异常
        await progress_manager.connect(novel_id, mock_websocket_no_accept)
        assert progress_manager.is_connected(novel_id)

    @pytest.mark.asyncio
    async def test_connect_overwrites_existing(self, progress_manager, mock_websocket):
        """相同 novel_id 重复 connect 应该覆盖旧连接"""
        novel_id = "novel-001"
        ws1 = AsyncMock()
        ws1.accept = AsyncMock()
        ws2 = AsyncMock()
        ws2.accept = AsyncMock()

        await progress_manager.connect(novel_id, ws1)
        await progress_manager.connect(novel_id, ws2)

        assert progress_manager.get_connection_count() == 1
        # 验证第二个 websocket 被存储
        assert progress_manager._connections[novel_id] == ws2

    @pytest.mark.asyncio
    async def test_connect_multiple_novels(self, progress_manager):
        """不同 novel_id 应该独立存储连接"""
        ws1 = AsyncMock()
        ws1.accept = AsyncMock()
        ws2 = AsyncMock()
        ws2.accept = AsyncMock()

        await progress_manager.connect("novel-001", ws1)
        await progress_manager.connect("novel-002", ws2)

        assert progress_manager.get_connection_count() == 2
        assert progress_manager.is_connected("novel-001")
        assert progress_manager.is_connected("novel-002")


# ========== push_progress 测试 ==========

class TestPushProgress:
    """push_progress 方法测试套件"""

    @pytest.mark.asyncio
    async def test_push_progress_sends_json(self, progress_manager, mock_websocket):
        """push_progress 应该发送 JSON 消息"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)

        data = {"progress": 50, "message": "分析中..."}
        await progress_manager.push_progress(novel_id, data)

        mock_websocket.send_json.assert_called_once()
        call_args = mock_websocket.send_json.call_args[0][0]
        assert call_args["type"] == "m2_18_progress"
        assert call_args["novel_id"] == novel_id
        assert call_args["progress"] == 50
        assert call_args["message"] == "分析中..."
        assert "timestamp" in call_args

    @pytest.mark.asyncio
    async def test_push_progress_disconnected_no_error(self, progress_manager):
        """断开的 novel_id 推送不应该报错（静默忽略）"""
        novel_id = "disconnected-novel"
        # 不应该抛出异常
        await progress_manager.push_progress(
            novel_id, {"progress": 50, "message": "test"}
        )

    @pytest.mark.asyncio
    async def test_push_progress_with_cache_hit(self, progress_manager, mock_websocket):
        """push_progress 应该支持 cache_hit 字段"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)

        data = {"progress": 100, "message": "完成", "cache_hit": True}
        await progress_manager.push_progress(novel_id, data)

        call_args = mock_websocket.send_json.call_args[0][0]
        assert call_args["cache_hit"] is True

    @pytest.mark.asyncio
    async def test_push_progress_with_error(self, progress_manager, mock_websocket):
        """push_progress 应该支持 error 字段"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)

        data = {"progress": -1, "error": "LLM 调用失败"}
        await progress_manager.push_progress(novel_id, data)

        call_args = mock_websocket.send_json.call_args[0][0]
        assert call_args["progress"] == -1
        assert call_args["error"] == "LLM 调用失败"

    @pytest.mark.asyncio
    async def test_push_progress_includes_timestamp(self, progress_manager, mock_websocket):
        """push_progress 应该包含时间戳"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)

        before = time.time()
        await progress_manager.push_progress(novel_id, {"progress": 0, "message": "开始"})
        after = time.time()

        call_args = mock_websocket.send_json.call_args[0][0]
        assert before <= call_args["timestamp"] <= after

    @pytest.mark.asyncio
    async def test_push_progress_send_failure_removes_connection(
        self, progress_manager, mock_websocket
    ):
        """推送失败时应该自动移除连接"""
        novel_id = "novel-001"
        await progress_manager.connect(novel_id, mock_websocket)

        # 模拟发送失败
        mock_websocket.send_json.side_effect = Exception("Connection closed")

        # 不应该抛出异常
        await progress_manager.push_progress(novel_id, {"progress": 50})

        # 连接应该被移除
        assert not progress_manager.is_connected(novel_id)
        assert progress_manager.get_connection_count() == 0


# ========== disconnect 测试 ==========

class TestDisconnect:
    """disconnect 方法测试套件"""

    def test_disconnect_removes_connection(self, progress_manager, mock_websocket):
        """disconnect 应该移除指定连接"""
        novel_id = "novel-001"
        # 手动设置连接（避免 async）
        progress_manager._connections[novel_id] = mock_websocket
        assert progress_manager.is_connected(novel_id)

        progress_manager.disconnect(novel_id)
        assert not progress_manager.is_connected(novel_id)
        assert progress_manager.get_connection_count() == 0

    def test_disconnect_nonexistent_no_error(self, progress_manager):
        """断开不存在的连接不应该报错"""
        # 不应该抛出异常
        progress_manager.disconnect("nonexistent-novel")
        assert progress_manager.get_connection_count() == 0

    def test_disconnect_only_removes_specified(self, progress_manager):
        """disconnect 只移除指定 novel_id 的连接"""
        ws1 = MagicMock()
        ws2 = MagicMock()
        progress_manager._connections["novel-001"] = ws1
        progress_manager._connections["novel-002"] = ws2

        progress_manager.disconnect("novel-001")

        assert not progress_manager.is_connected("novel-001")
        assert progress_manager.is_connected("novel-002")
        assert progress_manager.get_connection_count() == 1


# ========== broadcast 测试 ==========

class TestBroadcast:
    """broadcast 方法测试套件"""

    @pytest.mark.asyncio
    async def test_broadcast_sends_to_all(self, progress_manager):
        """broadcast 应该发送消息到所有连接"""
        ws1 = AsyncMock()
        ws1.accept = AsyncMock()
        ws2 = AsyncMock()
        ws2.accept = AsyncMock()

        await progress_manager.connect("novel-001", ws1)
        await progress_manager.connect("novel-002", ws2)

        data = {"progress": 100, "message": "全部完成"}
        await progress_manager.broadcast(data)

        ws1.send_json.assert_called_once()
        ws2.send_json.assert_called_once()

        # 验证两个连接收到相同的数据
        call1 = ws1.send_json.call_args[0][0]
        call2 = ws2.send_json.call_args[0][0]
        assert call1["progress"] == 100
        assert call2["progress"] == 100
        assert call1["novel_id"] == "novel-001"
        assert call2["novel_id"] == "novel-002"

    @pytest.mark.asyncio
    async def test_broadcast_no_connections(self, progress_manager):
        """没有连接时 broadcast 不应该报错"""
        await progress_manager.broadcast({"progress": 50, "message": "test"})
        # 无异常即通过

    @pytest.mark.asyncio
    async def test_broadcast_skips_disconnected(self, progress_manager):
        """broadcast 应该跳过已断开的连接"""
        ws1 = AsyncMock()
        ws1.accept = AsyncMock()
        ws2 = AsyncMock()
        ws2.accept = AsyncMock()
        ws2.send_json.side_effect = Exception("Disconnected")

        await progress_manager.connect("novel-001", ws1)
        await progress_manager.connect("novel-002", ws2)

        data = {"progress": 50, "message": "test"}
        # 不应该抛出异常
        await progress_manager.broadcast(data)

        # novel-002 应该被移除
        assert progress_manager.is_connected("novel-001")
        assert not progress_manager.is_connected("novel-002")


# ========== is_connected 测试 ==========

class TestIsConnected:
    """is_connected 方法测试套件"""

    def test_is_connected_true(self, progress_manager):
        """有连接时返回 True"""
        progress_manager._connections["novel-001"] = MagicMock()
        assert progress_manager.is_connected("novel-001") is True

    def test_is_connected_false(self, progress_manager):
        """无连接时返回 False"""
        assert progress_manager.is_connected("nonexistent") is False

    def test_is_connected_after_disconnect(self, progress_manager):
        """断开后返回 False"""
        progress_manager._connections["novel-001"] = MagicMock()
        progress_manager.disconnect("novel-001")
        assert progress_manager.is_connected("novel-001") is False


# ========== get_connection_count 测试 ==========

class TestGetConnectionCount:
    """get_connection_count 方法测试套件"""

    def test_initial_count_is_zero(self, progress_manager):
        """初始连接数为 0"""
        assert progress_manager.get_connection_count() == 0

    def test_count_increases_on_connect(self, progress_manager):
        """连接后计数增加"""
        progress_manager._connections["novel-001"] = MagicMock()
        progress_manager._connections["novel-002"] = MagicMock()
        assert progress_manager.get_connection_count() == 2

    def test_count_decreases_on_disconnect(self, progress_manager):
        """断开后计数减少"""
        progress_manager._connections["novel-001"] = MagicMock()
        progress_manager._connections["novel-002"] = MagicMock()
        progress_manager.disconnect("novel-001")
        assert progress_manager.get_connection_count() == 1


# ========== 集成场景测试 ==========

class TestIntegrationScenarios:
    """集成场景测试"""

    @pytest.mark.asyncio
    async def test_full_lifecycle(self, progress_manager):
        """完整生命周期：连接 -> 推送 -> 断开"""
        ws = AsyncMock()
        ws.accept = AsyncMock()
        ws.send_json = AsyncMock()
        novel_id = "novel-lifecycle"

        # 连接
        await progress_manager.connect(novel_id, ws)
        assert progress_manager.is_connected(novel_id)

        # 推送进度
        await progress_manager.push_progress(novel_id, {"progress": 0, "message": "开始"})
        await progress_manager.push_progress(novel_id, {"progress": 50, "message": "分析中"})
        await progress_manager.push_progress(novel_id, {"progress": 100, "message": "完成"})
        assert ws.send_json.call_count == 3

        # 断开
        progress_manager.disconnect(novel_id)
        assert not progress_manager.is_connected(novel_id)

        # 断开后推送不报错
        await progress_manager.push_progress(novel_id, {"progress": 0, "message": "test"})

    @pytest.mark.asyncio
    async def test_progress_sequence(self, progress_manager):
        """验证进度序列推送"""
        ws = AsyncMock()
        ws.accept = AsyncMock()
        ws.send_json = AsyncMock()
        novel_id = "novel-seq"

        await progress_manager.connect(novel_id, ws)

        # 模拟典型进度序列
        progress_steps = [
            {"progress": 0, "message": "初始化"},
            {"progress": 20, "message": "构建上下文"},
            {"progress": 40, "message": "调用 LLM"},
            {"progress": 80, "message": "验证结果"},
            {"progress": 100, "message": "完成", "cache_hit": False},
        ]

        for step in progress_steps:
            await progress_manager.push_progress(novel_id, step)

        assert ws.send_json.call_count == 5

        # 验证最后一条消息
        last_call = ws.send_json.call_args_list[-1][0][0]
        assert last_call["progress"] == 100
        assert last_call["cache_hit"] is False

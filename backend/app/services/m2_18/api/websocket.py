# backend/app/services/m2_18/api/websocket.py
"""
M2.18 WebSocket 进度推送管理器

提供 IntelligenceProgressManager 用于管理 WebSocket 连接和推送进度消息。
支持按 novel_id 隔离连接，确保进度消息推送到正确的客户端。

设计参考: docs/m2_18_llm_intelligence_layer_design.md Section 9.2
"""
import logging
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)


class IntelligenceProgressManager:
    """
    WebSocket 进度推送管理器

    管理 WebSocket 连接，按 novel_id 推送分析进度消息。

    使用内存字典存储连接信息，适用于单实例部署。
    多实例部署时需要替换为 Redis Pub/Sub 实现。

    Attributes:
        _connections: 存储 novel_id 到 WebSocket 连接的映射
    """

    def __init__(self) -> None:
        """初始化 IntelligenceProgressManager"""
        self._connections: dict[str, Any] = {}

    async def connect(self, novel_id: str, websocket: Any) -> None:
        """
        建立 WebSocket 连接

        Args:
            novel_id: 小说 ID
            websocket: WebSocket 连接对象
        """
        # 如果 WebSocket 有 accept 方法，先接受连接
        if hasattr(websocket, 'accept'):
            await websocket.accept()
        self._connections[novel_id] = websocket
        logger.info(f"WebSocket connected for novel: {novel_id}")

    def disconnect(self, novel_id: str) -> None:
        """
        断开 WebSocket 连接

        Args:
            novel_id: 小说 ID
        """
        if novel_id in self._connections:
            del self._connections[novel_id]
            logger.info(f"WebSocket disconnected for novel: {novel_id}")

    async def push_progress(self, novel_id: str, data: dict) -> None:
        """
        推送进度消息到指定小说的 WebSocket 连接

        Args:
            novel_id: 小说 ID
            data: 进度数据字典，包含：
                - progress: 进度百分比 (0-100, -1 表示错误)
                - message: 进度消息
                - cache_hit: 是否缓存命中 (可选)
                - error: 错误信息 (可选)
        """
        if novel_id not in self._connections:
            # 没有连接时静默忽略（避免日志过多）
            logger.debug(f"No WebSocket connection for novel: {novel_id}")
            return

        ws = self._connections[novel_id]
        message = {
            "type": "m2_18_progress",
            "novel_id": novel_id,
            **data,
            "timestamp": time.time(),
        }

        try:
            # 支持不同 WebSocket 实现的 send_json 方法
            if hasattr(ws, 'send_json'):
                await ws.send_json(message)
            elif hasattr(ws, 'send'):
                import json
                await ws.send(json.dumps(message))
            else:
                logger.warning(f"WebSocket object has no send method for novel: {novel_id}")
        except Exception as e:
            logger.warning(f"Failed to push progress to {novel_id}: {e}")
            # 推送失败时移除连接
            self.disconnect(novel_id)

    async def broadcast(self, data: dict) -> None:
        """
        广播进度消息到所有连接的 WebSocket

        Args:
            data: 进度数据字典
        """
        for novel_id in list(self._connections.keys()):
            await self.push_progress(novel_id, data)

    def get_connection_count(self) -> int:
        """
        获取当前连接数

        Returns:
            int: 当前 WebSocket 连接数
        """
        return len(self._connections)

    def is_connected(self, novel_id: str) -> bool:
        """
        检查指定小说是否有活跃的 WebSocket 连接

        Args:
            novel_id: 小说 ID

        Returns:
            bool: 是否有活跃连接
        """
        return novel_id in self._connections

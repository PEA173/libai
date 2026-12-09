"""
V17 A2UI (Agent-to-UI) 命令系统 — Live Canvas 视觉随动

设计理念（借鉴 OpenClaw A2UI）:
  - Agent 的动作直接驱动前端 UI 状态
  - 通过 WebSocket 下发结构化 UI 操作指令
  - 纯视觉反馈，不修改数据，不需要 TrustDialog
  - 统一命令格式: { action: "a2ui", data: { a2ui_type, ... } }
"""

import logging
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class A2UIType(str, Enum):
    """A2UI 命令类型"""
    HIGHLIGHT_NODES = "highlight_nodes"      # 高亮画布节点
    DRAW_CONNECTION = "draw_connection"      # 绘制节点间连线（因果红线）
    EXPAND_PANEL = "expand_panel"            # 展开面板（如任务面板）
    NAVIGATE_VIEW = "navigate_view"          # 导航到视图/标签页
    SHOW_NOTIFICATION = "show_notification"  # 显示通知


class A2UICommand(BaseModel):
    """A2UI 命令（匹配前端处理逻辑）"""
    a2ui_type: A2UIType
    node_ids: list[int] = Field(default_factory=list, description="高亮/连线的节点 ID 列表")
    target_node_id: Optional[int] = Field(default=None, description="连线目标节点 ID")
    panel_name: str = Field(default="", description="展开的面板名称: priority_task / agent_status / draft_preview")
    view_path: str = Field(default="", description="导航目标路径: /canvas /chapters /characters")
    notification_type: str = Field(default="info", description="通知类型: info / warning / error / success")
    notification_message: str = Field(default="", description="通知内容")
    target_url: str = Field(default="", description="浏览器随动时要同步到可见标签的真实 http(s) URL")
    browser_session_id: str = Field(default="", description="浏览器会话/标签 ID")
    color: str = Field(default="#f85149", description="高亮/连线颜色")
    duration_ms: int = Field(default=3000, description="高亮持续时间（毫秒）")


async def send_a2ui(command: A2UICommand) -> dict:
    """
    发送 A2UI 命令到前端（通过 WebSocket 广播）

    Args:
        command: A2UI 命令对象

    Returns:
        {"success": bool, "a2ui_type": str}
    """
    try:
        from app.services.proactive_conversation import proactive_system
        await proactive_system.broadcast_raw({
            "action": "a2ui",
            "data": command.model_dump(),
        })
        logger.info(f"[A2UI] 命令已下发: type={command.a2ui_type.value}")
        return {"success": True, "a2ui_type": command.a2ui_type.value}
    except Exception as e:
        logger.error(f"[A2UI] 命令下发失败: {e}")
        return {"success": False, "error": str(e)}


# ============================================================
# Agent 工具函数
# ============================================================

async def a2ui_emit(
    a2ui_type: str,
    node_ids: str = "",
    panel_name: str = "",
    view_path: str = "",
    notification_type: str = "info",
    notification_message: str = "",
    target_url: str = "",
    browser_session_id: str = "",
    color: str = "#f85149",
    duration_ms: int = 3000,
) -> dict:
    """
    Agent 驱动前端 UI（A2UI 命令）

    参数:
        a2ui_type: 命令类型 (highlight_nodes/draw_connection/expand_panel/navigate_view/show_notification)
        node_ids: 节点 ID 列表，逗号分隔（如 "1,3,5"），用于 highlight_nodes 和 draw_connection
        panel_name: 面板名称 (priority_task/agent_status/draft_preview)，用于 expand_panel
        view_path: 视图路径 (/canvas/chapters/characters)，用于 navigate_view
        notification_type: 通知类型 (info/warning/error/success)
        notification_message: 通知内容
        color: 高亮/连线颜色（十六进制）
        duration_ms: 高亮持续时间（毫秒）

    返回:
        发送结果
    """
    # 解析 node_ids 字符串
    parsed_node_ids = []
    if node_ids:
        try:
            parsed_node_ids = [int(x.strip()) for x in node_ids.split(",") if x.strip()]
        except ValueError:
            return {"success": False, "error": "node_ids 格式错误，应为逗号分隔的数字"}

    try:
        a2ui_type_enum = A2UIType(a2ui_type)
    except ValueError:
        return {"success": False, "error": f"未知 A2UI 类型: {a2ui_type}"}

    command = A2UICommand(
        a2ui_type=a2ui_type_enum,
        node_ids=parsed_node_ids,
        panel_name=panel_name,
        view_path=view_path,
        notification_type=notification_type,
        notification_message=notification_message,
        target_url=target_url,
        browser_session_id=browser_session_id,
        color=color,
        duration_ms=duration_ms,
    )

    return await send_a2ui(command)

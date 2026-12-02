# backend/app/core/trust_dialog.py
"""审批流管理器 — Agent 修改操作的"主编审批"闭环"""
import asyncio
import logging
import time
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field
from app.core.diff_generator import DiffResult

logger = logging.getLogger(__name__)

DIALOG_TIMEOUT = 120.0  # 2 分钟超时自动拒绝


class DialogState(str, Enum):
    PENDING = "pending"      # 等待用户确认
    ACCEPTED = "accepted"    # 用户采纳
    REJECTED = "rejected"    # 用户拒绝
    PARTIAL = "partial"      # 局部应用
    TIMEOUT = "timeout"      # 超时


class PendingDialog(BaseModel):
    """待审批的 Diff 对话"""
    dialog_id: str
    diff: DiffResult
    state: DialogState = DialogState.PENDING
    created_at: float = Field(default_factory=time.time)
    resolved_at: Optional[float] = None
    user_note: str = ""
    applied_hunks: Optional[list[int]] = None  # PARTIAL 模式下用户选择的 hunk 索引


class TrustDialogManager:
    """审批流管理器（单例）"""

    _instance: Optional["TrustDialogManager"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._pending: dict[str, PendingDialog] = {}
        self._futures: dict[str, asyncio.Future] = {}

    async def request_approval(
        self,
        diff: DiffResult,
        broadcast_fn=None,
        timeout: float = DIALOG_TIMEOUT,
        dialog_id: str = None,
    ) -> PendingDialog:
        """请求用户审批 Diff，阻塞直到用户响应或超时

        timeout: 等待用户响应的秒数，默认 DIALOG_TIMEOUT；
        后台长任务（如全书实体提取）可传更长窗口，避免用户写作中错过审批
        dialog_id: 可选，外部指定的 dialog_id（用于调用方需要提前知道 ID 的场景）
        """
        import uuid
        if not dialog_id:
            dialog_id = f"dialog_{uuid.uuid4().hex[:12]}"
        dialog = PendingDialog(dialog_id=dialog_id, diff=diff)
        self._pending[dialog_id] = dialog

        # 创建 Future 等待用户响应
        # I-8: asyncio.get_event_loop() 在 Python 3.10+ 已弃用，改用 get_running_loop()
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._futures[dialog_id] = future

        # 通过 WebSocket 下发 Diff 到前端
        if broadcast_fn:
            try:
                await broadcast_fn({
                    "action": "trust_dialog",
                    "data": {
                        "dialog_id": dialog_id,
                        "diff": diff.model_dump(),
                    },
                })
                logger.info(f"[TrustDialog] 审批请求已下发: {dialog_id} (target={diff.target_type})")
            except Exception as e:
                logger.error(f"[TrustDialog] 下发审批请求失败: {e}")
                dialog.state = DialogState.TIMEOUT
                dialog.resolved_at = time.time()
                future.set_result(dialog)
                return dialog

        # 等待用户响应（带超时）
        try:
            result = await asyncio.wait_for(future, timeout=timeout)
            return result
        except asyncio.TimeoutError:
            dialog.state = DialogState.TIMEOUT
            dialog.resolved_at = time.time()
            logger.warning(f"[TrustDialog] 审批超时: {dialog_id}")
            return dialog
        finally:
            self._pending.pop(dialog_id, None)
            self._futures.pop(dialog_id, None)

    def resolve(self, dialog_id: str, state: DialogState, user_note: str = "", applied_hunks: list[int] | None = None):
        """用户响应审批（由 WebSocket 上行事件调用）"""
        dialog = self._pending.get(dialog_id)
        if dialog is None:
            logger.warning(f"[TrustDialog] 未知 dialog_id: {dialog_id}")
            return

        dialog.state = state
        dialog.resolved_at = time.time()
        dialog.user_note = user_note
        dialog.applied_hunks = applied_hunks

        future = self._futures.get(dialog_id)
        if future and not future.done():
            future.set_result(dialog)

        logger.info(f"[TrustDialog] 审批已解决: {dialog_id} → {state.value}")

    def get_pending(self) -> list[PendingDialog]:
        """获取所有待审批对话"""
        return [d for d in self._pending.values() if d.state == DialogState.PENDING]


# 全局单例
trust_dialog_manager = TrustDialogManager()

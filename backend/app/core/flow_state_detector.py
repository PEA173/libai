# backend/app/core/flow_state_detector.py
"""
P2-1: 心流状态检测器 — 接收前端心流数据，判断是否需要触发静默辅助。

设计原则:
- 无状态计算模块，不维护任何持久状态
- Pydantic v2 强校验所有输入输出
- 阈值判定: flow_index >= 0.8 → 心流态（不干扰）; blocker_index >= 0.7 → 阻碍态（静默辅助）
- 心流优先于阻碍: 当两者同时满足阈值时，判定为心流（保护创作自由）
"""
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class FlowStateInput(BaseModel):
    """前端上报的心流数据输入模型"""

    flow_index: float = Field(
        default=0.0, ge=0.0, le=1.0, description="心流指数 (0.0-1.0)"
    )
    blocker_index: float = Field(
        default=0.0, ge=0.0, le=1.0, description="阻碍指数 (0.0-1.0)"
    )
    typing_speed: float = Field(
        default=0.0, ge=0.0, description="打字速度 (字符/秒)"
    )
    pause_duration: int = Field(
        default=0, ge=0, description="最近停顿时长 (毫秒)"
    )

    @field_validator("flow_index", "blocker_index", mode="before")
    @classmethod
    def clamp_index(cls, v):
        """将超出 [0.0, 1.0] 范围的值自动 clamp"""
        try:
            v = float(v)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, v))


class FlowStateAssessment(BaseModel):
    """心流状态判定结果模型"""

    state: Literal["flow", "blocker", "neutral"] = Field(description="心流状态: 'flow' | 'blocker' | 'neutral'")
    should_assist: bool = Field(description="是否需要触发静默辅助")
    intention: str = Field(default="", description="辅助意图描述（仅 blocker 态非空）")


class FlowStateDetector:
    """
    心流状态检测器（无状态）。

    阈值规则:
    - flow_index >= 0.8 → state='flow'（心流态，绝不干扰）
    - blocker_index >= 0.7 且 flow_index < 0.8 → state='blocker'（阻碍态，静默辅助）
    - 其他 → state='neutral'（中性态，不干预）
    """

    FLOW_THRESHOLD = 0.8
    BLOCKER_THRESHOLD = 0.7

    @staticmethod
    def detect(input: FlowStateInput) -> FlowStateAssessment:
        """
        判定心流状态。

        Args:
            input: 前端上报的心流数据

        Returns:
            FlowStateAssessment: 状态判定结果
        """
        # 心流优先: flow_index >= 0.8 时，无论 blocker 多高都不干扰
        if input.flow_index >= FlowStateDetector.FLOW_THRESHOLD:
            return FlowStateAssessment(
                state="flow",
                should_assist=False,
                intention="",
            )

        # 阻碍态: blocker_index >= 0.7 且不在心流中
        if input.blocker_index >= FlowStateDetector.BLOCKER_THRESHOLD:
            return FlowStateAssessment(
                state="blocker",
                should_assist=True,
                intention="提示建议：检测到创作阻碍，静默组装光标上下文 + 世界观 + 大纲分支",
            )

        # 中性态
        return FlowStateAssessment(
            state="neutral",
            should_assist=False,
            intention="",
        )

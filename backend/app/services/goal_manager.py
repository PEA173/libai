"""
V15.0 GoalManager 目标管理器 — 对标 Hermes GoalManager "Ralph loop"

功能:
  - 持久化目标追踪
  - 裁判判定目标完成度
  - 轮次预算 (防 Token 黑洞)
"""

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class GoalStatus(Enum):
    """目标状态"""
    PENDING = "pending"
    ACTIVE = "active"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    PAUSED = "paused"


@dataclass
class CreativeGoal:
    """创作目标"""
    id: str
    goal: str                          # 目标描述
    status: GoalStatus = GoalStatus.PENDING
    novel_id: Optional[int] = None

    # 轮次预算
    max_turns: int = 20
    turns_used: int = 0

    # 进度追踪
    progress: float = 0.0              # 0.0 ~ 1.0
    last_verdict: Optional[str] = None  # done / continue / stuck
    last_eval_time: float = 0.0

    # 子目标
    subgoals: List["CreativeGoal"] = field(default_factory=list)
    parent_id: Optional[str] = None

    # 元数据
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_expired(self) -> bool:
        return self.turns_used >= self.max_turns

    @property
    def remaining_turns(self) -> int:
        return max(0, self.max_turns - self.turns_used)


class GoalManager:
    """
    V15.0 目标管理器 — 对标 Hermes GoalManager

    核心功能:
    1. 目标 CRUD
    2. 每轮评估目标完成度 (Ralph loop)
    3. 轮次预算管理
    """

    def __init__(self, max_concurrent_goals: int = 5):
        self._goals: Dict[str, CreativeGoal] = {}
        self._active_goal_id: Optional[str] = None
        self._max_concurrent = max_concurrent_goals
        self._history: List[Dict] = []  # 完成/失败的历史目标

    # --------------------------------------------------------
    # 目标 CRUD
    # --------------------------------------------------------

    def create_goal(
        self,
        goal_text: str,
        novel_id: Optional[int] = None,
        max_turns: int = 20,
        parent_id: Optional[str] = None,
    ) -> CreativeGoal:
        """创建新目标"""
        import uuid
        goal_id = str(uuid.uuid4())[:8]

        goal = CreativeGoal(
            id=goal_id,
            goal=goal_text,
            novel_id=novel_id,
            max_turns=max_turns,
            parent_id=parent_id,
            status=GoalStatus.PENDING,
        )

        self._goals[goal_id] = goal
        logger.info(f"[GoalManager] 创建目标: {goal_id} = '{goal_text}' (预算 {max_turns} 轮)")
        return goal

    def get_goal(self, goal_id: str) -> Optional[CreativeGoal]:
        return self._goals.get(goal_id)

    def get_active_goal(self) -> Optional[CreativeGoal]:
        if self._active_goal_id:
            return self._goals.get(self._active_goal_id)
        return None

    def set_active_goal(self, goal_id: str):
        """设置活跃目标"""
        if goal_id in self._goals:
            self._active_goal_id = goal_id
            self._goals[goal_id].status = GoalStatus.ACTIVE
            logger.info(f"[GoalManager] 激活目标: {goal_id}")

    def list_active_goals(self) -> List[CreativeGoal]:
        """列出所有活跃目标"""
        return [
            g for g in self._goals.values()
            if g.status in (GoalStatus.ACTIVE, GoalStatus.IN_PROGRESS)
        ]

    def remove_goal(self, goal_id: str):
        """移除目标"""
        goal = self._goals.pop(goal_id, None)
        if goal:
            self._history.append({
                "id": goal.id,
                "goal": goal.goal,
                "status": goal.status.value,
                "turns_used": goal.turns_used,
                "progress": goal.progress,
            })
        if self._active_goal_id == goal_id:
            self._active_goal_id = None

    # --------------------------------------------------------
    # 核心: 每轮评估 (Ralph loop)
    # --------------------------------------------------------

    async def evaluate_after_turn(
        self,
        goal: Optional[str],
        response: str,
        turns_used: int,
    ) -> str:
        """
        每轮结束后评估目标完成度。

        返回: "done" / "continue" / "stuck"
        """
        if not goal:
            return "continue"

        # 查找目标
        creative_goal = None
        for g in self._goals.values():
            if g.id == goal or g.goal == goal:
                creative_goal = g
                break

        if not creative_goal:
            return "continue"

        creative_goal.turns_used = turns_used
        creative_goal.last_eval_time = time.time()
        creative_goal.status = GoalStatus.IN_PROGRESS

        # 检查预算耗尽
        if creative_goal.is_expired:
            creative_goal.status = GoalStatus.FAILED
            creative_goal.last_verdict = "stuck"
            logger.warning(
                f"[GoalManager] 目标 {creative_goal.id} 预算耗尽 "
                f"({creative_goal.turns_used}/{creative_goal.max_turns})"
            )
            return "stuck"

        # 使用 LLM 裁判评估完成度
        verdict = await self._judge_goal(creative_goal, response)
        creative_goal.last_verdict = verdict

        if verdict == "done":
            creative_goal.status = GoalStatus.COMPLETED
            creative_goal.progress = 1.0
            creative_goal.completed_at = time.time()
            logger.info(
                f"[GoalManager] 目标完成: {creative_goal.id} "
                f"({creative_goal.turns_used} 轮)"
            )
            return "done"

        # 继续
        return "continue"

    async def _judge_goal(self, goal: CreativeGoal, response: str) -> str:
        """
        裁判判定目标完成度。
        使用 LLM 或规则判断。
        """
        # 快速规则判断
        response_lower = response.lower()
        if any(kw in response_lower for kw in ["完成", "done", "finished", "已完成"]):
            return "done"

        # LLM 裁判 (轻量级判断)
        try:
            from app.core.llm_helper import call_llm

            judge_prompt = (
                "你是一个目标完成度裁判。请判断以下响应是否表明目标已完成。\n"
                f"目标: {goal.goal}\n"
                f"已用轮次: {goal.turns_used}/{goal.max_turns}\n"
                f"最新响应: {response[:300]}\n\n"
                "请只回答 'done' 或 'continue'，不要解释。"
            )

            verdict = await call_llm(
                messages=[{"role": "user", "content": judge_prompt}],
                temperature=0.0,
                max_tokens=20,
                feature_domain="writing",
            )

            verdict = verdict.strip().lower()
            if "done" in verdict:
                return "done"
            return "continue"

        except Exception as e:
            logger.debug(f"[GoalManager] 裁判 LLM 调用失败: {e}")
            return "continue"

    # --------------------------------------------------------
    # 状态报告
    # --------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        """获取目标管理器状态"""
        return {
            "total_goals": len(self._goals),
            "active_goal": self._active_goal_id,
            "active_goals": [
                {
                    "id": g.id,
                    "goal": g.goal,
                    "status": g.status.value,
                    "progress": g.progress,
                    "turns": f"{g.turns_used}/{g.max_turns}",
                }
                for g in self.list_active_goals()
            ],
            "history_count": len(self._history),
        }


# ============================================================
# 全局单例
# ============================================================

_goal_manager_instance: Optional[GoalManager] = None


def get_goal_manager() -> GoalManager:
    """获取全局 GoalManager 单例"""
    global _goal_manager_instance
    if _goal_manager_instance is None:
        _goal_manager_instance = GoalManager()
    return _goal_manager_instance

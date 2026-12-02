"""
V15.0 KanbanService — 对标 Hermes 多 Profile 协作看板

功能:
  - 任务状态机: triage → todo → in_progress → done → archived (支持 blocked)
  - 原子认领 (TTL 900s) + 任务依赖
  - 诊断系统: 自动检测卡壳 / 死锁 / 孤立任务
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


# ============================================================
# 任务状态机
# ============================================================

class TaskStatus(Enum):
    """看板任务状态"""
    TRIAGE = "triage"               # 待分类
    TODO = "todo"                   # 待办
    IN_PROGRESS = "in_progress"     # 进行中
    BLOCKED = "blocked"             # 被阻塞
    DONE = "done"                   # 已完成
    ARCHIVED = "archived"           # 已归档


# 合法状态转移
VALID_TRANSITIONS = {
    TaskStatus.TRIAGE: {TaskStatus.TODO, TaskStatus.ARCHIVED},
    TaskStatus.TODO: {TaskStatus.IN_PROGRESS, TaskStatus.ARCHIVED},
    TaskStatus.IN_PROGRESS: {TaskStatus.DONE, TaskStatus.BLOCKED, TaskStatus.TODO},
    TaskStatus.BLOCKED: {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.ARCHIVED},
    TaskStatus.DONE: {TaskStatus.ARCHIVED, TaskStatus.TODO},  # 允许重开
    TaskStatus.ARCHIVED: set(),
}


class TaskPriority(Enum):
    """任务优先级"""
    CRITICAL = 0
    HIGH = 1
    MEDIUM = 2
    LOW = 3


# ============================================================
# 看板任务数据模型
# ============================================================

@dataclass
class KanbanTask:
    """看板任务"""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:12])
    title: str = ""
    description: str = ""
    status: TaskStatus = TaskStatus.TRIAGE
    priority: TaskPriority = TaskPriority.MEDIUM

    # 认领
    assignee: Optional[str] = None          # 认领者 (Agent profile / session_id)
    claimed_at: float = 0.0                 # 认领时间
    claim_ttl: float = 900.0                # 认领 TTL (秒)

    # 依赖
    depends_on: List[str] = field(default_factory=list)     # 前置任务 ID
    blocked_by: Optional[str] = None        # 阻塞本任务的任务 ID

    # 关联
    novel_id: Optional[int] = None
    session_id: Optional[str] = None        # 关联的 Agent session
    goal_id: Optional[str] = None           # 关联的 GoalManager 目标

    # 时间
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    completed_at: Optional[float] = None

    # 元数据
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    # 诊断
    stall_count: int = 0                    # 卡壳计数
    last_progress_at: float = field(default_factory=time.time)

    @property
    def is_claim_expired(self) -> bool:
        """认领是否已过期"""
        if not self.assignee or self.claimed_at == 0:
            return False
        return (time.time() - self.claimed_at) > self.claim_ttl

    @property
    def is_stalled(self) -> bool:
        """是否卡壳 (超过 5 分钟无进展)"""
        if self.status != TaskStatus.IN_PROGRESS:
            return False
        return (time.time() - self.last_progress_at) > 300

    @property
    def elapsed_seconds(self) -> float:
        if self.started_at:
            end = self.completed_at or time.time()
            return end - self.started_at
        return 0.0

    def touch_progress(self):
        """更新进展时间"""
        self.last_progress_at = time.time()
        self.updated_at = time.time()


# ============================================================
# KanbanService 主类
# ============================================================

class KanbanService:
    """
    V15.0 看板服务 — 对标 Hermes Kanban

    功能:
    1. 任务 CRUD + 状态机
    2. 原子认领 (CAS + TTL)
    3. 依赖管理
    4. 诊断系统 (卡壳/死锁/孤立检测)
    """

    def __init__(self):
        self._tasks: Dict[str, KanbanTask] = {}
        self._lock = asyncio.Lock()
        self._diagnostic_callbacks: List[Callable] = []

    # --------------------------------------------------------
    # 任务 CRUD
    # --------------------------------------------------------

    async def create_task(
        self,
        title: str,
        description: str = "",
        priority: TaskPriority = TaskPriority.MEDIUM,
        novel_id: Optional[int] = None,
        depends_on: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict] = None,
    ) -> KanbanTask:
        """创建新任务"""
        async with self._lock:
            task = KanbanTask(
                title=title,
                description=description,
                priority=priority,
                novel_id=novel_id,
                depends_on=depends_on or [],
                tags=tags or [],
                metadata=metadata or {},
            )

            # 验证依赖
            for dep_id in task.depends_on:
                if dep_id not in self._tasks:
                    logger.warning(f"[Kanban] 任务 {task.id} 依赖不存在的任务 {dep_id}")

            self._tasks[task.id] = task
            logger.info(f"[Kanban] 创建任务: {task.id} '{title}' priority={priority.name}")
            return task

    async def get_task(self, task_id: str) -> Optional[KanbanTask]:
        """获取任务"""
        return self._tasks.get(task_id)

    async def list_tasks(
        self,
        status: Optional[TaskStatus] = None,
        novel_id: Optional[int] = None,
        assignee: Optional[str] = None,
    ) -> List[KanbanTask]:
        """列出任务 (支持过滤)"""
        tasks = list(self._tasks.values())
        if status is not None:
            tasks = [t for t in tasks if t.status == status]
        if novel_id is not None:
            tasks = [t for t in tasks if t.novel_id == novel_id]
        if assignee is not None:
            tasks = [t for t in tasks if t.assignee == assignee]
        # 按优先级 + 创建时间排序
        tasks.sort(key=lambda t: (t.priority.value, t.created_at))
        return tasks

    # --------------------------------------------------------
    # 状态机转移
    # --------------------------------------------------------

    async def transition(self, task_id: str, new_status: TaskStatus) -> bool:
        """
        任务状态转移 (原子操作)
        返回是否成功
        """
        async with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                logger.warning(f"[Kanban] 任务 {task_id} 不存在")
                return False

            # 验证合法转移
            if new_status not in VALID_TRANSITIONS.get(task.status, set()):
                logger.warning(
                    f"[Kanban] 非法状态转移: {task.id} "
                    f"{task.status.value} → {new_status.value}"
                )
                return False

            old_status = task.status
            task.status = new_status
            task.updated_at = time.time()

            # 状态副作用
            if new_status == TaskStatus.IN_PROGRESS:
                task.started_at = time.time()
                task.touch_progress()
            elif new_status == TaskStatus.DONE:
                task.completed_at = time.time()
                task.touch_progress()
            elif new_status == TaskStatus.BLOCKED:
                task.stall_count += 1

            logger.info(
                f"[Kanban] 状态转移: {task.id} "
                f"{old_status.value} → {new_status.value}"
            )

            return True

    # --------------------------------------------------------
    # 原子认领 (CAS + TTL)
    # --------------------------------------------------------

    async def claim_task(self, task_id: str, assignee: str) -> bool:
        """
        原子认领任务 (Compare-And-Swap)
        - 只能认领 TODO 或 TRIAGE 状态的任务
        - 过期认领自动释放
        """
        async with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False

            # 检查状态
            if task.status not in (TaskStatus.TODO, TaskStatus.TRIAGE):
                logger.warning(f"[Kanban] 任务 {task_id} 状态 {task.status.value} 不可认领")
                return False

            # 检查是否已被认领 (未过期)
            if task.assignee and not task.is_claim_expired:
                if task.assignee != assignee:
                    logger.warning(
                        f"[Kanban] 任务 {task_id} 已被 {task.assignee} 认领 (未过期)"
                    )
                    return False

            # CAS 认领
            task.assignee = assignee
            task.claimed_at = time.time()
            task.updated_at = time.time()

            logger.info(f"[Kanban] 任务 {task_id} 被 {assignee} 认领")
            return True

    async def release_task(self, task_id: str, assignee: str) -> bool:
        """释放认领"""
        async with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task.assignee != assignee:
                return False

            task.assignee = None
            task.claimed_at = 0.0
            task.updated_at = time.time()

            logger.info(f"[Kanban] 任务 {task_id} 由 {assignee} 释放")
            return True

    async def expire_claims(self) -> int:
        """清理过期认领"""
        expired_count = 0
        async with self._lock:
            for task in self._tasks.values():
                if task.is_claim_expired:
                    old_assignee = task.assignee
                    task.assignee = None
                    task.claimed_at = 0.0
                    task.updated_at = time.time()
                    expired_count += 1
                    logger.info(
                        f"[Kanban] 任务 {task.id} 认领过期 "
                        f"(原认领者: {old_assignee})"
                    )
        return expired_count

    # --------------------------------------------------------
    # 依赖管理
    # --------------------------------------------------------

    async def check_dependencies_met(self, task_id: str) -> bool:
        """检查任务的所有依赖是否已完成"""
        task = self._tasks.get(task_id)
        if not task or not task.depends_on:
            return True

        for dep_id in task.depends_on:
            dep = self._tasks.get(dep_id)
            if not dep or dep.status != TaskStatus.DONE:
                return False
        return True

    async def get_blocked_tasks(self) -> List[KanbanTask]:
        """获取所有被阻塞的任务"""
        blocked = []
        for task in self._tasks.values():
            if task.status == TaskStatus.IN_PROGRESS:
                if not await self.check_dependencies_met(task.id):
                    blocked.append(task)
        return blocked

    # --------------------------------------------------------
    # 诊断系统 (对标 Hermes 诊断)
    # --------------------------------------------------------

    async def diagnose(self) -> Dict[str, Any]:
        """
        看板诊断 — 自动检测异常
        返回诊断报告
        """
        report = {
            "total_tasks": len(self._tasks),
            "stalled_tasks": [],
            "deadlock_tasks": [],
            "orphan_tasks": [],
            "expired_claims": 0,
            "status_distribution": {},
        }

        # 状态分布
        for status in TaskStatus:
            count = sum(1 for t in self._tasks.values() if t.status == status)
            report["status_distribution"][status.value] = count

        # 1. 卡壳检测: in_progress 超过 5 分钟无进展
        for task in self._tasks.values():
            if task.is_stalled:
                report["stalled_tasks"].append({
                    "id": task.id,
                    "title": task.title,
                    "stall_seconds": time.time() - task.last_progress_at,
                    "stall_count": task.stall_count,
                })

        # 2. 死锁检测: 循环依赖
        deadlocks = self._detect_circular_dependencies()
        report["deadlock_tasks"] = deadlocks

        # 3. 孤立任务检测: 无关联 session 且超过 30 分钟
        for task in self._tasks.values():
            if (task.status == TaskStatus.TODO
                    and not task.session_id
                    and (time.time() - task.created_at) > 1800):
                report["orphan_tasks"].append({
                    "id": task.id,
                    "title": task.title,
                    "age_seconds": time.time() - task.created_at,
                })

        # 4. 过期认领
        report["expired_claims"] = sum(
            1 for t in self._tasks.values() if t.is_claim_expired
        )

        logger.info(
            f"[Kanban] 诊断完成: "
            f"卡壳={len(report['stalled_tasks'])} "
            f"死锁={len(report['deadlock_tasks'])} "
            f"孤立={len(report['orphan_tasks'])}"
        )

        return report

    def _detect_circular_dependencies(self) -> List[List[str]]:
        """检测循环依赖 (DFS)"""
        deadlocks = []
        visited = set()
        rec_stack = set()

        def _dfs(task_id: str, path: List[str]):
            if task_id in rec_stack:
                # 找到环
                cycle_start = path.index(task_id)
                deadlocks.append(path[cycle_start:] + [task_id])
                return
            if task_id in visited:
                return

            visited.add(task_id)
            rec_stack.add(task_id)
            path.append(task_id)

            task = self._tasks.get(task_id)
            if task:
                for dep_id in task.depends_on:
                    _dfs(dep_id, path)

            path.pop()
            rec_stack.discard(task_id)

        for task_id in self._tasks:
            if task_id not in visited:
                _dfs(task_id, [])

        return deadlocks

    # --------------------------------------------------------
    # 统计
    # --------------------------------------------------------

    async def get_stats(self) -> Dict[str, Any]:
        """获取看板统计"""
        status_dist = {}
        for status in TaskStatus:
            status_dist[status.value] = sum(
                1 for t in self._tasks.values() if t.status == status
            )

        return {
            "total_tasks": len(self._tasks),
            "status_distribution": status_dist,
            "claimed_tasks": sum(1 for t in self._tasks.values() if t.assignee),
            "expired_claims": sum(1 for t in self._tasks.values() if t.is_claim_expired),
        }

    async def cleanup_done_tasks(self, max_age_seconds: float = 86400) -> int:
        """归档已完成超过指定时间的任务"""
        archived = 0
        now = time.time()
        async with self._lock:
            for task in list(self._tasks.values()):
                if task.status == TaskStatus.DONE:
                    if task.completed_at and (now - task.completed_at) > max_age_seconds:
                        task.status = TaskStatus.ARCHIVED
                        task.updated_at = now
                        archived += 1
        return archived


# ============================================================
# 全局单例
# ============================================================

_kanban_instance: Optional[KanbanService] = None


def get_kanban_service() -> KanbanService:
    """获取全局看板服务单例"""
    global _kanban_instance
    if _kanban_instance is None:
        _kanban_instance = KanbanService()
    return _kanban_instance


def reset_kanban_service():
    """重置看板服务 (测试用)"""
    global _kanban_instance
    _kanban_instance = None

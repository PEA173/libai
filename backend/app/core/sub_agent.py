"""
子 Agent 系统 — 独立子 Agent 生成、隔离执行、生命周期管理

对标:
  - Claude Code AgentTool: 6 种内置 Agent + 精细工具白名单
  - Hermes delegate_tool: 3 并发, 深度 1-3, 审批机制, 独立对话历史
  - OpenClaw subagent: 2 种生成模式 (run/session), 4 个生命周期 Hook

核心设计:
  - 子 Agent 拥有独立对话历史（不继承父上下文，对标 Hermes）
  - 子 Agent 的 IterationBudget 与父级共享（取 min）
  - 最大并发 3（对标 Hermes）
  - 最大生成深度 3（对标 Hermes）
  - 所有异常必须捕获并优雅降级
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set

from app.core.creative_agent_loop import IterationBudget

logger = logging.getLogger(__name__)


# ============================================================
# 1. SubAgentType 枚举 — 内置 Agent 类型 (对标 Claude Code 6 种)
# ============================================================

class SubAgentType(Enum):
    """
    子 Agent 类型枚举

    对标 Claude Code 6 种内置 Agent:
    - GENERAL: 通用 Agent，处理任意任务
    - EXPLORE: 探索 Agent，一次性搜索/检索
    - ANALYZE: 分析 Agent，一次性诊断/评估
    - WRITE: 写作 Agent，创建/修改内容
    - REVIEW: 审查 Agent，质检/守卫
    - COORDINATOR: 协调 Agent，拆分/编排子任务
    """
    GENERAL = "general"           # 通用 Agent
    EXPLORE = "explore"           # 探索 Agent（一次性）
    ANALYZE = "analyze"           # 分析 Agent（一次性）
    WRITE = "write"               # 写作 Agent
    REVIEW = "review"             # 审查 Agent
    COORDINATOR = "coordinator"   # 协调 Agent


# ============================================================
# 2. SubAgentConfig 数据类 — 子 Agent 配置
# ============================================================

@dataclass
class SubAgentConfig:
    """
    子 Agent 配置

    对标:
    - Claude Code: agent_type + allowed_tools 精细白名单
    - Hermes: max_iterations=50, 独立对话历史
    - OpenClaw: spawn_mode (run=session一次性 / session=持久)
    """
    agent_type: SubAgentType                        # Agent 类型
    task: str                                       # 任务描述
    max_iterations: int = 50                        # 最大迭代（对标 Hermes 50）
    allowed_tools: Optional[List[str]] = None       # 允许的工具集（None = 使用类型默认）
    context_mode: str = "isolated"                  # "isolated" | "fork"
    sandbox_mode: str = "inherit"                   # "inherit" | "require"
    spawn_mode: str = "run"                         # "run"(一次性) | "session"(持久)
    parent_novel_id: Optional[int] = None           # 关联的小说 ID
    metadata: Dict[str, Any] = field(default_factory=dict)  # 扩展元数据


# ============================================================
# 3. 工具白名单 (对标 Claude Code 精细工具白名单)
# ============================================================

# 子 Agent 禁用的工具（安全边界）
SUBAGENT_DISALLOWED_TOOLS: Set[str] = {
    "checkpoint_restore",       # 子 Agent 不能回滚
    "mcp_add_server",           # 子 Agent 不能添加 MCP 服务器
    "mcp_remove_server",        # 子 Agent 不能移除 MCP 服务器
    "security_scan_command",    # 安全工具不暴露
}

# 各类型 Agent 的默认工具集（对标 Claude Code 精细白名单）
AGENT_TYPE_TOOLS: Dict[SubAgentType, List[str]] = {
    SubAgentType.EXPLORE: [
        "hybrid_search",
        "query_foreshadows",
        "query_causality",
        "list_outline_versions",
    ],
    SubAgentType.ANALYZE: [
        "collect_anomalies",
        "run_guards",
        "get_lifecycle",
        "query_foreshadows",
        "query_causality",
    ],
    SubAgentType.WRITE: [
        "brainstorm",
        "hybrid_search",
    ],
    SubAgentType.REVIEW: [
        "run_guards",
        "collect_anomalies",
        "query_foreshadows",
        "query_causality",
        "get_lifecycle",
    ],
    SubAgentType.GENERAL: [
        "hybrid_search",
        "query_foreshadows",
        "query_causality",
        "list_outline_versions",
    ],
    SubAgentType.COORDINATOR: [
        "hybrid_search",
    ],
}


# ============================================================
# 4. 生命周期 Hook 名称常量 (对标 OpenClaw 4 个 Hook)
# ============================================================

class SubAgentHook:
    """
    子 Agent 生命周期 Hook 名称常量

    对标 OpenClaw 4 个生命周期 Hook:
    - subagent_spawning: 生成前（可拦截，返回 False 阻止生成）
    - subagent_spawned: 生成后通知
    - subagent_ended: 结束通知（含 outcome: ok/error/timeout/killed）
    - subagent_delivery_target: 投递目标解析
    """
    SPAWNING = "subagent_spawning"            # 生成前（可拦截）
    SPAWNED = "subagent_spawned"              # 生成后通知
    ENDED = "subagent_ended"                  # 结束通知
    DELIVERY_TARGET = "subagent_delivery_target"  # 投递目标解析


# ============================================================
# 5. SubAgent 类 — 单个子 Agent 实例
# ============================================================

class SubAgent:
    """
    独立子 Agent — 拥有独立对话历史、工具集、迭代预算

    对标:
    - Hermes: 独立对话历史，不继承父上下文
    - Claude Code: 工具白名单 + 迭代预算
    - OpenClaw: 生命周期状态追踪
    """

    def __init__(self, config: SubAgentConfig, parent_budget: Optional[IterationBudget] = None):
        # 基础标识
        self.id: str = str(uuid.uuid4())
        self.agent_type: SubAgentType = config.agent_type
        self.config: SubAgentConfig = config

        # 运行状态
        self.status: str = "spawning"  # "spawning" | "running" | "completed" | "error" | "cancelled"
        self.conversation: List[Dict[str, Any]] = []  # 独立对话历史（不继承父上下文）
        self.result: Optional[str] = None
        self.error: Optional[str] = None

        # 独立迭代预算（与父级共享，取 min）
        if parent_budget is not None:
            self.budget: IterationBudget = parent_budget.create_child_budget(
                config.max_iterations
            )
        else:
            self.budget = IterationBudget(
                max_iterations=config.max_iterations
            )

        # 时间追踪
        self.start_time: float = time.time()
        self.end_time: Optional[float] = None

        # 取消信号
        self._cancel_event: asyncio.Event = asyncio.Event()

        # 内部任务引用（用于 session 模式）
        self._task: Optional[asyncio.Task] = None

    async def run(self, parent_context: Dict[str, Any]) -> str:
        """
        执行子 Agent 任务

        流程:
        1. 构建独立对话历史（注入任务描述 + 上下文）
        2. 进入迭代循环
        3. 每轮: LLM 调用 → 工具执行 → 结果追加
        4. 终止: 无工具调用 / 预算耗尽 / 取消 / 错误

        Args:
            parent_context: 父级上下文信息（仅用于初始化，不继承对话历史）

        Returns:
            执行结果文本
        """
        self.status = "running"
        self.start_time = time.time()

        try:
            # 构建独立对话历史（对标 Hermes: 不继承父上下文）
            self.conversation = self._build_initial_conversation(parent_context)

            # 获取允许的工具集
            allowed_tools = self._resolve_allowed_tools()

            # 导入 Agent Loop 执行实际推理
            from app.core.creative_agent_loop import (
                CreativeAgentLoop,
                AgentLoopConfig,
            )

            loop_config = AgentLoopConfig(
                max_iterations=self.config.max_iterations,
                temperature=0.3,
                feature_domain="writing",
            )
            from app.core.agent_runtime import blocking_loop_impl
            loop = blocking_loop_impl()(loop_config)

            # 构建任务描述作为用户消息
            task_message = self._build_task_message(parent_context)

            # 档位（T-013c）：父会话 ctx 显式声明的 tier 优先（parent_context["tier"]）；
            # 父未声明时按入口开关决定 —— 开关关闭 → None（= global，与今天逐位一致）。
            # tier 只来自父会话上下文，绝不从工具参数读取。
            _parent_tier = ""
            if isinstance(parent_context, dict):
                _candidate = parent_context.get("tier")
                if isinstance(_candidate, str):
                    _parent_tier = _candidate.strip()
            from app.core.agent_tier import tier_for_entry
            _sub_tier = _parent_tier or tier_for_entry("sub_agent")

            # 执行 Agent Loop（传入受限工具集）
            ctx = await loop.run(
                user_message=task_message,
                novel_id=self.config.parent_novel_id,
                parent_budget=self.budget,
                allowed_tools=allowed_tools,
                tier=_sub_tier,
            )

            # 提取结果
            self.result = ctx.final_response or ""
            self.conversation = ctx.messages  # 保存最终对话历史

            if ctx.state.value == "error":
                self.status = "error"
                self.error = ctx.error_message or "子 Agent 执行出错"
                logger.warning(
                    f"[SubAgent] {self.agent_type.value} id={self.id[:8]} "
                    f"执行出错: {self.error}"
                )
            elif ctx.state.value == "cancelled":
                self.status = "cancelled"
                logger.info(
                    f"[SubAgent] {self.agent_type.value} id={self.id[:8]} 已取消"
                )
            elif ctx.state.value == "budget_exhausted":
                self.status = "completed"
                self.result = self.result or "子 Agent 迭代预算耗尽，部分完成。"
                logger.info(
                    f"[SubAgent] {self.agent_type.value} id={self.id[:8]} "
                    f"预算耗尽, turns={ctx.turn_count}"
                )
            else:
                self.status = "completed"
                logger.info(
                    f"[SubAgent] {self.agent_type.value} id={self.id[:8]} "
                    f"完成, turns={ctx.turn_count}, tools={ctx.tool_calls_made}"
                )

            return self.result

        except asyncio.CancelledError:
            self.status = "cancelled"
            self.error = "子 Agent 被取消"
            logger.info(f"[SubAgent] id={self.id[:8]} 被 CancelledError 取消")
            return self.result or ""

        except Exception as e:
            self.status = "error"
            self.error = str(e)
            logger.error(
                f"[SubAgent] id={self.id[:8]} 未捕获异常: {e}",
                exc_info=True,
            )
            return f"子 Agent 执行异常: {e}"

        finally:
            self.end_time = time.time()

    async def cancel(self):
        """取消子 Agent"""
        self._cancel_event.set()
        self.status = "cancelled"

        # 取消内部 asyncio Task（如果有）
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception) as exc:
                logger.debug("[sub_agent] Suppressed: %s", exc)

        if self.end_time is None:
            self.end_time = time.time()

        logger.info(f"[SubAgent] id={self.id[:8]} cancel() 已调用")

    def get_status(self) -> Dict[str, Any]:
        """
        获取状态快照

        Returns:
            包含 id, type, status, budget, elapsed 等信息的字典
        """
        elapsed = (self.end_time or time.time()) - self.start_time
        return {
            "id": self.id,
            "agent_type": self.agent_type.value,
            "task": self.config.task[:100],  # 截断长任务描述
            "status": self.status,
            "budget": {
                "max": self.budget.max_iterations,
                "used": self.budget.used,
                "remaining": self.budget.remaining,
                "exhausted": self.budget.is_exhausted,
            },
            "result_preview": (
                self.result[:200] if self.result else None
            ),
            "error": self.error,
            "elapsed_seconds": round(elapsed, 2),
            "conversation_length": len(self.conversation),
            "spawn_mode": self.config.spawn_mode,
            "context_mode": self.config.context_mode,
        }

    # --------------------------------------------------------
    # 内部方法
    # --------------------------------------------------------

    def _build_initial_conversation(
        self, parent_context: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        构建独立对话历史（对标 Hermes: 不继承父上下文）

        仅注入必要的上下文信息（如 novel_id），不复制父对话历史。
        """
        messages: List[Dict[str, Any]] = []

        # 系统消息: 注入 Agent 身份和任务
        system_parts = [
            f"你是一个 {self.agent_type.value} 类型的子 Agent。",
            f"你的任务是: {self.config.task}",
        ]

        # 注入小说 ID（如果有）
        if self.config.parent_novel_id is not None:
            system_parts.append(
                f"当前关联的小说 ID: {self.config.parent_novel_id}"
            )

        # 注入父上下文摘要（仅摘要，不传完整历史）
        if parent_context:
            summary = parent_context.get("summary", "")
            if summary:
                system_parts.append(f"父级上下文摘要: {summary}")

        messages.append({
            "role": "system",
            "content": "\n".join(system_parts),
        })

        # 用户消息: 任务描述
        messages.append({
            "role": "user",
            "content": self.config.task,
        })

        return messages

    def _build_task_message(self, parent_context: Dict[str, Any]) -> str:
        """构建发送给 Agent Loop 的任务消息"""
        parts = [self.config.task]

        # 如果有父上下文摘要，附加到任务消息
        if parent_context:
            summary = parent_context.get("summary", "")
            if summary:
                parts.append(f"\n[父级上下文摘要]: {summary}")

        return "\n".join(parts)

    def _resolve_allowed_tools(self) -> Optional[Set[str]]:
        """
        解析最终允许的工具集

        逻辑:
        1. 如果 config.allowed_tools 显式指定，使用它
        2. 否则使用 AGENT_TYPE_TOOLS 中该类型的默认工具集
        3. 无论如何都要移除 SUBAGENT_DISALLOWED_TOOLS
        """
        if self.config.allowed_tools is not None:
            tools = set(self.config.allowed_tools)
        else:
            tools = set(AGENT_TYPE_TOOLS.get(self.agent_type, []))

        # 移除禁用工具
        tools -= SUBAGENT_DISALLOWED_TOOLS

        return tools if tools else None


# ============================================================
# 6. SubAgentManager 类 — 子 Agent 管理器 (对标 Hermes delegate_tool)
# ============================================================

class SubAgentManager:
    """
    子 Agent 管理器

    对标:
    - Claude Code: 6 种内置 Agent + 精细工具白名单
    - Hermes: 3 并发, 深度 1-3, 审批机制
    - OpenClaw: 2 种生成模式, 4 个生命周期 Hook

    职责:
    - 生成/取消/列出子 Agent
    - 并发控制（信号量）
    - 深度追踪（防止递归爆炸）
    - 生命周期 Hook 触发
    - 全局暂停/恢复
    """

    MAX_CONCURRENT = 3              # 最大并发子 Agent（对标 Hermes）
    MAX_SPAWN_DEPTH = 3             # 最大生成深度（对标 Hermes）
    DEFAULT_SUB_ITERATIONS = 50     # 子 Agent 默认迭代

    def __init__(self):
        # 所有子 Agent 实例（id -> SubAgent）
        self._agents: Dict[str, SubAgent] = {}

        # 并发信号量
        self._semaphore = asyncio.Semaphore(self.MAX_CONCURRENT)

        # 深度追踪（当前生成深度）
        self._spawn_depth: int = 0

        # 全局暂停标志
        self._paused: bool = False
        self._pause_event: asyncio.Event = asyncio.Event()
        self._pause_event.set()  # 初始为非暂停状态

        # 父级预算引用（用于传递给子 Agent）
        self._parent_budget: Optional[IterationBudget] = None

        # 统计
        self._total_spawned: int = 0
        self._total_completed: int = 0
        self._total_errors: int = 0

    # --------------------------------------------------------
    # 核心方法: 生成子 Agent
    # --------------------------------------------------------

    async def spawn(
        self,
        config: SubAgentConfig,
        parent_context: Dict[str, Any],
    ) -> SubAgent:
        """
        生成子 Agent（异步，不等待完成）

        流程:
        1. 检查暂停状态
        2. 检查深度限制
        3. 触发 subagent_spawning Hook（可拦截）
        4. 创建 SubAgent 实例
        5. 启动异步任务
        6. 触发 subagent_spawned Hook

        Args:
            config: 子 Agent 配置
            parent_context: 父级上下文

        Returns:
            SubAgent 实例

        Raises:
            RuntimeError: 超出并发/深度限制或被 Hook 拦截
        """
        # 检查暂停
        if self._paused:
            raise RuntimeError("子 Agent 管理器已暂停，无法生成新的子 Agent")

        # 检查深度
        if self._spawn_depth >= self.MAX_SPAWN_DEPTH:
            raise RuntimeError(
                f"超出最大生成深度限制 ({self.MAX_SPAWN_DEPTH})，"
                f"不允许嵌套生成更多子 Agent"
            )

        # 获取钩子管理器
        hook_manager = self._get_hook_manager()

        # Hook: subagent_spawning（可拦截）
        spawn_data = {
            "config": config,
            "parent_context": parent_context,
            "allowed": True,
        }
        spawn_data = await hook_manager.fire(
            SubAgentHook.SPAWNING,
            context=self,
            data=spawn_data,
        )
        if spawn_data and not spawn_data.get("allowed", True):
            raise RuntimeError(
                "子 Agent 生成被 Hook 拦截 (subagent_spawning)"
            )

        # 创建 SubAgent 实例
        agent = SubAgent(config, parent_budget=self._parent_budget)

        # 注册到管理器
        self._agents[agent.id] = agent
        self._total_spawned += 1
        self._spawn_depth += 1

        logger.info(
            f"[SubAgentManager] 生成子 Agent: type={config.agent_type.value} "
            f"id={agent.id[:8]} depth={self._spawn_depth} "
            f"mode={config.spawn_mode}"
        )

        # 启动异步执行
        agent._task = asyncio.create_task(
            self._run_with_semaphore(agent, parent_context)
        )

        # Hook: subagent_spawned（通知）
        await hook_manager.fire(
            SubAgentHook.SPAWNED,
            context=self,
            data={"agent": agent, "agent_id": agent.id},
        )

        return agent

    async def spawn_and_wait(
        self,
        config: SubAgentConfig,
        parent_context: Dict[str, Any],
    ) -> str:
        """
        生成并等待完成

        对标 Hermes delegate_tool 的同步委托模式:
        父 Agent 调用后阻塞等待子 Agent 完成，获取结果。

        Args:
            config: 子 Agent 配置
            parent_context: 父级上下文

        Returns:
            子 Agent 执行结果文本
        """
        agent = await self.spawn(config, parent_context)

        # 等待完成
        if agent._task is not None:
            try:
                await agent._task
            except asyncio.CancelledError:
                agent.status = "cancelled"
                agent.error = "等待子 Agent 时被取消"
            except Exception as e:
                agent.status = "error"
                agent.error = str(e)
                logger.error(
                    f"[SubAgentManager] spawn_and_wait 异常: {e}",
                    exc_info=True,
                )

        return agent.result or agent.error or "子 Agent 无结果"

    async def spawn_multiple(
        self,
        configs: List[SubAgentConfig],
        parent_context: Dict[str, Any],
    ) -> List[str]:
        """
        并行生成多个子 Agent

        对标 Hermes 的并行委托:
        - 最多 MAX_CONCURRENT 个并发
        - 每个子 Agent 独立执行
        - 全部完成后返回结果列表

        Args:
            configs: 子 Agent 配置列表
            parent_context: 父级上下文

        Returns:
            结果文本列表（顺序与 configs 对应）
        """
        if not configs:
            return []

        # 创建所有子 Agent 任务
        tasks = []
        agents = []
        for config in configs:
            try:
                agent = await self.spawn(config, parent_context)
                agents.append(agent)
                tasks.append(agent._task)
            except RuntimeError as e:
                # 生成失败（如超出限制），记录错误并继续
                logger.warning(f"[SubAgentManager] spawn_multiple 生成失败: {e}")
                agents.append(None)
                tasks.append(None)

        # 等待所有完成
        results: List[str] = []
        for agent, task in zip(agents, tasks):
            if agent is None:
                results.append("子 Agent 生成失败")
                continue

            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception) as e:
                    agent.status = "error"
                    agent.error = str(e)

            results.append(agent.result or agent.error or "子 Agent 无结果")

        return results

    # --------------------------------------------------------
    # 控制方法
    # --------------------------------------------------------

    async def cancel_agent(self, agent_id: str):
        """
        取消指定子 Agent

        Args:
            agent_id: 子 Agent ID
        """
        agent = self._agents.get(agent_id)
        if agent is None:
            logger.warning(f"[SubAgentManager] cancel_agent: 未找到 {agent_id}")
            return

        await agent.cancel()

        # Hook: subagent_ended（killed）
        hook_manager = self._get_hook_manager()
        await hook_manager.fire(
            SubAgentHook.ENDED,
            context=self,
            data={
                "agent_id": agent_id,
                "outcome": "killed",
                "agent_type": agent.agent_type.value,
            },
        )

        logger.info(f"[SubAgentManager] 已取消子 Agent: {agent_id[:8]}")

    async def cancel_all(self):
        """取消所有子 Agent"""
        agent_ids = list(self._agents.keys())
        if not agent_ids:
            return

        logger.info(
            f"[SubAgentManager] cancel_all: 取消 {len(agent_ids)} 个子 Agent"
        )

        tasks = []
        for agent_id in agent_ids:
            agent = self._agents.get(agent_id)
            if agent and agent.status in ("spawning", "running"):
                tasks.append(self.cancel_agent(agent_id))

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def list_agents(self) -> List[Dict[str, Any]]:
        """
        列出所有子 Agent 状态

        Returns:
            状态快照列表
        """
        return [agent.get_status() for agent in self._agents.values()]

    def get_agent(self, agent_id: str) -> Optional[SubAgent]:
        """
        获取子 Agent 实例

        Args:
            agent_id: 子 Agent ID

        Returns:
            SubAgent 实例或 None
        """
        return self._agents.get(agent_id)

    def pause_all(self):
        """
        全局暂停 — 阻止新的子 Agent 生成

        已运行的子 Agent 不受影响（它们继续执行直到完成或被取消）。
        """
        self._paused = True
        self._pause_event.clear()
        logger.info("[SubAgentManager] 全局暂停已启用")

    def resume_all(self):
        """
        全局恢复 — 允许新的子 Agent 生成
        """
        self._paused = False
        self._pause_event.set()
        logger.info("[SubAgentManager] 全局暂停已解除")

    def get_stats(self) -> Dict[str, Any]:
        """
        获取管理器统计信息

        Returns:
            包含并发数、深度、总数等的字典
        """
        status_counts: Dict[str, int] = {}
        for agent in self._agents.values():
            s = agent.status
            status_counts[s] = status_counts.get(s, 0) + 1

        return {
            "total_agents": len(self._agents),
            "total_spawned": self._total_spawned,
            "total_completed": self._total_completed,
            "total_errors": self._total_errors,
            "current_depth": self._spawn_depth,
            "max_concurrent": self.MAX_CONCURRENT,
            "max_spawn_depth": self.MAX_SPAWN_DEPTH,
            "paused": self._paused,
            "status_counts": status_counts,
        }

    def set_parent_budget(self, budget: IterationBudget):
        """
        设置父级预算（子 Agent 会与父级共享）

        Args:
            budget: 父级迭代预算
        """
        self._parent_budget = budget

    # --------------------------------------------------------
    # 内部方法
    # --------------------------------------------------------

    async def _run_with_semaphore(
        self,
        agent: SubAgent,
        parent_context: Dict[str, Any],
    ):
        """
        通过信号量控制并发执行子 Agent

        对标 Hermes 的并发限制:
        - 最多 MAX_CONCURRENT 个子 Agent 同时运行
        - 超出的排队等待
        """
        async with self._semaphore:
            try:
                # 执行子 Agent
                await agent.run(parent_context)

                # 更新统计
                if agent.status == "completed":
                    self._total_completed += 1
                elif agent.status == "error":
                    self._total_errors += 1

            except Exception as e:
                agent.status = "error"
                agent.error = str(e)
                self._total_errors += 1
                logger.error(
                    f"[SubAgentManager] _run_with_semaphore 异常: {e}",
                    exc_info=True,
                )

            finally:
                self._spawn_depth = max(0, self._spawn_depth - 1)

                # Hook: subagent_ended
                hook_manager = self._get_hook_manager()
                outcome = self._status_to_outcome(agent.status)
                await hook_manager.fire(
                    SubAgentHook.ENDED,
                    context=self,
                    data={
                        "agent_id": agent.id,
                        "outcome": outcome,
                        "agent_type": agent.agent_type.value,
                        "result_preview": (
                            agent.result[:200] if agent.result else None
                        ),
                        "error": agent.error,
                    },
                )

                logger.info(
                    f"[SubAgentManager] 子 Agent 结束: id={agent.id[:8]} "
                    f"type={agent.agent_type.value} status={agent.status} "
                    f"outcome={outcome}"
                )

    @staticmethod
    def _status_to_outcome(status: str) -> str:
        """
        将子 Agent 状态映射为 Hook outcome

        对标 OpenClaw outcome 枚举: ok / error / timeout / killed
        """
        mapping = {
            "completed": "ok",
            "error": "error",
            "cancelled": "killed",
            "spawning": "error",
            "running": "error",
        }
        return mapping.get(status, "error")

    @staticmethod
    def _get_hook_manager():
        """
        获取全局钩子管理器

        延迟导入以避免循环依赖。
        如果钩子系统不可用，返回一个空操作的代理对象。
        """
        try:
            from app.core.plugin_hooks import get_hook_manager
            return get_hook_manager()
        except Exception:
            # 钩子系统不可用时，返回空操作代理
            return _NoopHookManager()


# ============================================================
# 空操作钩子代理（钩子系统不可用时使用）
# ============================================================

class _NoopHookManager:
    """当 PluginHookManager 不可用时的空操作代理"""

    async def fire(self, hook_name: str, context: Any = None, data: Any = None) -> Any:
        return data


# ============================================================
# 7. 全局单例
# ============================================================

_sub_agent_manager_instance: Optional[SubAgentManager] = None


def get_sub_agent_manager() -> SubAgentManager:
    """获取全局子 Agent 管理器单例"""
    global _sub_agent_manager_instance
    if _sub_agent_manager_instance is None:
        _sub_agent_manager_instance = SubAgentManager()
    return _sub_agent_manager_instance


def reset_sub_agent_manager():
    """重置子 Agent 管理器（测试用）"""
    global _sub_agent_manager_instance
    _sub_agent_manager_instance = None


# ============================================================
# 8. Agent 工具注册 — initialize_subagent_tools()
# ============================================================

def initialize_subagent_tools():
    """
    将子 Agent 管理功能注册为 Agent 可调用的工具

    注册 7 个工具到 AgentToolRegistry:
    - agent_spawn: 生成子 Agent（异步）
    - agent_spawn_and_wait: 生成并等待完成
    - agent_cancel: 取消子 Agent
    - agent_list: 列出所有子 Agent
    - agent_status: 获取子 Agent 状态
    - agent_pause_all: 全局暂停
    - agent_resume_all: 全局恢复
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[SubAgent] 开始注册子 Agent 工具...")

    # --------------------------------------------------------
    # 工具 1: agent_spawn — 生成子 Agent（异步，不等待完成）
    # --------------------------------------------------------
    async def _agent_spawn(
        agent_type: str,
        task: str,
        max_iterations: int = 50,
        novel_id: int = 0,
    ):
        """生成子 Agent（异步，返回 Agent ID）"""
        try:
            # 解析 Agent 类型
            try:
                sa_type = SubAgentType(agent_type)
            except ValueError:
                return {
                    "success": False,
                    "error": f"未知的 Agent 类型: {agent_type}，"
                             f"可选: {[t.value for t in SubAgentType]}",
                }

            config = SubAgentConfig(
                agent_type=sa_type,
                task=task,
                max_iterations=max_iterations,
                parent_novel_id=novel_id if novel_id else None,
                spawn_mode="run",
            )

            manager = get_sub_agent_manager()
            parent_context = {"summary": f"由主 Agent 委托的{sa_type.value}任务"}

            agent = await manager.spawn(config, parent_context)

            return {
                "success": True,
                "agent_id": agent.id,
                "agent_type": sa_type.value,
                "status": agent.status,
                "message": (
                    f"子 Agent 已生成: type={sa_type.value}, id={agent.id[:8]}"
                ),
            }
        except RuntimeError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            logger.error(f"[SubAgent] agent_spawn 异常: {e}", exc_info=True)
            return {"success": False, "error": f"生成子 Agent 失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_spawn",
        description="生成一个独立子 Agent（异步执行，立即返回 Agent ID）。"
                    "子 Agent 拥有独立对话历史和迭代预算，适合委托独立任务。",
        func=_agent_spawn,
        schema={
            "type": "object",
            "properties": {
                "agent_type": {
                    "type": "string",
                    "description": (
                        "Agent 类型: general/explore/analyze/write/review/coordinator"
                    ),
                },
                "task": {
                    "type": "string",
                    "description": "任务描述（要具体、明确）",
                },
                "max_iterations": {
                    "type": "integer",
                    "description": "最大迭代次数（默认 50）",
                    "default": 50,
                },
                "novel_id": {
                    "type": "integer",
                    "description": "关联的小说 ID（可选）",
                    "default": 0,
                },
            },
            "required": ["agent_type", "task"],
        },
        category="agent",
    )

    # --------------------------------------------------------
    # 工具 2: agent_spawn_and_wait — 生成并等待完成
    # --------------------------------------------------------
    async def _agent_spawn_and_wait(
        agent_type: str,
        task: str,
        max_iterations: int = 50,
        novel_id: int = 0,
    ):
        """生成子 Agent 并等待完成，返回结果"""
        try:
            # 解析 Agent 类型
            try:
                sa_type = SubAgentType(agent_type)
            except ValueError:
                return {
                    "success": False,
                    "error": f"未知的 Agent 类型: {agent_type}",
                }

            config = SubAgentConfig(
                agent_type=sa_type,
                task=task,
                max_iterations=max_iterations,
                parent_novel_id=novel_id if novel_id else None,
                spawn_mode="run",
            )

            manager = get_sub_agent_manager()
            parent_context = {"summary": f"由主 Agent 委托的{sa_type.value}任务"}

            result = await manager.spawn_and_wait(config, parent_context)

            return {
                "success": True,
                "agent_type": sa_type.value,
                "result": result,
            }
        except RuntimeError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            logger.error(
                f"[SubAgent] agent_spawn_and_wait 异常: {e}", exc_info=True
            )
            return {"success": False, "error": f"子 Agent 执行失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_spawn_and_wait",
        description="生成子 Agent 并同步等待其完成，返回执行结果。"
                    "适合需要立即使用子 Agent 结果的场景。",
        func=_agent_spawn_and_wait,
        schema={
            "type": "object",
            "properties": {
                "agent_type": {
                    "type": "string",
                    "description": (
                        "Agent 类型: general/explore/analyze/write/review/coordinator"
                    ),
                },
                "task": {
                    "type": "string",
                    "description": "任务描述（要具体、明确）",
                },
                "max_iterations": {
                    "type": "integer",
                    "description": "最大迭代次数（默认 50）",
                    "default": 50,
                },
                "novel_id": {
                    "type": "integer",
                    "description": "关联的小说 ID（可选）",
                    "default": 0,
                },
            },
            "required": ["agent_type", "task"],
        },
        category="agent",
    )

    # --------------------------------------------------------
    # 工具 3: agent_cancel — 取消子 Agent
    # --------------------------------------------------------
    async def _agent_cancel(agent_id: str):
        """取消指定子 Agent"""
        try:
            manager = get_sub_agent_manager()
            await manager.cancel_agent(agent_id)
            return {"success": True, "message": f"子 Agent {agent_id[:8]} 已取消"}
        except Exception as e:
            logger.error(f"[SubAgent] agent_cancel 异常: {e}", exc_info=True)
            return {"success": False, "error": f"取消失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_cancel",
        description="取消一个正在运行的子 Agent",
        func=_agent_cancel,
        schema={
            "type": "object",
            "properties": {
                "agent_id": {
                    "type": "string",
                    "description": "子 Agent ID",
                },
            },
            "required": ["agent_id"],
        },
        category="agent",
    )

    # --------------------------------------------------------
    # 工具 4: agent_list — 列出所有子 Agent
    # --------------------------------------------------------
    async def _agent_list():
        """列出所有子 Agent 状态"""
        try:
            manager = get_sub_agent_manager()
            agents = manager.list_agents()
            stats = manager.get_stats()
            return {
                "success": True,
                "agents": agents,
                "stats": stats,
            }
        except Exception as e:
            logger.error(f"[SubAgent] agent_list 异常: {e}", exc_info=True)
            return {"success": False, "error": f"列出失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_list",
        description="列出所有子 Agent 的状态、预算、结果摘要",
        func=_agent_list,
        schema={"type": "object", "properties": {}},
        category="agent",
    )

    # --------------------------------------------------------
    # 工具 5: agent_status — 获取子 Agent 状态
    # --------------------------------------------------------
    async def _agent_status(agent_id: str):
        """获取指定子 Agent 的详细状态"""
        try:
            manager = get_sub_agent_manager()
            agent = manager.get_agent(agent_id)
            if agent is None:
                return {
                    "success": False,
                    "error": f"未找到子 Agent: {agent_id}",
                }
            return {"success": True, **agent.get_status()}
        except Exception as e:
            logger.error(f"[SubAgent] agent_status 异常: {e}", exc_info=True)
            return {"success": False, "error": f"查询失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_status",
        description="获取指定子 Agent 的详细状态（预算、对话长度、结果等）",
        func=_agent_status,
        schema={
            "type": "object",
            "properties": {
                "agent_id": {
                    "type": "string",
                    "description": "子 Agent ID",
                },
            },
            "required": ["agent_id"],
        },
        category="agent",
    )

    # --------------------------------------------------------
    # 工具 6: agent_pause_all — 全局暂停
    # --------------------------------------------------------
    async def _agent_pause_all():
        """全局暂停子 Agent 生成"""
        try:
            manager = get_sub_agent_manager()
            manager.pause_all()
            return {"success": True, "message": "子 Agent 管理器已全局暂停"}
        except Exception as e:
            logger.error(f"[SubAgent] agent_pause_all 异常: {e}", exc_info=True)
            return {"success": False, "error": f"暂停失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_pause_all",
        description="全局暂停子 Agent 管理器（阻止新子 Agent 生成，已运行的不受影响）",
        func=_agent_pause_all,
        schema={"type": "object", "properties": {}},
        category="agent",
    )

    # --------------------------------------------------------
    # 工具 7: agent_resume_all — 全局恢复
    # --------------------------------------------------------
    async def _agent_resume_all():
        """全局恢复子 Agent 生成"""
        try:
            manager = get_sub_agent_manager()
            manager.resume_all()
            return {"success": True, "message": "子 Agent 管理器已恢复"}
        except Exception as e:
            logger.error(f"[SubAgent] agent_resume_all 异常: {e}", exc_info=True)
            return {"success": False, "error": f"恢复失败: {e}"}

    AgentToolRegistry.register_tool(
        name="agent_resume_all",
        description="恢复子 Agent 管理器（允许生成新的子 Agent）",
        func=_agent_resume_all,
        schema={"type": "object", "properties": {}},
        category="agent",
    )

    # --------------------------------------------------------
    # 注册完成
    # --------------------------------------------------------
    stats = AgentToolRegistry.get_stats()
    agent_tools = [t for t in stats.get("tool_names", []) if t.startswith("agent_")]
    logger.info(
        f"[SubAgent] 子 Agent 工具注册完成: {len(agent_tools)} 个工具 "
        f"({', '.join(agent_tools)})"
    )

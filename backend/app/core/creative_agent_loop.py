"""
V15.0 统一 Agent Loop — 三大架构融合的核心引擎

对标:
  - Claude Code query.ts: State 状态机 + transition reason 多路径恢复
  - Hermes run_agent.py: 迭代预算(90) + 记忆 Nudge + GoalManager 集成
  - OpenClaw run.ts: Hook 注入 + 工具策略管道

会话模式 (SessionType):
  - CREATIVE: 深度创作/改写模式（高预算、多工具调用）
  - CONVERSATIONAL: 陪伴聊天/全局答疑模式（低预算=1~2次、仅只读工具）

结构合一（统一 Agent Runtime 阶段）:
  状态机 / 预算 / hooks / 确认门 / 回退语义 / 权限 / 审计 七维已迁至
  app/core/agent_runtime.py 统一内核；本模块是 BLOCKING 通道的运行期
  宿主与形态出口（/api/agent、/ai/chat 阻塞式），迁移定义经文件头
  导入 re-export，既有导入面（ai.py / agent.py / sub_agent / 测试）零改动。
  AssistantToolLoop（/ai/chat/stream）与本模块共用同一内核。
"""

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set

# P3: 模块级导入 AgentToolRegistry 以支持单元测试 patch（避免函数内 local import 影子化）
from app.core.agent_tool_registry import AgentToolRegistry
# 结构合一：七维机制取自统一内核（re-export 见下方迁移注记）
from app.core.agent_runtime import (
    HookBus,
    IterationBudget,
    LoopState,
    SessionType,
    ToolCallResult,
    TransitionReason,
    classify_failure,
    execute_tool_call,
    transition,
)
from app.core.prompt_registry import get_prompt
from app.core.session_journal import new_session_id

logger = logging.getLogger(__name__)


# ============================================================
# 前置事实检索门控 — “有据可查”防猜测硬约束 (System Prompt Restriction)
# ============================================================

GROUNDING_HARD_CONSTRAINT = """【有据可查硬约束】你必须严格基于证据回答，严禁猜测、杜撰或推演。证据来源按优先级：
1. 当前作品知识库（system 提示中的【当前作品知识库】片段，正文原文标注 [第X章]）—— 正文即使是不完整的开篇/章节，其中明确写到的地点、人物、事件、状态同样可以作为依据；
2. 已加载的 character（角色档案）、world_setting（世界设定）与 item_trajectory（物品轨迹）设定；
3. 工具/检索返回的结果。
任何关于人物位置、世界状态、物品去向的陈述，必须在回复中给出引用的依据来源（如：根据[第1章]；根据《赤霄剑轨迹档案》第 5 条记录）。
只有上述全部证据来源均未记载该实体当前状态时，才允许回复：“【核对失败】：未查到关于<实体名>的相关历史状态记载，无法判定其当前状态，请在设定中予以补充。”"""


def get_grounding_constraint() -> str:
    """有据可查硬约束（Prompt Registry：agent_grounding_hard_constraint，发布即生效）。

    代码里的 GROUNDING_HARD_CONSTRAINT 是 default；
    config/prompts/agent_grounding_hard_constraint.md 存在时以文件为准（mtime 缓存）。
    """
    return get_prompt("agent_grounding_hard_constraint", GROUNDING_HARD_CONSTRAINT)


# ============================================================
# 状态机定义 — 已迁至统一内核 app/core/agent_runtime.py
# （LoopState / SessionType / TransitionReason 由文件头导入并 re-export，
#   ai.py / agent.py / sub_agent / 测试等既有导入面零改动）
# ============================================================


# ============================================================
# 迭代预算 — 已迁至统一内核 app/core/agent_runtime.py
# （IterationBudget 由文件头导入并 re-export，
#   sub_agent 的 from ...creative_agent_loop import IterationBudget 保持可用）
# ============================================================


# ============================================================
# Token 预算 (对标 Claude Code TokenBudget)
# ============================================================

@dataclass
class TokenBudget:
    """Token 预算管理"""
    max_context_tokens: int = 128000
    compression_threshold: float = 0.75    # 75% 时触发压缩
    warning_threshold: float = 0.85        # 85% 警告
    critical_threshold: float = 0.95       # 95% 紧急

    @property
    def compression_trigger(self) -> int:
        return int(self.max_context_tokens * self.compression_threshold)

    @property
    def critical_trigger(self) -> int:
        return int(self.max_context_tokens * self.critical_threshold)


# ============================================================
# 循环上下文 (每轮迭代的完整状态)
# ============================================================

@dataclass
class LoopContext:
    """Agent Loop 的完整运行上下文"""
    # 基础信息
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    novel_id: Optional[int] = None
    user_message: str = ""

    # 消息历史
    messages: List[Dict[str, Any]] = field(default_factory=list)

    # 迭代控制
    turn_count: int = 0
    state: LoopState = LoopState.IDLE
    last_transition: TransitionReason = TransitionReason.USER_INPUT

    # 预算
    iteration_budget: IterationBudget = field(default_factory=IterationBudget)
    token_budget: TokenBudget = field(default_factory=TokenBudget)
    total_tokens_used: int = 0

    # 工具调用统计
    tool_calls_made: int = 0
    tool_errors: int = 0

    # 目标管理
    active_goal: Optional[str] = None
    goal_turns_used: int = 0

    # 时间追踪
    start_time: float = field(default_factory=time.time)
    last_activity_time: float = field(default_factory=time.time)

    # 中间结果
    final_response: str = ""
    error_message: str = ""
    # 最后一次 LLM 调用的原始错误详情（429/401/网络等），供上层错误分类展示
    last_llm_error: str = ""

    # V15.0 安全：工具白名单（None = 全部可用，自主模式下只暴露安全工具）
    allowed_tools: Optional[Set[str]] = None

    # 会话类型：CREATIVE=深度创作 / CONVERSATIONAL=轻量聊天
    session_type: SessionType = SessionType.CREATIVE

    # 会话档位（T-013c）：由调用方在建立会话时显式声明；None/缺省 = global。
    # 唯一消费者是 agent_runtime.resolve_session_tier(ctx) → authorize_tool 的档位门禁，
    # 绝不从请求体/工具参数读取（与 STREAM 通道 RuntimeContext.tier 同构）。
    tier: Optional[str] = None

    # T-137：本轮实际由哪个引擎产出（"legacy" | "dsh" | "invalid"）。
    # 只给日志与验收读，不进 agent.py 的响应模型（那个文件 T-182 在改，本仓不动）。
    engine: str = ""

    # T-105：novel_id 是否构成"服务端会话事实"（resolve_session_scope 的 ③ 号来源）。
    # 创作侧与 STREAM 通道 RuntimeContext 同构：novel_id 由入口（后端路由）传入，
    # 不是模型自报；缺省 False = 未声明的地方一律不放宽。
    novel_id_is_session_context: bool = False

    # V19: 前端模型配置覆盖（provider/model/api_key/base_url/temperature 等）
    # 当 CONVERSATIONAL 模式由 /api/ai/chat 路由进来时，携带前端的模型选择
    llm_config: Optional[Dict[str, Any]] = None

    # V19: 跳过 PromptLayerAssembler（CONVERSATIONAL 模式下前端已有自己的 system prompt）
    skip_prompt_assembly: bool = False

    # 取消信号
    _cancel_event: Optional[asyncio.Event] = field(default=None, repr=False)

    def mark_activity(self):
        self.last_activity_time = time.time()

    def request_cancel(self):
        if self._cancel_event:
            self._cancel_event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    @property
    def elapsed_seconds(self) -> float:
        return time.time() - self.start_time


# ============================================================
# 工具调用结果 — 已迁至统一内核 app/core/agent_runtime.py
# （ToolCallResult 由文件头导入并 re-export）
# ============================================================


# ============================================================
# Agent Loop 配置
# ============================================================

@dataclass
class AgentLoopConfig:
    """Agent Loop 配置"""
    max_iterations: int = 90              # 最大迭代次数 (Hermes 同款)
    max_react_steps: int = 10             # 单次请求最大 ReAct 步数
    nudge_interval: int = 5               # 每 N 轮触发记忆 Nudge
    temperature: float = 0.3              # LLM 温度
    max_tokens_per_call: int = 4000       # 单次 LLM 调用最大 Token
    feature_domain: str = "writing"       # 功能域
    enable_goal_manager: bool = True      # 启用目标管理
    enable_context_compression: bool = True  # 启用上下文压缩
    enable_tool_policy: bool = True       # 启用工具策略
    enable_error_recovery: bool = True    # 启用错误恢复
    enable_hooks: bool = True             # 启用插件钩子
    enable_facts_gate: bool = True        # 启用后置 L1 事实层门控（CONVERSATIONAL 防幻觉防线）


# ============================================================
# T-137：创作入口的引擎选择点（默认内核 / legacy 回旧路径）
# ------------------------------------------------------------
# 入口名只在这里出现一次：档位（creative）与引擎都靠它查表，请求体里的
# tier / engine 字段没有任何代码读取（红线：档位与引擎都不来自请求参数）。
# 与孵化入口（INCUBATE_ENTRY）同一套口径：resolve_entry_tier 不看
# AGENT_TIER_ENFORCEMENT 开关——创作域从 T-013c 起就显式声明 creative，
# 关掉全局闸门不该让它的内核调用降级成"无档位"。
CREATIVE_ENTRY = "agent_blocking_loop"


# ============================================================
# 主引擎: CreativeAgentLoop
# ============================================================

class CreativeAgentLoop:
    """
    V15.0 统一 Agent Loop — 三大架构融合的核心引擎

    对标 Claude Code query.ts 的 State 状态机设计:
    - 显式状态 + transition reason
    - 多路径恢复 (reactive_compact / collapse_drain / error_retry)
    - 迭代预算 (Hermes) — 根据 SessionType 动态分配
    - Hook 注入 (OpenClaw)
    - 单一 Agent 内核，多形态出口（CREATIVE / CONVERSATIONAL）
    """

    def __init__(self, config: Optional[AgentLoopConfig] = None):
        self.config = config or AgentLoopConfig()
        self._hooks = HookBus()  # 统一内核钩子总线（七维之三）
        self._tool_policy = None
        self._context_compressor = None
        self._error_recovery = None
        self._goal_manager = None
        self._running = False
        self._current_ctx: Optional[LoopContext] = None  # V13.0: 存储当前上下文以支持 cancel()

    # --------------------------------------------------------
    # Hook 注册 (对标 OpenClaw Plugin Hooks)
    # --------------------------------------------------------

    def register_hook(self, hook_name: str, handler: Callable):
        """注册插件钩子（机制在统一内核 HookBus，签名不变）"""
        self._hooks.register(hook_name, handler)

    async def _fire_hooks(self, hook_name: str, context: LoopContext, data: Any = None) -> Any:
        """触发钩子链（机制在统一内核 HookBus，开关仍看 config.enable_hooks）"""
        return await self._hooks.fire(
            hook_name, context, data, enabled=self.config.enable_hooks,
        )

    # --------------------------------------------------------
    # T-137：内核分支（默认态；legacy 走下面的主入口原逻辑）
    # --------------------------------------------------------

    async def _run_via_kernel(
        self,
        ctx: LoopContext,
        *,
        user_message: str,
        context_messages: Optional[List[Dict]],
        engine: str,
    ) -> LoopContext:
        """本轮交给内核（与全局/孵化同一条思考链路）。

        上下文只做**形状转换**（system/历史/user 摊平成一条 prompt），不重建、不裁剪；
        档位按入口取（agent_blocking_loop → creative）；"当前作品"随会话进内核
        （T-132：只经 env → 插件控制字段 scope_novel_id，绝不写进 prompt 让模型自报）。

        失败：state=ERROR + **中性** error_message，结构化明细（status/reason/门禁）
        只进日志。绝不回落本类循环 —— 回落会把"没切过去"伪装成成功。
        """
        from app.api.ai import (
            _engine_user_message,
            _flatten_messages_for_dsh,
            _gate_payload,
            _kernel_failure,
        )
        from app.core import dsh_bridge
        from app.core.agent_tier import resolve_entry_tier

        ctx.engine = engine
        msgs: List[Dict[str, Any]] = [m for m in (context_messages or []) if isinstance(m, dict)]
        # skip_prompt_assembly 的调用方（创作面板）已经把**本轮用户消息**放进 context_messages
        # 末尾，这里不重复追加；否则会同一句话出现两次。
        if not (
            msgs
            and str(msgs[-1].get("role") or "") == "user"
            and str(msgs[-1].get("content") or "").strip() == (user_message or "").strip()
        ):
            msgs = msgs + [{"role": "user", "content": user_message or ""}]

        tier_value = resolve_entry_tier(CREATIVE_ENTRY).value
        logger.info(
            "[AgentLoop] 引擎=%s：本轮交给内核（入口 %s 档位=%s novel=%s）",
            engine,
            CREATIVE_ENTRY,
            tier_value,
            ctx.novel_id,
        )
        result = await dsh_bridge.run_assistant_task(
            _flatten_messages_for_dsh(msgs),
            tier=tier_value,
            timeout_s=110.0,
            novel_id=ctx.novel_id,
            chat_session_id=(
                str(getattr(ctx, "session_id", "") or "").strip()
                or new_session_id("creative")
            ),
        )
        if result.ok and result.status == dsh_bridge.STATUS_OK and result.text.strip():
            ctx.final_response = result.text.strip()
            ctx.turn_count = 1
            transition(ctx, LoopState.COMPLETE, TransitionReason.LLM_RESPONSE)
            logger.info("[AgentLoop] 回复来源=内核 DSH（%.1fs）", result.elapsed_s)
            return ctx

        status, reason = _kernel_failure(result)
        logger.error(
            "[AgentLoop] 内核路径失败（不回落，靠显式改开关回滚）：status=%s reason=%s gate=%s",
            status,
            reason,
            _gate_payload(result),
        )
        ctx.error_message = _engine_user_message(status)
        ctx.final_response = ctx.error_message
        transition(ctx, LoopState.ERROR, TransitionReason.ERROR_ESCALATE)
        return ctx

    # --------------------------------------------------------
    # 主入口
    # --------------------------------------------------------

    async def run(
        self,
        user_message: str,
        novel_id: Optional[int] = None,
        context_messages: Optional[List[Dict]] = None,
        active_goal: Optional[str] = None,
        parent_budget: Optional[IterationBudget] = None,
        allowed_tools: Optional[Set[str]] = None,
        session_type: SessionType = SessionType.CREATIVE,
        llm_config: Optional[Dict[str, Any]] = None,
        skip_prompt_assembly: bool = False,
        tier: Optional[str] = None,
    ) -> LoopContext:
        """
        Agent Loop 主入口 — 单一内核，多形态出口

        流程:
        1. 初始化 LoopContext（根据 session_type 动态分配预算）
        2. 构建初始消息列表
        3. 进入 State 状态机循环
        4. 每轮: 上下文预处理 → Hook → LLM → 工具执行 → 状态转移
        5. 终止条件: 无工具调用 / 预算耗尽 / 目标完成 / 取消 / 错误

        Args:
            session_type: 会话类型 — CREATIVE(深度创作,高预算) / CONVERSATIONAL(轻量聊天,预算=2)
            allowed_tools: 工具白名单（None = 全部可用）。
                          CONVERSATIONAL 模式下自动限制为只读工具。
            llm_config: V19 前端模型配置覆盖（provider/model/api_key/base_url 等）。
                        CONVERSATIONAL 模式由 /api/ai/chat 路由时传入。
            skip_prompt_assembly: V19 是否跳过 PromptLayerAssembler 四层组装。
                        CONVERSATIONAL 模式下前端已有自己的 system prompt。
            tier: 会话档位（global / incubation / creative）。只由入口在建立会话时
                  显式声明（经 app.core.agent_tier.tier_for_entry）；缺省 None = global，
                  与三档分层前行为逐位一致。
        """
        # ---- T-137：引擎选择点（创作执行入口）----
        #   未设开关 ⇒ dsh：本轮交给内核（下面 return 前不碰本类循环的任何一轮）；
        #   非 dsh 取值已无处可取（T-297 把枚举收敛成只剩 dsh、未知值回落 dsh），
        #   本类循环的原逻辑因此只作为**不可达的旧路径**保留在下面，等 B 阶段收尾。
        #   T-304：解析器不再抛配置错误，原来那圈 except 守卫（伪造 state=ERROR）
        #          不可达，已删。
        from app.core import dsh_bridge

        _engine = dsh_bridge.assistant_engine_for_entry(CREATIVE_ENTRY)

        # 根据会话类型动态分配迭代预算
        if session_type == SessionType.CONVERSATIONAL:
            # 聊天模式：限制为 2 次迭代（通常只需一次 THINKING 或单次只读工具查询）
            effective_max_iterations = min(self.config.max_iterations, 2)
        elif session_type == SessionType.COMPARE:
            # 抽卡对比模式：限制为 3 次迭代（允许少量只读工具调用收集上下文后生成）
            effective_max_iterations = min(self.config.max_iterations, 3)
        else:
            # 创作模式：释放完整迭代预算
            effective_max_iterations = self.config.max_iterations

        # 初始化上下文
        ctx = LoopContext(
            novel_id=novel_id,
            user_message=user_message,
            active_goal=active_goal,
            allowed_tools=allowed_tools,
            session_type=session_type,
            llm_config=llm_config,
            skip_prompt_assembly=skip_prompt_assembly,
            tier=tier,
            # T-105：本次会话所属作品由调用方（创作侧后端入口）确定 ⇒ 会话事实
            novel_id_is_session_context=True,
            _cancel_event=asyncio.Event(),
        )

        # 迭代预算 (支持父子共享)
        if parent_budget:
            ctx.iteration_budget = parent_budget.create_child_budget(
                effective_max_iterations
            )
        else:
            ctx.iteration_budget = IterationBudget(
                max_iterations=effective_max_iterations
            )

        logger.info(
            f"[AgentLoop] 启动 session={ctx.session_id[:8]} novel={novel_id} "
            f"mode={session_type.value} budget={effective_max_iterations} engine={_engine}"
        )

        # T-137：dsh ⇒ 本轮整块交给内核，本类循环一轮都不跑（也不做只读白名单收窄：
        # 内核侧的工具面与档位天花板由插件的门禁 + P-05 统一裁决，两套收窄只会互相打架）。
        if _engine == dsh_bridge.ASSISTANT_ENGINE_DSH:
            return await self._run_via_kernel(
                ctx,
                user_message=user_message,
                context_messages=context_messages,
                engine=_engine,
            )
        ctx.engine = _engine

        # CONVERSATIONAL / COMPARE 模式：自动限制为只读工具
        if session_type in (SessionType.CONVERSATIONAL, SessionType.COMPARE):
            mode_label = "CONVERSATIONAL" if session_type == SessionType.CONVERSATIONAL else "COMPARE"
            # 1. 自动限制工具白名单为 READ 级别（禁用一切 WRITE 工具）
            if ctx.allowed_tools is None:
                try:
                    read_only_tools = AgentToolRegistry.get_read_only_tool_names()
                    ctx.allowed_tools = read_only_tools
                    logger.info(
                        f"[AgentLoop] {mode_label} 模式: 已限制为 {len(read_only_tools)} 个只读工具"
                    )
                except Exception as e:
                    logger.warning(f"[AgentLoop] 只读工具过滤失败: {e}")

            # 2. CONVERSATIONAL 模式额外注入当前小说的创作语境（COMPARE 模式跳过）
            if session_type == SessionType.CONVERSATIONAL and novel_id:
                try:
                    novel_context = await self._inject_novel_context(novel_id)
                    if novel_context:
                        # 将创作语境作为 system 消息注入到消息历史头部
                        context_messages = (context_messages or []) + [{
                            "role": "system",
                            "content": f"[创作语境自动注入]\n{novel_context}",
                        }]
                except Exception as e:
                    logger.warning(f"[AgentLoop] 创作语境注入失败: {e}")

                # 3. 前置事实检索门控：注入“有据可查”防猜测硬约束（Prompt Registry 管控）
                context_messages = (context_messages or []) + [{
                    "role": "system",
                    "content": get_grounding_constraint(),
                }]

        # 构建初始消息
        # V19: 当 skip_prompt_assembly=True 时，context_messages 已含最后一条 user 消息
        ctx.messages = self._build_initial_messages(
            user_message, context_messages,
            skip_append_user=skip_prompt_assembly,
        )

        # Hook: on_session_start
        await self._fire_hooks("on_session_start", ctx)

        # ===== 会话事件流（Harness: Model-visible means logged） =====
        # 阻塞通道入口绑定会话；下游 llm_helper 据此自动落 assistant/message，
        # 工具执行由 execute_and_audit 统一落 tool/call 与 tool/result。
        from app.core.session_journal import (
            append as _append_event,
            new_session_id as _new_sid,
            set_current_session as _set_sid,
        )
        self.session_id = (
            getattr(ctx, "session_id", "")
            or getattr(self, "session_id", "")
            or _new_sid("creative")
        )
        _set_sid(self.session_id)
        await _append_event(self.session_id, "session/start", {
            "channel": "blocking",
            "novel_id": str(getattr(ctx, "novel_id", "") or ""),
        })
        if user_message:
            await _append_event(self.session_id, "user/message", {"content": user_message})

        # ===== turn / step 生命周期（与 STREAM 通道语义对齐）=====
        # turn = 本次运行（一条用户指令），step = 一次模型请求 + 它调用的工具。
        # 阻塞通道此前只有 session/start|end，投影侧读不到轮次边界。
        self._turn_id = "t1"
        self._step_seq = 0
        self._step_id = ""
        await _append_event(self.session_id, "turn/start",
                            {"user_chars": len(user_message or "")}, turn_id=self._turn_id)

        self._running = True
        self._current_ctx = ctx  # 保存上下文引用以支持外部 cancel()

        try:
            while True:
                # 检查取消
                if ctx.is_cancelled:
                    transition(ctx, LoopState.CANCELLED, TransitionReason.USER_CANCEL)
                    break

                # 检查预算
                if ctx.iteration_budget.is_exhausted:
                    transition(ctx, LoopState.BUDGET_EXHAUSTED, TransitionReason.BUDGET_CHECK)
                    ctx.final_response = self._build_budget_exhausted_response(ctx)
                    break

                # 检查迭代上限
                if ctx.turn_count >= self.config.max_iterations:
                    transition(ctx, LoopState.BUDGET_EXHAUSTED, TransitionReason.BUDGET_CHECK)
                    ctx.final_response = "已达到最大迭代次数限制，任务暂停。"
                    break

                # 状态机主循环（每次迭代 = 一个 step）
                self._step_seq += 1
                self._step_id = f"st{self._step_seq}"
                await _append_event(self.session_id, "step/start",
                                    {"round": self._step_seq - 1},
                                    turn_id=self._turn_id, step_id=self._step_id)
                ctx = await self._step_state_machine(ctx)
                await _append_event(self.session_id, "step/end",
                                    {"state": str(getattr(ctx.state, "value", ctx.state)),
                                     "tools": getattr(ctx, "tool_calls_made", 0)},
                                    turn_id=self._turn_id, step_id=self._step_id)
                self._step_id = ""

                # 终止检查
                if ctx.state in (LoopState.COMPLETE, LoopState.ERROR,
                                 LoopState.BUDGET_EXHAUSTED, LoopState.CANCELLED):
                    break

        except Exception as e:
            logger.error(f"[AgentLoop] 未捕获异常: {e}", exc_info=True)
            transition(ctx, LoopState.ERROR)
            ctx.error_message = str(e)
            ctx.final_response = f"Agent 运行异常: {e}"
            # 触发 on_error 钩子
            await self._fire_hooks("on_error", ctx, {"error": str(e), "type": type(e).__name__})

        finally:
            self._running = False
            ctx.mark_activity()

            # Hook: on_session_end
            await self._fire_hooks("on_session_end", ctx)

            if getattr(self, "session_id", ""):
                _turn_id = getattr(self, "_turn_id", "")
                if getattr(self, "_step_id", ""):
                    # 异常打断的 step 必须闭合（否则投影把这一轮当成仍在进行）
                    await _append_event(self.session_id, "step/end",
                                        {"reason": "aborted"}, turn_id=_turn_id,
                                        step_id=self._step_id)
                    self._step_id = ""
                await _append_event(self.session_id, "turn/end", {
                    "state": str(getattr(ctx.state, "value", ctx.state)),
                }, turn_id=_turn_id)
                await _append_event(self.session_id, "session/end", {
                    "state": str(getattr(ctx.state, "value", ctx.state)),
                    "turns": getattr(ctx, "turn_count", 0),
                })

            logger.info(
                f"[AgentLoop] 结束 session={ctx.session_id[:8]} "
                f"state={ctx.state.value} turns={ctx.turn_count} "
                f"tools={ctx.tool_calls_made} tokens={ctx.total_tokens_used} "
                f"elapsed={ctx.elapsed_seconds:.1f}s"
            )

        # 后置质检过滤：L1 事实层守卫作为最终防线（仅 CONVERSATIONAL + 有小说语境）
        if (
            self.config.enable_facts_gate
            and session_type == SessionType.CONVERSATIONAL
            and novel_id
            and ctx.state == LoopState.COMPLETE
            and ctx.final_response
        ):
            try:
                await self._run_facts_gate(ctx)
            except Exception as e:
                logger.warning(f"[AgentLoop] 事实门控执行失败 (非致命): {e}")

        return ctx

    # --------------------------------------------------------
    # 后置事实门控 (L1 事实层守卫 — facts_only 模式)
    # --------------------------------------------------------

    async def _run_facts_gate(self, ctx: "LoopContext") -> None:
        """
        对 final_response 运行 facts_only 守卫模式（continuity_evidence /
        canon_evidence / hallucination，均为纯规则实现，无 LLM 调用）。
        非致命策略：命中 fail 时不拒绝输出，而是在回复末尾追加 Anomaly Warning，
        列出具体依据不符项，提示用户核对设定库。
        """
        try:
            # B4：guard 直连本地实现（GUARDS 就是 GuardService），不再问内核
            from app.services.guards_local import GUARDS
        except Exception:
            logger.exception("[AgentLoop] 事实门控依赖解析失败，本次跳过门控")
            return
        # 纯规则守卫为同步实现，放入线程池避免阻塞事件循环（线程语义不变）
        report = await asyncio.to_thread(
            GUARDS.run_guards, ctx.final_response, 1, "facts_only"
        )
        status = report.get("status") or report.get("overall_status", "pass")
        if status != "fail":
            return

        findings = report.get("findings", []) or []
        lines = []
        for f in findings[:5]:
            if isinstance(f, dict):
                msg = f.get("message") or f.get("issue") or f.get("description") or json.dumps(f, ensure_ascii=False)
            else:
                msg = str(f)
            lines.append(f"- {msg}")
        detail = "\n".join(lines) if lines else "- 存在与设定库依据不符的陈述，请人工核对。"

        ctx.final_response += (
            "\n\n---\n⚠️ 【Anomaly Warning · 事实门控】"
            "以下陈述未通过 L1 事实层守卫（连续性/正典证据核对），可能存在幻觉：\n"
            f"{detail}\n"
            "请以设定库与物品轨迹档案为准，必要时在创作中心补充相关设定。"
        )
        logger.warning(
            f"[AgentLoop] 事实门控命中 fail: session={ctx.session_id[:8]} "
            f"findings={len(findings)}"
        )

    # --------------------------------------------------------
    # 状态机单步
    # --------------------------------------------------------

    async def _step_state_machine(self, ctx: LoopContext) -> LoopContext:
        """状态机单步执行"""

        # === Phase 1: 上下文预处理 ===
        if self.config.enable_context_compression:
            ctx = await self._preprocess_context(ctx)

        # === Phase 2: Hook pre_llm_call ===
        await self._fire_hooks("pre_llm_call", ctx)

        # === Phase 3: LLM 调用 (带错误恢复) ===
        transition(ctx, LoopState.THINKING)
        ctx.mark_activity()

        response = None
        if self.config.enable_error_recovery:
            response = await self._call_llm_with_recovery(ctx)
        else:
            response = await self._call_llm_direct(ctx)

        if response is None:
            transition(ctx, LoopState.ERROR)
            # 保留原始错误详情（429/401/网络等），供上层分类展示；无详情时用通用文案
            ctx.error_message = ctx.last_llm_error or "LLM 调用失败，所有恢复策略已耗尽"
            ctx.final_response = "抱歉，AI 调用暂时不可用，请稍后重试。"
            # 触发 on_error 钩子
            await self._fire_hooks("on_error", ctx, {"error": ctx.error_message})
            return ctx

        # === Phase 3.5: Hook post_llm_call (V15.1 新增) ===
        await self._fire_hooks("post_llm_call", ctx, response)

        # === Phase 4: 解析 LLM 响应 ===
        tool_calls, text_response = self._parse_response(response)

        # === Phase 5: 处理工具调用 ===
        if tool_calls:
            transition(ctx, LoopState.TOOL_CALL, TransitionReason.TOOL_REQUESTED)

            # Hook: on_tool_calls
            tool_calls = await self._fire_hooks("on_tool_calls", ctx, tool_calls)

            # 执行工具 (带策略过滤)
            results = await self._execute_tools(tool_calls, ctx)

            # 将工具结果追加到消息
            # V15.0 修复：统一 tool_call_id（对标 Claude Code / OpenClaw sanitizeToolCallId）
            # assistant 消息和 tool 消息必须使用同一个 ID，否则违反 OpenAI 消息格式规范
            for tc, result in zip(tool_calls, results):
                call_id = f"call_{uuid.uuid4().hex[:8]}"
                ctx.messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc.get("arguments", {}), ensure_ascii=False),
                        }
                    }]
                })
                ctx.messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": self._truncate_tool_result(result, 2000),
                })

            ctx.tool_calls_made += len(tool_calls)
            ctx.turn_count += 1
            ctx.iteration_budget.consume(1)

            # 目标评估 (Hermes GoalManager)
            if self.config.enable_goal_manager and ctx.active_goal:
                ctx = await self._evaluate_goal(ctx, text_response)
                if ctx.state == LoopState.COMPLETE:
                    return ctx

            # 状态转移: 继续下一轮
            transition(ctx, LoopState.IDLE, TransitionReason.NEXT_TURN)
            return ctx

        else:
            # 无工具调用 → 最终响应
            ctx.final_response = text_response or ""
            transition(ctx, LoopState.COMPLETE, TransitionReason.LLM_RESPONSE)

            # Hook: on_complete
            await self._fire_hooks("on_complete", ctx)

            return ctx

    # --------------------------------------------------------
    # 上下文预处理 (对标 Claude Code 四层压缩)
    # --------------------------------------------------------

    async def _preprocess_context(self, ctx: LoopContext) -> LoopContext:
        """上下文预处理 — 检查是否需要压缩"""
        estimated_tokens = self._estimate_tokens(ctx.messages)

        # 超过压缩阈值
        if estimated_tokens > ctx.token_budget.compression_trigger:
            transition(ctx, LoopState.CONTEXT_COMPACT, TransitionReason.REACTIVE_COMPACT)

            # Hook: on_compact (通知插件固化重要记忆)
            await self._fire_hooks("on_compact", ctx)

            # 执行压缩
            if self._context_compressor:
                ctx.messages = await self._context_compressor.compress(
                    ctx.messages, ctx.token_budget
                )
            else:
                ctx.messages = self._simple_compress(ctx.messages)

            transition(ctx, LoopState.IDLE, TransitionReason.COLLAPSE_DRAIN)

        return ctx

    def _simple_compress(self, messages: List[Dict]) -> List[Dict]:
        """简单压缩: 保留 system + 头尾，中间折叠"""
        if len(messages) <= 8:
            return messages

        system_msgs = [m for m in messages if m.get("role") == "system"]
        recent_msgs = messages[-6:]  # 保留最近 6 条

        compressed_count = len(messages) - len(system_msgs) - len(recent_msgs)
        if compressed_count <= 0:
            return messages

        summary = {
            "role": "system",
            "content": f"[上下文压缩: {compressed_count} 条历史消息已折叠为摘要]"
        }

        return system_msgs[:2] + [summary] + recent_msgs

    # --------------------------------------------------------
    # LLM 调用 (带错误恢复)
    # --------------------------------------------------------

    async def _call_llm_with_recovery(self, ctx: LoopContext) -> Optional[str]:
        """
        多层错误恢复 (对标 Claude Code)
        Layer 1: ContextTooLarge → 紧急压缩 → 重试
        Layer 2: RateLimit → 凭证轮转 → 重试
        Layer 3: MaxOutputTokens → 升级限制 → 重试
        Layer 4: AuthError → 备用模型 → 重试
        Layer 5: 全部失败 → 返回 None
        """
        max_retries = 3
        last_error: Optional[Exception] = None
        for attempt in range(max_retries):
            try:
                return await self._call_llm_direct(ctx)
            except Exception as e:
                last_error = e
                error_str = str(e).lower()
                fc = classify_failure(e, context="llm")
                logger.warning(
                    f"[AgentLoop] LLM 调用失败 (attempt {attempt+1}/{max_retries}) "
                    f"[{fc.value}]: {e}"
                )

                if "context length" in error_str or "too many tokens" in error_str:
                    # Layer 1: 紧急压缩
                    ctx.messages = self._simple_compress(ctx.messages)
                    continue

                if "rate limit" in error_str or "429" in error_str:
                    # Layer 2: 等待后重试
                    await asyncio.sleep(2 ** attempt)
                    continue

                if "max output" in error_str:
                    # Layer 3: 不重试，直接降级响应
                    return "输出内容过长，已自动截断。请尝试更具体的指令。"

                if attempt == max_retries - 1:
                    # Layer 4: 最终失败
                    if last_error is not None:
                        ctx.last_llm_error = str(last_error)
                    return None

                await asyncio.sleep(1)

        if last_error is not None:
            ctx.last_llm_error = str(last_error)
        return None

    async def _call_llm_direct(self, ctx: LoopContext) -> Optional[str]:
        """直接 LLM 调用 (通过 llm_helper.call_llm)

        V19: 支持 CONVERSATIONAL 模式下的前端模型配置覆盖。
        当 ctx.llm_config 存在时，使用前端传入的 provider/model/api_key/base_url，
        而非后端默认配置。当 ctx.skip_prompt_assembly=True 时，跳过 PromptLayerAssembler，
        直接使用前端构建的 messages（含前端自己的 system prompt）。
        """
        try:
            from app.core.llm_helper import call_llm

            # 构建工具定义
            tools_metadata = []
            try:
                from app.core.agent_tool_registry import AgentToolRegistry
                tools_metadata = AgentToolRegistry.get_all_tools_metadata()
                # V15.0 安全：自主模式下只暴露白名单工具（LLM 看不到其他工具）
                if ctx.allowed_tools is not None:
                    tools_metadata = [
                        t for t in tools_metadata
                        if t.get("name") in ctx.allowed_tools
                        or t.get("function", {}).get("name") in ctx.allowed_tools
                    ]
            except Exception as exc:
                logger.debug("[creative_agent_loop] Suppressed: %s", exc)

            # V19: CONVERSATIONAL 模式 — 前端已有 system prompt，跳过四层组装
            if ctx.skip_prompt_assembly:
                # 直接使用前端传入的 messages（已含 system prompt + 历史）
                # 仅追加工具定义到 system 消息（如果有工具可用）
                messages = list(ctx.messages)
                if tools_metadata:
                    # 在最后一条 system 消息中追加工具说明
                    for i in range(len(messages) - 1, -1, -1):
                        if messages[i].get("role") == "system":
                            tools_desc = json.dumps(tools_metadata, ensure_ascii=False)
                            messages[i]["content"] += (
                                f"\n\n[可用工具]\n{tools_desc}\n\n"
                                "[工具调用规则]\n"
                                "当你需要使用工具获取信息时，返回如下 JSON 格式（不要加 markdown 代码块标记）：\n"
                                '{"tool_call": {"name": "工具名", "arguments": {"参数名": "参数值"}}}\n\n'
                                "如果需要同时调用多个工具：\n"
                                '{"tool_calls": [{"name": "工具1", "arguments": {}}, {"name": "工具2", "arguments": {}}], "thought": "为什么调用这些工具"}\n\n'
                                "规则：\n"
                                "1. 用户提到搜索/查看/读取网页/B站/YouTube/Twitter/Reddit/RSS/V2EX/雪球等互联网内容时，优先使用 reach_* 开头的工具\n"
                                "2. 用户提到安装软件/工具时，使用 system_install 工具\n"
                                "3. 不需要工具时，直接用自然语言回复用户\n"
                                "4. 工具返回结果后，基于结果用自然语言总结回复用户\n"
                            )
                            break
            else:
                # CREATIVE 模式 — 使用 PromptLayerAssembler 四层组装
                messages = await self._inject_agent_context(ctx, tools_metadata)

            # V19: 根据是否有前端模型配置，选择调用方式
            if ctx.llm_config:
                # CONVERSATIONAL 模式：使用前端指定的模型配置
                cfg = ctx.llm_config
                response = await call_llm(
                    messages=messages,
                    model=cfg.get("model", ""),
                    provider=cfg.get("provider", ""),
                    temperature=cfg.get("temperature", self.config.temperature),
                    top_p=cfg.get("top_p", 0.9),
                    frequency_penalty=cfg.get("frequency_penalty", 0.0),
                    presence_penalty=cfg.get("presence_penalty", 0.0),
                    max_tokens=cfg.get("max_tokens", self.config.max_tokens_per_call),
                    api_key=cfg.get("api_key", ""),
                    base_url=cfg.get("base_url", ""),
                    enable_thinking=cfg.get("enable_thinking", False),
                    reasoning_effort=cfg.get("reasoning_effort", ""),
                )
            else:
                # CREATIVE 模式：使用后端默认模型配置
                response = await call_llm(
                    messages=messages,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens_per_call,
                    feature_domain=self.config.feature_domain,
                    novel_id=str(ctx.novel_id) if ctx.novel_id else "",
                    skip_auto_injection=True,  # V18: PromptLayerAssembler 已组装四层
                )

            ctx.total_tokens_used += len(response) // 2  # 粗略估算
            return response

        except Exception as e:
            logger.error(f"[AgentLoop] LLM 直接调用失败: {e}")
            raise

    async def _inject_agent_context(
        self, ctx: LoopContext, tools_metadata: List[Dict]
    ) -> List[Dict]:
        """
        注入 Agent 上下文到消息列表 — V18 四层分层组装。

        使用 PromptLayerAssembler 组装四层 messages:
        层 1: 静态规则层 (公理锁 + 身份 + 工具 + 格式)
        层 2: 设定背景层 (Policy + 角色 + 世界观, 哈希冻结)
        层 3: 桶装对齐历史 (1024 边界对齐)
        层 4: 动态参数尾置区 (工程状态 + 迭代状态 + 前端感知)
        """
        from app.core.prompt_layer_assembler import PromptLayerAssembler

        assembler = PromptLayerAssembler()

        # 从 ctx 提取历史消息（排除已有的 system 消息，但保留 Memory Nudge）
        # I-1: Memory Nudge 作为 system 消息追加到 ctx.messages，若全部过滤掉
        # LLM 将永远收不到记忆提醒。此处保留含 [Memory Nudge] 标记的 system 消息。
        history = []
        for msg in ctx.messages:
            role = msg.get("role")
            content = msg.get("content", "")
            if role == "system":
                # Memory Nudge 是作为 system 消息追加的，需要保留
                if isinstance(content, str) and "[Memory Nudge]" in content:
                    history.append(msg)
            else:
                history.append(msg)

        # 组装 loop_context
        loop_context = {
            "novel_id": ctx.novel_id if hasattr(ctx, 'novel_id') and ctx.novel_id else 0,
            "turn_count": ctx.turn_count,
            "max_iterations": self.config.max_iterations,
            "tool_calls_made": ctx.tool_calls_made,
            "active_goal": ctx.active_goal,
        }

        # 四层组装
        messages = await assembler.assemble_all(
            novel_id=loop_context["novel_id"],
            history=history,
            loop_context=loop_context,
            tools_metadata=tools_metadata,
        )

        return messages

    # --------------------------------------------------------
    # 工具执行 (对标 Claude Code 并发分区)
    # --------------------------------------------------------

    async def _execute_tools(
        self, tool_calls: List[Dict], ctx: LoopContext
    ) -> List[ToolCallResult]:
        """
        执行工具调用 (对标 Claude Code 并发分区)
        - 只读工具: 并行执行 (最多 10 并发)
        - 写入工具: 串行执行
        """
        results = []

        # V15.0 安全：执行层白名单拦截（双重保险，防止 LLM 绕过工具列表直接调用）
        if ctx.allowed_tools is not None:
            blocked = [tc for tc in tool_calls if tc.get("name") not in ctx.allowed_tools]
            for tc in blocked:
                results.append(ToolCallResult(
                    tool_name=tc.get("name", ""),
                    arguments=tc.get("arguments", {}),
                    error=f"[安全拦截] 工具 '{tc.get('name')}' 不在自主模式白名单中",
                    success=False,
                ))
            tool_calls = [tc for tc in tool_calls if tc.get("name") in ctx.allowed_tools]
            if not tool_calls:
                return results

        # 分类: 只读 vs 写入
        READONLY_TOOLS = {
            "hybrid_search", "query_foreshadows", "query_causality",
            "list_outline_versions", "collect_anomalies",
            "get_lifecycle", "generate_trend_report",
        }

        readonly_calls = []
        write_calls = []
        for tc in tool_calls:
            if tc.get("name") in READONLY_TOOLS:
                readonly_calls.append(tc)
            else:
                write_calls.append(tc)

        # 并行执行只读工具
        if readonly_calls:
            tasks = [self._execute_single_tool(tc, ctx) for tc in readonly_calls]
            readonly_results = await asyncio.gather(*tasks, return_exceptions=True)
            for tc, result in zip(readonly_calls, readonly_results):
                if isinstance(result, Exception):
                    results.append(ToolCallResult(
                        tool_name=tc["name"],
                        arguments=tc.get("arguments", {}),
                        error=str(result),
                        success=False,
                    ))
                else:
                    results.append(result)

        # 串行执行写入工具
        for tc in write_calls:
            result = await self._execute_single_tool(tc, ctx)
            results.append(result)

        return results

    async def _execute_single_tool(
        self, tool_call: Dict, ctx: LoopContext
    ) -> ToolCallResult:
        """执行单个工具 — 统一内核全管线（策略 → Mock → 确认门 → TrustDialog → 执行 → 审计）。

        确认门 / 权限分级 / TrustDialog / 审计七维机制在
        app/core/agent_runtime.execute_tool_call（结构合一阶段迁入）；
        registry 以模块级绑定传入，保持单元测试 patch 点不变。
        """
        return await execute_tool_call(
            tool_call,
            ctx,
            registry=AgentToolRegistry,
            tool_policy=self._tool_policy if self.config.enable_tool_policy else None,
            broadcast_fn=getattr(self, "_broadcast_fn", None),
        )


    # --------------------------------------------------------
    # 响应解析
    # --------------------------------------------------------

    def _parse_response(self, response: str) -> tuple:
        """
        解析 LLM 响应，提取工具调用和文本
        返回: (tool_calls_list, text_response)
        """
        if not response:
            return [], ""

        response = response.strip()

        # 尝试解析 JSON 工具调用
        tool_calls = []
        text_parts = []

        # 清理 markdown 代码块
        cleaned = response
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.startswith("```")]
            cleaned = "\n".join(lines).strip()

        # 尝试解析为 JSON
        try:
            data = json.loads(cleaned)
            if isinstance(data, dict):
                # 检查 finish
                if data.get("finish"):
                    return [], data.get("summary", "任务完成。")

                # 检查 tool_call
                tc = data.get("tool_call")
                if tc and isinstance(tc, dict) and "name" in tc:
                    tool_calls.append(tc)
                    return tool_calls, data.get("thought", "")

                # 检查 tool_calls (数组)
                tcs = data.get("tool_calls", [])
                if isinstance(tcs, list):
                    for item in tcs:
                        if isinstance(item, dict) and "name" in item:
                            tool_calls.append(item)
                    if tool_calls:
                        return tool_calls, data.get("thought", "")
        except (json.JSONDecodeError, ValueError) as exc:
            logger.debug("[creative_agent_loop] Suppressed: %s", exc)

        # 非 JSON → 纯文本响应
        return [], response

    # --------------------------------------------------------
    # 目标评估 (Hermes GoalManager 集成)
    # --------------------------------------------------------

    async def _evaluate_goal(self, ctx: LoopContext, response: str) -> LoopContext:
        """评估目标完成度"""
        if not self._goal_manager:
            return ctx

        transition(ctx, LoopState.GOAL_EVAL)
        ctx.goal_turns_used += 1

        verdict = await self._goal_manager.evaluate_after_turn(
            goal=ctx.active_goal,
            response=response,
            turns_used=ctx.goal_turns_used,
        )

        if verdict == "done":
            transition(ctx, LoopState.COMPLETE, TransitionReason.GOAL_DONE)
            # V15.1: 触发 on_goal_complete 钩子（通过钩子管理器广播）
            await self._fire_hooks("on_goal_complete", ctx, ctx.active_goal)
        else:
            transition(ctx, LoopState.IDLE, TransitionReason.GOAL_CONTINUE)

        return ctx

    # --------------------------------------------------------
    # 辅助方法
    # --------------------------------------------------------

    async def _inject_novel_context(self, novel_id: int) -> str:
        """
        为 CONVERSATIONAL 模式自动注入当前小说的创作语境。
        通过 MCPResourceManager 加载大纲、人物、伏笔等只读资源，
        使全局聊天也能感知整部小说的设定。
        """
        try:
            from app.core.mcp_resources import MCPResourceManager
            manager = MCPResourceManager()
            # 获取小说资源总览（大纲 + 人物 + 伏笔 + 世界观）
            context = await manager.list_resources(novel_id)
            if context and context.strip():
                # 截断过长的上下文（避免 Token 浪费）
                if len(context) > 3000:
                    context = context[:3000] + "\n... [语境已截断]"
                return context
        except Exception as e:
            logger.warning(f"[AgentLoop] MCP 资源加载失败: {e}")
        return ""

    def _build_initial_messages(
        self, user_message: str, context_messages: Optional[List[Dict]],
        skip_append_user: bool = False,
    ) -> List[Dict]:
        """构建初始消息列表

        Args:
            skip_append_user: 当 skip_prompt_assembly=True 时，context_messages
                              已包含最后一条 user 消息，无需再追加。
        """
        messages = []
        if context_messages:
            messages.extend(context_messages)
        if not skip_append_user:
            messages.append({"role": "user", "content": user_message})
        return messages

    def _build_budget_exhausted_response(self, ctx: LoopContext) -> str:
        """预算耗尽时的响应"""
        return (
            f"已达到迭代预算上限 ({ctx.iteration_budget.max_iterations} 轮)。"
            f"已执行 {ctx.tool_calls_made} 次工具调用。"
            f"建议将任务拆分为更小的子目标后继续。"
        )

    def _estimate_tokens(self, messages: List[Dict]) -> int:
        """粗略估算 Token 数"""
        total = 0
        for msg in messages:
            content = msg.get("content", "")
            if content:
                total += len(content) // 2 + 50  # 中文约 2 字符/token
        return total

    def _truncate_tool_result(self, result: ToolCallResult, max_chars: int) -> str:
        """截断工具结果"""
        if result.error:
            return f"工具 {result.tool_name} 执行失败: {result.error}"
        result_str = str(result.result)
        if len(result_str) > max_chars:
            return result_str[:max_chars] + f"\n... [截断, 共 {len(result_str)} 字符]"
        return result_str

    # --------------------------------------------------------
    # 外部控制接口
    # --------------------------------------------------------

    def cancel(self):
        """V13.0 修复：真正终止运行中的 Agent Loop"""
        logger.info("[AgentLoop] 收到取消请求")
        if self._current_ctx is not None:
            self._current_ctx.request_cancel()
            logger.info(f"[AgentLoop] 取消信号已发送至 session={self._current_ctx.session_id[:8]}")
        else:
            logger.warning("[AgentLoop] 无活跃上下文，仅标记 _running=False")
            self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def set_tool_policy(self, policy):
        """设置工具策略管道"""
        self._tool_policy = policy

    def set_context_compressor(self, compressor):
        """设置上下文压缩器"""
        self._context_compressor = compressor

    def set_error_recovery(self, recovery):
        """设置错误恢复策略"""
        self._error_recovery = recovery

    def set_goal_manager(self, goal_manager):
        """设置目标管理器"""
        self._goal_manager = goal_manager


# ============================================================
# 全局单例
# ============================================================

_agent_loop_instance: Optional[CreativeAgentLoop] = None


def get_agent_loop(config: Optional[AgentLoopConfig] = None) -> CreativeAgentLoop:
    """获取全局 Agent Loop 单例"""
    global _agent_loop_instance
    if _agent_loop_instance is None:
        from app.core.agent_runtime import blocking_loop_impl
        _agent_loop_instance = blocking_loop_impl()(config)
    return _agent_loop_instance


def reset_agent_loop():
    """重置 Agent Loop (测试用)"""
    global _agent_loop_instance
    _agent_loop_instance = None

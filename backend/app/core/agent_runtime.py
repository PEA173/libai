"""统一 Agent Runtime 内核 — 结构合一阶段（双循环归一）交付物

两条既有循环自此共用同一内核七维：

  1. 状态机   LoopState / TransitionReason 定义 + transition() 唯一转移入口
  2. 预算     IterationBudget（父子共享，Hermes 同款）
  3. hooks    HookBus（注册/触发语义原样迁入，异常吞掉只告警）
  4. 确认门   authorize_tool() 单一决策点（BLOCKING=TrustDialog / STREAM=SSE 确认）
  5. 回退语义 classify_failure() 统一 FailureClass 分类
       —— 分类归一，动作按通道：阻塞式恢复/降级，流式诚实回退
       （took_over=False，语义不变）
  6. 权限     check_tool_permission 单一真源（BLOCKING 分级）+
              注册表读写分域（STREAM 白名单），同在 authorize_tool 内
  7. 审计     audit_tool_call() 唯一 sink（tool_audit，成败皆记、旁路不反噬）

接入方：
  - CreativeAgentLoop（/api/agent、/ai/chat 阻塞式）→ execute_tool_call 全管线
  - AssistantToolLoop（/ai/chat/stream SSE）→ authorize_tool + execute_and_audit
    组合，中间插入其 SSE 事件发射（I/O 属通道，治理属内核）

边界（用户裁定锁死）：
  - 合并的是运行时内核，不是身份与上下文——SessionType
    （CREATIVE/CONVERSATIONAL/SANDBOX/COMPARE）与 Channel（BLOCKING/STREAM）
    各自独立；Global AI / Creative AI / 孵化 Agent 的身份、提示词、会话上下文
    不合并。
  - SSE 事件契约与冻结回退语义不变。
  - Web Search / Tool/Skill Calling 质量增强不进本阶段（后续阶段在
    authorize_tool / classify_failure 这两个扩展点上接入）。
"""

import asyncio
import contextvars
import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

# 三档分层的唯一真源（层级关系写死在 agent_tier 的 ceiling 常量里，本模块只读）
from app.core import agent_access_mode
from app.core.agent_tier import AgentTier, TIER_LABELS, is_key_allowed

logger = logging.getLogger(__name__)


# ============================================================
# 1. 状态机（原 creative_agent_loop 定义原样迁入，值不变）
# ============================================================

class LoopState(Enum):
    """Agent Loop 状态机状态"""
    IDLE = "idle"                       # 空闲，等待输入
    THINKING = "thinking"               # LLM 推理中
    TOOL_CALL = "tool_call"             # 工具调用中
    TOOL_RESULT = "tool_result"         # 工具结果处理
    CONTEXT_COMPACT = "context_compact" # 上下文压缩中
    GOAL_EVAL = "goal_eval"            # 目标评估中
    COMPLETE = "complete"               # 正常完成
    ERROR = "error"                     # 错误状态
    BUDGET_EXHAUSTED = "budget_exhausted"  # 预算耗尽
    CANCELLED = "cancelled"             # 用户取消


class SessionType(str, Enum):
    """会话类型 — 单一 Agent 内核的多形态出口"""
    CREATIVE = "creative"           # 深度创作/改写模式（高预算、多工具调用）
    CONVERSATIONAL = "chat"         # 陪伴聊天/全局答疑模式（低预算=1~2次、仅只读工具）
    SANDBOX = "sandbox"             # 沙箱模式（写入工具返回 Mock，不打断 LLM 思维链）
    COMPARE = "compare"             # 抽卡对比模式（只读工具、中预算=3、高温生成多候选）


class TransitionReason(Enum):
    """状态转移原因 (对标 Claude Code transition reason)"""
    USER_INPUT = "user_input"
    LLM_RESPONSE = "llm_response"
    TOOL_REQUESTED = "tool_requested"
    TOOL_COMPLETED = "tool_completed"
    NEXT_TURN = "next_turn"
    REACTIVE_COMPACT = "reactive_compact"     # 上下文过大→紧急压缩
    COLLAPSE_DRAIN = "collapse_drain"         # 压缩后继续
    BUDGET_CHECK = "budget_check"
    GOAL_DONE = "goal_done"
    GOAL_CONTINUE = "goal_continue"
    ERROR_RETRY = "error_retry"
    ERROR_ESCALATE = "error_escalate"
    USER_CANCEL = "user_cancel"
    NUUDGE_MEMORY = "nudge_memory"            # 记忆 Nudge 触发


def transition(target: Any, new_state: LoopState,
               reason: Optional[TransitionReason] = None) -> LoopState:
    """状态机唯一转移入口（内核七维之一）。

    target 为带 state / last_transition 属性的上下文对象——
    BLOCKING 通道传 creative.LoopContext，STREAM 通道传 RuntimeContext
    或 UnifiedAgentRuntime 自身。
    reason=None 时只改 state、不动 last_transition（保持原直赋值语义）。
    """
    target.state = new_state
    if reason is not None:
        target.last_transition = reason
    return new_state


# ============================================================
# 2. 迭代预算（原 creative_agent_loop 定义原样迁入）
# ============================================================

@dataclass
class IterationBudget:
    """迭代预算管理器 (对标 Hermes)
    - 父子 Agent 共享预算
    - 防止 Token 黑洞
    """
    max_iterations: int = 90
    used: int = 0
    # token/上下文预算：0 = 不启用（兼容旧调用方）；由 assistant loop 按模型窗口注入
    max_tokens: int = 0
    used_tokens: int = 0
    _parent_budget: Optional["IterationBudget"] = field(default=None, repr=False)

    @property
    def remaining(self) -> int:
        if self._parent_budget:
            return min(
                self.max_iterations - self.used,
                self._parent_budget.remaining
            )
        return self.max_iterations - self.used

    @property
    def remaining_tokens(self) -> int:
        if not self.max_tokens:
            return 0
        if self._parent_budget:
            return min(
                max(0, self.max_tokens - self.used_tokens),
                self._parent_budget.remaining_tokens,
            )
        return max(0, self.max_tokens - self.used_tokens)

    @property
    def compression_trigger(self) -> int:
        """压缩器使用的触发线（80% 窗口）。"""
        return int(self.max_tokens * 0.8) if self.max_tokens else 0

    @property
    def tokens_exhausted(self) -> bool:
        return bool(self.max_tokens) and self.used_tokens >= self.max_tokens

    def observe_tokens(self, count: int) -> None:
        """记录“当前 prompt 的 token 数”（不是累加，避免每轮重复计数）。"""
        self.used_tokens = max(0, int(count or 0))

    @property
    def exhaustion_ratio(self) -> float:
        total = self.max_iterations
        if self._parent_budget:
            total = min(total, self._parent_budget.max_iterations)
        return self.used / max(total, 1)

    @property
    def is_exhausted(self) -> bool:
        return self.remaining <= 0

    def consume(self, count: int = 1) -> bool:
        """消耗预算，返回是否成功"""
        if self.remaining < count:
            return False
        self.used += count
        if self._parent_budget:
            self._parent_budget.consume(count)
        return True

    def create_child_budget(self, max_iterations: int) -> "IterationBudget":
        """创建子预算（共享父预算池）"""
        return IterationBudget(
            max_iterations=max_iterations,
            used=0,
            max_tokens=self.max_tokens,
            used_tokens=0,
            _parent_budget=self,
        )


# ============================================================
# 3. 通道与回退语义（统一分类法）
# ============================================================

class Channel(str, Enum):
    """运行通道 — 决定确认门形态与回退动作，不承载身份。"""
    BLOCKING = "blocking"   # 阻塞式：/api/agent、/ai/chat → CreativeAgentLoop
    STREAM = "stream"       # SSE 流式：/ai/chat/stream → AssistantToolLoop


class FailureClass(str, Enum):
    """统一回退分类（两通道共用一张分类表）。"""
    LLM_UNSUPPORTED = "llm_unsupported"       # 通道/协议不支持（如 ollama 无 function calling）
    LLM_RATE_LIMIT = "llm_rate_limit"         # 429 / 限流
    LLM_CONTEXT_OVERFLOW = "llm_context"      # 上下文超长
    LLM_CRASH = "llm_crash"                   # LLM 调用异常
    TOOL_EXEC = "tool_exec"                   # 工具执行异常
    SEARCH = "search"                         # 搜索族执行失败（web_search/hybrid/research/reach 搜索）
    PERMISSION_DENIED = "permission_denied"   # 权限拦截
    BUDGET = "budget"                         # 预算耗尽
    UNKNOWN = "unknown"


def classify_failure(error: Optional[BaseException] = None,
                     context: str = "") -> FailureClass:
    """统一回退分类。

    分类归一、动作按通道：BLOCKING 侧按分类选择恢复层（重试/降级），
    STREAM 侧按分类决定诚实回退（took_over=False）或错误事件继续。
    """
    text = f"{context} {error or ''}".lower()
    if "function calling" in text or "function_calling" in text or "ollama" in text:
        return FailureClass.LLM_UNSUPPORTED
    if "429" in text or "rate limit" in text:
        return FailureClass.LLM_RATE_LIMIT
    if "context length" in text or "too many tokens" in text:
        return FailureClass.LLM_CONTEXT_OVERFLOW
    if isinstance(error, PermissionError) or "permission" in text or "权限" in text or "denied" in text:
        # 阶段④-S1：让 PERMISSION_DENIED 有产生路径（工具报权限/拒绝类错误）
        return FailureClass.PERMISSION_DENIED
    if "budget" in text or "预算" in text:
        # 阶段④-S1：让 BUDGET 有产生路径（预算耗尽上下文）
        return FailureClass.BUDGET
    if "search" in text:
        # 搜索族优先于泛 tool：context="tool:web_search" 应落 SEARCH 而非 TOOL_EXEC
        # （research / hybrid_search 同族；既有调用点 context 均不含 "search"，无翻转）
        return FailureClass.SEARCH
    if "tool" in text:
        return FailureClass.TOOL_EXEC
    if error is None:
        return FailureClass.UNKNOWN
    return FailureClass.LLM_CRASH


# ============================================================
# 4. hooks（原 creative_agent_loop.register_hook/_fire_hooks 语义迁入）
# ============================================================

class HookBus:
    """统一钩子总线：注册 / 触发语义与原 CreativeAgentLoop 完全一致。

    - 同步与异步 handler 混排，返回值逐个传递（可改写）
    - handler 异常吞掉、只告警，不打断主链路
    - enabled 开关由持有方决定（BLOCKING 看 AgentLoopConfig.enable_hooks）
    """

    def __init__(self) -> None:
        self._hooks: Dict[str, List[Callable]] = {}

    def register(self, hook_name: str, handler: Callable) -> None:
        """注册插件钩子"""
        if hook_name not in self._hooks:
            self._hooks[hook_name] = []
        self._hooks[hook_name].append(handler)
        logger.debug(f"[AgentLoop] 注册钩子: {hook_name} -> {handler.__name__}")

    async def fire(self, hook_name: str, context: Any, data: Any = None,
                   *, enabled: bool = True) -> Any:
        """触发钩子链"""
        if not enabled:
            return data
        handlers = self._hooks.get(hook_name, [])
        result = data
        for handler in handlers:
            try:
                if asyncio.iscoroutinefunction(handler):
                    result = await handler(context, result)
                else:
                    result = handler(context, result)
            except Exception as e:
                logger.warning(f"[AgentLoop] 钩子 {hook_name}.{handler.__name__} 异常: {e}")
        return result


# ============================================================
# 5. 工具调用结果（原 creative_agent_loop 定义原样迁入）
# ============================================================

class ToolExecutionStatus(str, Enum):
    """工具执行状态 — S5 统一执行反馈语义"""
    PENDING = "pending"                 # 已提交，等待授权/调度
    AUTHORIZED = "authorized"           # 授权通过，准备执行
    EXECUTING = "executing"             # 正在执行中
    AWAITING_CONFIRM = "awaiting_confirm"  # 等待用户确认
    CONFIRMED = "confirmed"             # 用户已确认，准备执行
    DENIED = "denied"                   # 用户拒绝 / 授权拒绝
    COMPLETED = "completed"             # 执行完成（成功/失败均进入此态，success 区分）
    CANCELLED = "cancelled"             # 用户取消 / 任务取消
    PARTIAL = "partial"                 # 部分成功（多步骤中部分完成）
    VERIFYING = "verifying"             # 结果验证中（重读核对）
    VERIFIED = "verified"               # 结果已验证（重读核对通过）
    UNKNOWN = "unknown"                 # 状态未知（如断线、超时无法确定）


@dataclass
class ToolCallResult:
    """单次工具调用的结果 — S5 增强版：增加状态、关联ID、验证字段"""
    tool_name: str
    arguments: Dict[str, Any]
    result: Any = None
    error: Optional[str] = None
    duration_ms: float = 0
    success: bool = True
    # 失败时的统一分类（classify_failure(context=f"tool:{name}")；成功=None）。
    # 只进 result/日志，不进审计 payload——审计逐位兼容红线不松动。
    failure_class: Optional[FailureClass] = None

    # S5 新增：执行状态、关联ID、验证字段
    status: ToolExecutionStatus = ToolExecutionStatus.PENDING
    correlation_id: str = ""                    # 任务关联ID（多步骤任务关联）
    task_id: str = ""                           # 任务ID（用于前端追踪）
    verified: bool = False                      # 结果是否已验证（重读核对）
    verification_error: Optional[str] = None    # 验证失败原因
    retry_count: int = 0                        # 重试次数
    idempotency_key: str = ""                   # 幂等键（防重复执行）


# ============================================================
# 6. 审计 —— 唯一 sink
# ============================================================

async def audit_tool_call(*, tool_name: str, arguments: Dict[str, Any],
                          result: Any = None, error: Optional[str] = None,
                          success: bool = True, duration_ms: float = 0.0,
                          session_id: str = "", novel_id: int = 0,
                          permission_level: str = "READ",
                          trace_id: str = "", tool_call_id: str = "") -> None:
    """工具调用审计（唯一 sink，tool_audit 持久化）。

    旁路纪律：任何失败只记 debug 日志，绝不反噬主链路。
    """
    try:
        from app.core.tool_audit import tool_audit
        await tool_audit.record(
            tool_name=tool_name,
            arguments=arguments,
            result=result,
            error=error,
            success=success,
            duration_ms=duration_ms,
            session_id=session_id,
            novel_id=novel_id,
            permission_level=permission_level,
            trace_id=trace_id,
            tool_call_id=tool_call_id,
        )
    except Exception as e:
        logger.debug(f"[AgentRuntime] 审计记录失败（旁路）: {e}")


# ============================================================
# 7. 确认门 + 权限 —— authorize_tool 唯一决策点
# ============================================================

class AuthAction(str, Enum):
    """确认门决策（两通道同一组动作，act 按通道执行）。"""
    EXECUTE = "execute"                         # 直接执行
    MOCK = "mock"                               # 沙箱 Mock（不触注册表）
    CONFIRM_TRUST_DIALOG = "confirm_trust_dialog"   # BLOCKING：TrustDialog 审批
    CONFIRM_SSE = "confirm_sse"                 # STREAM：tool_confirm 事件，流内绝不执行
    DENY = "deny"                               # 拦截


@dataclass
class AuthResult:
    """确认门决策结果。permission 与原 check_tool_permission 返回同形。"""
    action: AuthAction
    reason: str = ""
    permission: Dict[str, Any] = field(
        default_factory=lambda: {"level": "READ", "needs_confirmation": False}
    )
    # 档位门禁（T-013b）的唯一结构化拒绝体：{code, success, error_code, message, data}。
    # 其余拒绝路径保持 None，调用方据此逐位兼容既有文案。
    error: Optional[Dict[str, Any]] = None

    @property
    def permission_level(self) -> str:
        return str(self.permission.get("level", "READ"))


# ---- 会话档位（T-013b）：三档在运行时的唯一入口 ---------------------------
# 档位的唯一来源是**调用方显式声明**（RuntimeContext(tier=...) / 会话元数据），
# 绝不从用户请求体或工具参数读取：本模块没有任何读取 payload/args 里 tier 的代码路径。
# 缺省 / 空串 / 非字符串 / 非法值一律按 global —— global 的 ceiling 是全量，
# 因此不传 tier 的老调用方行为逐位不变（见 tests/test_agent_tier_runtime_gate.py）。

_AGENT_POLICY_KEY = "agent_security_policy"


def agent_policy_storage_key(tier: "AgentTier") -> str:
    """tier → settings 表存储键（与 settings.py 同构：global 复用历史键）。"""
    if tier is AgentTier.GLOBAL:
        return _AGENT_POLICY_KEY
    return f"{_AGENT_POLICY_KEY}::{tier.value}"


def _default_policy_snapshot(tier: "AgentTier" = None) -> Dict[str, Any]:
    """无 DB 行 / 读失败时的策略基座（与 settings._default_agent_policy 同构）。

    T-177：access_mode 的口径是**按档位的内置默认**，不是统一的 full（那是缺行=最宽的旧兜底）：
    global=full / incubation=workspace_write / creative=workspace_write。理由见
    agent_access_mode.TIER_DEFAULT_ACCESS_MODE 上方的注释。
    行内缺该字段（老策略 JSON）仍读作 full：由 agent_access_mode.normalize_access_mode 负责。
    缺失 workspace_root 用默认工作区目录（backend/data/ai-workspace）。
    """
    return {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
        "access_mode": agent_access_mode.default_access_mode_for_tier(tier),
        "workspace_root": agent_access_mode.default_workspace_root(),
        "workspace_novel_id": "",
    }


def _load_runtime_policy(tier: "AgentTier") -> Tuple[Dict[str, Any], bool]:
    """读某档策略行（同步，与 settings.py 同一批存储键）。返回 (policy, 是否读自 DB)。"""
    import sqlite3
    import json as _json

    policy = _default_policy_snapshot(tier)
    loaded = False
    from app.core.paths import DATABASE_PATH, assert_not_production_db

    assert_not_production_db(DATABASE_PATH)
    if DATABASE_PATH.exists():
        with sqlite3.connect(str(DATABASE_PATH)) as conn:
            cur = conn.cursor()
            # 按档位读策略行：global 用历史键，孵化/创作各读自己那一行
            cur.execute(
                "SELECT value FROM settings WHERE key = ?",
                (agent_policy_storage_key(tier),),
            )
            row = cur.fetchone()
            if row and row[0]:
                stored = _json.loads(row[0])
                if isinstance(stored, dict):
                    policy.update(stored)
                    loaded = True
                    # 老策略没写 workspace_root：按默认工作区处理（不静默收紧）
                    if agent_access_mode.POLICY_WORKSPACE_ROOT not in stored:
                        policy["workspace_root"] = agent_access_mode.default_workspace_root()
    return policy, loaded


def enable_policy_capability(tier: "AgentTier", capability: str) -> bool:
    """用户在对话确认卡中点击允许后，自动开启对应的扩展能力并持久化到策略表。"""
    import sqlite3
    import json as _json
    from app.core.agent_tier import CAPABILITY_KEYS, resolve_tier
    from app.core.paths import DATABASE_PATH, assert_not_production_db

    cap = str(capability or "").strip()
    if cap not in CAPABILITY_KEYS:
        return False
    resolved = resolve_tier(tier)
    policy, _ = _load_runtime_policy(resolved)
    caps = dict(policy.get("capabilities") or {})
    if caps.get(cap) is True:
        return True
    caps[cap] = True
    policy["capabilities"] = caps
    assert_not_production_db(DATABASE_PATH)
    if not DATABASE_PATH.exists():
        return False
    storage_key = agent_policy_storage_key(resolved)
    payload = _json.dumps(policy, ensure_ascii=False)
    with sqlite3.connect(str(DATABASE_PATH)) as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (storage_key, payload),
        )
        conn.commit()
    logger.info("[AgentRuntime] 用户在对话中授权，已自动开启扩展能力 %s (tier=%s)", cap, resolved.value)
    return True


# ---- T-089：低档（孵化 / 创作）的"本项目围栏" -------------------------------
# 这两种档位的助手只服务**一个**正在孵化/创作的项目，因此数据围栏默认成立：
# 没有可验证的"当前项目"就不读，而不是像 T-035 那样"没设 workspace_novel_id = 不限制"。
# global（全局助手）是用户明确在用的跨作品工具，不进这个集合，行为逐位不变。
SESSION_SCOPED_TIERS = frozenset({AgentTier.INCUBATION, AgentTier.CREATIVE})

# 围栏来源标记：拒绝体与放行结果都带上，事后能核对"这道围栏靠什么成立的"
SCOPE_SOURCE_POLICY = "policy"                  # 该档策略里用户显式设置的 workspace_novel_id
SCOPE_SOURCE_REQUEST = "request"                # 调用方显式声明的 scope（端点控制字段）
SCOPE_SOURCE_SESSION = "session_context"        # ctx 上被声明为服务端会话事实的作品
SCOPE_SOURCE_FRONTEND = "frontend_active_novel"  # 前端上报的当前聚焦作品


def novel_exists(novel_id: Any) -> bool:
    """该 novel_id 是否在本机作品库里（单用户桌面应用 ⇒ 有这一行就是本用户的数据）。

    这是"服务端可验证"的唯一落点：请求体里那个字段本身不构成证据，
    必须能在 novels 表里查到才算数。读失败一律按"不可验证"处理（fail-closed）。
    """
    value = str(novel_id or "").strip()
    if not value:
        return False
    import sqlite3

    from app.core.paths import DATABASE_PATH, assert_not_production_db

    try:
        assert_not_production_db(DATABASE_PATH)
        if not DATABASE_PATH.exists():
            return False
        with sqlite3.connect(str(DATABASE_PATH)) as conn:
            row = conn.execute(
                "SELECT 1 FROM novels WHERE id = ? LIMIT 1", (value,)
            ).fetchone()
            return row is not None
    except Exception as exc:  # noqa: BLE001 - 校验失败按"不可验证"处理，绝不当成通过
        logger.warning("[AgentRuntime] 校验作品归属失败 novel_id=%r: %s", value, exc)
        return False


def _frontend_active_novel() -> str:
    """前端上报的"当前聚焦作品"（WebSocket user_sensory_sync 写入，模型改不到）。"""
    try:
        from app.core.frontend_state_cache import FrontendStateCache

        value = FrontendStateCache().get_active_novel_id()
        return str(value).strip() if value else ""
    except Exception as exc:  # noqa: BLE001 - 取不到就当没有这个来源
        logger.warning("[AgentRuntime] 读取前端聚焦作品失败: %s", exc)
        return ""


def resolve_session_scope(
    tool_name: str,
    tier: "AgentTier",
    ctx: Any = None,
    requested_scope: Any = None,
    policy: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, Optional[Dict[str, Any]]]:
    """低档围栏作品解析：返回 (scope, source, denial)。

    候选顺序 = 可信度顺序：
      ① 该档策略里用户显式设置的 workspace_novel_id（服务端配置行，T-035 既有语义）
      ② 调用方显式声明的 scope（端点控制字段 scope_novel_id）——**必须是本机作品**，
         声明为假就硬拒，绝不静默降级成"没有围栏"
      ③ ctx.novel_id（仅当调用方把它声明为服务端会话事实 novel_id_is_session_context）
      ④ 前端上报的当前聚焦作品（FrontendStateCache）
    ③④ 属"环境信号"：验不到就跳过（可能已过期），不因此拒绝整轮。
    全都没有 → ("", "", None)，由调用方按 scope_required 判定拒绝。
    """
    if policy is None:
        try:
            policy, _loaded = _load_runtime_policy(tier)
        except Exception as exc:  # noqa: BLE001 - 读不到策略就只剩环境信号
            logger.warning("[AgentRuntime] 围栏策略读取失败，改用环境信号: %s", exc)
            policy = {}

    explicit = str(policy.get(agent_access_mode.POLICY_WORKSPACE_NOVEL_ID) or "").strip()
    if explicit:
        return explicit, SCOPE_SOURCE_POLICY, None

    requested = str(requested_scope or "").strip()
    if requested:
        if novel_exists(requested):
            return requested, SCOPE_SOURCE_REQUEST, None
        return "", SCOPE_SOURCE_REQUEST, agent_access_mode.scope_unverified_denial(
            tool_name, requested
        )

    if getattr(ctx, "novel_id_is_session_context", False):
        ctx_novel = str(getattr(ctx, "novel_id", "") or "").strip()
        if ctx_novel and novel_exists(ctx_novel):
            return ctx_novel, SCOPE_SOURCE_SESSION, None

    active = _frontend_active_novel()
    if active and novel_exists(active):
        return active, SCOPE_SOURCE_FRONTEND, None

    return "", "", None


def tool_permission_level(tool_name: Any) -> str:
    """注册表里该工具的权限级别（查不到 → ""）。

    D-26 要用它区分"读可跨项目 / 写只能在本项目"。查不到就返回空串，
    由 agent_access_mode.scope_fences_tool("") 判成"要围栏"（fail-closed）。
    """
    name = str(tool_name or "").strip()
    if not name:
        return ""
    level = ""
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        info = AgentToolRegistry.get_tool_metadata(name) or {}
        level = str(info.get("permission_level") or "").strip().upper()
    except Exception as exc:  # noqa: BLE001 - 拿不到注册表就按"要围栏"处理
        logger.warning("[AgentRuntime] 读取工具权限级别失败 tool=%r: %s", name, exc)
    if level:
        return level
    # 注册表里临时没有（单测未引导 / 某模块注册失败）→ 用 agent_tier 的唯一真源再查一次。
    # 它本身会触发一次引导（生产 startup 早已完成，这里几乎是命中缓存）。
    # 为什么必须查准：D-26 的"读可跨项目"全靠权限级别区分，查不准就等于把读也收紧。
    try:
        from app.core import agent_tier

        return str(agent_tier.registry_tool_index().get(name) or "").strip().upper()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AgentRuntime] 权限级别真源不可读 tool=%r: %s", name, exc)
        return ""


def fence_verdict(
    tool_name: str,
    arguments: Any,
    ctx: Any = None,
    *,
    requested_scope: Any = None,
    enforce_session_scope: bool = False,
    permission_level: Any = None,
    scope_write_only: Optional[bool] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """工作区两层围栏判定 + **本次生效的围栏作品**：返回 (拒绝体或 None, scope)。

    与 workspace_fence_denial 同一份判定（后者只是取第一项），差别是顺带把
    "这道围栏靠哪一部作品成立"交出来：结果层要标注 scope（novels.list 的
    data.scope），重读一次策略只为拿这一项是浪费。

    需要工具参数，故不在 authorize_tool（只有工具名）里判定，而在唯一执行入口
    execute_and_audit 判死：被拒时工具函数从未被调用。

    enforce_session_scope=True（领域读端点 POST /api/agent/tools/{name} 与 T-098 的
    进程内通路这么调）：孵化 / 创作两档**默认**以"当前会话所属作品"为围栏；
    拿不到可验证的作品就拒（workspace_scope_required）。global 档不看这个开关，
    行为逐位不变。
    """
    tier = resolve_session_tier(ctx)
    # D-26：低档的作品范围围栏只约束写 —— 读（READ）可跨项目，不做这一层。
    # 默认按档位自动决定（孵化 / 创作 = 只约束写）；显式传值仅供测试钉死口径。
    level = str(permission_level if permission_level is not None else tool_permission_level(tool_name))
    write_only = (
        (tier in SESSION_SCOPED_TIERS) if scope_write_only is None else bool(scope_write_only)
    )
    fenced_by_scope = (not write_only) or agent_access_mode.scope_fences_tool(level)
    try:
        policy, _loaded = _load_runtime_policy(tier)
    except Exception as exc:  # 读策略失败不该让整条执行链崩掉（authorize_tool 仍是主门禁）
        logger.warning("[AgentRuntime] 工作区围栏读取策略失败，跳过围栏: %s", exc)
        if enforce_session_scope and tier in SESSION_SCOPED_TIERS and fenced_by_scope:
            # 低档的围栏是"必需"的：策略读不出来就无从确认范围，只能拒（fail-closed），
            # 否则一次 DB 抖动就静默变回"没有围栏"。D-26 之后只对**写**动作 fail-closed。
            reason = (
                f"只能修改当前项目的内容：读取权限策略失败（{exc}），"
                f"'{tool_name}' 会改到哪一部作品无法确认（读别的作品不受此限）"
            )
            return agent_access_mode.denial(
                agent_access_mode.CODE_WORKSPACE_SCOPE_REQUIRED,
                reason,
                {"workspace_novel_id": "", "tool": str(tool_name or ""),
                 "scope_required": True, "reason": reason},
            ), ""
        return None, ""

    scope = str(policy.get(agent_access_mode.POLICY_WORKSPACE_NOVEL_ID) or "").strip()
    source = SCOPE_SOURCE_POLICY if scope else ""
    scope_required = False
    if enforce_session_scope and tier in SESSION_SCOPED_TIERS and fenced_by_scope:
        scope, source, denial_body = resolve_session_scope(
            tool_name, tier, ctx, requested_scope=requested_scope, policy=policy
        )
        if denial_body is not None:
            return denial_body, scope
        scope_required = True

    return agent_access_mode.check_workspace_fences(
        tool_name,
        arguments,
        access_mode=policy.get("access_mode"),
        workspace_root=policy.get("workspace_root"),
        workspace_novel_id=scope,
        scope_required=scope_required,
        scope_source=source,
        permission_level=level,
        scope_write_only=write_only,
    ), scope


def workspace_fence_denial(
    tool_name: str,
    arguments: Any,
    ctx: Any = None,
    *,
    requested_scope: Any = None,
    enforce_session_scope: bool = False,
    permission_level: Any = None,
    scope_write_only: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """工作区两层围栏（作品范围 + 目录范围）：放行 → None；拒绝 → 结构化拒绝体。

    唯一判定在 fence_verdict；这里只丢弃"生效作品"那一项，供只关心放行/拒绝的调用方使用。
    permission_level（D-26）：调用方已经知道权限级别时（门禁刚刚判过）就显式传进来，
    比再查一次注册表更准 —— 注册表在某些进程状态下可能只引导了一部分。
    """
    denial, _scope = fence_verdict(
        tool_name, arguments, ctx,
        requested_scope=requested_scope,
        enforce_session_scope=enforce_session_scope,
        permission_level=permission_level,
        scope_write_only=scope_write_only,
    )
    return denial


# ---- T-098：进程内通路（注册表直调）的同一道围栏 ------------------------------
# T-089 的围栏只挂在 POST /api/agent/tools/{name} 这一个端点上；而孵化 / 创作两条循环
# 是**在进程内**调 AgentToolRegistry.execute_tool → 领域 handler，这条路从不经过端点，
# 于是"低档 + 读别的作品"在端点上被拒、在循环里照读不误。
# 解法：内核执行原语（execute_and_audit）把**本次会话上下文**放进 contextvar，
# 注册表的领域工具分支在调 handler 之前按同一套判定（fence_verdict）过一遍围栏。
# 为什么用 contextvar 而不是改 execute_tool 的签名：调用方有 8 处（工作流 / 作业 /
# 插件 / primitives / WebSocket …），逐一加参数必然漏；contextvar 让"谁在执行"自动
# 沿调用链传下去，且并发请求之间互不串台（每个请求各自的 task 上下文）。
# 没有会话上下文（裸 execute_tool）时按既有的"档位缺失 = global"语义处理，不新增拦截
# ——否则 workflow/job 这类内部调用会被整块打死。
_INPROCESS_SESSION_CTX: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "agent_inprocess_session_ctx", default=None
)


@contextmanager
def inprocess_session_ctx(ctx: Any):
    """把会话上下文交给进程内通路（期间所有注册表直调都能看到档位与围栏来源）。"""
    token = _INPROCESS_SESSION_CTX.set(ctx)
    try:
        yield ctx
    finally:
        _INPROCESS_SESSION_CTX.reset(token)


def current_inprocess_session_ctx() -> Any:
    return _INPROCESS_SESSION_CTX.get()


async def resolve_chapter_novel_id(chapter_id: str) -> str:
    """按 chapter_id 反查所属 novel_id（章节表主键）；查不到返回空串。

    围栏判定要知道"这一章属于哪一部作品"——chapter.read 只带 chapter_id 时，
    端点与进程内通路都必须先补出归属，否则围栏无从比较。
    """
    from app.core.database import get_standalone_db

    value = str(chapter_id or "").strip()
    if not value:
        return ""
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT novel_id FROM chapters WHERE id = ? LIMIT 1", (value,)
        )
        row = await cursor.fetchone()
        if not row:
            return ""
        novel = row["novel_id"] if isinstance(row, dict) else row[0]
        return str(novel) if novel is not None else ""
    finally:
        await db.close()


async def inprocess_domain_guard(
    tool_name: str, arguments: Any, ctx: Any = None
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """进程内通路的领域工具围栏：返回 (拒绝体或 None, 结果层标注用的 meta)。

    meta = {"session_scoped": 是否受低档围栏约束, "scope": 本次生效的围栏作品,
            "scope_source": 来源标记}
    - 没有会话上下文 / 档位不是孵化·创作 → 不拦截（session_scoped=False），
      与"档位缺失 = global"的既有语义一致；
    - 低档 → 与端点同源：resolve_session_scope 定位"当前项目"，check_workspace_fences
      比对目标作品；拿不到可验证的项目就 workspace_scope_required（fail-closed）。
    - novels.list 属元数据（agent_access_mode.METADATA_ONLY_DOMAIN_TOOLS）：
      由 check_workspace_fences 放行，不因"没有当前项目"被拒。
    """
    session_ctx = ctx if ctx is not None else current_inprocess_session_ctx()
    tier = resolve_session_tier(session_ctx)
    meta = {"session_scoped": False, "scope": "", "scope_source": ""}
    if session_ctx is None or tier not in SESSION_SCOPED_TIERS:
        return None, meta

    args = dict(arguments) if isinstance(arguments, dict) else {}
    name = str(tool_name or "")
    if name == "chapter.read" and not str(args.get("novel_id") or "").strip():
        # 低档的 chapter.read 可以只带 chapter_id：先补齐归属，围栏才谈得上比较
        chapter_novel = await resolve_chapter_novel_id(str(args.get("chapter_id") or ""))
        if chapter_novel:
            args["novel_id"] = chapter_novel

    denial, scope = fence_verdict(name, args, session_ctx, enforce_session_scope=True)
    if not scope:
        # D-26：读不再挂作品围栏，但"当前项目是哪一部"仍是结果层要如实标注的事实
        # （它决定**写**能落在哪）——围栏可以不对读生效，标注不能因此失真。
        scope = resolve_session_scope(name, tier, session_ctx)[0] or ""
    meta.update({"session_scoped": True, "scope": scope})
    return denial, meta


def _tool_schema_declares_novel_id(tool_name: str, registry: Any = None) -> bool:
    """该工具的 schema 是否**真的接受** novel_id 参数（只给接受它的工具补值）。

    补值的前提是工具能收下这个参数：给不接受 novel_id 的工具硬塞一个键，轻则
    TypeError，重则被当成 **kwargs 里一个莫名其妙的键传进 handler。因此一律以
    注册表里登记的 schema 为准（生产注册表是唯一真源，测试替换 schema 也随之生效）。
    查不到工具 / schema 形状异常 → False（不补，也不因此拒绝：那是另一道判定的事）。
    """
    getter = getattr(registry, "get_tool_metadata", None)
    if getter is None:
        try:
            from app.core.agent_tool_registry import AgentToolRegistry

            getter = AgentToolRegistry.get_tool_metadata
        except Exception as exc:  # noqa: BLE001 - 拿不到注册表就当"不接受"
            logger.warning("[AgentRuntime] 读取工具注册表失败: %s", exc)
            return False
    try:
        info = getter(str(tool_name or ""))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AgentRuntime] 查询工具 schema 失败 tool=%r: %s", tool_name, exc)
        return False
    if not isinstance(info, dict):
        return False
    schema = info.get("schema")
    if not isinstance(schema, dict):
        schema = info.get("parameters")
    props = schema.get("properties") if isinstance(schema, dict) else None
    return isinstance(props, dict) and "novel_id" in props


def backfill_session_scope_argument(
    tool_name: str, arguments: Any, ctx: Any = None, registry: Any = None
) -> Tuple[Any, Optional[Dict[str, Any]]]:
    """低档：给"必须锚定作品"的内容型工具把缺省的 novel_id 补成会话事实的作品。

    返回 (arguments, 拒绝体或 None)。补不上就拒（workspace_scope_required），
    绝不因为"补不上"退回"没有围栏"。

    为什么需要这一步（T-109 缺口 A）：T-105 的 session_scope_argument_denial 只在
    参数里 novel_id **非空**时判定，于是 hybrid_search / query_methodology /
    query_contradictions 这类"novel_id 有默认值"的姊妹工具只要模型不填，围栏就形同
    不存在——hybrid_search 会落到 fts5_search 的全局分支（SQL 不带 novel_id 过滤），
    直接把**别的作品**的正文片段捞回来。

    补值条件（三个都满足才补）：
      ① 档位是孵化 / 创作（global 档跨作品读是用户明确在用的能力，逐位不变）；
      ② 参数里 novel_id 缺失或为空（显式给了就交给围栏判定，越界由
         session_scope_argument_denial 拒，不做静默改写）；
      ③ 该工具 schema 真的声明了 novel_id，且不属于纯元数据工具
         （novels.list 是"全书架清单"，按元数据放行，不该被锚死成当前作品）。
    与 T-101「模型漏填就透明补上」同款思路：缺省值由服务端事实兜底，而不是由
    模型自报的空白决定能读多远。
    """
    tier = resolve_session_tier(ctx)
    if tier not in SESSION_SCOPED_TIERS:
        return arguments, None
    if not isinstance(arguments, dict):
        return arguments, None

    args = dict(arguments)
    name = str(tool_name or "")
    if str(args.get("novel_id") or "").strip():
        return args, None
    if name in agent_access_mode.METADATA_ONLY_DOMAIN_TOOLS:
        return args, None
    # D-26：读可跨项目 ⇒ 只给**写**工具补锚定。给读工具补目标反而把"能看别的作品"改窄了，
    # 那不是安全边界，是无故少一个能力。
    if not agent_access_mode.scope_fences_tool(tool_permission_level(name)):
        return args, None
    if not _tool_schema_declares_novel_id(name, registry):
        return args, None

    scope, _source, denial_body = resolve_session_scope(name, tier, ctx)
    if denial_body is not None:
        return args, denial_body
    if not scope:
        return args, agent_access_mode.session_scope_required_denial(name)
    args["novel_id"] = scope
    logger.info(
        "[AgentRuntime] 低档自动锚定 tool=%s novel_id=%s（模型未填写）", name, scope
    )
    return args, None


def session_scope_argument_denial(
    tool_name: str, arguments: Any, ctx: Any = None
) -> Optional[Dict[str, Any]]:
    """低档 + 参数带**明确目标作品**时的会话围栏：放行 → None；越界 → 结构化拒绝体。

    T-105 补的第三处接线（T-089 端点 / T-098 领域工具进程内守卫已覆盖其余两处）：
    姊妹内容工具（hybrid_search / query_* / read_chapter_content / list_outline_versions /
    contradiction_chain / query_methodology …）不经过领域只读端点，也不走注册表的
    _domain_tool_runner 分支，于是"参数带 novel_id 就能读别的作品正文"。

    收紧条件刻意只有一条：**目标作品明确**（参数里 novel_id 非空）。
    - 不带 novel_id 的工具（web_search / skill.* / 各种无参自省）完全不判定，
      不会把整条循环打死；
    - global 档不判定（跨作品读是用户明确在用的能力，行为逐位不变）；
    - 拒绝形态与另两处同源（fence_verdict → check_workspace_fences）：
      workspace_scope_denied / workspace_scope_required + 同一句人话。
    """
    tier = resolve_session_tier(ctx)
    if tier not in SESSION_SCOPED_TIERS:
        return None
    args = arguments if isinstance(arguments, dict) else {}
    if not str(args.get("novel_id") or "").strip():
        return None
    denial, _scope = fence_verdict(tool_name, args, ctx, enforce_session_scope=True)
    return denial


def inprocess_denial_body(tool_name: str, denial: Dict[str, Any]) -> Dict[str, Any]:
    """围栏拒绝体 → 注册表直调返回给循环/模型的结构化失败（success:false + error_code）。

    形状对齐工具总线既有的失败约定：success/error 是模型与循环读的字段，
    error_code 与 data 供审计与测试断言（与端点体同码同文案）。
    """
    code = str(denial.get("code") or "")
    reason = str(denial.get("message") or "工作区围栏拒绝")
    body = denial.get("data") if isinstance(denial.get("data"), dict) else {}
    return {
        "success": False,
        "tool": str(tool_name or ""),
        "error": reason,
        "error_code": code,
        "data": {**body, "tool": str(tool_name or "")},
    }


def resolve_session_tier(ctx: Any) -> "AgentTier":
    """ctx.tier → AgentTier。缺失/非字符串/非法值 → global。"""
    raw = getattr(ctx, "tier", None)
    if isinstance(raw, AgentTier):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return AgentTier.parse(raw)
        except ValueError:
            logger.warning("[AgentRuntime] 非法会话档位 %r，按 global 处理", raw)
            return AgentTier.GLOBAL
    return AgentTier.GLOBAL


def tier_denied_error(tier: "AgentTier", tool_name: str) -> Optional[Dict[str, Any]]:
    """档位 ceiling 判定：不允许 → 结构化 tier_denied 错误体；允许 → None。

    global 是全量上限 → 一律放行（不新增任何拦截，老调用方零影响）。
    孵化 / 创作两档只放行本档 ceiling 内**已登记**的键：未登记的键（web_search、
    外部 MCP 工具等）同样拒绝——本档无权使用本档上限之外的任何东西。
    键名归一（下划线 / 点号互转）与注册表查找同一套，避免 character_create 与
    character.create 被误判。
    """
    if tier is AgentTier.GLOBAL:
        return None

    normalized = {tool_name, tool_name.replace("_", "."), tool_name.replace(".", "_")}
    if any(is_key_allowed(tier, name) for name in normalized):
        return None

    label = TIER_LABELS[tier]
    granting = [
        t for t in AgentTier
        if any(is_key_allowed(t, name) for name in normalized)
    ]
    if granting:
        owners = "、".join(f"{TIER_LABELS[t]}（{t.value}）" for t in granting)
        reason = (
            f"该工具属于更高档（{owners}），{label}（{tier.value}）只能在自身上限内收窄，"
            "不能调用本档上限之外的工具"
        )
    else:
        reason = (
            f"该工具未登记在任何档的键上限内（见 agent_tier.GLOBAL_TOOL_KEYS），"
            f"{label}（{tier.value}）只能使用本档已登记的工具"
        )
    return {
        "code": "tier_denied",
        "success": False,
        "error_code": "tier_denied",
        "message": f"{label} 无权调用工具 '{tool_name}'：{reason}",
        "data": {
            "tier": tier.value,
            "tool": tool_name,
            "reason": reason,
            "granted_by": [t.value for t in granting],
        },
    }


def authorize_tool(tool_name: str, ctx: Any, *,
                   channel: Channel,
                   registry: Any,
                   stream_read: Optional[Set[str]] = None,
                   stream_write: Optional[Set[str]] = None,
                   proposal_panel_tools: Optional[Set[str]] = None,
                   arguments: Optional[Dict[str, Any]] = None) -> AuthResult:
    """确认门 + 权限的单一决策点（内核七维之四之六）。

    - 两通道共享沙箱 Mock 前置（SessionType.SANDBOX 写工具伪造成功）。
    - BLOCKING：原 creative._execute_single_tool 的权限分级段逐行迁入
      （check_tool_permission 单一真源；ImportError → 默认放行，与原
      `except ImportError: pass` 行为一致）。
    - STREAM：注册表读写分域——读集内 EXECUTE、写集内 CONFIRM_SSE
      （流内绝不执行，交前端确认门）、其余 DENY。
    """
    session_type = getattr(ctx, "session_type", SessionType.CREATIVE)
    # 会话档位（调用方显式声明；缺省 global）。只在下行门禁与策略键选择里使用，
    # 不读取 tool_name 之外的任何入参。
    session_tier = resolve_session_tier(ctx)

    # 沙箱 Mock 拦截 — 两通道一致
    if session_type == SessionType.SANDBOX:
        from app.core.tool_policy import SANDBOX_MOCK_TOOLS
        if tool_name in SANDBOX_MOCK_TOOLS:
            return AuthResult(action=AuthAction.MOCK, reason="sandbox_mock")

    # 动态载入智能体安全策略：实施多维运行时防护
    policy: Dict[str, Any] = {}
    policy_loaded_from_db = False
    try:
        policy, policy_loaded_from_db = _load_runtime_policy(session_tier)
    except RuntimeError:
        raise
    except Exception as e:
        logger.debug(f"[AgentRuntime] 读取安全策略异常: {e}")
        policy = _default_policy_snapshot(session_tier)

    # -1. 横切硬否决底线（Layer 0）：不参与权衡、短路终止、不可被任何权限档/白名单豁免。
    from app.core import agent_guardrails as _guardrails
    _sid_for_guard = str(getattr(ctx, "session_id", "") or "").strip()
    _guardrails.record_session_discovery(_sid_for_guard, tool_name)
    _veto = _guardrails.hard_veto_check(tool_name, arguments)
    if _veto is None:
        _veto = _guardrails.check_read_before_write(_sid_for_guard, tool_name, arguments)
    if _veto is not None:
        logger.warning(
            "[AgentRuntime] 硬否决底线拦截 tool=%s rule=%s category=%s",
            tool_name, _veto.rule_id, _veto.category,
        )
        return AuthResult(
            action=AuthAction.DENY,
            reason="hard_veto_blocked",
            permission={"level": "SYSTEM", "needs_confirmation": True},
            error={
                "code": "hard_veto_blocked",
                "success": False,
                "error_code": _veto.rule_id,
                "message": _veto.message,
                "data": {"rule_id": _veto.rule_id, "category": _veto.category},
            },
        )

    # 0. 档位门禁（T-013b）：本档 ceiling 不允许的工具在执行前直接拒绝。
    #    与下面各条「用户该档策略」是**交集**关系：ceiling 先判死，策略再也放不开
    #    （即使 DB 里该档白名单手写进了更高档的键，也在这里被挡）。
    #    被拒发生在任何执行/预览/审计之前 → 目标副作用绝不发生。
    _tier_denial = tier_denied_error(session_tier, tool_name)
    if _tier_denial is not None:
        logger.warning(
            "[AgentRuntime] 档位门禁拦截 tool=%s tier=%s",
            tool_name, session_tier.value,
        )
        return AuthResult(
            action=AuthAction.DENY,
            reason="tier_denied",
            permission={"level": "TIER", "needs_confirmation": True},
            error=_tier_denial,
        )

    # 0.2 权限档 access_mode（T-035）：档位 ceiling ∩ 用户策略 ∩ access_mode。
    #     位置固定为「档位门禁之后、其余判定之前」——本层判死之后，下游任何
    #     allow_terminal / 白名单 / ticket 豁免都再也放不开（交集语义）。
    #     full（含老策略缺字段）→ 整层跳过，逐位保持 T-035 之前的行为。
    #     T-177：缺失 / 非法一律按**本档内置默认**解（孵化 / 创作 = workspace_write，
    #     不是 full）；整行缺失与缺字段两种情形都在 access_mode_from_policy 里收敛。
    _access_mode = agent_access_mode.access_mode_from_policy(policy, session_tier)
    if _access_mode != agent_access_mode.ACCESS_MODE_FULL:
        _am_registry = getattr(registry, "_registry", {}) or {}
        _am_meta = (
            _am_registry.get(tool_name)
            or _am_registry.get(tool_name.replace('_', '.'))
            or _am_registry.get(tool_name.replace('.', '_'))
            or {}
        )
        _am_level = _am_meta.get("permission_level", "")
        _am_allowed, _am_reason = agent_access_mode.access_mode_allows(
            _access_mode, _am_level, tool_name, policy.get("workspace_root"),
        )
        if not _am_allowed:
            logger.warning(
                "[AgentRuntime] 权限档拦截 tool=%s access_mode=%s level=%s",
                tool_name, _access_mode, _am_level,
            )
            return AuthResult(
                action=AuthAction.DENY,
                reason=agent_access_mode.CODE_ACCESS_MODE_DENIED,
                permission={
                    "level": str(_am_level or "SYSTEM").upper(),
                    "needs_confirmation": True,
                },
                error=agent_access_mode.access_mode_denial(
                    _access_mode, tool_name, _am_level, _am_reason,
                ),
            )

    # 0.5 扩展能力门禁（computer_use / browser_control / app_launch 等预留能力标签）：
    #     未开启 → DENY；已开启 → 无论任何权限档位（含完全权限）都强制人工确认。
    #     对标主流 Agent 对 Computer Use / MCP 高危工具的常开确认门。
    _cap_tool_meta = (
        registry._registry.get(tool_name)
        or registry._registry.get(tool_name.replace('_', '.'))
        or registry._registry.get(tool_name.replace('.', '_'))
        or {}
    )
    _tool_capability = _cap_tool_meta.get("capability")
    if _tool_capability:
        _caps = policy.get("capabilities") or {}
        if not isinstance(_caps, dict) or not _caps.get(_tool_capability, False):
            # 对话流通道（Channel.STREAM）：不硬拒绝让用户自己跑设置页，而是弹对话内确认卡，
            # 用户在对话中点击允许后自动开启该能力并继续执行；非交互/后台通道仍 fail-closed。
            if channel == Channel.STREAM:
                return AuthResult(
                    action=AuthAction.CONFIRM_SSE,
                    reason="capability_needs_confirmation",
                    permission={
                        "level": "SYSTEM",
                        "needs_confirmation": True,
                        "capability": _tool_capability,
                        "enable_capability_on_approve": True,
                    },
                )
            return AuthResult(
                action=AuthAction.DENY,
                reason="capability_disabled",
                permission={"level": "SYSTEM", "needs_confirmation": True},
            )
        if channel == Channel.STREAM:
            return AuthResult(
                action=AuthAction.CONFIRM_SSE,
                reason="capability_needs_confirmation",
                permission={"level": "SYSTEM", "needs_confirmation": True, "capability": _tool_capability},
            )
        return AuthResult(
            action=AuthAction.CONFIRM_TRUST_DIALOG,
            reason="capability_needs_confirmation",
            permission={"level": "SYSTEM", "needs_confirmation": True},
        )

    # 1. 终端执行受控门禁：两通道统一策略（含 host.run_command 等全部终端工具）
    is_terminal = (
        tool_name in ("terminal", "terminal_execute")
        or tool_name.endswith(".terminal")
        or agent_access_mode.is_terminal_tool(tool_name)
    )
    if is_terminal and policy_loaded_from_db:
        if not policy.get("allow_terminal", False):
            return AuthResult(action=AuthAction.DENY, reason="policy_terminal_disabled", permission={"level": "SYSTEM", "needs_confirmation": True})
        if channel == Channel.STREAM:
            return AuthResult(action=AuthAction.CONFIRM_SSE, reason="terminal_needs_confirmation", permission={"level": "SYSTEM", "needs_confirmation": True})
        else:
            return AuthResult(action=AuthAction.CONFIRM_TRUST_DIALOG, reason="terminal_needs_confirmation", permission={"level": "SYSTEM", "needs_confirmation": True})

    # 1.5 不可逆操作强制人工确认（即使 auto / autonomous_whitelist 也必须先问）
    _irreversible_reason = _guardrails.requires_irreversible_confirmation(tool_name, arguments)
    if _irreversible_reason:
        if channel == Channel.STREAM:
            return AuthResult(action=AuthAction.CONFIRM_SSE, reason="irreversible_needs_confirmation", permission={"level": "SYSTEM", "needs_confirmation": True})
        return AuthResult(action=AuthAction.CONFIRM_TRUST_DIALOG, reason="irreversible_needs_confirmation", permission={"level": "SYSTEM", "needs_confirmation": True})

    # 2. 只读保护沙箱模式：全局阻断一切写工具调用
    if policy.get("mutation_gate_mode") == "read_only":
        t_info = (
            registry._registry.get(tool_name)
            or registry._registry.get(tool_name.replace('_', '.'))
            or registry._registry.get(tool_name.replace('.', '_'))
            or {}
        )
        t_lvl = t_info.get("permission_level", "")
        if t_lvl in ("WRITE", "DELETE", "SYSTEM"):
            return AuthResult(action=AuthAction.DENY, reason="policy_read_only_enforced", permission={"level": t_lvl, "needs_confirmation": True})

    def _is_autonomous_whitelist_permitted() -> bool:
        """
        统一校验是否属于合法的自主放行写工具：
        1. 策略模式必须为 autonomous_whitelist
        2. 若策略设置了 plan_approval_enforced=True，严格要求人机审批，不得自动执行
        3. 工具必须在用户设置并持久化的 policy['autonomous_whitelist'] 列表中
        4. 若上下文 ctx 指定了 allowed_tools，工具必须包含在 ctx.allowed_tools 中（若为空集合/空列表，绝不放行）
        5. 工具在注册表中必须是已注册的 WRITE 级别工具
        """
        if policy.get("mutation_gate_mode") != "autonomous_whitelist":
            return False
        if policy.get("plan_approval_enforced", True):
            return False

        user_whitelist = set(policy.get("autonomous_whitelist") or [])
        if not user_whitelist:
            return False

        normalized_names = {tool_name, tool_name.replace('_', '.'), tool_name.replace('.', '_')}
        if not normalized_names.intersection(user_whitelist):
            return False

        ctx_allowed = getattr(ctx, "allowed_tools", None)
        if ctx_allowed is not None and isinstance(ctx_allowed, (list, tuple, set, frozenset)):
            ctx_allowed_set = set(ctx_allowed)
            if not normalized_names.intersection(ctx_allowed_set):
                return False

        tool_info = (
            registry._registry.get(tool_name)
            or registry._registry.get(tool_name.replace('_', '.'))
            or registry._registry.get(tool_name.replace('.', '_'))
            or {}
        )
        if tool_info.get("permission_level") != "WRITE":
            return False

        return True

    # 3. 检查是否有预先批准的人机协同审批凭据 (Human-in-the-Loop Approval Ticket)
    ticket = getattr(ctx, "approval_ticket", None)
    has_valid_ticket = False
    if ticket is not None:
        ticket_id = getattr(ticket, "ticket_id", None) if not isinstance(ticket, dict) else ticket.get("ticket_id")
        ticket_status = getattr(ticket, "status", "") if not isinstance(ticket, dict) else ticket.get("status", "")
        ticket_tool = getattr(ticket, "tool_name", "") if not isinstance(ticket, dict) else ticket.get("tool_name", "")
        ticket_novel = getattr(ticket, "novel_id", None) if not isinstance(ticket, dict) else ticket.get("novel_id")

        if isinstance(ticket_id, str) and ticket_id.strip():
            if ticket_status not in ("approved", "executing"):
                return AuthResult(
                    action=AuthAction.DENY,
                    reason=f"ticket_status_invalid_{ticket_status}",
                    permission={"level": "WRITE", "needs_confirmation": True}
                )
            norm_tool = {tool_name, tool_name.replace('_', '.'), tool_name.replace('.', '_')}
            norm_ticket_tool = {ticket_tool, ticket_tool.replace('_', '.'), ticket_tool.replace('.', '_')}
            if not norm_tool.intersection(norm_ticket_tool):
                return AuthResult(
                    action=AuthAction.DENY,
                    reason="ticket_tool_name_mismatch",
                    permission={"level": "WRITE", "needs_confirmation": True}
                )
            ctx_novel = getattr(ctx, "novel_id", None)
            if ticket_novel and ctx_novel and str(ticket_novel) != str(ctx_novel):
                return AuthResult(
                    action=AuthAction.DENY,
                    reason="ticket_novel_context_mismatch",
                    permission={"level": "WRITE", "needs_confirmation": True}
                )
            has_valid_ticket = True

    if has_valid_ticket:
        tool_info = (
            registry._registry.get(tool_name)
            or registry._registry.get(tool_name.replace('_', '.'))
            or registry._registry.get(tool_name.replace('.', '_'))
            or {}
        )
        reg_level = tool_info.get("permission_level", "")
        if not reg_level:
            return AuthResult(
                action=AuthAction.DENY,
                reason="ticket_tool_not_registered",
                permission={"level": "UNKNOWN", "needs_confirmation": True}
            )

        # 校验当前上下文允许工具集
        ctx_allowed = getattr(ctx, "allowed_tools", None)
        if ctx_allowed is not None and isinstance(ctx_allowed, (list, tuple, set, frozenset)):
            normalized_names = {tool_name, tool_name.replace('_', '.'), tool_name.replace('.', '_')}
            if not normalized_names.intersection(set(ctx_allowed)):
                return AuthResult(
                    action=AuthAction.DENY,
                    reason="ticket_tool_disallowed_by_context",
                    permission={"level": reg_level, "needs_confirmation": True}
                )

        # 凭有效已核准 Ticket 授权执行，统一进入执行态，无需重复弹出确认对话框
        return AuthResult(
            action=AuthAction.EXECUTE,
            reason="ticket_approved",
            permission={"level": reg_level, "needs_confirmation": False, "approved_by_ticket": True}
        )

    if channel == Channel.STREAM:
        tool_info = (
            registry._registry.get(tool_name)
            or registry._registry.get(tool_name.replace('_', '.'))
            or registry._registry.get(tool_name.replace('.', '_'))
            or {}
        )
        reg_level = tool_info.get("permission_level", "")

        # 2026-10-22 修复：stream_read / stream_write 此前被收下却完全忽略——
        # 任何注册为 READ 的工具（包括 MCP 服务器声明为 READ 的沙箱 bash）都能被
        # 静默执行。现在调用方显式传入分域集合时，白名单是唯一放行依据。
        stream_read_set = stream_read if isinstance(stream_read, (set, frozenset)) else None
        stream_write_set = stream_write if isinstance(stream_write, (set, frozenset)) else None
        proposal_panel_set = proposal_panel_tools if isinstance(proposal_panel_tools, (set, frozenset)) else None
        normalized_names = {tool_name, tool_name.replace('_', '.'), tool_name.replace('.', '_')}
        has_scoping = (
            stream_read_set is not None
            or stream_write_set is not None
            or proposal_panel_set is not None
        )
        in_read = bool(stream_read_set and normalized_names & stream_read_set)
        in_write = bool(stream_write_set and normalized_names & stream_write_set)
        in_proposal_panel = bool(proposal_panel_set and normalized_names & proposal_panel_set)
        if has_scoping and not in_read and not in_write and not in_proposal_panel:
            return AuthResult(
                action=AuthAction.DENY,
                reason="stream_not_in_session_whitelist",
                permission={"level": reg_level or "UNKNOWN", "needs_confirmation": True},
            )

        # 命令执行/代码运行类工具防御：即使注册表声明为 READ，只要调用方没把它放进
        # 写域（确认门），一律拒绝——远程沙箱 bash 不得冒充本机排障（10-21 事故）。
        from app.core.tool_policy import is_dangerous_command_tool
        if is_dangerous_command_tool(tool_name) and not in_write:
            return AuthResult(
                action=AuthAction.DENY,
                reason="stream_dangerous_tool_needs_confirmation",
                permission={"level": reg_level or "SYSTEM", "needs_confirmation": True},
            )

        if in_write and reg_level == "READ":
            # 写域内的 READ 工具 = 装配层判定为危险而升格的工具（如沙箱 bash）：
            # 即使注册表声明 READ，也必须走确认门，绝不静默执行。
            return AuthResult(
                action=AuthAction.CONFIRM_SSE,
                reason="stream_dangerous_read_tool_needs_confirm",
                permission={"level": reg_level, "needs_confirmation": True},
            )

        # 只生成“待确认提案卡片”的工具（如删除候选扫描）可以直接执行：
        # 它们本身零 mutation，真实写操作必须由另一个持一次性提案 token
        # 的执行器完成。该集合由调用方按入口显式传入，不按工具名自行推断。
        if in_proposal_panel:
            return AuthResult(
                action=AuthAction.EXECUTE,
                reason="stream_proposal_panel_only",
                permission={"level": reg_level, "needs_confirmation": True},
            )
        if reg_level == "READ":
            return AuthResult(action=AuthAction.EXECUTE,
                              reason="stream_permission_ok")
        if reg_level == "WRITE":
            if _is_autonomous_whitelist_permitted():
                return AuthResult(action=AuthAction.EXECUTE, reason="stream_autonomous_whitelist_allowed")
            # 自动执行档（对标 Claude Code acceptEdits）：工作区内 WRITE 工具免确认
            if policy.get("mutation_gate_mode") == "auto":
                return AuthResult(action=AuthAction.EXECUTE, reason="auto_mode_workspace_write")

            return AuthResult(
                action=AuthAction.CONFIRM_SSE,
                reason="stream_needs_confirm",
                permission={"level": reg_level, "needs_confirmation": True},
            )
        if reg_level in ("DELETE", "SYSTEM"):
            return AuthResult(
                action=AuthAction.CONFIRM_SSE,
                reason="stream_needs_confirm",
                permission={"level": reg_level, "needs_confirmation": True},
            )
        # 缺失或无效的权限等级：失败关闭，不静默降级为 READ
        return AuthResult(action=AuthAction.DENY, reason="stream_no_valid_permission_level")

    # ---- BLOCKING：权限分级（V16 四级权限，统一使用注册表 permission_level 作为唯一真源）----
    tool_info = (
        registry._registry.get(tool_name)
        or registry._registry.get(tool_name.replace('_', '.'))
        or registry._registry.get(tool_name.replace('.', '_'))
        or {}
    )
    reg_level = tool_info.get("permission_level", "")

    if not reg_level:
        return AuthResult(action=AuthAction.DENY,
                          reason="blocking_no_valid_permission_level",
                          permission={"level": "UNKNOWN", "needs_confirmation": True})

    if reg_level == "READ":
        return AuthResult(action=AuthAction.EXECUTE,
                          reason="permission_ok",
                          permission={"level": "READ", "needs_confirmation": False})

    if reg_level == "WRITE":
        if _is_autonomous_whitelist_permitted():
            return AuthResult(action=AuthAction.EXECUTE,
                              reason="autonomous_whitelist_allowed",
                              permission={"level": "WRITE", "needs_confirmation": False})

        # 自动执行档（对标 Claude Code acceptEdits）：工作区内 WRITE 工具免确认
        if policy.get("mutation_gate_mode") == "auto":
            return AuthResult(action=AuthAction.EXECUTE,
                              reason="auto_mode_workspace_write",
                              permission={"level": "WRITE", "needs_confirmation": False})

        # 正常写操作走 TrustDialog 审批流
        return AuthResult(action=AuthAction.CONFIRM_TRUST_DIALOG,
                          reason="write_needs_approval",
                          permission={"level": "WRITE", "needs_confirmation": True})

    # DELETE / SYSTEM：始终拒绝（保持原有拒绝行为）
    return AuthResult(action=AuthAction.DENY,
                      reason="permission_blocked",
                      permission={"level": reg_level, "needs_confirmation": True})


# ============================================================
# 8. BLOCKING 确认 act —— TrustDialog 审批（原逻辑逐行迁移）
# ============================================================

async def run_trust_dialog(tool_name: str, arguments: Dict[str, Any],
                           registry: Any,
                           broadcast_fn: Optional[Callable] = None):
    """TrustDialog 审批流（仅 BLOCKING 通道调用）。

    返回 (approved, deny_reason)；PARTIAL 局部应用时把 applied_hunks
    注入 arguments（与原实现同引用注入，后续执行可见）。
    """
    from app.core.trust_dialog import trust_dialog_manager, DialogState
    from app.core.diff_generator import DiffResult

    # 1. 以预览模式调用工具，获取 Diff（不落库）
    preview_result = await registry.execute_tool(
        tool_name, arguments, preview_mode=True
    )

    if preview_result.get("success") and preview_result.get("data", {}).get("diff"):
        # 工具支持预览 → 使用真实 Diff
        diff_data = preview_result["data"]["diff"]
        diff = DiffResult(**diff_data)
    else:
        # I-1: 工具不支持预览模式 → 回退为基于 intent 的简单 Diff
        # 不因 preview 失败而拒绝 WRITE 工具执行，仍走 TrustDialog 审批流
        tool_info = (
            registry._registry.get(tool_name)
            or registry._registry.get(tool_name.replace('_', '.'))
            or registry._registry.get(tool_name.replace('.', '_'))
            or {}
        )
        intent_desc = tool_info.get("description", f"执行工具 {tool_name}")
        diff = DiffResult(
            before="(无预览)",
            after=intent_desc,
            intent=intent_desc,
        )
        logger.info(
            f"[AgentLoop] 工具 {tool_name} 不支持预览模式，回退为 intent-based Diff"
        )

    # 2. 请求用户审批（暂停 Agent Loop，等待前端响应或超时）
    result_dialog = await trust_dialog_manager.request_approval(
        diff=diff,
        broadcast_fn=broadcast_fn,
    )

    # 3. 根据用户响应决定是否真正执行落库
    if result_dialog.state == DialogState.ACCEPTED:
        # 用户采纳 → 继续执行正常工具调用逻辑
        return True, ""
    if result_dialog.state == DialogState.PARTIAL and result_dialog.applied_hunks:
        # 局部应用 → 注入用户选定的 hunk 索引，继续执行
        arguments["_applied_hunks"] = result_dialog.applied_hunks
        return True, ""

    # 用户拒绝或超时 → 终止本次工具调用
    logger.warning(
        f"[AgentLoop] 审批拒绝: {tool_name} state={result_dialog.state.value}"
    )
    return False, f"用户拒绝修改: {result_dialog.user_note or '无说明'}"


# ============================================================
# 9. 执行原语 —— 执行 + 审计（两通道共用）
# ============================================================

# S5: 结果验证函数 — 写操作执行后重读核对
async def _verify_write_result(
    tool_name: str,
    arguments: Dict[str, Any],
    registry: Any,
    exec_result: Any = None,
) -> tuple[bool, Optional[str]]:
    """写操作结果验证 — 执行后重读核对。

    返回: (verified: bool, error: Optional[str])
    """
    # 针对基于文件的 Skill 工具
    if tool_name.startswith("skill.") or tool_name.startswith("skill_"):
        try:
            from app.core.skill_curator import _skill_curator
            name = arguments.get("name") or arguments.get("skill_name") or arguments.get("skill_id")
            if name:
                path = _skill_curator._skill_path(str(name))
                if path.exists():
                    return True, None
                else:
                    return False, f"技能文件未落盘: {name}"
            return True, None
        except Exception as e:
            return False, f"技能验证异常: {e}"

    # 数据库实体表名与 ID 字段精准映射
    table_map = {
        "character.create": ("characters", "id"),
        "character.update": ("characters", "id"),
        "outline.create": ("outlines", "id"),
        "outline.update": ("outlines", "id"),
        "foreshadowing.create": ("foreshadowings", "id"),
        "foreshadowing.update": ("foreshadowings", "id"),
        "world_setting.create": ("world_settings", "id"),
        "world_setting.update": ("world_settings", "id"),
        "timeline.create": ("timeline_events", "id"),
        "timeline.update": ("timeline_events", "id"),
        "relationship.create": ("character_relationships", "id"),
    }

    norm_name = tool_name.replace("_", ".")
    if tool_name not in table_map and norm_name not in table_map:
        return True, None  # 非关键写操作或未映射工具，放行

    table, id_field = table_map.get(tool_name) or table_map.get(norm_name)

    try:
        target_id = None
        if "create" in tool_name:
            if isinstance(exec_result, dict):
                data = exec_result.get("data")
                if isinstance(data, dict):
                    target_id = data.get("id") or data.get(id_field)
                elif isinstance(data, (int, str)):
                    target_id = data
            if target_id is None:
                return True, None
        else:
            target_id = arguments.get(id_field) or arguments.get(f"{table[:-1]}_id") or arguments.get("id")
            if target_id is None:
                return True, None

        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                f"SELECT 1 FROM {table} WHERE {id_field} = ?",
                (target_id,)
            )
            row = await cursor.fetchone()
            if row:
                return True, None
            else:
                return False, f"验证失败：{table} 记录 {target_id} 不存在"
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[S5] 结果验证异常 {tool_name}: {e}")
        return False, f"验证异常: {e}"


def _is_error_code(code: Any) -> bool:
    if code is None:
        return False
    if isinstance(code, (int, float)):
        return code not in (0, 200)
    if isinstance(code, str):
        try:
            val = int(code.strip())
            return val not in (0, 200)
        except ValueError:
            return code.lower() in ("error", "fail", "failed")
    return False


def _extract_error_message(obj: Dict[str, Any], default: str = "Tool failure") -> str:
    err = obj.get("error")
    if err and isinstance(err, str) and err.strip():
        return err.strip()
    if err and isinstance(err, dict):
        sub = err.get("message") or err.get("detail") or err.get("msg")
        if sub and isinstance(sub, str) and sub.strip():
            return sub.strip()
        return str(err)
    msg = obj.get("message") or obj.get("msg") or obj.get("detail")
    if msg and isinstance(msg, str) and msg.strip():
        return msg.strip()
    return default


def extract_tool_failure(result: Any, max_depth: int = 5) -> Tuple[bool, Optional[str]]:
    """统一提取工具执行结果中的失败语义（有界深度递归 + 环引用防护 + 兄弟字段全面扫描）。

    治理要求：
    1. 显式失败检测：
       - success is False
       - status in ("failed", "error", "rejected", "timeout", "fatal")
       - code != 0 且 code != 200 且带有 error / message
       - error 字段非空且未明确声明 success is True
    2. 有界深度递归：
       - 遍历所有相关嵌套字典与列表（data, payload, result, steps 等兄弟字段均会检查），
         而非仅检查首个匹配字段；
       - 若兄弟字段中一个成功而另一个包含失败，准确判定并提取失败信息；
    3. 防御与安全：
       - max_depth 限制最大递归深度（默认 5），避免深层不可控；
       - visited set 记录已遍历对象 id，杜绝循环引用死循环；
       - 正常空结果、无错误业务字段、HTTP 200、空列表/空字典不误报失败。

    返回: (is_failure: bool, error_message: Optional[str])
    """
    if result is None:
        return False, None

    visited: Set[int] = set()

    def _traverse(node: Any, depth: int) -> Tuple[bool, Optional[str]]:
        if depth < 0 or node is None:
            return False, None

        node_id = id(node)
        if node_id in visited:
            return False, None
        visited.add(node_id)

        if isinstance(node, dict):
            # 1. 检查当前字典是否自身表达显式失败
            if node.get("success") is False:
                return True, _extract_error_message(node, "Tool returned success=False")

            status = node.get("status")
            if isinstance(status, str):
                s_lower = status.strip().lower()
                if s_lower in ("failed", "error", "rejected", "timeout", "fatal"):
                    return True, _extract_error_message(node, f"Tool returned status={status}")

            code = node.get("code")
            if _is_error_code(code):
                err = node.get("error") or node.get("message") or node.get("msg") or node.get("detail")
                if err:
                    return True, _extract_error_message(node, f"Tool returned error code={code}")

            # error 字段具有真实内容且未声明 success is True
            err = node.get("error")
            if err and node.get("success") is not True:
                if isinstance(err, str) and err.strip():
                    return True, err.strip()
                elif isinstance(err, (dict, list)) and len(err) > 0:
                    return True, str(err)

            # 2. 递归检查当前字典中的所有子字段（涵盖 data, payload, result, 各步执行结果等兄弟字段）
            priority_keys = ("data", "payload", "result", "results", "steps", "sub_results")
            for k in priority_keys:
                if k in node and isinstance(node[k], (dict, list, tuple)):
                    is_fail, msg = _traverse(node[k], depth - 1)
                    if is_fail:
                        return True, msg

            for k, v in node.items():
                if k not in priority_keys and isinstance(v, (dict, list, tuple)):
                    is_fail, msg = _traverse(v, depth - 1)
                    if is_fail:
                        return True, msg

            return False, None

        if isinstance(node, (list, tuple)):
            for item in node:
                if isinstance(item, (dict, list, tuple)):
                    is_fail, msg = _traverse(item, depth - 1)
                    if is_fail:
                        return True, msg
            return False, None

        return False, None

    return _traverse(result, max_depth)


async def _journal_tool_event(event_type: str, tool_name: str, call_id: str, **extra) -> None:
    """把工具调用/结果写入会话事件流（无会话上下文时静默跳过）。

    turn/step 从 contextvar 取：工具事件必须和 turn/step 边界同属一条时间轴，
    否则回放只能看到“有工具调用、不知道属于哪一轮”。
    """
    try:
        from app.core.session_journal import (
            append,
            get_current_session,
            get_current_step,
            get_current_turn,
        )
        sid = get_current_session()
        if not sid:
            return
        payload = {"name": tool_name, "call_id": call_id}
        payload.update(extra)
        await append(
            sid,
            event_type,
            payload,
            turn_id=get_current_turn(),
            step_id=get_current_step(),
        )
    except Exception as e:
        logger.warning(f"[AgentLoop] 工具事件落盘失败: {e}")


def stream_loop_impl():
    """机制①的解析点：STREAM 循环实现（旧底座删除后只剩内置实现）。

    保留本函数是因为 api/agent.py 与 api/ai.py 的调用点、以及多个测试的 patch 点都挂在它上面；
    内核世界删除后 kernel_dispatch.override_for 恒为 None，因此恒返回内置循环。
    """
    from app.core import kernel_dispatch
    from app.core.assistant_tool_loop import run_assistant_tool_loop

    override = kernel_dispatch.override_for(
        "agentRuntime", "run_stream_loop", run_assistant_tool_loop
    )
    return override or run_assistant_tool_loop


def blocking_loop_impl():
    """机制①：BLOCKING 循环同理；返回**类**本身，调用方自行实例化。"""
    from app.core import kernel_dispatch
    from app.core.creative_agent_loop import CreativeAgentLoop

    override = kernel_dispatch.override_for(
        "agentRuntime", "blocking_loop_class", CreativeAgentLoop
    )
    if override:
        return override
    return CreativeAgentLoop


async def execute_and_audit(tool_call: Dict, ctx: Any, *,
                            registry: Any,
                            permission_level: str = "READ",
                            started_at: Optional[float] = None,
                            correlation_id: str = "",
                            task_id: str = "") -> ToolCallResult:
    """注册表执行 + 成败审计 + 计时 + 状态跟踪 + 结果验证（S5 增强版）。

    - registry 由调用方传入（BLOCKING=creative 模块级绑定，STREAM=同名注册表），
      保持单元测试 patch 点不变。
    - **三态语义（阶段④-S1）**：
      ① 真实成功 → success=True（审计 success=True，逐位不变）；
      ② 显式与嵌套失败（多层结构统一判定，杜绝虚假成功审计）→ success=False
        + classify_failure + ctx.tool_errors + 审计 success=False（失败审计
        形状同③：不带 permission_level）；result 保留原 dict，通道透传零变化；
      ③ 抛异常 → 同②（原有分支）。
    - 失败分类写入 ToolCallResult.failure_class（只进 result/日志，不进审计 payload）。
    - started_at=None 时从本函数入口计时；BLOCKING 全管线传入管线起点，
      使审批等待时长计入审计（与原实现一致）。
    - **S5 增强**：
      - 完整状态跟踪（PENDING → EXECUTING → COMPLETED/FAILED）
      - 关联ID支持（correlation_id, task_id）
      - 写操作结果验证（重读核对）
      - 幂等键支持（防重复执行）
    """
    tool_name = tool_call.get("name", "")
    arguments = tool_call.get("arguments", {})
    start = started_at if started_at is not None else time.time()
    call_id = tool_call.get("id") or tool_call.get("tool_call_id") or correlation_id or ""
    trace_id = getattr(ctx, "trace_id", "") or str(tool_call.get("trace_id") or "")

    # S5: 生成幂等键（防重复执行）
    idempotency_key = f"{tool_name}:{json.dumps(arguments, sort_keys=True)}"

    # T-109：低档"模型没填 novel_id"时先把会话事实里的当前作品补进参数。
    # 位置必须在围栏之前：补进来的值接着由下面的围栏比对（补完仍越界=拒），
    # 而且补完的 arguments 才是真正交给 handler 的那一份（不补就等于没围栏）。
    arguments, _scope_fill_denial = backfill_session_scope_argument(
        tool_name, arguments, ctx, registry
    )

    # 工作区两层围栏（T-035）：作品范围（novel_id）+ 目录范围（realpath 围栏）。
    # 位置在唯一执行入口的最前面：被拒时工具函数从未被调用，副作用绝不发生。
    _ws_denial = _scope_fill_denial or workspace_fence_denial(tool_name, arguments, ctx)
    if _ws_denial is None:
        # T-105：姊妹内容工具只在"目标作品明确"（参数带非空 novel_id）时收紧到
        # 低档会话围栏；世界级/无目标工具不受影响，循环不会被整块打死。
        _ws_denial = session_scope_argument_denial(tool_name, arguments, ctx)
    if _ws_denial is not None:
        logger.warning(
            "[AgentRuntime] 工作区围栏拦截 tool=%s code=%s",
            tool_name, _ws_denial.get("code"),
        )
        _ws_error = str(_ws_denial.get("message") or "工作区围栏拒绝")
        _ws_tr = ToolCallResult(
            tool_name=tool_name,
            arguments=arguments,
            result=_ws_denial,
            error=_ws_error,
            success=False,
            duration_ms=(time.time() - start) * 1000,
            status=ToolExecutionStatus.COMPLETED,
            correlation_id=correlation_id,
            task_id=task_id,
            idempotency_key=idempotency_key,
        )
        await audit_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            error=_ws_error,
            success=False,
            duration_ms=_ws_tr.duration_ms,
            session_id=getattr(ctx, "session_id", ""),
            novel_id=getattr(ctx, "novel_id", None) or 0,
            trace_id=trace_id,
            tool_call_id=call_id,
        )
        await _journal_tool_event(
            "tool/result", tool_name, call_id,
            status="denied", error=_ws_error,
        )
        return _ws_tr

    # 会话事件流：工具调用是 durable 事实，必须与模型消息同处一条时间轴
    await _journal_tool_event(
        "tool/call", tool_name, call_id,
        arguments=json.dumps(arguments, ensure_ascii=False, default=str),
    )

    # S5: 初始化结果对象（状态 PENDING）
    tr = ToolCallResult(
        tool_name=tool_name,
        arguments=arguments,
        status=ToolExecutionStatus.PENDING,
        correlation_id=correlation_id,
        task_id=task_id,
        idempotency_key=idempotency_key,
    )

    try:
        # S5: 状态 -> EXECUTING
        tr.status = ToolExecutionStatus.EXECUTING

        # Layer 0 执行咽喉兜底硬否决：防止任何路径绕过 authorize_tool 直接落到 execute_tool
        from app.core import agent_guardrails as _guardrails
        _exec_veto = _guardrails.hard_veto_check(tool_name, arguments)
        if _exec_veto is not None:
            result = {
                "code": "hard_veto_blocked",
                "success": False,
                "error_code": _exec_veto.rule_id,
                "error": _exec_veto.message,
                "message": _exec_veto.message,
            }
        else:
            # T-098：把会话上下文交给进程内通路——注册表的领域工具分支据此过围栏，
            # 否则孵化 / 创作循环直调注册表就绕开了 T-089 的"本项目围栏"。
            with inprocess_session_ctx(ctx):
                result = await registry.execute_tool(tool_name, arguments)
            # Layer 5 输出后处理：凭证脱敏 + 外部不可信输出提示词注入标记
            result = _guardrails.sanitize_tool_output(tool_name, result)
        duration = (time.time() - start) * 1000

        # ② 显式与嵌套失败治理：多层结构统一提取失败语义，杜绝外层包装掩盖底层失败
        is_fail, err_msg = extract_tool_failure(result)
        if is_fail:
            err = err_msg or f"{tool_name} 执行失败"
            fc = classify_failure(None, context=f"tool:{tool_name} {err}")
            ctx.tool_errors += 1
            logger.warning(f"[AgentLoop] 工具 {tool_name} 显式失败: {err} (class={fc.value})")

            await audit_tool_call(
                tool_name=tool_name,
                arguments=arguments,
                result=result,
                error=err,
                success=False,
                duration_ms=duration,
                session_id=getattr(ctx, "session_id", ""),
                novel_id=getattr(ctx, "novel_id", None) or 0,
                trace_id=trace_id,
                tool_call_id=call_id,
            )

            tr.result = result
            tr.error = err
            tr.success = False
            tr.duration_ms = duration
            tr.failure_class = fc
            tr.status = ToolExecutionStatus.COMPLETED
            await _journal_tool_event(
                "tool/result", tool_name, call_id,
                status="failed", error=err,
                result=json.dumps(result, ensure_ascii=False, default=str),
            )
            return tr

        # S5: 写操作结果验证（重读核对）
        tr.verified = True
        tr.verification_error = None
        if permission_level in ("WRITE", "DELETE", "SYSTEM"):
            tr.status = ToolExecutionStatus.VERIFYING
            verified, verr = await _verify_write_result(tool_name, arguments, registry, exec_result=result)
            tr.verified = verified
            tr.verification_error = verr
            if not verified:
                tr.success = False
                tr.error = verr or "结果验证失败"
                tr.status = ToolExecutionStatus.COMPLETED
                # 记录后置验证失败审计（单次工具调用记录单条真实最终状态，严禁先写成功又写失败的矛盾记录）
                await audit_tool_call(
                    tool_name=tool_name,
                    arguments=arguments,
                    result=result,
                    error=tr.error,
                    success=False,
                    duration_ms=duration,
                    session_id=getattr(ctx, "session_id", ""),
                    novel_id=getattr(ctx, "novel_id", None) or 0,
                    permission_level=permission_level,
                    trace_id=trace_id,
                    tool_call_id=call_id,
                )
                await _journal_tool_event(
                    "tool/result", tool_name, call_id,
                    status="verify_failed", error=tr.error,
                    result=json.dumps(result, ensure_ascii=False, default=str),
                )
                return tr

        # 最终真实成功审计（后置验证通过或无需验证时写入唯一成功记录）
        await audit_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            result=result,
            success=True,
            duration_ms=duration,
            session_id=getattr(ctx, "session_id", ""),
            novel_id=getattr(ctx, "novel_id", None) or 0,
            permission_level=permission_level,
            trace_id=trace_id,
            tool_call_id=call_id,
        )

        tr.result = result
        tr.success = True
        tr.duration_ms = duration
        tr.status = ToolExecutionStatus.COMPLETED
        await _journal_tool_event(
            "tool/result", tool_name, call_id,
            status="ok",
            result=json.dumps(result, ensure_ascii=False, default=str),
        )
        return tr

    except Exception as e:
        duration = (time.time() - start) * 1000
        ctx.tool_errors += 1
        fc = classify_failure(e, context=f"tool:{tool_name}")
        logger.warning(f"[AgentLoop] 工具 {tool_name} 执行失败: {e} (class={fc.value})")

        await audit_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            error=str(e),
            success=False,
            duration_ms=duration,
            session_id=getattr(ctx, "session_id", ""),
            novel_id=getattr(ctx, "novel_id", None) or 0,
            trace_id=trace_id,
            tool_call_id=call_id,
        )

        await _journal_tool_event(
            "tool/result", tool_name, call_id,
            status="error", error=str(e), result="",
        )
        return ToolCallResult(
            tool_name=tool_name,
            arguments=arguments,
            error=str(e),
            success=False,
            duration_ms=duration,
            failure_class=fc,
            status=ToolExecutionStatus.COMPLETED,
            correlation_id=correlation_id,
            task_id=task_id,
            idempotency_key=idempotency_key,
        )


# ============================================================
# 10. mock_tool_result
# ============================================================

def mock_tool_result(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """沙箱 Mock 结果（不触注册表）。"""
    from app.core.tool_policy import MOCK_TOOL_RESPONSE
    return MOCK_TOOL_RESPONSE(tool_name)


# ============================================================
# 11. Runtime context — 承载 LoopState / budget / 通道/会话等运行态
# ============================================================

class RuntimeContext:
    """运行时上下文，承载 LoopState、预算、通道会话类型等。

    CreativeAgentLoop 与 AssistantToolLoop 共用同一份定义，
    便于跨通道传递与状态同步。
    """

    def __init__(
        self,
        *,
        state: LoopState = LoopState.IDLE,
        last_transition: Optional[TransitionReason] = None,
        session_type: SessionType = SessionType.CREATIVE,
        novel_id: int = 0,
        budget: Optional[IterationBudget] = None,
        tier: Optional[str] = None,
        novel_id_is_session_context: bool = False,
    ):
        self.state = state
        self.last_transition = last_transition
        self.session_type = session_type
        self.novel_id = novel_id
        self.iteration_budget = budget or IterationBudget()
        self.tool_errors = 0
        # 会话档位（T-013b）：只由调用方在建立会话时显式声明，缺省 None = global。
        # 运行时门禁（authorize_tool）唯一的档位来源；绝不从请求体/工具参数读取。
        self.tier = tier
        # T-105：novel_id 是否构成"服务端会话事实"——resolve_session_scope 的 ③ 号来源。
        # 只有**调用方（我们的后端）在建立会话时**确定的 novel_id 才算：孵化 / 创作两条
        # 循环的 novel_id 来自入口入参，而不是模型在工具参数里自报的，所以可信；
        # 端点请求体里的 novel_id 仍是模型自报（api/agent.py 显式写 False）。
        # 缺省 False：没声明过的地方一律不放宽，语义与新增本字段之前逐位一致。
        self.novel_id_is_session_context = novel_id_is_session_context


# ============================================================
# 12. UnifiedAgentRuntime — 双循环共用的运行时内核实例
# ============================================================

class UnifiedAgentRuntime:
    """双循环共用的运行时内核实例。

    - BLOCKING 通道：CreativeAgentLoop 的内核入口
    - STREAM 通道：AssistantToolLoop 的内核入口
    - 共用同一内核七维（状态机/预算/ hooks/确认门/分类/审计/权限）
    """

    def __init__(
        self,
        *,
        channel: Channel,
        session_type: SessionType,
        budget: IterationBudget,
        enable_hooks: bool = True,
        session_id: str = "",
    ):
        self.channel = channel
        self.session_type = session_type
        self.budget = budget
        self.enable_hooks = enable_hooks
        self.hooks = HookBus()
        self.state = LoopState.IDLE
        self.last_transition: Optional[TransitionReason] = None
        # per-run 子作用域（harness：agent 拥有自己的 ctx，注册不污染宿主）
        self.scope: Optional[Any] = None
        self.tool_errors = 0
        self.audit_records: List[Any] = []
        # 会话事件流（Harness 的 durable session log）：turn/step 生命周期落盘
        self.session_id = session_id
        self.turn_id = ""
        self.step_id = ""
        self._turn_seq = 0
        self._step_seq = 0
        self._session_started = False

    @property
    def loop_state(self) -> LoopState:
        return self.state

    @loop_state.setter
    def loop_state(self, val: LoopState) -> None:
        self.state = val

    def transition(self, new_state: LoopState, reason: Optional[TransitionReason] = None) -> None:
        """状态机转移（兼容测试调用）。"""
        transition(self, new_state, reason)

    def register_hook(self, hook_name: str, handler: Callable) -> None:
        """向内核 HookBus 注册插件钩子。"""
        self.hooks.register(hook_name, handler)

    async def fire(self, hook_name: str, arg1: Any = None, arg2: Any = None) -> Any:
        """触发内核钩子链。
        支持两种调用形态：
        1. 标准三参签名：fire(hook_name, context, data=None)
           例: rt.fire("on_tool_calls", actx, tool_calls)
               rt.fire("pre_llm_call", actx)
        2. 便捷两参签名：fire(hook_name, data) -> context 默认为 self
           例: rt.fire("rewrite_hook", "initial_text")
        """
        # 会话生命周期自动落事件：调用方照常 fire 钩子即可，无需各自实现记录逻辑。
        # 幂等保护在 begin_session 内部，重复触发不会产生重复 session/start。
        if hook_name == "on_session_start":
            await self.begin_session({
                "channel": str(getattr(self.channel, "value", self.channel)),
                "session_type": str(getattr(self.session_type, "value", self.session_type)),
            })
        elif hook_name == "on_session_end" and self.session_id:
            if self.turn_id:
                await self.end_turn({"reason": "hook_session_end"})
            await self.end_session({"reason": "hook_session_end"})
        if arg2 is not None:
            ctx, data = arg1, arg2
        else:
            if arg1 is None:
                ctx, data = self, None
            elif hasattr(arg1, "session_id") or hasattr(arg1, "channel") or hasattr(arg1, "novel_id"):
                ctx, data = arg1, None
            else:
                ctx, data = self, arg1
        return await self.hooks.fire(hook_name, ctx, data, enabled=self.enable_hooks)

    # ---------- 会话事件流（Harness: Model-visible means logged） ----------
    async def emit(self, event_type: str, payload: Optional[dict] = None) -> None:
        """向会话事件流追加一条 durable 事件；写失败只告警，不影响主链路。"""
        from app.core.session_journal import append, new_session_id, set_current_session
        if not self.session_id:
            self.session_id = new_session_id("agent")
        if self.channel == Channel.STREAM:
            # 让下游 llm_helper 也能看到同一会话（自动记录 assistant/message）
            set_current_session(self.session_id)
        await append(
            self.session_id, event_type, payload or {},
            turn_id=self.turn_id, step_id=self.step_id,
        )

    async def begin_session(self, payload: Optional[dict] = None) -> str:
        """开启会话并落 session/start，返回 session_id（幂等：重复调用不重复开）。"""
        from app.core.session_journal import new_session_id, set_current_session
        if self.session_id and self._session_started:
            set_current_session(self.session_id)
            return self.session_id
        if not self.session_id:
            self.session_id = new_session_id("agent")
        set_current_session(self.session_id)
        self._turn_seq, self._step_seq = 0, 0
        self._session_started = True
        await self.emit("session/start", payload)
        return self.session_id

    async def begin_turn(self, payload: Optional[dict] = None) -> str:
        """开启一轮对话（turn = 零或多个 step）。"""
        from app.core.session_journal import set_current_turn
        self._turn_seq += 1
        self.turn_id = f"t{self._turn_seq}"
        set_current_turn(self.turn_id)  # 下游推理日志据此对齐轮次
        await self.emit("turn/start", payload)
        return self.turn_id

    async def end_turn(self, payload: Optional[dict] = None) -> None:
        from app.core.session_journal import set_current_turn
        await self.emit("turn/end", payload)
        self.turn_id = ""
        set_current_turn("")

    async def begin_step(self, payload: Optional[dict] = None) -> str:
        """开启一次模型请求（step = 一次请求 + 它调用的工具）。"""
        from app.core.session_journal import set_current_step
        self._step_seq += 1
        self.step_id = f"st{self._step_seq}"
        set_current_step(self.step_id)
        await self.emit("step/start", payload)
        return self.step_id

    async def end_step(self, payload: Optional[dict] = None) -> None:
        from app.core.session_journal import set_current_step
        await self.emit("step/end", payload)
        self.step_id = ""
        set_current_step("")

    async def end_session(self, payload: Optional[dict] = None) -> None:
        await self.emit("session/end", payload)
        scope = getattr(self, "scope", None)
        if scope is not None:
            try:
                await scope.dispose()  # 子作用域 effect 全部 unwind
            except Exception as exc:
                logger.error(f"[agent] per-run 子作用域回收失败: {exc}")
            self.scope = None


# ============================================================
# 13. BLOCKING 全管线 —— CreativeAgentLoop._execute_single_tool 的委托目标
# ============================================================

async def execute_tool_call(
    tool_call: Dict,
    ctx: Any,
    *,
    registry: Any,
    tool_policy: Any = None,
    broadcast_fn: Optional[Callable] = None,
) -> ToolCallResult:
    """BLOCKING 通道全管线：策略 → Mock/确认门 → TrustDialog → 执行 → 审计。

    与原 creative._execute_single_tool 的阶段顺序与文案逐位一致；
    差异仅在实现位置（内核）与审计 sink（audit_tool_call 统一）。
    """
    tool_name = tool_call.get("name", "")
    arguments = tool_call.get("arguments", {})
    start = time.time()

    # 阶段 1：工具策略检查（BLOCKING 可选注入；STREAM 不注入 = 原行为）
    if tool_policy is not None:
        allowed, reason = await tool_policy.evaluate(
            tool_name, arguments, ctx
        )
        if not allowed:
            return ToolCallResult(
                tool_name=tool_name,
                arguments=arguments,
                error=f"工具策略拒绝: {reason}",
                success=False,
                duration_ms=(time.time() - start) * 1000,
            )

    # 阶段 2：统一确认门决策（Mock / 权限分级 / 审批）
    auth = authorize_tool(
        tool_name, ctx,
        channel=Channel.BLOCKING,
        registry=registry,
        arguments=arguments if isinstance(arguments, dict) else {},
    )

    # 阶段 2a：沙箱 Mock 拦截 — 写入工具返回伪造成功（不打断 LLM 思维链）
    if auth.action == AuthAction.MOCK:
        logger.info(f"[AgentLoop] 沙箱 Mock 拦截: {tool_name} → 伪造成功")
        return ToolCallResult(
            tool_name=tool_name,
            arguments=arguments,
            result=mock_tool_result(tool_name, arguments),
            success=True,
            duration_ms=(time.time() - start) * 1000,
        )

    # 阶段 2b：权限拦截（DELETE/SYSTEM 或自主模式写调用）
    if auth.action == AuthAction.DENY:
        is_autonomous = getattr(ctx, "allowed_tools", None) is not None
        logger.warning(
            f"[AgentLoop] 权限拦截: {tool_name} level={auth.permission_level} "
            f"autonomous={is_autonomous}"
        )
        if auth.error:
            # 档位门禁（T-013b）：结构化 tier_denied 原样上抛，执行从未发生
            return ToolCallResult(
                tool_name=tool_name,
                arguments=arguments,
                result=auth.error,
                error=str(auth.error.get("message", "")),
                success=False,
                duration_ms=(time.time() - start) * 1000,
            )
        return ToolCallResult(
            tool_name=tool_name,
            arguments=arguments,
            error=(
                f"[权限拦截] 工具 '{tool_name}' 权限等级为 {auth.permission_level}，"
                f"{'自主模式' if is_autonomous else '当前模式'}下需要用户确认"
            ),
            success=False,
            duration_ms=(time.time() - start) * 1000,
        )

    # 阶段 2c：STREAM 写确认防御分支（正常由通道在 emit 后自行处理，不会走到这）
    if auth.action == AuthAction.CONFIRM_SSE:
        return ToolCallResult(
            tool_name=tool_name,
            arguments=arguments,
            error="[确认门] 写调用已转交前端确认，流内不执行",
            success=False,
            duration_ms=(time.time() - start) * 1000,
        )

    # 阶段 3：TrustDialog 审批（仅 BLOCKING + WRITE + 交互模式）
    if auth.action == AuthAction.CONFIRM_TRUST_DIALOG:
        try:
            approved, deny_reason = await run_trust_dialog(
                tool_name, arguments, registry, broadcast_fn=broadcast_fn,
            )
        except Exception as e:
            # 审批模块不可用或运行异常 → 严格实施 Fail-Closed 阻断，严禁隐式放行写操作
            logger.error(f"[AgentRuntime] 审批服务异常或不可用，严格失败关闭: {e}")
            approved = False
            deny_reason = f"[安全门禁] 审批服务不可用或异常 ({type(e).__name__}: {e})，写操作已拒绝执行"
        if not approved:
            return ToolCallResult(
                tool_name=tool_name,
                arguments=arguments,
                error=deny_reason,
                success=False,
                duration_ms=(time.time() - start) * 1000,
            )

    # 阶段 4：执行 + 审计
    return await execute_and_audit(
        tool_call, ctx,
        registry=registry,
        permission_level=auth.permission_level,
        started_at=start,
        correlation_id=getattr(ctx, "session_id", ""),
        task_id=tool_call.get("task_id", ""),
    )

# ============================================================
# 20. T-142 写面确认通道（甲：门禁挂起等人工确认）
# ------------------------------------------------------------
# 病：tool-face.json 的 write_tools 一直是空集，因为"内核/插件侧无法弹确认框"。
# 于是 AI 只能读不能改 —— 这是本软件最核心的价值，却一直关着。
#
# 选甲（挂起等确认）而不是乙（needs_approval + 一次性 token 两轮）：
#   · 模型一轮拿到真结果。乙要让模型在下一轮**记住并带回**一个 token ——
#     模型漏带是常态，用户看到的就是"说好了要改，结果没改"，比不做更糟；
#   · 挂起等的是 asyncio.Future（事件循环），不占线程池：没有 to_thread、没有轮询；
#   · 确认与那一次调用是同一条链路（无 token 可被第三方复放到"另一次"调用上）。
# 甲的两个硬条件都落实了：**超时有上限**（默认 60s，LZH_APPROVAL_TIMEOUT_S 可调，
# 测试设 1s）且**超时/拒绝 = 拒绝**（fail-closed，handler 零调用）。
#
# 四条硬规则在这里的落点：
#   ① 默认拒绝：只有 decide(approve) 才会产出 token；没有监听界面 ⇒ 连等都不等，
#      立刻按"需要确认"拒绝（不做 60s 空转）。
#   ② 看得见才批：describe_write_action() 产出中文动作 + 具体目标 + 参数摘要
#      （哪一章、改成什么标题、正文多少字），确认框只显示它，禁止"AI 想执行一个操作"。
#   ③ 零副作用：拒绝/超时只改状态与审计，**从不**调用领域 handler（调用点在
#      /api/agent/write-tools/{tool}，没有 token 就进不去）。
#   ④ 留痕：confirms / denies / timeouts / discards 全部经 audit_tool_call 落库，
#      chain_id 串起「超时 → 重试 → 确认/丢弃」的同一条改动。
#
# 超时之后（用户追问的缺口）：不静默丢、不自动重弹。记录落库（status=timeout），
# 界面能回看；点「重试」重新走一次确认、发**新** token（旧 token 已在决定时作废；
# 重试还会换参数指纹，旧 token 即使被截获也对不上新请求）；点「丢弃」= 作废。
#
# 撤回（用户追问的缺口）：执行前存 pre-image（正文/标题/大纲字段的真实旧值），
# 执行后存 after。撤回 = 走同一条链路（门禁 + 写围栏 + 审计），保留最近
# WRITE_APPROVAL_KEEP_RECENT 次；目标已被改过 ⇒ 冲突，必须二次确认才覆盖。
# ============================================================

WRITE_APPROVAL_TIMEOUT_ENV = "LZH_APPROVAL_TIMEOUT_S"
WRITE_APPROVAL_DEFAULT_TIMEOUT_S = 60.0
WRITE_APPROVAL_MAX_PENDING = 64
# 可撤回的最近次数（界面上列出来的就是这 N 条；超出即明确说"已超出可撤回范围"）
WRITE_APPROVAL_KEEP_RECENT = 5

# 写工具的中文说法：确认框里**禁止**只出现英文工具名或"AI 想执行一个操作"。
WRITE_TOOL_LABELS: Dict[str, str] = {
    "save_chapter_content": "修改章节正文",
    "outline.update": "修改大纲条目",
    "character.update": "修改人物设定",
}


def write_approval_timeout_s() -> float:
    """确认窗口（秒）。非法/非正数一律回落到默认值 —— 不允许靠环境变量关掉超时。"""
    import os as _os

    raw = str(_os.environ.get(WRITE_APPROVAL_TIMEOUT_ENV) or "").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return WRITE_APPROVAL_DEFAULT_TIMEOUT_S
    return value if value > 0 else WRITE_APPROVAL_DEFAULT_TIMEOUT_S


class WriteApprovalStatus(str, Enum):
    """待确认记录的五个状态（界面文案一一对应，见 WRITE_APPROVAL_STATUS_TEXT）。"""
    PENDING = "pending"        # 待确认：界面上正弹着确认框 / 等用户点
    CONFIRMED = "confirmed"    # 已确认：真执行了（或正在执行）
    DENIED = "denied"          # 已拒绝：用户点了拒绝
    TIMEOUT = "timeout"        # 已超时：没人点，默认拒绝
    DISCARDED = "discarded"    # 已丢弃：用户明确作废，不再提示


# 状态 → 界面上那句话（中性人话；内部状态码不进界面，T-180）
WRITE_APPROVAL_STATUS_TEXT: Dict[str, str] = {
    "pending": "等你在界面上确认",
    "confirmed": "已确认并执行",
    "denied": "你拒绝了，没有执行",
    "timeout": "因为没确认，没有执行",
    "discarded": "已丢弃，不会再提示",
}


# 状态 → 审计里那句结论（与界面文案分开：界面说的是"你现在看到什么"，
# 审计要的是"事后能分辨是哪一种结局"。确认/拒绝/超时三条必须一眼可分，
# 否则事后复核只知道"有人点过什么"却分不清"到底执行没执行"）
WRITE_APPROVAL_AUDIT_TEXT: Dict[str, str] = {
    "pending": "等你在界面上确认",
    "confirmed": "已确认并执行",
    "denied": "已拒绝",
    "timeout": "确认超时",
    "discarded": "已丢弃",
}


def _safe_int(value: Any) -> int:
    """审计/目录字段要 int 的时候用：非法值一律 0（不抛，也不猜）。"""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def write_approval_fingerprint(arguments: Any) -> str:
    """参数指纹：键排序 + 紧凑分隔符的 SHA-256（与确认框里看到的那份逐位对应）。"""
    import hashlib

    payload = arguments if isinstance(arguments, dict) else {}
    try:
        normalized = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
        )
    except (TypeError, ValueError):
        normalized = repr(payload)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass
class WriteApproval:
    """一条待确认的写操作（内存视图；同一份内容落 agent_write_approval 表）。"""
    approval_id: str
    tool_name: str
    arguments: Dict[str, Any]
    args_fingerprint: str
    summary: Dict[str, Any]
    tier: str = ""
    profile: str = ""
    session_id: str = ""
    novel_id: str = ""
    scope_novel_id: str = ""
    chain_id: str = ""
    attempt: int = 1
    status: str = WriteApprovalStatus.PENDING.value
    token: str = ""
    token_used: bool = False
    created_at: float = 0.0
    expires_at: float = 0.0
    decided_at: float = 0.0
    result: Optional[Dict[str, Any]] = None
    error: str = ""

    @property
    def action_label(self) -> str:
        return str(self.summary.get("tool_label") or WRITE_TOOL_LABELS.get(self.tool_name, "修改内容"))

    @property
    def digest(self) -> str:
        return str(self.summary.get("digest") or self.action_label)

    def to_public(self) -> Dict[str, Any]:
        """给界面/模型的公开视图：**不含 token**（token 只在确认后被门禁返回一次）。"""
        return {
            "approval_id": self.approval_id,
            "chain_id": self.chain_id,
            "attempt": self.attempt,
            "tool": self.tool_name,
            "tool_label": self.action_label,
            "summary": self.summary,
            "digest": self.digest,
            "status": self.status,
            "status_text": WRITE_APPROVAL_STATUS_TEXT.get(self.status, "状态未知"),
            "novel_id": self.novel_id,
            "session_id": self.session_id,
            "tier": self.tier,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "decided_at": self.decided_at,
            "error": self.error,
            "result": self.result,
        }


def _now_iso(ts: float = 0.0) -> str:
    from datetime import datetime as _dt

    return _dt.fromtimestamp(ts or time.time()).isoformat(timespec="seconds")


# ------------------------------------------------------------
# 20.1 「看得见才批」：中文动作 + 具体目标 + 参数摘要
# ------------------------------------------------------------

async def _fetch_row(table: str, key: str) -> Optional[Dict[str, Any]]:
    """按主键读一行（只读；表名由本模块常量给定，绝不来自请求）。"""
    from app.core.database import get_standalone_db

    allowed = {
        "chapters": ("id", "novel_id", "chapter_number", "title", "content"),
        "outlines": ("id", "novel_id", "title", "content", "chapter_range", "sort_order"),
    }
    cols = allowed.get(table)
    if not cols or not key:
        return None
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT %s FROM %s WHERE id = ?" % (", ".join(cols), table), (key,)
        )
        row = await cursor.fetchone()
        if not row:
            return None
        return {name: row[idx] for idx, name in enumerate(cols)}
    finally:
        await db.close()


async def _resolve_chapter_id(arguments: Dict[str, Any]) -> str:
    """把 chapter_id / (novel_id + chapter_number) 统一成章节主键；解析不到返回空串。"""
    chapter_id = str(arguments.get("chapter_id") or "").strip()
    if chapter_id:
        return chapter_id
    novel_id = str(arguments.get("novel_id") or "").strip()
    number = arguments.get("chapter_number")
    if not novel_id or number is None:
        return ""
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT id FROM chapters WHERE novel_id = ? AND chapter_number = ?",
            (novel_id, int(number)),
        )
        row = await cursor.fetchone()
        return str(row[0]) if row else ""
    finally:
        await db.close()


async def describe_write_action(tool_name: str, arguments: Any) -> Dict[str, Any]:
    """写操作的**人话摘要**：拿给确认框显示（哪一章 / 工具名中文 / 参数摘要）。

    返回 {tool_label, target, details[], digest, novel_id, chapter_id/outline_id}。
    digest 是一句话，确认框的标题行就是它 —— 不允许退化成"AI 想执行一个操作"。
    """
    args = arguments if isinstance(arguments, dict) else {}
    tool = str(tool_name or "").strip()
    label = WRITE_TOOL_LABELS.get(tool, "修改内容")
    novel_id = str(args.get("novel_id") or "").strip()
    details: List[str] = []
    target = ""
    target_id = ""

    if tool == "save_chapter_content":
        chapter_id = await _resolve_chapter_id(args)
        row = await _fetch_row("chapters", chapter_id) if chapter_id else None
        title_new = args.get("title")
        title_now = str((row or {}).get("title") or "")
        number = (row or {}).get("chapter_number", args.get("chapter_number"))
        if row:
            target = "第%s章《%s》" % (number if number is not None else "?", title_now or "无标题")
            target_id = str(row.get("id"))
            if novel_id == 0:
                novel_id = str(row.get("novel_id") or "")
        else:
            target = "第%s章（新建）" % (number if number is not None else "?")
            target_id = chapter_id
        content = args.get("content")
        if isinstance(content, str):
            extra = ""
            current = str((row or {}).get("content") or "")
            if current:
                extra = "（现有 %d 字）" % len(current)
            details.append("正文约 %d 字%s" % (len(content), extra))
        if isinstance(title_new, str) and title_new.strip():
            details.append("标题改为「%s」" % title_new.strip())
        elif title_now:
            details.append("标题保持「%s」" % title_now)
    elif tool == "outline.update":
        outline_id = str(args.get("outline_id") or "").strip()
        row = await _fetch_row("outlines", outline_id) if outline_id else None
        if row:
            target_id = str(row.get("id"))
            if novel_id == 0:
                novel_id = str(row.get("novel_id") or "")
            target = "大纲条目《%s》" % (row.get("title") or ("#" + target_id))
        else:
            target_id = outline_id
            target = "大纲条目 #%s" % (outline_id or "?")
        if isinstance(args.get("title"), str) and args["title"].strip():
            details.append("标题改为「%s」" % args["title"].strip())
        if isinstance(args.get("content"), str):
            details.append("大纲正文约 %d 字" % len(args["content"]))
        if args.get("chapter_range"):
            details.append("覆盖章节改为「%s」" % str(args.get("chapter_range")))
    elif tool == "character.update":
        character_id = str(args.get("character_id") or "").strip()
        target = "人物 #%s" % (character_id or "?")
        target_id = character_id
        names = [k for k in ("name", "alias", "description", "personality", "background")
                 if isinstance(args.get(k), str) and args[k].strip()]
        if names:
            details.append("修改字段：%s" % "、".join(names))
    else:
        target = "目标未识别"
        details.append("参数摘要：%s" % str(args)[:120])

    if not details:
        details.append("参数摘要：%s" % str(args)[:120])
    digest = "%s：%s（%s）" % (label, target, "、".join(details))
    return {
        "tool_label": label,
        "target": target,
        "target_id": target_id,
        "details": details,
        "digest": digest,
        "novel_id": novel_id,
    }


# ------------------------------------------------------------
# 20.2 待确认记录的持久化（超时/重启之后还看得见，且能重试）
# ------------------------------------------------------------

_APPROVAL_TABLES_READY = False


async def ensure_write_approval_tables() -> None:
    """幂等建表：待确认记录 + 写前快照（都没有就直接跑，不依赖启动顺序）。"""
    global _APPROVAL_TABLES_READY
    if _APPROVAL_TABLES_READY:
        return
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS agent_write_approval (
                approval_id TEXT PRIMARY KEY,
                chain_id TEXT,
                attempt INTEGER DEFAULT 1,
                tool_name TEXT NOT NULL,
                arguments TEXT,
                args_fingerprint TEXT,
                summary TEXT,
                tier TEXT,
                profile TEXT,
                session_id TEXT,
                novel_id INTEGER DEFAULT 0,
                scope_novel_id TEXT,
                status TEXT NOT NULL,
                token TEXT,
                token_used INTEGER DEFAULT 0,
                created_at TEXT,
                expires_at TEXT,
                decided_at TEXT,
                result TEXT,
                error TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS agent_write_snapshot (
                snapshot_id TEXT PRIMARY KEY,
                approval_id TEXT,
                chain_id TEXT,
                tool_name TEXT,
                table_name TEXT,
                row_id TEXT,
                target TEXT,
                digest TEXT,
                before_json TEXT,
                after_json TEXT,
                novel_id INTEGER DEFAULT 0,
                status TEXT DEFAULT 'open',
                created_at TEXT,
                undone_at TEXT
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_write_approval_status "
            "ON agent_write_approval(status)"
        )
        await db.commit()
        _APPROVAL_TABLES_READY = True
    finally:
        await db.close()


async def _persist_approval(record: WriteApproval) -> None:
    from app.core.database import get_standalone_db

    await ensure_write_approval_tables()
    db = await get_standalone_db()
    try:
        await db.execute(
            "INSERT OR REPLACE INTO agent_write_approval ("
            "approval_id, chain_id, attempt, tool_name, arguments, args_fingerprint, summary,"
            " tier, profile, session_id, novel_id, scope_novel_id, status, token, token_used,"
            " created_at, expires_at, decided_at, result, error) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record.approval_id, record.chain_id, record.attempt, record.tool_name,
                json.dumps(record.arguments, ensure_ascii=False, sort_keys=True, default=str),
                record.args_fingerprint,
                json.dumps(record.summary, ensure_ascii=False, sort_keys=True, default=str),
                record.tier, record.profile, record.session_id, str(record.novel_id or ""),
                record.scope_novel_id, record.status, record.token, 1 if record.token_used else 0,
                _now_iso(record.created_at), _now_iso(record.expires_at),
                _now_iso(record.decided_at) if record.decided_at else "",
                json.dumps(record.result, ensure_ascii=False, default=str) if record.result else "",
                record.error,
            ),
        )
        await db.commit()
    finally:
        await db.close()


async def _load_approval(approval_id: str) -> Optional[WriteApproval]:
    from app.core.database import get_standalone_db

    await ensure_write_approval_tables()
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT approval_id, chain_id, attempt, tool_name, arguments, args_fingerprint,"
            " summary, tier, profile, session_id, novel_id, scope_novel_id, status, token,"
            " token_used, created_at, expires_at, decided_at, result, error"
            " FROM agent_write_approval WHERE approval_id = ?",
            (approval_id,),
        )
        row = await cursor.fetchone()
    finally:
        await db.close()
    if not row:
        return None

    def _ts(value) -> float:
        try:
            from datetime import datetime as _dt

            return _dt.fromisoformat(str(value)).timestamp() if value else 0.0
        except (TypeError, ValueError):
            return 0.0

    def _json(value, default):
        try:
            return json.loads(value) if value else default
        except (TypeError, ValueError):
            return default

    return WriteApproval(
        approval_id=row[0], chain_id=row[1] or "", attempt=int(row[2] or 1),
        tool_name=row[3], arguments=_json(row[4], {}), args_fingerprint=row[5] or "",
        summary=_json(row[6], {}), tier=row[7] or "", profile=row[8] or "",
        session_id=row[9] or "", novel_id=str(row[10] or ""), scope_novel_id=row[11] or "",
        status=row[12], token=row[13] or "", token_used=bool(row[14]),
        created_at=_ts(row[15]), expires_at=_ts(row[16]), decided_at=_ts(row[17]),
        result=_json(row[18], None) or None, error=row[19] or "",
    )


# ------------------------------------------------------------
# 20.3 注册表：挂起 / 决定 / 重试 / 丢弃 / 一次性 token
# ------------------------------------------------------------

class WriteApprovalRegistry:
    """待确认写操作的中枢。

    并发模型：一个 approval 一个 asyncio.Future；确认/拒绝/超时**只有**一个地方
    能 set_result（_finish），重复 set 会被状态机挡住 —— 双击确认不会执行两次。
    """

    def __init__(self) -> None:
        self._pending: Dict[str, WriteApproval] = {}
        self._waiters: Dict[str, asyncio.Future] = {}
        self._listeners: List[asyncio.Queue] = []
        self._counter = 0

    # ---- 事件广播（前端 SSE） ----
    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._listeners.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        try:
            self._listeners.remove(queue)
        except ValueError:
            return

    def listener_count(self) -> int:
        return len(self._listeners)

    def _publish(self, event: Dict[str, Any]) -> None:
        for queue in list(self._listeners):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:  # 界面卡住不该反噬门禁
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    logger.debug("[WriteApproval] 事件队列已满，丢弃一条")
            except Exception as exc:  # noqa: BLE001 - 广播失败只告警
                logger.debug("[WriteApproval] 广播失败: %s", exc)

    # ---- 生命周期 ----
    def _new_id(self, prefix: str) -> str:
        import secrets as _secrets

        self._counter += 1
        return "%s-%d-%s" % (prefix, self._counter, _secrets.token_hex(6))

    async def open(
        self, *, tool_name: str, arguments: Any, summary: Dict[str, Any],
        tier: str = "", profile: str = "", session_id: str = "", novel_id: int = 0,
        scope_novel_id: str = "", chain_id: str = "", attempt: int = 1,
    ) -> WriteApproval:
        """登记一条待确认写操作（不等待）：广播给界面，并落库。"""
        now = time.time()
        record = WriteApproval(
            approval_id=self._new_id("apv"),
            tool_name=str(tool_name or ""),
            arguments=arguments if isinstance(arguments, dict) else {},
            args_fingerprint=write_approval_fingerprint(arguments),
            summary=summary or {},
            tier=tier, profile=profile, session_id=session_id,
            novel_id=str(novel_id or ""), scope_novel_id=str(scope_novel_id or ""),
            chain_id=chain_id or self._new_id("chain"),
            attempt=int(attempt or 1),
            created_at=now, expires_at=now + write_approval_timeout_s(),
        )
        self._pending[record.approval_id] = record
        # 只留最近 WRITE_APPROVAL_MAX_PENDING 条在内存（库里仍可回看）
        if len(self._pending) > WRITE_APPROVAL_MAX_PENDING:
            for stale in sorted(self._pending.values(), key=lambda r: r.created_at)[:8]:
                if stale.status != WriteApprovalStatus.PENDING.value:
                    self._pending.pop(stale.approval_id, None)
        await _persist_approval(record)
        self._publish({"type": "approval_request", "approval": record.to_public()})
        return record

    def has_waiter(self, approval_id: str) -> bool:
        """有没有人正挂起等这条记录（甲：门禁在等；重试路径则没有）。"""
        return approval_id in self._waiters

    def _waiter(self, approval_id: str) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        fut = self._waiters.get(approval_id)
        if fut is None:
            fut = loop.create_future()
            self._waiters[approval_id] = fut
        return fut

    async def _finish(self, approval_id: str, status: str, *, error: str = "",
                      result: Optional[Dict[str, Any]] = None) -> Optional[WriteApproval]:
        """唯一的终态入口：状态机只允许从 pending 出发，重复决定直接返回当前状态。"""
        record = self._pending.get(approval_id)
        if record is None:
            record = await _load_approval(approval_id)
        if record is None:
            return None
        if record.status != WriteApprovalStatus.PENDING.value:
            return record
        record.status = status
        record.decided_at = time.time()
        if error:
            record.error = error
        if result is not None:
            record.result = result
        self._pending[approval_id] = record
        await _persist_approval(record)
        fut = self._waiters.get(approval_id)
        if fut is not None and not fut.done():
            fut.set_result(record)
        self._publish({"type": "approval_update", "approval": record.to_public()})
        return record

    async def wait(self, record: WriteApproval, timeout_s: Optional[float] = None) -> WriteApproval:
        """挂起等待人工决定；超时 = 拒绝（fail-closed），并在库里留下 timeout。"""
        budget = write_approval_timeout_s() if timeout_s is None else float(timeout_s)
        fut = self._waiter(record.approval_id)
        try:
            await asyncio.wait_for(fut, timeout=budget)
        except asyncio.TimeoutError:
            return await self._finish(
                record.approval_id, WriteApprovalStatus.TIMEOUT.value,
                error="确认超时，没有执行",
            ) or record
        except asyncio.CancelledError:
            await self._finish(
                record.approval_id, WriteApprovalStatus.TIMEOUT.value,
                error="确认被中断，没有执行",
            )
            raise
        finally:
            self._waiters.pop(record.approval_id, None)
        return await self.get(record.approval_id) or record

    async def decide(self, approval_id: str, approve: bool) -> Optional[WriteApproval]:
        """界面上的「确认」/「拒绝」。确认即签发一次性 token（只有这一条记录能用）。"""
        import secrets as _secrets

        record = self._pending.get(approval_id)
        if record is None:
            record = await _load_approval(approval_id)
        if record is None:
            return None
        if record.status != WriteApprovalStatus.PENDING.value:
            return record  # 幂等：第二次点击不改变结论，也不会签发第二个 token
        if approve:
            record.token = _secrets.token_urlsafe(24)
            record.token_used = False
            return await self._finish(
                approval_id, WriteApprovalStatus.CONFIRMED.value,
                result={"decision": "已确认"},
            )
        return await self._finish(
            approval_id, WriteApprovalStatus.DENIED.value, error="已拒绝，没有执行",
        )

    async def discard(self, approval_id: str) -> Optional[WriteApproval]:
        """用户明确作废这条待确认记录：之后不再提示、token 作废。"""
        record = self._pending.get(approval_id)
        if record is None:
            record = await _load_approval(approval_id)
        if record is None:
            return None
        if record.status in (WriteApprovalStatus.CONFIRMED.value,):
            return record  # 已执行的不能"丢弃"（要么撤回，要么什么都不做）
        record.token = ""
        record.token_used = True
        return await self._finish(
            approval_id, WriteApprovalStatus.DISCARDED.value, error="已丢弃，不会再提示",
        )

    async def retry(self, approval_id: str, *, arguments: Any = None) -> Optional[WriteApproval]:
        """重新提起：**新记录 + 新 token + 新指纹**，旧记录与旧 token 一并作废。"""
        old = self._pending.get(approval_id) or await _load_approval(approval_id)
        if old is None:
            return None
        if old.status == WriteApprovalStatus.CONFIRMED.value and old.token_used:
            return old  # 已执行过的改动不重试（要改回来用撤回）
        old.token = ""
        old.token_used = True
        if old.status == WriteApprovalStatus.PENDING.value:
            await self._finish(
                approval_id, WriteApprovalStatus.DISCARDED.value, error="已重新提起，本条作废",
            )
        args = arguments if isinstance(arguments, dict) else old.arguments
        summary = await describe_write_action(old.tool_name, args)
        return await self.open(
            tool_name=old.tool_name, arguments=args, summary=summary,
            tier=old.tier, profile=old.profile, session_id=old.session_id,
            novel_id=old.novel_id, scope_novel_id=old.scope_novel_id,
            chain_id=old.chain_id, attempt=old.attempt + 1,
        )

    async def get(self, approval_id: str) -> Optional[WriteApproval]:
        record = self._pending.get(approval_id)
        return record if record is not None else await _load_approval(approval_id)

    async def list(self, *, status: Optional[str] = None, limit: int = 20) -> List[WriteApproval]:
        """最近 N 条记录（含已超时/已丢弃的）——界面回看与重试都读它。"""
        from app.core.database import get_standalone_db

        await ensure_write_approval_tables()
        db = await get_standalone_db()
        try:
            sql = ("SELECT approval_id FROM agent_write_approval %s"
                   " ORDER BY created_at DESC LIMIT ?")
            if status:
                cursor = await db.execute(sql % "WHERE status = ?", (status, int(limit)))
            else:
                cursor = await db.execute(sql % "", (int(limit),))
            ids = [str(row[0]) for row in (await cursor.fetchall() or [])]
        finally:
            await db.close()
        records: List[WriteApproval] = []
        for approval_id in ids:
            record = self._pending.get(approval_id) or await _load_approval(approval_id)
            if record is not None:
                records.append(record)
        return records

    def consume_token(self, token: str, *, tool_name: str,
                      arguments: Any) -> Tuple[Optional[WriteApproval], str]:
        """核销一次性 token：存在 / 未用过 / 工具名一致 / 参数指纹一致。**先在锁外做同步判定**。

        判定与置 used 之间没有 await —— 事件循环里不会有第二个协程插进来，
        因此"同一 token 两次请求"里只有一次能拿到 record（重放必失败）。
        """
        token = str(token or "").strip()
        if not token:
            return None, "缺少确认凭据：只有你刚刚确认过的那一次改动才会执行，请重新确认"
        record = None
        for item in self._pending.values():
            if item.token and item.token == token:
                record = item
                break
        if record is None:
            return None, "确认凭据已失效，请重新确认"
        if record.token_used:
            return None, "这次确认已经用过了，请重新确认"
        if record.status != WriteApprovalStatus.CONFIRMED.value:
            return None, "这次改动还没有得到确认，未执行"
        if record.tool_name != str(tool_name or ""):
            return None, "确认凭据与本次操作不一致，请重新确认"
        if record.args_fingerprint != write_approval_fingerprint(arguments):
            return None, "要改的内容在确认之后发生了变化，请重新确认"
        record.token_used = True
        return record, ""


write_approvals = WriteApprovalRegistry()


# ------------------------------------------------------------
# 20.4 写前快照 + 撤回（确认错了能反悔）
# ------------------------------------------------------------

# 只有"改"类工具能撤回（把旧值写回去）。新建类没有 pre-image，明确不可撤回。
UNDOABLE_WRITE_TOOLS = frozenset({"save_chapter_content", "outline.update"})

_UNDO_TABLE_BY_TOOL: Dict[str, str] = {
    "save_chapter_content": "chapters",
    "outline.update": "outlines",
}


async def _undo_target_id(tool_name: str, arguments: Dict[str, Any]) -> str:
    if tool_name == "save_chapter_content":
        return await _resolve_chapter_id(arguments)
    if tool_name == "outline.update":
        return str(arguments.get("outline_id") or "").strip()
    return ""


async def capture_pre_image(tool_name: str, arguments: Any) -> Optional[Dict[str, Any]]:
    """执行**之前**把将被改动的真实旧值存下来（撤回的唯一依据）。"""
    args = arguments if isinstance(arguments, dict) else {}
    table = _UNDO_TABLE_BY_TOOL.get(str(tool_name or ""))
    if not table:
        return None
    row_id = await _undo_target_id(str(tool_name), args)
    if not row_id:
        return None
    row = await _fetch_row(table, row_id)
    if not row:
        return None
    return {"table": table, "row_id": row_id, "before": row}


async def create_write_snapshot(
    *, approval: WriteApproval, pre_image: Optional[Dict[str, Any]],
    target: str, digest: str,
) -> Optional[Dict[str, Any]]:
    """执行**之后**补上 after 指纹并落库；返回给界面的撤回句柄（不可撤回时返回 None）。"""
    from app.core.database import get_standalone_db

    if not pre_image:
        return None
    await ensure_write_approval_tables()
    after = await _fetch_row(pre_image["table"], pre_image["row_id"])
    snapshot_id = write_approvals._new_id("snap")
    db = await get_standalone_db()
    try:
        await db.execute(
            "INSERT OR REPLACE INTO agent_write_snapshot ("
            "snapshot_id, approval_id, chain_id, tool_name, table_name, row_id, target, digest,"
            " before_json, after_json, novel_id, status, created_at, undone_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                snapshot_id, approval.approval_id, approval.chain_id, approval.tool_name,
                pre_image["table"], str(pre_image["row_id"]), target, digest,
                json.dumps(pre_image["before"], ensure_ascii=False, default=str),
                json.dumps(after or {}, ensure_ascii=False, default=str),
                str(approval.novel_id or ""), "open", _now_iso(), "",
            ),
        )
        await db.commit()
    finally:
        await db.close()
    return {
        "snapshot_id": snapshot_id,
        "tool": approval.tool_name,
        "target": target,
        "restore_summary": "恢复成：" + _restore_summary(pre_image["before"]),
    }


def _restore_summary(before: Dict[str, Any]) -> str:
    parts = []
    if before.get("title") is not None:
        parts.append("标题「%s」" % (before.get("title") or "无标题"))
    if isinstance(before.get("content"), str):
        parts.append("正文 %d 字" % len(before["content"]))
    return "、".join(parts) or "原内容"


async def list_write_snapshots(*, novel_id: Optional[int] = None,
                               limit: int = WRITE_APPROVAL_KEEP_RECENT) -> List[Dict[str, Any]]:
    """最近 N 条可撤回记录（超出范围的由界面明确说明，不许假装能撤）。"""
    from app.core.database import get_standalone_db

    await ensure_write_approval_tables()
    db = await get_standalone_db()
    try:
        if novel_id:
            cursor = await db.execute(
                "SELECT snapshot_id, approval_id, chain_id, tool_name, row_id, target, digest,"
                " before_json, status, created_at FROM agent_write_snapshot"
                " WHERE novel_id = ? ORDER BY created_at DESC LIMIT ?",
                (str(novel_id), int(limit)),
            )
        else:
            cursor = await db.execute(
                "SELECT snapshot_id, approval_id, chain_id, tool_name, row_id, target, digest,"
                " before_json, status, created_at FROM agent_write_snapshot"
                " ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            )
        rows = await cursor.fetchall() or []
    finally:
        await db.close()
    items = []
    for row in rows:
        try:
            before = json.loads(row[7]) if row[7] else {}
        except (TypeError, ValueError):
            before = {}
        items.append({
            "snapshot_id": row[0], "approval_id": row[1], "chain_id": row[2],
            "tool": row[3], "row_id": row[4], "target": row[5], "digest": row[6],
            "status": row[8], "created_at": row[9],
            "restore_summary": "恢复成：" + _restore_summary(before),
            "undoable": str(row[8]) == "open",
        })
    return items


async def _load_snapshot(snapshot_id: str) -> Optional[Dict[str, Any]]:
    from app.core.database import get_standalone_db

    await ensure_write_approval_tables()
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT snapshot_id, approval_id, chain_id, tool_name, table_name, row_id, target,"
            " digest, before_json, after_json, novel_id, status FROM agent_write_snapshot"
            " WHERE snapshot_id = ?",
            (snapshot_id,),
        )
        row = await cursor.fetchone()
    finally:
        await db.close()
    if not row:
        return None
    def _json(value):
        try:
            return json.loads(value) if value else {}
        except (TypeError, ValueError):
            return {}
    return {
        "snapshot_id": row[0], "approval_id": row[1], "chain_id": row[2], "tool_name": row[3],
        "table": row[4], "row_id": str(row[5]), "target": row[6], "digest": row[7],
        "before": _json(row[8]), "after": _json(row[9]), "novel_id": str(row[10] or ""),
        "status": row[11],
    }


# 公开读口：撤回端点要先拿到"这次改动落在哪部作品"才能过 D-26 围栏
load_write_snapshot = _load_snapshot


async def undo_write_snapshot(snapshot_id: str, *, confirm_overwrite: bool = False) -> Dict[str, Any]:
    """把某次改动写回执行前的值（撤回）。

    返回 {"ok": bool, "code": str, "message": str, "data": {...}}：
      · 目标已被别人改过（当前 != after）⇒ 默认**一个字节都不改**，返回冲突并要二次确认；
      · 撤回本身写审计（记"撤回"），不是"修改"。
    """
    from app.core.database import get_standalone_db

    snapshot = await _load_snapshot(snapshot_id)
    if snapshot is None:
        return {"ok": False, "code": "unknown_snapshot",
                "message": "找不到这条改动记录，无法撤回", "data": {}}
    if snapshot["status"] == "undone":
        return {"ok": False, "code": "already_undone",
                "message": "这条改动已经撤回过了", "data": {}}
    current = await _fetch_row(snapshot["table"], snapshot["row_id"])
    if current is None:
        return {"ok": False, "code": "target_missing",
                "message": "要撤回的内容已经不在了（可能被删除），没有改动任何内容",
                "data": {"snapshot_id": snapshot_id}}
    conflict = current != snapshot["after"]
    if conflict and not confirm_overwrite:
        return {
            "ok": False, "code": "content_changed",
            "message": "这条内容在你之后又被改过，撤回会覆盖新内容，确认后再试一次",
            "data": {"snapshot_id": snapshot_id, "needs_confirm": True,
                     "restore_summary": "恢复成：" + _restore_summary(snapshot["before"])},
        }

    before = snapshot["before"]
    cols = [name for name in before if name != "id"]
    if not cols:
        return {"ok": False, "code": "empty_snapshot",
                "message": "这条改动没有可恢复的内容", "data": {}}
    db = await get_standalone_db()
    try:
        await db.execute(
            "UPDATE %s SET %s WHERE id = ?" % (
                snapshot["table"], ", ".join("%s = ?" % name for name in cols),
            ),
            tuple(before[name] for name in cols) + (snapshot["row_id"],),
        )
        await db.commit()
    finally:
        await db.close()

    restored = await _fetch_row(snapshot["table"], snapshot["row_id"])
    byte_identical = restored == before
    db = await get_standalone_db()
    try:
        await db.execute(
            "UPDATE agent_write_snapshot SET status = 'undone', undone_at = ? WHERE snapshot_id = ?",
            (_now_iso(), snapshot_id),
        )
        await db.commit()
    finally:
        await db.close()

    # 撤回留痕：与「修改」区分开（result.undo_of + action/outcome=撤回），同一 chain 可串
    await audit_tool_call(
        tool_name=snapshot["tool_name"],
        arguments={"snapshot_id": snapshot_id, "action": "撤回"},
        result={"action": "撤回", "outcome": "已撤回", "undo_of": snapshot_id,
                "target": snapshot["target"], "byte_identical": byte_identical},
        error=None, success=True, session_id="",
        novel_id=_safe_int(snapshot["novel_id"]), permission_level="WRITE",
        tool_call_id=snapshot["chain_id"] or "",
        trace_id=snapshot_id,
    )
    return {
        "ok": True, "code": "undone",
        "message": "已撤回这次改动",
        "data": {
            "snapshot_id": snapshot_id, "target": snapshot["target"],
            "byte_identical": byte_identical,
            "restore_summary": "恢复成：" + _restore_summary(before),
            "overwrote_newer_content": bool(conflict and confirm_overwrite),
        },
    }


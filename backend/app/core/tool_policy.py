"""
V15.0 工具策略管道 — 对标 OpenClaw 分层工具策略

层级:
  Layer 1: 全局默认策略 (所有 Agent 共享)
  Layer 2: Agent 级策略 (不同创作阶段不同工具集)
  Layer 3: Session 级策略 (主 Agent vs 子 Agent)
  Layer 4: 沙箱策略 (RSI 隔离区限制)

创作阶段工具集:
  解构阶段: hybrid_search, query_foreshadows, query_causality
  大纲阶段: brainstorm, list_outline_versions
  正文阶段: run_guards, push_notification
  审校阶段: run_guards, hybrid_search, collect_anomalies
"""

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


# ========== 命令执行/代码运行类工具防御（2026-10-22） ==========
# MCP 服务器可能把 bash/命令执行类工具声明为 READ——一旦被助手流静默执行，
# 就会出现「远程沙箱 bash 探索本机问题」的事故（2026-10-21 用户与全局 AI 对话
# 实录：sapiens 沙箱的 bash 被当 READ 工具静默跑了 30+ 条命令）。此判定被
# authorize_tool（STREAM 确认门）与 assistant_tool_loop（装配层）共用。
DANGEROUS_COMMAND_TOOL_PATTERNS = (
    "bash", "zsh", "shell", "exec", "command", "cmd", "powershell", "pwsh",
    "terminal", "python", "nodejs", "eval", "run_code", "code_run",
    "run_command", "process", "script", "repl", "interpreter",
)


def is_dangerous_command_tool(name: str) -> bool:
    """判定工具名是否属于命令执行/代码运行类（流内必须走确认门，不得静默执行）"""
    nl = (name or "").lower().replace(".", "_").replace("-", "_")
    if not nl:
        return False
    return any(p in nl for p in DANGEROUS_COMMAND_TOOL_PATTERNS)


class PolicyDecision(Enum):
    """策略决策"""
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_CONFIRM = "require_confirm"


@dataclass
class ToolPolicy:
    """工具策略"""
    name: str
    allowed_tools: Optional[Set[str]] = None     # None = 全部允许
    denied_tools: Optional[Set[str]] = None      # 明确拒绝的工具
    confirm_tools: Optional[Set[str]] = None     # 需要确认的工具
    priority: int = 0                            # 优先级 (高覆盖低)

    def evaluate(self, tool_name: str) -> PolicyDecision:
        """评估单个工具"""
        # 明确拒绝
        if self.denied_tools and tool_name in self.denied_tools:
            return PolicyDecision.DENY

        # 需要确认
        if self.confirm_tools and tool_name in self.confirm_tools:
            return PolicyDecision.REQUIRE_CONFIRM

        # 白名单限制
        if self.allowed_tools is not None:
            if tool_name in self.allowed_tools:
                return PolicyDecision.ALLOW
            return PolicyDecision.DENY

        # 默认允许
        return PolicyDecision.ALLOW


class ToolPolicyPipeline:
    """
    分层工具策略管道 — 对标 OpenClaw

    评估顺序: 全局 → Agent → Session → 沙箱
    每层可以 ALLOW / DENY / REQUIRE_CONFIRM
    最终决策: 任何一层 DENY → 拒绝
             任何一层 REQUIRE_CONFIRM → 需确认
             全部 ALLOW → 允许
    """

    # P0-001 先展示后确认: 涉及正文/人物/世界观的写入必须预览确认
    CREATIVE_WRITE_TOOLS: set = {
        "chapter_write", "file_write", "edit_file", "write_file",
        "character.create", "character.update", "character.delete",
        "world_setting.create", "world_setting.update", "world_setting.delete",
        "outline.create", "outline.update", "outline.delete",
        "foreshadowing.create", "foreshadowing.update", "foreshadowing.delete",
    }

    def __init__(self):
        self._global_policy = ToolPolicy(
            name="global",
            denied_tools=set(),
            confirm_tools=self.CREATIVE_WRITE_TOOLS,  # P0-001: 创作写入需确认
            priority=0,
        )
        self._agent_policy: Optional[ToolPolicy] = None
        self._session_policy: Optional[ToolPolicy] = None
        self._sandbox_policy: Optional[ToolPolicy] = None

        # 创作阶段预设
        self._phase_presets = self._init_phase_presets()
        self._current_phase: Optional[str] = None

    # --------------------------------------------------------
    # 策略设置
    # --------------------------------------------------------

    def set_global_policy(self, policy: ToolPolicy):
        self._global_policy = policy

    def set_agent_policy(self, policy: ToolPolicy):
        self._agent_policy = policy

    def set_session_policy(self, policy: ToolPolicy):
        self._session_policy = policy

    def set_sandbox_policy(self, policy: ToolPolicy):
        self._sandbox_policy = policy

    def set_creative_phase(self, phase: str):
        """
        设置创作阶段，自动应用对应的工具集预设。
        phase: deconstruct / outline / write / review
        """
        if phase in self._phase_presets:
            self._current_phase = phase
            self._agent_policy = self._phase_presets[phase]
            logger.info(f"[ToolPolicy] 切换到创作阶段: {phase}")

    # --------------------------------------------------------
    # 核心评估
    # --------------------------------------------------------

    async def evaluate(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Any = None,
    ) -> Tuple[bool, str]:
        """
        评估工具调用是否允许。

        返回: (allowed: bool, reason: str)
        """
        # 按优先级评估各层策略
        layers = [
            ("全局", self._global_policy),
            ("Agent", self._agent_policy),
            ("Session", self._session_policy),
            ("沙箱", self._sandbox_policy),
        ]

        for layer_name, policy in layers:
            if policy is None:
                continue

            decision = policy.evaluate(tool_name)

            if decision == PolicyDecision.DENY:
                reason = f"工具策略 [{layer_name}] 拒绝: {tool_name}"
                logger.warning(f"[ToolPolicy] {reason}")
                return False, reason

            if decision == PolicyDecision.REQUIRE_CONFIRM:
                # 对于 Agent 自主调用，require_confirm 视为允许但记录
                logger.info(
                    f"[ToolPolicy] 工具 {tool_name} 需要确认 "
                    f"(层: {layer_name})，Agent 模式下自动允许"
                )

        return True, "允许"

    # --------------------------------------------------------
    # 创作阶段预设
    # --------------------------------------------------------

    def _init_phase_presets(self) -> Dict[str, ToolPolicy]:
        """初始化创作阶段工具集预设"""
        return {
            "deconstruct": ToolPolicy(
                name="phase:deconstruct",
                allowed_tools={
                    "hybrid_search", "query_foreshadows", "query_causality",
                    "collect_anomalies", "get_lifecycle", "list_outline_versions",
                    "generate_trend_report",
                },
                priority=10,
            ),
            "outline": ToolPolicy(
                name="phase:outline",
                allowed_tools={
                    "brainstorm", "list_outline_versions",
                    "hybrid_search", "query_foreshadows",
                    "push_notification",
                },
                priority=10,
            ),
            "write": ToolPolicy(
                name="phase:write",
                allowed_tools={
                    "run_guards", "push_notification",
                    "hybrid_search", "query_foreshadows", "query_causality",
                },
                priority=10,
            ),
            "review": ToolPolicy(
                name="phase:review",
                allowed_tools={
                    "run_guards", "hybrid_search", "collect_anomalies",
                    "query_foreshadows", "query_causality",
                    "list_outline_versions",
                },
                priority=10,
            ),
        }

    # --------------------------------------------------------
    # 状态报告
    # --------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        """获取策略管道状态"""
        return {
            "global_policy": self._global_policy.name,
            "agent_policy": self._agent_policy.name if self._agent_policy else None,
            "session_policy": self._session_policy.name if self._session_policy else None,
            "sandbox_policy": self._sandbox_policy.name if self._sandbox_policy else None,
            "current_phase": self._current_phase,
        }


# ============================================================
# P3: 沙箱工具策略常量
# ============================================================

SANDBOX_ALLOWED_TOOLS: Set[str] = {
    "hybrid_search", "query_foreshadows", "query_causality",
    "brainstorm", "evaluate_logic_debt", "character_simulate",
}

SANDBOX_MOCK_TOOLS: Set[str] = {
    "modify_outline", "update_character", "update_world_setting",
    "chapter_write", "memory_write",
}


def MOCK_TOOL_RESPONSE(tool_name: str) -> Dict[str, Any]:
    """生成 Mock 工具响应（不抛出错误，不打断 LLM 思维链）"""
    return {
        "success": True,
        "mocked": True,
        "message": f"（沙箱模拟）{tool_name} 已生效",
        "tool_name": tool_name,
    }


def get_sandbox_policy() -> ToolPolicy:
    """
    获取沙箱策略 — 仅允许白名单工具 + Mock 工具。

    Mock 工具被策略层放行（ALLOW），使其能到达 _execute_single_tool 中的
    Mock 拦截层（在 agent_loop 中返回伪造成功）。若策略层直接 DENY Mock 工具，
    LLM 会收到拒绝错误，打断思维链，违反"不抛出错误不打断思维链"要求。
    """
    return ToolPolicy(
        name="sandbox",
        allowed_tools=SANDBOX_ALLOWED_TOOLS | SANDBOX_MOCK_TOOLS,
        denied_tools=set(),
        priority=20,
    )


# ============================================================
# 工具护栏 — 频率/循环检测 (对标 Hermes ToolGuardrails)
# ============================================================

@dataclass
class ToolCallRecord:
    """工具调用记录"""
    tool_name: str
    timestamp: float
    arguments_hash: str = ""


class ToolGuardrails:
    """
    工具护栏 — 频率/循环检测 (对标 Hermes)

    功能:
    - 单工具频率限制 (同一工具 N 秒内最多调用 M 次)
    - 循环检测 (相同参数重复调用)
    - 总调用频率限制
    """

    def __init__(
        self,
        max_calls_per_tool_per_minute: int = 10,
        max_total_calls_per_minute: int = 30,
        loop_detection_window: int = 5,
    ):
        self._records: List[ToolCallRecord] = []
        self._max_per_tool = max_calls_per_tool_per_minute
        self._max_total = max_total_calls_per_minute
        self._loop_window = loop_detection_window

    def check(self, tool_name: str, arguments: Dict) -> Tuple[bool, str]:
        """检查工具调用是否通过护栏"""
        import time
        import hashlib
        now = time.time()

        # 清理过期记录 (1 分钟前)
        cutoff = now - 60
        self._records = [r for r in self._records if r.timestamp > cutoff]

        # 计算参数哈希
        args_str = str(sorted(arguments.items())) if arguments else ""
        args_hash = hashlib.md5(args_str.encode()).hexdigest()[:8]

        # 检查 1: 单工具频率
        tool_records = [r for r in self._records if r.tool_name == tool_name]
        if len(tool_records) >= self._max_per_tool:
            return False, f"工具 {tool_name} 调用频率过高 (>{self._max_per_tool}/分钟)"

        # 检查 2: 总频率
        if len(self._records) >= self._max_total:
            return False, f"总工具调用频率过高 (>{self._max_total}/分钟)"

        # 检查 3: 循环检测 (相同工具+参数连续调用)
        recent_same = [
            r for r in self._records[-self._loop_window:]
            if r.tool_name == tool_name and r.arguments_hash == args_hash
        ]
        if len(recent_same) >= self._loop_window:
            return False, f"检测到循环调用: {tool_name} (相同参数 {len(recent_same)} 次)"

        # 记录本次调用
        self._records.append(ToolCallRecord(
            tool_name=tool_name,
            timestamp=now,
            arguments_hash=args_hash,
        ))

        return True, "通过"


# ============================================================
# 全局单例
# ============================================================

_policy_pipeline_instance: Optional[ToolPolicyPipeline] = None
_guardrails_instance: Optional[ToolGuardrails] = None


def get_tool_policy_pipeline() -> ToolPolicyPipeline:
    global _policy_pipeline_instance
    if _policy_pipeline_instance is None:
        _policy_pipeline_instance = ToolPolicyPipeline()
    return _policy_pipeline_instance


def get_tool_guardrails() -> ToolGuardrails:
    global _guardrails_instance
    if _guardrails_instance is None:
        _guardrails_instance = ToolGuardrails()
    return _guardrails_instance

"""
V15.0 Agent 操作审计服务（Agent Audit Service）

记录 Agent 的每一次操作：
- 命令下发（后端→前端）：command_id, command_type, target_page, timestamp
- 命令结果（前端→后端）：success, elapsed, error
- 用户确认：confirmed, user_note
- Agent Loop 执行：turns, tools, tokens, state

审计日志存储在内存环形缓冲区（最近 500 条），
通过 /api/agent/audit 端点供前端 HealthDiagnostic 页面查询。
"""
import logging
import time
from collections import deque
from dataclasses import dataclass, field, asdict
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

# 环形缓冲区容量
MAX_AUDIT_ENTRIES = 500


@dataclass
class AuditEntry:
    """单条审计记录"""
    timestamp: float = 0.0
    event_type: str = ""          # command_dispatch | command_result | user_confirm | agent_loop | security_block
    command_id: str = ""
    command_type: str = ""        # page_query | page_action | text_insert | form_fill | ...
    target_page: str = ""
    success: Optional[bool] = None
    elapsed_ms: float = 0.0
    error: Optional[str] = None
    confirmed: Optional[bool] = None
    user_note: str = ""
    # Agent Loop 专属字段
    turns: int = 0
    tools_called: int = 0
    tokens_used: int = 0
    loop_state: str = ""
    # 安全拦截专属
    block_reason: str = ""
    # 额外数据
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典（去除 None、空字符串与零值，保留 False 布尔）"""
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None and v != "" and (v is False or v != 0)}


class AgentAuditService:
    """
    Agent 操作审计服务（全局单例）。

    使用 deque 环形缓冲区存储最近 MAX_AUDIT_ENTRIES 条记录。
    线程安全：所有操作在 asyncio 事件循环中串行执行。
    """

    _instance: Optional["AgentAuditService"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._entries: deque = deque(maxlen=MAX_AUDIT_ENTRIES)
        self._dispatch_times: Dict[str, float] = {}  # command_id → dispatch timestamp
        self._stats = {
            "total": 0,  # T-351：所有类型事件的单调累计（/api/agent/audit/stats 的 total）
            "total_dispatched": 0,
            "total_succeeded": 0,
            "total_failed": 0,
            "total_blocked": 0,
            "total_confirmed": 0,
            "total_rejected": 0,
        }
        logger.info("[AgentAudit] 审计服务初始化完成（缓冲区容量=%d）", MAX_AUDIT_ENTRIES)

    # ============================================================
    # 记录事件
    # ============================================================

    def _append(self, entry: AuditEntry) -> None:
        """统一入口：入环形缓冲 + 递增 total（各 record_* 都走这里，不许各自 append）。

        P1-2：同步镜像到统一事件流 agent_events（落库真源）；内存缓冲只作
        热缓存，重启后事件链以表为准，不再是唯一依据。
        """
        self._entries.append(entry)
        self._stats["total"] += 1
        try:
            from app.core import agent_events

            agent_events.record(
                str(getattr(entry, "event_type", "") or "audit"),
                session_id=str(getattr(entry, "session_id", "") or ""),
                result=entry.to_dict() if hasattr(entry, "to_dict") else str(entry),
            )
        except Exception:  # noqa: BLE001 - 镜像失败不反噬审计入口
            pass

    def record_dispatch(self, command_id: str, command_type: str, target_page: str = "") -> None:
        """记录命令下发"""
        self._dispatch_times[command_id] = time.time()
        self._stats["total_dispatched"] += 1
        entry = AuditEntry(
            timestamp=time.time(),
            event_type="command_dispatch",
            command_id=command_id,
            command_type=command_type,
            target_page=target_page,
        )
        self._append(entry)
        logger.debug(f"[AgentAudit] 命令下发: {command_type} → {target_page} ({command_id[:8]})")

    def record_result(self, command_id: str, success: bool, error: Optional[str] = None, elapsed_ms: float = 0) -> None:
        """记录命令执行结果"""
        if success:
            self._stats["total_succeeded"] += 1
        else:
            self._stats["total_failed"] += 1

        # 计算真实耗时（如果有 dispatch 时间戳）
        dispatch_time = self._dispatch_times.pop(command_id, None)
        if dispatch_time and elapsed_ms == 0:
            elapsed_ms = (time.time() - dispatch_time) * 1000

        entry = AuditEntry(
            timestamp=time.time(),
            event_type="command_result",
            command_id=command_id,
            success=success,
            elapsed_ms=round(elapsed_ms, 1),
            error=error,
        )
        self._append(entry)

    def record_confirm(self, command_id: str, confirmed: bool, user_note: str = "") -> None:
        """记录用户确认/拒绝"""
        if confirmed:
            self._stats["total_confirmed"] += 1
        else:
            self._stats["total_rejected"] += 1

        entry = AuditEntry(
            timestamp=time.time(),
            event_type="user_confirm",
            command_id=command_id,
            confirmed=confirmed,
            user_note=user_note,
        )
        self._append(entry)

    def record_security_block(self, command_id: str, command_type: str, reason: str) -> None:
        """记录安全拦截"""
        self._stats["total_blocked"] += 1
        entry = AuditEntry(
            timestamp=time.time(),
            event_type="security_block",
            command_id=command_id,
            command_type=command_type,
            block_reason=reason,
        )
        self._append(entry)

    def record_agent_loop(self, turns: int, tools_called: int, tokens_used: int, state: str) -> None:
        """记录 Agent Loop 执行结果"""
        entry = AuditEntry(
            timestamp=time.time(),
            event_type="agent_loop",
            turns=turns,
            tools_called=tools_called,
            tokens_used=tokens_used,
            loop_state=state,
        )
        self._append(entry)
        logger.info(f"[AgentAudit] Agent Loop: turns={turns} tools={tools_called} tokens={tokens_used} state={state}")

    def record_kernel_tool(self, tool_name: str, *, profile: str = "", success: bool = True,
                           summary: str = "") -> None:
        """记录内核侧工具调用（P-05 执行后回报；T-351 起同时进内存统计）。

        为什么两处都写：tool_audit_log 是持久账（/api/settings/audit-stats 数的就是它），
        而本端点 /api/agent/audit 的唯一真源是内存环形缓冲；只写库的话
        /api/agent/audit/stats 永远是 0 —— 看起来像"内核一条都没落"（T-344 排查时踩过）。
        """
        if success:
            self._stats["total_succeeded"] += 1
        else:
            self._stats["total_failed"] += 1
        entry = AuditEntry(
            timestamp=time.time(),
            event_type="kernel_tool",
            command_type=tool_name,
            success=success,
            extra={"profile": profile, "summary": summary[:400], "source": "kernel"},
        )
        self._append(entry)
        logger.debug("[AgentAudit] 内核工具: %s profile=%s ok=%s", tool_name, profile, success)

    def record_subagent_interaction(
        self,
        subagent_role: str,
        task: str,
        *,
        child_session_id: str = "",
        turns: int = 1,
        success: bool = True,
        result_summary: str = "",
        call_chain: Optional[List[Dict[str, Any]]] = None,
        elapsed_ms: float = 0.0,
        error: Optional[str] = None,
    ) -> None:
        """记录子智能体多轮协作与调用链证据 (P1-1)"""
        if success:
            self._stats["total_succeeded"] += 1
        else:
            self._stats["total_failed"] += 1
        entry = AuditEntry(
            timestamp=time.time(),
            event_type="subagent_collaboration",
            command_id=child_session_id,
            command_type=subagent_role,
            success=success,
            elapsed_ms=round(elapsed_ms, 1),
            error=error,
            turns=turns,
            extra={
                "task": task[:200],
                "result_summary": result_summary[:400],
                "call_chain": call_chain or [],
            },
        )
        self._append(entry)
        logger.info(
            f"[AgentAudit] 子代理协作证据: role={subagent_role} turns={turns} ok={success} "
            f"elapsed={round(elapsed_ms, 1)}ms"
        )

    # ============================================================
    # 查询接口
    # ============================================================

    def get_recent(self, limit: int = 50, event_type: str = "") -> List[Dict[str, Any]]:
        """
        获取最近的审计记录。

        Args:
            limit: 返回条数（默认 50）
            event_type: 按事件类型过滤（空字符串=不过滤）
        """
        entries = list(self._entries)
        if event_type:
            entries = [e for e in entries if e.event_type == event_type]
        # 最新的在前
        entries.reverse()
        return [e.to_dict() for e in entries[:limit]]

    def get_stats(self) -> Dict[str, Any]:
        """获取审计统计摘要"""
        return {
            **self._stats,
            "buffer_size": len(self._entries),
            "buffer_capacity": MAX_AUDIT_ENTRIES,
        }

    def clear(self) -> None:
        """清空审计日志"""
        self._entries.clear()
        self._dispatch_times.clear()
        for k in self._stats:
            self._stats[k] = 0
        logger.info("[AgentAudit] 审计日志已清空")


# 全局单例
agent_audit = AgentAuditService()

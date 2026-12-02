"""
梨最好食小说创作软件 - Plan Mode 写入操作审批状态机与凭据管理器
实现严格的人机协同审批门禁 (Human-in-the-Loop Approval Gate) 与持久化生命周期状态机。
确保 Plan Mode 中任何 WRITE / SYSTEM 操作必须经过：
方案生成 -> 参数提炼与哈希锁定 -> 用户明确审查批准 -> 凭不可篡改 Ticket 原子写入 -> 状态机存档与故障恢复

支持完整状态流转：
pending -> approved -> executing -> succeeded
                                 -> failed (可安全重试)
pending -> rejected
pending -> expired
"""

import hashlib
import json
import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class PlanApprovalTicket:
    ticket_id: str
    step_id: str
    tool_name: str
    novel_id: Optional[Any]
    arguments: Dict[str, Any]
    arguments_hash: str
    created_at: float
    expires_at: float
    task_id: str = ""
    plan_version: str = "v1"
    status: str = "pending"  # pending, approved, executing, succeeded, failed, rejected, expired
    retry_count: int = 0
    error_message: Optional[str] = None
    approved_at: Optional[float] = None
    executed_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticket_id": self.ticket_id,
            "step_id": self.step_id,
            "task_id": self.task_id,
            "plan_version": self.plan_version,
            "tool_name": self.tool_name,
            "novel_id": self.novel_id,
            "arguments": self.arguments,
            "arguments_hash": self.arguments_hash,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "retry_count": self.retry_count,
            "error_message": self.error_message,
            "approved_at": self.approved_at,
            "executed_at": self.executed_at,
        }


class PlanApprovalService:
    """管理 Plan Mode 写操作审批凭证的持久化生命周期与故障恢复状态机"""

    def __init__(self):
        self._tickets: Dict[str, PlanApprovalTicket] = {}
        self._table_initialized = False

    def _get_db_conn(self) -> Optional[sqlite3.Connection]:
        """获取 SQLite 连接（兼容单测重定向与主库路径，测试模式严禁连生产库）"""
        from app.core.paths import DATABASE_PATH, assert_not_production_db
        assert_not_production_db(DATABASE_PATH)
        try:
            if not DATABASE_PATH.parent.exists():
                DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(DATABASE_PATH), timeout=5.0)
            conn.row_factory = sqlite3.Row
            return conn
        except RuntimeError:
            raise
        except Exception as e:
            logger.debug(f"[PlanApproval] 获取数据库连接异常: {e}")
            return None

    def ensure_table(self):
        """确保 plan_approval_tickets 表存在"""
        try:
            from app.core.paths import DATABASE_PATH
            curr_path = str(DATABASE_PATH)
        except Exception:
            curr_path = None

        if self._table_initialized and getattr(self, "_last_db_path", None) == curr_path:
            return

        conn = self._get_db_conn()
        if not conn:
            return
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS plan_approval_tickets (
                        ticket_id TEXT PRIMARY KEY,
                        task_id TEXT DEFAULT '',
                        step_id TEXT NOT NULL,
                        plan_version TEXT DEFAULT 'v1',
                        tool_name TEXT NOT NULL,
                        novel_id TEXT,
                        arguments TEXT NOT NULL,
                        arguments_hash TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        retry_count INTEGER DEFAULT 0,
                        error_message TEXT,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        approved_at REAL,
                        executed_at REAL
                    )
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_plan_tickets_status
                    ON plan_approval_tickets(status)
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_plan_tickets_step
                    ON plan_approval_tickets(step_id)
                """)
            self._table_initialized = True
            self._last_db_path = curr_path
        except Exception as e:
            logger.debug(f"[PlanApproval] 初始化审批数据表异常: {e}")
        finally:
            conn.close()

    @staticmethod
    def compute_hash(tool_name: str, arguments: Dict[str, Any]) -> str:
        """生成工具名与参数的规范化哈希（防篡改）"""
        canonical_str = json.dumps(
            {"tool": tool_name, "args": arguments},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        return hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

    def create_ticket(
        self,
        step_id: str,
        tool_name: str,
        arguments: Dict[str, Any],
        novel_id: Optional[Any] = None,
        task_id: str = "",
        plan_version: str = "v1",
        ttl_seconds: int = 600,
    ) -> PlanApprovalTicket:
        """为待写入操作签发不可篡改的审批凭据并持久化（默认10分钟有效）"""
        self.ensure_table()
        ticket_id = f"appr-{uuid.uuid4().hex[:12]}"
        now = time.time()
        arg_hash = self.compute_hash(tool_name, arguments)

        ticket = PlanApprovalTicket(
            ticket_id=ticket_id,
            step_id=step_id,
            tool_name=tool_name,
            novel_id=str(novel_id) if novel_id is not None else None,
            arguments=arguments,
            arguments_hash=arg_hash,
            created_at=now,
            expires_at=now + ttl_seconds,
            task_id=task_id,
            plan_version=plan_version,
            status="pending",
        )
        self._tickets[ticket_id] = ticket

        conn = self._get_db_conn()
        if not conn:
            logger.error("[PlanApproval] 无法获取数据库连接，审批凭据创建失败")
            raise RuntimeError("持久层不可用，无法签发审批凭据")
        try:
            with conn:
                conn.execute("""
                    INSERT OR REPLACE INTO plan_approval_tickets (
                        ticket_id, task_id, step_id, plan_version, tool_name,
                        novel_id, arguments, arguments_hash, status,
                        retry_count, created_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """, (
                    ticket_id, task_id, step_id, plan_version, tool_name,
                    str(novel_id) if novel_id is not None else None,
                    json.dumps(arguments, ensure_ascii=False),
                    arg_hash, "pending", now, now + ttl_seconds
                ))
        except Exception as e:
            logger.error(f"[PlanApproval] 持久化 Ticket 异常: {e}")
            raise RuntimeError(f"持久化 Ticket 失败: {e}")
        finally:
            conn.close()

        logger.info(
            f"[PlanApproval] 签发写操作审批凭证: ticket_id={ticket_id}, "
            f"tool={tool_name}, step_id={step_id}, hash={arg_hash[:8]}..."
        )
        return ticket

    def get_ticket(self, ticket_id: str) -> Optional[PlanApprovalTicket]:
        """获取凭据。先查缓存，未命中则查数据库恢复（支持服务重启恢复）"""
        if ticket_id in self._tickets:
            return self._tickets[ticket_id]

        self.ensure_table()
        conn = self._get_db_conn()
        if not conn:
            return None
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT ticket_id, task_id, step_id, plan_version, tool_name,
                       novel_id, arguments, arguments_hash, status, retry_count,
                       error_message, created_at, expires_at, approved_at, executed_at
                FROM plan_approval_tickets WHERE ticket_id = ?
            """, (ticket_id,))
            row = cur.fetchone()
            if row:
                t = PlanApprovalTicket(
                    ticket_id=row["ticket_id"],
                    task_id=row["task_id"] or "",
                    step_id=row["step_id"],
                    plan_version=row["plan_version"] or "v1",
                    tool_name=row["tool_name"],
                    novel_id=row["novel_id"],
                    arguments=json.loads(row["arguments"]),
                    arguments_hash=row["arguments_hash"],
                    status=row["status"],
                    retry_count=row["retry_count"] or 0,
                    error_message=row["error_message"],
                    created_at=row["created_at"],
                    expires_at=row["expires_at"],
                    approved_at=row["approved_at"],
                    executed_at=row["executed_at"],
                )
                self._tickets[ticket_id] = t
                return t
        except Exception as e:
            logger.debug(f"[PlanApproval] 从持久层恢复 Ticket 异常: {e}")
        finally:
            conn.close()
        return None

    def get_tickets_by_task(self, task_id: str) -> List[PlanApprovalTicket]:
        """获取指定任务下的所有审批凭据列表（支持跨进程与重启恢复）"""
        if not task_id:
            return []
        self.ensure_table()
        conn = self._get_db_conn()
        if not conn:
            return [t for t in self._tickets.values() if t.task_id == task_id]
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT ticket_id, task_id, step_id, plan_version, tool_name,
                       novel_id, arguments, arguments_hash, status, retry_count,
                       error_message, created_at, expires_at, approved_at, executed_at
                FROM plan_approval_tickets WHERE task_id = ?
                ORDER BY created_at ASC
            """, (task_id,))
            rows = cur.fetchall()
            tickets = []
            for row in rows:
                t = PlanApprovalTicket(
                    ticket_id=row["ticket_id"],
                    task_id=row["task_id"] or "",
                    step_id=row["step_id"],
                    plan_version=row["plan_version"] or "v1",
                    tool_name=row["tool_name"],
                    novel_id=row["novel_id"],
                    arguments=json.loads(row["arguments"]),
                    arguments_hash=row["arguments_hash"],
                    status=row["status"],
                    retry_count=row["retry_count"] or 0,
                    error_message=row["error_message"],
                    created_at=row["created_at"],
                    expires_at=row["expires_at"],
                    approved_at=row["approved_at"],
                    executed_at=row["executed_at"],
                )
                self._tickets[t.ticket_id] = t
                tickets.append(t)
            return tickets
        except Exception as e:
            logger.debug(f"[PlanApproval] 获取任务 tickets 异常: {e}")
            return [t for t in self._tickets.values() if t.task_id == task_id]
        finally:
            conn.close()

    def approve_ticket(self, ticket_id: str) -> Tuple[bool, Optional[str]]:
        """用户显式核准 Ticket（状态 pending -> approved，条件原子更新）"""
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return False, "审批凭据不存在或已失效"
        if ticket.status in ("executing", "succeeded", "rejected", "expired"):
            return False, f"Ticket 状态为 {ticket.status}，禁止再次批准"
        if time.time() > ticket.expires_at:
            ticket.status = "expired"
            self._update_db_status(ticket_id, "expired")
            return False, "审批凭据已超过有效时间失效，请重新生成方案"

        now = time.time()
        conn = self._get_db_conn()
        if not conn:
            return False, "持久层不可用，无法更新审批状态"
        try:
            with conn:
                cur = conn.cursor()
                cur.execute("""
                    UPDATE plan_approval_tickets
                    SET status = 'approved', approved_at = ?
                    WHERE ticket_id = ? AND status = 'pending'
                """, (now, ticket_id))
                if cur.rowcount != 1:
                    return False, "审批凭据已被并发处理或已脱离待审状态，核准失败"
        except Exception as e:
            logger.error(f"[PlanApproval] 核准凭据异常: {e}")
            return False, f"核准写入异常: {e}"
        finally:
            conn.close()

        ticket.status = "approved"
        ticket.approved_at = now
        logger.info(f"[PlanApproval] 用户显式核准 Ticket: {ticket_id}")
        return True, None

    def reject_ticket(self, ticket_id: str) -> Tuple[bool, Optional[str]]:
        """用户显式拒绝写操作审批（状态 pending -> rejected，条件原子更新）"""
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return False, "审批凭据不存在"
        if ticket.status in ("succeeded", "executing", "rejected", "expired"):
            return False, f"已处于 {ticket.status} 状态的操作无法撤回拒绝"

        conn = self._get_db_conn()
        if not conn:
            return False, "持久层不可用，无法更新拒绝状态"
        try:
            with conn:
                cur = conn.cursor()
                cur.execute("""
                    UPDATE plan_approval_tickets
                    SET status = 'rejected'
                    WHERE ticket_id = ? AND status = 'pending'
                """, (ticket_id,))
                if cur.rowcount != 1:
                    return False, "审批凭据已被并发处理或已脱离待审状态，拒绝失败"
        except Exception as e:
            logger.error(f"[PlanApproval] 拒绝凭据异常: {e}")
            return False, f"拒绝写入异常: {e}"
        finally:
            conn.close()

        ticket.status = "rejected"
        logger.info(f"[PlanApproval] 用户显式拒绝写操作凭据: ticket_id={ticket_id}")
        return True, None

    def verify_and_consume_ticket(
        self,
        ticket_id: str,
        step_id: str,
        tool_name: str,
        novel_id: Optional[Any] = None,
        arguments: Optional[Dict[str, Any]] = None,
        plan_version: Optional[str] = None,
        task_id: Optional[str] = None,
    ) -> Tuple[bool, Optional[str], Optional[PlanApprovalTicket]]:
        """
        严格校验并消费审批凭证（状态机生命周期门禁）：
        1. 凭据存在性与重启恢复
        2. 待审状态严禁直接执行（必须经由批准）
        3. 状态有效性（必须为 approved 或可重试的 failed 状态）
        4. 审批证据校验（approved_at 必须存在）
        5. 超时失效检查
        6. 上下文绑定匹配（step_id, tool_name, novel_id, task_id, plan_version）
        7. 参数哈希防篡改校验
        8. 数据库级条件原子转移为 executing，防止并发重复执行
        """
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return False, "审批凭据不存在或已在持久层中销毁", None

        # 1. 待审批状态严禁直接执行
        if ticket.status == "pending":
            return False, "该写操作审批凭据尚未经过作者审查与批准 (status=pending)，严禁直接执行写入！", None

        # 2. 状态机只允许 approved 或 failed (重试)
        if ticket.status == "rejected":
            return False, "该写操作已被作者明确拒绝，禁止写入系统持久层", None

        if ticket.status == "succeeded":
            return False, "该写操作审批凭据已被成功执行入库，系统严禁二次重复执行（防重放）", None

        if ticket.status == "executing":
            return False, "该审批凭据当前正在执行中，系统阻止并发重复提交", None

        if ticket.status not in ("approved", "failed"):
            return False, f"审批凭据状态非法 (status={ticket.status})，仅允许执行已核准或待重试的凭据", None

        # 3. 校验人工核准证据
        if not ticket.approved_at:
            return False, "审批凭据缺少有效的人工审批记录 (approved_at 为空)，禁止执行写入", None

        # 4. 超时校验
        if time.time() > ticket.expires_at:
            ticket.status = "expired"
            self._update_db_status(ticket_id, "expired")
            return False, "该审批凭据已超过有效时间失效，请重新发起方案生成", None

        # 5. 上下文与归属校验（强绑定，严禁通过缺失/空字符串绕过）
        if not step_id or str(ticket.step_id).strip() != str(step_id).strip():
            return (
                False,
                f"步骤上下文不匹配：凭据绑定的步骤 ID ({ticket.step_id}) 与请求步骤 ID ({step_id}) 不符！",
                None,
            )

        if not tool_name or str(ticket.tool_name).strip() != str(tool_name).strip():
            return (
                False,
                f"工具上下文不匹配：凭据绑定的工具 ({ticket.tool_name}) 与请求执行工具 ({tool_name}) 不符！",
                None,
            )

        # 作品 ID 强绑定校验
        if ticket.novel_id is not None and str(ticket.novel_id).strip():
            if novel_id is None or not str(novel_id).strip():
                return False, f"执行拒绝：该写操作审批凭据已强绑定作品 (novel_id={ticket.novel_id})，执行请求缺失作品上下文 novel_id！", None
            if str(novel_id).strip() != str(ticket.novel_id).strip():
                return False, f"作品归属不匹配：凭据绑定的作品 ID ({ticket.novel_id}) 与请求上下文 ({novel_id}) 不符！", None

        # 任务 ID 强绑定校验（严禁通过省略 task_id 绕过）
        if ticket.task_id and str(ticket.task_id).strip():
            if not task_id or not str(task_id).strip():
                return False, f"执行拒绝：该写操作审批凭据已强绑定任务 (task_id={ticket.task_id})，执行请求缺失任务上下文参数 (task_id 为空)！", None
            if str(task_id).strip() != str(ticket.task_id).strip():
                return False, f"任务上下文不匹配：凭据绑定的任务 ID ({ticket.task_id}) 与请求上下文 ({task_id}) 不符，禁止跨任务串号执行！", None

        # 计划版本强绑定校验（严禁通过省略 plan_version 绕过）
        if ticket.plan_version and str(ticket.plan_version).strip():
            if not plan_version or not str(plan_version).strip():
                return False, f"执行拒绝：该写操作审批凭据已强绑定计划版本 (plan_version={ticket.plan_version})，执行请求缺失版本参数！", None
            if str(plan_version).strip() != str(ticket.plan_version).strip():
                return False, f"规划版本已变更：凭据绑定的计划版本 ({ticket.plan_version}) 与请求版本 ({plan_version}) 不符，旧版凭据已失效！", None

        # 持久化跨进程/重启规划版本活性校验：若持久层 agent_plan_versions 表中无记录或存在更新版本，直接失效凭据 (Fail-Closed)
        # 持久化跨进程/重启规划版本活性校验：若持久层 agent_plan_versions 表中已存在更新的版本，直接失效旧凭据
        if ticket.task_id:
            conn = self._get_db_conn()
            if conn:
                try:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT name FROM sqlite_master WHERE type='table' AND name='agent_plan_versions'
                    """)
                    if cur.fetchone():
                        cur.execute("SELECT current_version FROM agent_plan_versions WHERE task_id = ?", (ticket.task_id,))
                        p_row = cur.fetchone()
                        if not p_row:
                            return False, f"任务规划不存在：任务 {ticket.task_id} 在持久层中未找到任何权威规划，严禁消费无规划关联的凭据！", None
                        if p_row and p_row[0] and str(p_row[0]).strip() != str(ticket.plan_version).strip():
                            return False, f"规划版本已过期：任务 {ticket.task_id} 在持久层中已更新至最新版本 ({p_row[0]})，旧版本凭据 ({ticket.plan_version}) 已失效！", None
                except Exception as pe:
                    logger.debug(f"[PlanApproval] 检查持久层规划版本异常: {pe}")
                finally:
                    conn.close()

        if arguments is not None:
            current_hash = self.compute_hash(tool_name, arguments)
            if current_hash != ticket.arguments_hash:
                return False, "实际传入的写入参数与已核准快照的哈希不匹配，检测到篡改风险！", None

        # 6. 数据库级条件原子转移为 executing 状态（防并发争抢）
        conn = self._get_db_conn()
        if not conn:
            return False, "持久层不可用，无法进行原子状态转换", None
        try:
            with conn:
                cur = conn.cursor()
                cur.execute("""
                    UPDATE plan_approval_tickets
                    SET status = 'executing'
                    WHERE ticket_id = ? AND status IN ('approved', 'failed')
                """, (ticket_id,))
                if cur.rowcount != 1:
                    return False, "原子并发冲突：该审批凭据已被其他请求消费或状态已变更，执行被阻止", None
        except Exception as e:
            logger.error(f"[PlanApproval] 原子状态转换异常: {e}")
            return False, f"持久层原子转换异常: {e}", None
        finally:
            conn.close()

        ticket.status = "executing"
        logger.info(f"[PlanApproval] 凭据核验通过，原子转入执行态: ticket_id={ticket_id}, tool={tool_name}")
        return True, None, ticket

    def mark_succeeded(self, ticket_id: str) -> Tuple[bool, Optional[str]]:
        """工具真实执行成功，原子转为 succeeded 态并保证持久化成功"""
        now = time.time()
        conn = self._get_db_conn()
        if not conn:
            err = "持久层不可用，无法将 Ticket 终态写入数据库"
            logger.error(f"[PlanApproval] {err}: ticket_id={ticket_id}")
            return False, err
        try:
            with conn:
                cur = conn.cursor()
                cur.execute("""
                    UPDATE plan_approval_tickets
                    SET status = 'succeeded', executed_at = ?
                    WHERE ticket_id = ? AND status = 'executing'
                """, (now, ticket_id))
                if cur.rowcount != 1:
                    err = f"Ticket 终态原子持久化更新受影响行数异常 (rowcount={cur.rowcount})，可能已被并发转移或脱离执行态"
                    logger.error(f"[PlanApproval] {err}: ticket_id={ticket_id}")
                    return False, err
        except Exception as e:
            err = f"标记成功持久化异常: {e}"
            logger.error(f"[PlanApproval] {err}: ticket_id={ticket_id}")
            return False, err
        finally:
            conn.close()

        ticket = self.get_ticket(ticket_id)
        if ticket:
            ticket.status = "succeeded"
            ticket.executed_at = now
        logger.info(f"[PlanApproval] Ticket 执行成功入库完成: {ticket_id}")
        return True, None

    def mark_failed(self, ticket_id: str, error_msg: str) -> Tuple[bool, Optional[str]]:
        """工具真实执行失败，保留快照并原子持久化转为 failed 态（支持安全重试）"""
        conn = self._get_db_conn()
        if not conn:
            err = "持久层不可用，无法将 Ticket 失败状态写入数据库"
            logger.error(f"[PlanApproval] {err}: ticket_id={ticket_id}")
            return False, err
        try:
            with conn:
                cur = conn.cursor()
                cur.execute("""
                    UPDATE plan_approval_tickets
                    SET status = 'failed', retry_count = retry_count + 1, error_message = ?
                    WHERE ticket_id = ? AND status = 'executing'
                """, (error_msg, ticket_id))
                if cur.rowcount != 1:
                    err = f"Ticket 失败状态原子持久化更新受影响行数异常 (rowcount={cur.rowcount})"
                    logger.error(f"[PlanApproval] {err}: ticket_id={ticket_id}")
                    return False, err
        except Exception as e:
            err = f"更新失败状态持久化异常: {e}"
            logger.error(f"[PlanApproval] {err}: ticket_id={ticket_id}")
            return False, err
        finally:
            conn.close()

        ticket = self.get_ticket(ticket_id)
        if ticket:
            ticket.status = "failed"
            ticket.retry_count += 1
            ticket.error_message = error_msg
        logger.warning(f"[PlanApproval] Ticket 执行失败已持久化记录，保留快照以供重试: {ticket_id}, error={error_msg}")
        return True, None

    def _update_db_status(self, ticket_id: str, status: str, approved_at: Optional[float] = None, executed_at: Optional[float] = None):
        """更新持久层状态"""
        conn = self._get_db_conn()
        if not conn:
            return
        try:
            with conn:
                if approved_at is not None:
                    conn.execute("UPDATE plan_approval_tickets SET status = ?, approved_at = ? WHERE ticket_id = ?", (status, approved_at, ticket_id))
                elif executed_at is not None:
                    conn.execute("UPDATE plan_approval_tickets SET status = ?, executed_at = ? WHERE ticket_id = ?", (status, executed_at, ticket_id))
                else:
                    conn.execute("UPDATE plan_approval_tickets SET status = ? WHERE ticket_id = ?", (status, ticket_id))
        except Exception as e:
            logger.debug(f"[PlanApproval] 更新状态异常: {e}")
        finally:
            conn.close()

    def clear(self):
        """清空内存与测试表凭据（测试专用）"""
        self._tickets.clear()
        self._table_initialized = False
        self._last_db_path = None
        conn = self._get_db_conn()
        if conn:
            try:
                with conn:
                    conn.execute("DELETE FROM plan_approval_tickets")
            except Exception as e:
                logger.debug(f"[PlanApproval] 清理测试数据异常: {e}")
            finally:
                conn.close()


plan_approval_service = PlanApprovalService()

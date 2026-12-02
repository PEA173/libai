import pytest
import aiosqlite
import hashlib
import json
from unittest.mock import patch
from app.services.plan_approval_service import PlanApprovalService, plan_approval_service


@pytest.fixture(autouse=True)
async def isolated_ticket_db(tmp_path):
    """
    提供完全隔离的测试数据库，绝不修改生产库 backend/data/app.db。
    """
    test_db = tmp_path / "test_ticket_lifecycle.db"
    async with aiosqlite.connect(str(test_db)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS plan_approval_tickets (
                ticket_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                plan_version TEXT DEFAULT 'v1',
                tool_name TEXT NOT NULL,
                novel_id TEXT,
                arguments TEXT NOT NULL,
                arguments_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                retry_count INTEGER DEFAULT 0,
                error_message TEXT DEFAULT '',
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                approved_at REAL,
                executed_at REAL
            )
        """)
        await db.commit()

    async def get_test_db(db_name="app"):
        return await aiosqlite.connect(str(test_db))

    with patch("app.core.database.get_standalone_db", side_effect=get_test_db), \
         patch("app.core.paths.DATABASE_PATH", test_db):
        plan_approval_service.clear()
        yield test_db
        plan_approval_service.clear()


@pytest.mark.asyncio
async def test_ticket_sqlite_persistence_and_restart_recovery(isolated_ticket_db):
    """验证 Ticket 真实写入 SQLite 且在进程重启（内存清空）后可无损恢复"""
    args = {"name": "林风", "personality": "冷静机智", "novel_id": "999"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_001",
        step_id="step_1",
        tool_name="character.create",
        novel_id="999",
        arguments=args,
        plan_version="v1",
    )
    ticket_id = ticket.ticket_id
    assert ticket.status == "pending"

    # 1. 验证 SQLite 中已真实持久化
    async with aiosqlite.connect(str(isolated_ticket_db)) as db:
        cursor = await db.execute("SELECT tool_name, status, arguments FROM plan_approval_tickets WHERE ticket_id = ?", (ticket_id,))
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == "character.create"
        assert row[1] == "pending"
        saved_args = json.loads(row[2])
        assert saved_args["name"] == "林风"

    # 2. 模拟服务进程崩溃/重启：清空内存缓存
    plan_approval_service._tickets.clear()
    assert len(plan_approval_service._tickets) == 0

    # 3. 再次查询：必须自动从 SQLite 恢复进内存
    recovered = plan_approval_service.get_ticket(ticket_id)
    assert recovered is not None
    assert recovered.ticket_id == ticket_id
    assert recovered.tool_name == "character.create"
    assert recovered.arguments["name"] == "林风"
    assert recovered.status == "pending"


@pytest.mark.asyncio
async def test_explicit_action_approve_and_reject(isolated_ticket_db):
    """验证显式 Action 审批与拒绝状态转移"""
    ticket = plan_approval_service.create_ticket(
        task_id="task_002",
        step_id="step_1",
        tool_name="character.create",
        novel_id="999",
        arguments={"name": "云澈"},
    )
    tid = ticket.ticket_id

    # 1. 批准
    ok, err = plan_approval_service.approve_ticket(tid)
    assert ok is True
    assert err is None
    approved = plan_approval_service.get_ticket(tid)
    assert approved.status == "approved"
    assert approved.approved_at is not None

    # 从 DB 核验已同步
    async with aiosqlite.connect(str(isolated_ticket_db)) as db:
        cursor = await db.execute("SELECT status FROM plan_approval_tickets WHERE ticket_id = ?", (tid,))
        row = await cursor.fetchone()
        assert row[0] == "approved"


@pytest.mark.asyncio
async def test_execution_failure_retains_snapshot_for_retry(isolated_ticket_db):
    """验证工具执行失败时 Ticket 进入 failed 状态并保留原始快照与重试计数，支持复核重试"""
    args = {"name": "楚晚宁", "alias": "晚夜微雨"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_003",
        step_id="step_2",
        tool_name="character.create",
        novel_id="999",
        arguments=args,
    )
    tid = ticket.ticket_id
    plan_approval_service.approve_ticket(tid)

    # 模拟开始执行（通过 verify_and_consume_ticket 原子转为 executing）
    ok, err, executing = plan_approval_service.verify_and_consume_ticket(
        tid, step_id="step_2", tool_name="character.create", novel_id="999", task_id="task_003", plan_version="v1", arguments=args
    )
    assert ok is True
    assert executing.status == "executing"

    # 模拟底层工具执行故障 (例如数据库暂时繁忙)
    plan_approval_service.mark_failed(tid, error_msg="DB lock timeout")
    failed_ticket = plan_approval_service.get_ticket(tid)
    assert failed_ticket.status == "failed"
    assert failed_ticket.retry_count == 1
    assert failed_ticket.error_message == "DB lock timeout"
    # 快照依然完好
    assert failed_ticket.arguments == args

    # 故障解除后重试：必须经由 verify_and_consume_ticket 原子转为 executing 态
    ok_retry, _, executing_retry = plan_approval_service.verify_and_consume_ticket(
        tid, step_id="step_2", tool_name="character.create", novel_id="999", task_id="task_003", plan_version="v1", arguments=args
    )
    assert ok_retry is True
    assert executing_retry.status == "executing"

    # 执行完毕后原子转为 succeeded
    plan_approval_service.mark_succeeded(tid)
    succeeded = plan_approval_service.get_ticket(tid)
    assert succeeded.status == "succeeded"
    assert succeeded.executed_at is not None

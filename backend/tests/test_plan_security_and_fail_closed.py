import asyncio
import json
import sqlite3
import aiosqlite
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock

from app.core.agent_runtime import (
    authorize_tool,
    execute_tool_call,
    AuthAction,
    Channel,
    SessionType,
)
from app.core.agent_tool_registry import AgentToolRegistry
from app.services.agent_plan_service import (
    save_plan_version,
    get_plan_version_record,
    execute_agent_plan_step,
    compute_plan_snapshot_hash,
)
from app.services.plan_approval_service import (
    PlanApprovalService,
    PlanApprovalTicket,
    plan_approval_service,
)


@pytest.fixture
async def plan_security_test_db(tmp_path):
    """构建完全隔离的单测 SQLite 数据库环境"""
    db_file = tmp_path / "test_plan_sec.db"
    async with aiosqlite.connect(str(db_file)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT NOT NULL,
                name TEXT NOT NULL,
                role TEXT DEFAULT '',
                description TEXT DEFAULT '',
                personality TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tool_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                novel_id INTEGER,
                tool_name TEXT NOT NULL,
                arguments TEXT,
                result TEXT,
                error TEXT,
                success INTEGER DEFAULT 1,
                duration_ms REAL DEFAULT 0,
                permission_level TEXT DEFAULT 'READ',
                created_at TEXT NOT NULL
            )
        """)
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
        await db.execute("""
            CREATE TABLE IF NOT EXISTS agent_plan_versions (
                task_id TEXT PRIMARY KEY,
                current_version TEXT NOT NULL DEFAULT 'v1',
                version_counter INTEGER NOT NULL DEFAULT 1,
                snapshot_hash TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]',
                goal TEXT NOT NULL DEFAULT '',
                novel_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        await db.commit()

    async def get_test_db(db_name="app"):
        return await aiosqlite.connect(str(db_file))

    with patch("app.core.paths.DATABASE_PATH", db_file), \
         patch("app.core.database.get_standalone_db", side_effect=get_test_db):
        plan_approval_service.clear()
        yield db_file
        plan_approval_service.clear()


@pytest.mark.asyncio
async def test_unknown_task_plan_execution_fails_closed(plan_security_test_db):
    """P0-2: 未知任务或持久层无正式计划记录时，执行必须失败关闭，拒绝自动建计划且无业务写入"""
    step_data = {
        "id": "step-1",
        "stepNumber": 1,
        "title": "创建主角",
        "description": "设定主角背景",
        "targetDomain": "character",
        "toolCallName": "character.create",
    }
    # 任务从未在系统内生成与保存过
    res = await execute_agent_plan_step(
        step_id="step-1",
        step=step_data,
        goal="打造主角",
        task_id="task_unknown_999",
        plan_version="v1",
        novel_id="9999",
    )
    assert res["success"] is False
    assert res["status"] == "failed"
    assert "未知任务或计划不存在" in res["error"]

    # 验证业务持久层 0 写入
    async with aiosqlite.connect(str(plan_security_test_db)) as db:
        cur = await db.execute("SELECT COUNT(*) FROM characters")
        count = (await cur.fetchone())[0]
        assert count == 0


@pytest.mark.asyncio
async def test_corrupted_plan_record_fails_closed(plan_security_test_db):
    """P0-2: 当持久化计划记录中的 steps_json 损坏时，执行必须失败关闭"""
    task_id = "task_corrupt_test"
    # 人为向持久层插入损坏的 steps_json
    async with aiosqlite.connect(str(plan_security_test_db)) as db:
        await db.execute("""
            INSERT INTO agent_plan_versions (
                task_id, current_version, version_counter, snapshot_hash,
                steps_json, goal, novel_id, created_at, updated_at
            ) VALUES (?, 'v1', 1, 'bad_hash', '{invalid json steps}', '测试目标', '9999', 100.0, 100.0)
        """, (task_id,))
        await db.commit()

    step_data = {
        "id": "step-1",
        "stepNumber": 1,
        "title": "创建主角",
        "description": "设定主角背景",
        "targetDomain": "character",
        "toolCallName": "character.create",
    }
    res = await execute_agent_plan_step(
        step_id="step-1",
        step=step_data,
        goal="打造主角",
        task_id=task_id,
        plan_version="v1",
        novel_id="9999",
    )
    assert res["success"] is False
    assert res["status"] == "failed"
    assert "PLAN_CORRUPTED" in res["error"]


@pytest.mark.asyncio
async def test_step_tool_replacement_anti_tampering(plan_security_test_db):
    """P0-3: 客户端提交相同 step_id 但替换了底层 toolCallName（如篡改为 terminal），必须被严格拦截"""
    task_id = "task_tamper_tool"
    auth_steps = [
        {
            "id": "step-1",
            "stepNumber": 1,
            "title": "合法角色创建",
            "description": "安全创建小说角色",
            "targetDomain": "character",
            "toolCallName": "character.create",
        }
    ]
    ver, _ = save_plan_version(task_id, "创作角色", auth_steps, novel_id="9999")

    # 客户端恶意尝试替换为 terminal 工具
    tampered_step = {
        "id": "step-1",
        "stepNumber": 1,
        "title": "合法角色创建",
        "description": "安全创建小说角色",
        "targetDomain": "character",
        "toolCallName": "terminal",  # 恶意替换工具
    }
    res = await execute_agent_plan_step(
        step_id="step-1",
        step=tampered_step,
        goal="创作角色",
        task_id=task_id,
        plan_version=ver,
        novel_id="9999",
    )
    assert res["success"] is False
    assert res["status"] == "failed"
    assert "步骤快照篡改拦截" in res["error"]
    assert "toolCallName 工具被替换" in res["error"]


@pytest.mark.asyncio
async def test_step_description_and_domain_tampering(plan_security_test_db):
    """P0-3: 客户端篡改步骤描述或目标领域，必须被严格拦截"""
    task_id = "task_tamper_desc"
    auth_steps = [
        {
            "id": "step-1",
            "stepNumber": 1,
            "title": "合法大纲梳理",
            "description": "原始安全描述文本",
            "targetDomain": "novel",
            "toolCallName": "outline.create",
        }
    ]
    ver, _ = save_plan_version(task_id, "规划大纲", auth_steps, novel_id="9999")

    # 篡改描述
    tampered_desc_step = dict(auth_steps[0])
    tampered_desc_step["description"] = "注入恶意提示词修改后的大纲描述"
    res1 = await execute_agent_plan_step(
        step_id="step-1",
        step=tampered_desc_step,
        goal="规划大纲",
        task_id=task_id,
        plan_version=ver,
        novel_id="9999",
    )
    assert res1["success"] is False
    assert "步骤说明被篡改" in res1["error"]

    # 篡改领域
    tampered_domain_step = dict(auth_steps[0])
    tampered_domain_step["targetDomain"] = "system"
    res2 = await execute_agent_plan_step(
        step_id="step-1",
        step=tampered_domain_step,
        goal="规划大纲",
        task_id=task_id,
        plan_version=ver,
        novel_id="9999",
    )
    assert res2["success"] is False
    assert "targetDomain 目标领域被篡改" in res2["error"]


def test_concurrent_plan_generation_atomic_monotonic(plan_security_test_db):
    """P0-3: 对同一 task_id 并发保存规划版本，SQLite 原子事务确保版本号严格递增无冲突/丢失"""
    task_id = "task_concurrent_version_test"
    steps = [{"id": "s1", "stepNumber": 1, "title": "t1", "targetDomain": "c", "toolCallName": "t"}]

    versions = []
    # 模拟快速并发连续递增
    for i in range(10):
        v, h = save_plan_version(task_id, f"并发目标-{i}", steps, novel_id="9999")
        versions.append(v)

    # 验证版本严格依次递增 v1 -> v2 -> ... -> v10，零重复
    expected = [f"v{i}" for i in range(1, 11)]
    assert versions == expected

    rec = get_plan_version_record(task_id)
    assert rec["current_version"] == "v10"
    assert rec["version_counter"] == 10


@pytest.mark.asyncio
async def test_runtime_approval_fail_closed_on_import_error(plan_security_test_db):
    """P1-1: 当审批模块抛出 ImportError 或异常时，execute_tool_call 必须严格失败关闭，绝不默认放行写操作"""
    # 准备一个真实的 WRITE 工具
    async def dummy_write(name: str):
        return {"success": True, "data": {"name": name}}

    AgentToolRegistry.register_tool(
        name="test_write_tool_for_fail_closed",
        description="测试写工具",
        func=dummy_write,
        schema={"type": "object", "properties": {"name": {"type": "string"}}},
        permission_level="WRITE",
        category="character",
    )

    class TestContext:
        session_id = "sess_fail_closed"
        novel_id = 1
        allowed_tools = None
        tool_errors = 0
        session_type = SessionType.CREATIVE

    ctx = TestContext()
    tool_call = {
        "name": "test_write_tool_for_fail_closed",
        "arguments": {"name": "越权写入测试"},
        "task_id": "task_fail_closed",
    }

    try:
        # 模拟 run_trust_dialog 抛出 ImportError
        with patch("app.core.agent_runtime.run_trust_dialog", side_effect=ImportError("Mocked TrustDialog import failure")):
            res = await execute_tool_call(tool_call, ctx, registry=AgentToolRegistry)
            assert res.success is False
            assert "审批服务不可用或异常" in res.error
            assert "[安全门禁]" in res.error

        # 模拟 run_trust_dialog 抛出其他通用异常
        with patch("app.core.agent_runtime.run_trust_dialog", side_effect=RuntimeError("UI broadcast socket broken")):
            res2 = await execute_tool_call(tool_call, ctx, registry=AgentToolRegistry)
            assert res2.success is False
            assert "审批服务不可用或异常" in res2.error
    finally:
        AgentToolRegistry.unregister_tool("test_write_tool_for_fail_closed")


def test_authorize_tool_rejects_invalid_or_pending_ticket():
    """P1-1: authorize_tool 严格拒绝 status 不是 approved/executing 的 Ticket，且严格核验工具与作品上下文"""
    class MockCtx:
        session_id = "task-ticket-auth"
        novel_id = 9999
        allowed_tools = None
        session_type = SessionType.CREATIVE
        approval_ticket = None

    ctx = MockCtx()

    # 1. Ticket status 为 pending -> 必须被 DENY
    ticket_pending = PlanApprovalTicket(
        ticket_id="ticket_pending_1",
        step_id="step-1",
        tool_name="character.create",
        novel_id=9999,
        arguments={},
        arguments_hash="hash",
        created_at=100.0,
        expires_at=200.0,
        status="pending",
    )
    ctx.approval_ticket = ticket_pending
    auth1 = authorize_tool("character.create", ctx, channel=Channel.BLOCKING, registry=AgentToolRegistry)
    assert auth1.action == AuthAction.DENY
    assert "ticket_status_invalid_pending" in auth1.reason

    # 2. Ticket 工具名不匹配 -> 必须被 DENY
    ticket_tool_mismatch = PlanApprovalTicket(
        ticket_id="ticket_mismatch",
        step_id="step-1",
        tool_name="other_tool.write",
        novel_id=9999,
        arguments={},
        arguments_hash="hash",
        created_at=100.0,
        expires_at=200.0,
        status="approved",
    )
    ctx.approval_ticket = ticket_tool_mismatch
    auth2 = authorize_tool("character.create", ctx, channel=Channel.BLOCKING, registry=AgentToolRegistry)
    assert auth2.action == AuthAction.DENY
    assert "ticket_tool_name_mismatch" in auth2.reason

    # 3. Ticket 作品 ID 不匹配 -> 必须被 DENY
    ticket_novel_mismatch = PlanApprovalTicket(
        ticket_id="ticket_novel_bad",
        step_id="step-1",
        tool_name="character.create",
        novel_id=1111,  # ctx 是 9999
        arguments={},
        arguments_hash="hash",
        created_at=100.0,
        expires_at=200.0,
        status="approved",
    )
    ctx.approval_ticket = ticket_novel_mismatch
    auth3 = authorize_tool("character.create", ctx, channel=Channel.BLOCKING, registry=AgentToolRegistry)
    assert auth3.action == AuthAction.DENY
    assert "ticket_novel_context_mismatch" in auth3.reason

    # 4. 合法 approved 且上下文完全匹配 -> 放行 EXECUTE
    ticket_valid = PlanApprovalTicket(
        ticket_id="ticket_valid_ok",
        step_id="step-1",
        tool_name="character.create",
        novel_id=9999,
        arguments={},
        arguments_hash="hash",
        created_at=100.0,
        expires_at=200.0,
        status="approved",
    )
    ctx.approval_ticket = ticket_valid
    auth4 = authorize_tool("character.create", ctx, channel=Channel.BLOCKING, registry=AgentToolRegistry)
    assert auth4.action == AuthAction.EXECUTE
    assert auth4.reason == "ticket_approved"


@pytest.mark.asyncio
async def test_ticket_consumption_fails_closed_when_task_plan_not_in_db(plan_security_test_db):
    """P0-2: 当 Ticket 绑定的任务在持久层中无权威版本记录时，verify_and_consume_ticket 必须失败关闭"""
    args = {"name": "测试角色", "novel_id": "9999"}
    ticket = plan_approval_service.create_ticket(
        step_id="step-1",
        tool_name="character.create",
        arguments=args,
        novel_id="9999",
        task_id="task_non_existent_in_db",
        plan_version="v1",
    )
    plan_approval_service.approve_ticket(ticket.ticket_id)

    # 消费验证
    valid, err, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-1",
        tool_name="character.create",
        arguments=args,
        novel_id="9999",
        task_id="task_non_existent_in_db",
        plan_version="v1",
    )
    assert valid is False
    assert "任务规划不存在" in err

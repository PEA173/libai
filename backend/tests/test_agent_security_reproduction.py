import pytest
import sqlite3
import aiosqlite
import json
import hashlib
import asyncio
from unittest.mock import patch, MagicMock, AsyncMock

from app.services.plan_approval_service import PlanApprovalService, plan_approval_service
from app.services.agent_plan_service import generate_agent_plan, execute_agent_plan_step, save_plan_version
from app.core.agent_runtime import authorize_tool, AuthAction, Channel, SessionType
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.creative_crud_tools import initialize_creative_crud_tools
from app.api.settings import (
    get_agent_security_policy,
    update_agent_security_policy,
    AgentSecurityPolicyRequest,
)
from app.api.skill_api import (
    list_all_skills,
    get_active_skills,
    set_active_skills,
    toggle_skill_active,
    ActiveSkillsRequest,
)


@pytest.fixture(autouse=True)
async def isolated_reproduction_db(tmp_path):
    """
    提供完全隔离的测试数据库，绝不修改生产库 backend/data/app.db。
    """
    test_db = tmp_path / "test_agent_security_repro.db"
    async with aiosqlite.connect(str(test_db)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                category TEXT DEFAULT 'general',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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
            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT NOT NULL,
                name TEXT NOT NULL,
                alias TEXT DEFAULT '',
                description TEXT DEFAULT '',
                personality TEXT DEFAULT '',
                background TEXT DEFAULT '',
                cognitive_state TEXT DEFAULT '',
                stress_state INTEGER DEFAULT 50,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS world_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT DEFAULT '',
                description TEXT DEFAULT '',
                rules TEXT DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()

    initialize_creative_crud_tools()

    async def get_test_db(db_name="app"):
        return await aiosqlite.connect(str(test_db))

    with patch("app.core.database.get_standalone_db", side_effect=get_test_db), \
         patch("app.core.paths.DATABASE_PATH", test_db), \
         patch("app.core.creative_crud_tools._get_db", side_effect=get_test_db), \
         patch("app.api.settings.get_standalone_db", side_effect=get_test_db):
        plan_approval_service.clear()
        yield test_db
        plan_approval_service.clear()


@pytest.mark.asyncio
async def test_pending_ticket_blocked_from_execution(isolated_reproduction_db):
    """
    复现与验证 P0-1:
    待审批 Ticket (status=pending) 严禁直接执行写入，verify_and_consume_ticket 必须阻断并返回 False。
    """
    args = {"novel_id": "9999", "name": "待审角色", "role": "主角"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_pending_test",
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        arguments=args,
        plan_version="v1",
    )
    assert ticket.status == "pending"

    # 直接尝试消费待审批的 Ticket
    valid, err_msg, consumed = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task_pending_test",
        plan_version="v1",
        arguments=args,
    )
    # 必须被坚决阻断
    assert valid is False
    assert consumed is None
    assert "尚未经过作者审查与批准" in err_msg

    # 查库确认状态绝没有被非法推进为 executing
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        cursor = await db.execute(
            "SELECT status, approved_at, executed_at FROM plan_approval_tickets WHERE ticket_id = ?",
            (ticket.ticket_id,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == "pending"
        assert row[1] is None
        assert row[2] is None


@pytest.mark.asyncio
async def test_execute_plan_step_rejects_pending_ticket(isolated_reproduction_db):
    """
    复现与验证 P0-1 链路层:
    直接调用 execute_agent_plan_step 传入未批准的 ticket_id 时，必须被拦截拒绝执行
    """
    args = {"novel_id": "9999", "name": "未批准步骤角色"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_exec_test",
        step_id="step-1",
        tool_name="character.create",
        novel_id="9999",
        arguments=args,
        plan_version="v1",
    )
    assert ticket.status == "pending"

    step_obj = {
        "id": "step-1",
        "title": "起草核心档案与能力金手指设定",
        "description": "创建主角",
        "targetDomain": "character",
        "toolCallName": "character.create",
    }
    save_plan_version("task_exec_test", "创建主角", [step_obj], novel_id="9999")

    res = await execute_agent_plan_step(
        step_id="step-1",
        step=step_obj,
        goal="创建主角",
        novel_id="9999",
        task_id="task_exec_test",
        plan_version="v1",
        approval_ticket_id=ticket.ticket_id,
    )
    # 必须执行失败或被阻断
    assert res["success"] is False
    assert "尚未经过作者审查与批准" in res["error"] or "核验失败" in res["error"]

    # 校验数据库未写入角色
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM characters WHERE novel_id = '9999'")
        cnt = (await cursor.fetchone())[0]
        assert cnt == 0


@pytest.mark.asyncio
async def test_concurrent_race_ticket_atomic_consumption(isolated_reproduction_db):
    """
    复现与验证 P0-2:
    并发双击或重放调用消费同一张 Approved Ticket 时，原子更新 WHERE status IN ('approved', 'failed')
    保证仅有一次能成功推进到 executing，第二次调用必须被排他拦截并返回 False。
    """
    args = {"novel_id": "9999", "name": "原子竞态角色", "role": "主角"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_race_test",
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        arguments=args,
        plan_version="v1",
    )
    # 正常批准
    ok, err = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok is True

    # 模拟并发 1：首次消费
    first_ok, _, first_consumed = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task_race_test",
        plan_version="v1",
        arguments=args,
    )
    assert first_ok is True
    assert first_consumed is not None

    # 模拟并发 2：二次消费（同一 Ticket 重放）
    second_ok, second_err, second_consumed = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task_race_test",
        plan_version="v1",
        arguments=args,
    )
    # 第二次必须失败（行数匹配为 0，原子条件竞争被拦截）
    assert second_ok is False
    assert second_consumed is None
    assert "并发" in second_err or "正在执行" in second_err or "不能重复消费" in second_err

    # 校验数据库最终状态
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        cursor = await db.execute(
            "SELECT status FROM plan_approval_tickets WHERE ticket_id = ?",
            (ticket.ticket_id,)
        )
        row = await cursor.fetchone()
        assert row[0] == "executing"


@pytest.mark.asyncio
async def test_reapproving_executing_or_succeeded_ticket_fails(isolated_reproduction_db):
    """
    验证状态机不可逆性：正处于 executing 或 succeeded 的 Ticket 不能被重新批准
    """
    args = {"novel_id": "9999", "name": "状态流转角色"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_state_test",
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        arguments=args,
    )
    plan_approval_service.approve_ticket(ticket.ticket_id)
    ok_cons, err_cons, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task_state_test",
        plan_version="v1",
        arguments=args,
    )
    assert ok_cons is True
    # 当前已是 executing
    t_exec = plan_approval_service.get_ticket(ticket.ticket_id)
    assert t_exec.status == "executing"

    # 尝试再次批准：必须失败
    re_approve_ok, err = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert re_approve_ok is False
    assert "禁止再次批准" in err or "不可被批准" in err

    # 标记成功后再次尝试批准：也必须失败
    plan_approval_service.mark_succeeded(ticket.ticket_id)
    re_approve_ok2, err2 = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert re_approve_ok2 is False
    assert "禁止再次批准" in err2 or "不可被批准" in err2


@pytest.mark.asyncio
async def test_ticket_context_binding_mismatch(isolated_reproduction_db):
    """
    验证 P1-1:
    Ticket 绑定了 task_id 与 plan_version，如果调用时上下文不一致，坚决拒绝执行。
    """
    args = {"novel_id": "9999", "name": "上下文绑定角色"}
    ticket = plan_approval_service.create_ticket(
        task_id="task_ctx_001",
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        arguments=args,
        plan_version="v1",
    )
    plan_approval_service.approve_ticket(ticket.ticket_id)

    # 1. task_id 不匹配
    res1, _, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task_ctx_DIFFERENT",
        plan_version="v1",
        arguments=args,
    )
    assert res1 is False

    # 2. plan_version 不匹配
    res2, _, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task_ctx_001",
        plan_version="v2",
        arguments=args,
    )
    assert res2 is False

    # 3. novel_id 不匹配
    res3, _, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step_1",
        tool_name="character.create",
        novel_id="8888",
        task_id="task_ctx_001",
        plan_version="v1",
        arguments=args,
    )
    assert res3 is False


@pytest.mark.asyncio
async def test_autonomous_whitelist_empty_allowed_tools_blocks_write(isolated_reproduction_db):
    """
    复现与验证 P0-3:
    当 ctx.allowed_tools = set() 时，哪怕系统配置了 autonomous_whitelist，
    也不得越权自动放行写工具！
    """
    # 写入极速自主模式，但 plan_approval_enforced=False，并将 character.create 加入白名单
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({
                "mutation_gate_mode": "autonomous_whitelist",
                "plan_approval_enforced": False,
                "audit_logging_enabled": True,
                "allow_terminal": False,
                "autonomous_whitelist": ["character.create"]
            }), "security")
        )
        await db.commit()

    # 构造 ctx 限制 allowed_tools 为空集合
    mock_ctx = MagicMock()
    mock_ctx.allowed_tools = set()  # 明确限制可用工具为空
    mock_ctx.session_type = SessionType.CREATIVE

    auth = authorize_tool(
        "character.create",
        mock_ctx,
        channel=Channel.STREAM,
        registry=AgentToolRegistry,
    )
    # 当 allowed_tools 为空集合且没有 character.create 时，绝不可直接 EXECUTE 放行
    assert auth.action != AuthAction.EXECUTE
    assert auth.action in (AuthAction.CONFIRM_SSE, AuthAction.DENY)


@pytest.mark.asyncio
async def test_autonomous_whitelist_plan_approval_enforced_blocks_auto_execute(isolated_reproduction_db):
    """
    复现与验证 P0-3:
    当用户开启了「任务规划自动挂起 (plan_approval_enforced=True)」时，
    即使工具在 autonomous_whitelist 中，execute_agent_plan_step 也必须签发 Ticket 挂起，
    严禁直接静默落库！
    """
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({
                "mutation_gate_mode": "autonomous_whitelist",
                "plan_approval_enforced": True,  # 开启安全挂起
                "audit_logging_enabled": True,
                "allow_terminal": False,
                "autonomous_whitelist": ["character.create"]
            }), "security")
        )
        await db.commit()

    step_obj = {
        "id": "step-1",
        "title": "起草核心档案与能力金手指设定",
        "description": "创建主角",
        "targetDomain": "character",
        "toolCallName": "character.create",
    }
    save_plan_version("task_auto_block", "创建主角", [step_obj], novel_id="9999")

    # 执行该步骤，未传入 approval_ticket_id
    with patch("app.core.llm_helper.call_llm", return_value="姓名: 萧炎\n性格: 坚韧不拔"):
        res = await execute_agent_plan_step(
            step_id="step-1",
            step=step_obj,
            goal="创建主角",
            novel_id="9999",
            task_id="task_auto_block",
            plan_version="v1",
            approval_ticket_id=None,
        )
    # 因为 plan_approval_enforced=True，必须拦截并返回 require_approval
    assert res["status"] == "pending_approval"
    assert res.get("require_approval") is True
    assert "approval_ticket" in res


@pytest.mark.asyncio
async def test_autonomous_whitelist_relaxed_auto_executes(isolated_reproduction_db):
    """
    验证 P0-3:
    当 mutation_gate_mode == 'autonomous_whitelist' 且 plan_approval_enforced == False
    且工具在用户配置的 autonomous_whitelist 中时，允许自主落库。
    """
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({
                "mutation_gate_mode": "autonomous_whitelist",
                "plan_approval_enforced": False,  # 关闭挂起，允许自主放行
                "audit_logging_enabled": True,
                "allow_terminal": False,
                "autonomous_whitelist": ["character.create"]
            }), "security")
        )
        await db.commit()

    step_obj = {
        "id": "step-1",
        "title": "起草核心档案与能力金手指设定",
        "description": "创建主角",
        "targetDomain": "character",
        "toolCallName": "character.create",
    }
    save_plan_version("task_auto_allow", "创建主角", [step_obj], novel_id="9999")

    with patch("app.core.llm_helper.call_llm", return_value="姓名: 牧尘\n性格: 沉着冷静"):
        res = await execute_agent_plan_step(
            step_id="step-1",
            step=step_obj,
            goal="创建主角",
            novel_id="9999",
            task_id="task_auto_allow",
            plan_version="v1",
            approval_ticket_id=None,
        )
    assert res["success"] is True
    assert res["status"] == "completed"
    assert "已通过自主白名单自动完成持久化入库" in res["resultSummary"]

    # 验证真实写入了临时数据库中的 characters 表
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        cursor = await db.execute("SELECT name FROM characters WHERE novel_id = '9999'")
        rows = await cursor.fetchall()
        assert len(rows) >= 1
        assert rows[0][0] == "牧尘"


@pytest.mark.asyncio
async def test_terminal_enforcement_stream_and_blocking_consistency(isolated_reproduction_db):
    """
    复现与验证 P0-4:
    terminal 工具的权限在 STREAM 与 BLOCKING 通道中必须具备语义一致性：
    1. allow_terminal=False 时，两通道均返回 DENY；
    2. allow_terminal=True 时，STREAM 通道返回 CONFIRM_SSE，BLOCKING 通道返回 CONFIRM_TRUST_DIALOG，
       绝不静默放行或单侧拒绝。
    """
    # 1. 默认状态：allow_terminal=False
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({
                "mutation_gate_mode": "always_ask",
                "allow_terminal": False,
            }), "security")
        )
        await db.commit()

    ctx_stream = MagicMock(session_type=SessionType.CREATIVE, allowed_tools=None)
    ctx_blocking = MagicMock(session_type=SessionType.CREATIVE, allowed_tools=None)

    auth_stream_deny = authorize_tool("terminal", ctx_stream, channel=Channel.STREAM, registry=AgentToolRegistry)
    auth_blocking_deny = authorize_tool("terminal", ctx_blocking, channel=Channel.BLOCKING, registry=AgentToolRegistry)

    assert auth_stream_deny.action == AuthAction.DENY
    assert auth_blocking_deny.action == AuthAction.DENY

    # 2. 开启终端：allow_terminal=True
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({
                "mutation_gate_mode": "always_ask",
                "allow_terminal": True,
            }), "security")
        )
        await db.commit()

    auth_stream_confirm = authorize_tool("terminal", ctx_stream, channel=Channel.STREAM, registry=AgentToolRegistry)
    auth_blocking_confirm = authorize_tool("terminal", ctx_blocking, channel=Channel.BLOCKING, registry=AgentToolRegistry)

    assert auth_stream_confirm.action == AuthAction.CONFIRM_SSE
    assert auth_blocking_confirm.action == AuthAction.CONFIRM_TRUST_DIALOG


@pytest.mark.asyncio
async def test_skill_api_three_state_semantics(isolated_reproduction_db):
    """
    复现与验证 P1-2:
    Skill 激活的三态语义：
    1. active_skill_ids 为 None (未配置) 时，list_all_skills 返回 is_configured=False，所有技能 active=True；
    2. 未配置状态下 toggle 某一个技能为 False，系统自动以全量技能为基底，仅将该技能剔除，绝不把所有其他技能全部置为关闭！
    3. 明确配置为 [] 时，所有技能 active=False。
    """
    # 1. 初始未配置
    init_res = await get_active_skills()
    assert init_res["code"] == 0
    assert init_res["data"]["is_configured"] is False
    assert init_res["data"]["active_skill_ids"] is None

    list_init = await list_all_skills()
    assert list_init["code"] == 0
    assert list_init["data"]["is_configured"] is False
    all_skills = list_init["data"]["skills"]
    assert len(all_skills) >= 6
    assert all(s["active"] is True for s in all_skills)

    # 2. 在未配置状态下，只关闭 continuation_master
    toggle_res = await toggle_skill_active("continuation_master", active=False)
    assert toggle_res["code"] == 0
    assert "continuation_master" not in toggle_res["data"]["active_skill_ids"]
    # 关键防漂移断言：其他技能必须仍然全部处于 active 列表中！
    # T-335：列表已按 id 去重（此前每个技能被追加两次，306 行 / 154 个 id），
    # 这里改用精确集合比对，并要求列表本身每个 id 只出现一次——不再依赖
    # 「总数-1」这种会被重复行带偏的算术。
    listed_ids = {s["id"] for s in all_skills}
    assert len(all_skills) == len(listed_ids), "技能列表出现重复 id（面板会看到重复行）"
    assert set(toggle_res["data"]["active_skill_ids"]) == listed_ids - {"continuation_master"}
    assert len(toggle_res["data"]["active_skill_ids"]) == len(listed_ids) - 1
    assert "polishing_expert" in toggle_res["data"]["active_skill_ids"]
    assert "plot_analyst" in toggle_res["data"]["active_skill_ids"]

    # 3. 明确全禁用 active_skill_ids = []
    set_res = await set_active_skills(ActiveSkillsRequest(skill_ids=[]))
    assert set_res["code"] == 0

    list_disabled = await list_all_skills()
    assert list_disabled["code"] == 0
    assert list_disabled["data"]["is_configured"] is True
    assert all(s["active"] is False for s in list_disabled["data"]["skills"])


@pytest.mark.asyncio
async def test_agent_security_policy_request_whitelist_validation(isolated_reproduction_db):
    """
    验证 AgentSecurityPolicyRequest 能够持久化 autonomous_whitelist，
    且对非合规/只读工具做严格安全校验与剥离。
    """
    # 正常提交 WRITE 工具
    req = AgentSecurityPolicyRequest(
        mutation_gate_mode="autonomous_whitelist",
        plan_approval_enforced=False,
        audit_logging_enabled=True,
        allow_terminal=False,
        autonomous_whitelist=["character.create", "outline.create"]
    )
    res = await update_agent_security_policy(req)
    assert res["code"] == 0
    assert set(res["data"]["autonomous_whitelist"]) == {"character.create", "outline.create"}

    # 回查策略
    cur_res = await get_agent_security_policy()
    assert cur_res["code"] == 0
    cur_policy = cur_res["data"]
    assert cur_policy["mutation_gate_mode"] == "autonomous_whitelist"
    assert "character.create" in cur_policy["autonomous_whitelist"]

    # 提交只读工具或伪造工具进白名单：系统必须严格剥离过滤，绝不放行
    invalid_req = AgentSecurityPolicyRequest(
        mutation_gate_mode="autonomous_whitelist",
        autonomous_whitelist=["file_read", "non_existent_tool"]
    )
    res_filtered = await update_agent_security_policy(invalid_req)
    assert res_filtered["code"] == 0
    # 非法与只读工具被过滤，返回空列表
    assert res_filtered["data"]["autonomous_whitelist"] == []


@pytest.mark.asyncio
async def test_ticket_task_id_omission_strictly_rejected(isolated_reproduction_db):
    """
    复现与验证 P0-1 (第四轮):
    Ticket 绑定 task_id 后，调用方绝不允许通过省略 task_id (None 或 空字符串) 绕过校验！
    """
    ticket = plan_approval_service.create_ticket(
        step_id="step-ctx-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "任务绑定测试角色"},
        novel_id="9999",
        task_id="task-SEC-A",
        plan_version="v1",
    )
    ok_appr, _ = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok_appr is True

    # 1. 企图通过 task_id=None 绕过校验：坚决拒绝！
    ok_none, err_none, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ctx-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "任务绑定测试角色"},
        novel_id="9999",
        task_id=None,
        plan_version="v1",
    )
    assert ok_none is False
    assert "缺失任务上下文" in err_none or "为空" in err_none
    assert plan_approval_service.get_ticket(ticket.ticket_id).status == "approved"

    # 2. 企图通过 task_id="" (空串) 绕过校验：坚决拒绝！
    ok_empty, err_empty, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ctx-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "任务绑定测试角色"},
        novel_id="9999",
        task_id="",
        plan_version="v1",
    )
    assert ok_empty is False
    assert "缺失任务上下文" in err_empty

    # 3. 传入错误的 task_id="task-SEC-B"：坚决拒绝跨任务串号！
    ok_wrong, err_wrong, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ctx-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "任务绑定测试角色"},
        novel_id="9999",
        task_id="task-SEC-B",
        plan_version="v1",
    )
    assert ok_wrong is False
    assert "不一致" in err_wrong or "不符" in err_wrong

    # 4. 传入完全匹配的 task_id="task-SEC-A"：合法通过并原子转入 executing！
    ok_valid, err_valid, consumed = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ctx-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "任务绑定测试角色"},
        novel_id="9999",
        task_id="task-SEC-A",
        plan_version="v1",
    )
    assert ok_valid is True
    assert err_valid is None
    assert consumed.status == "executing"


@pytest.mark.asyncio
async def test_ticket_plan_version_and_novel_id_strictly_enforced(isolated_reproduction_db):
    """
    验证计划版本 plan_version 与作品 ID novel_id 的强绑定防绕过：
    1. 缺少 plan_version 拒绝；
    2. plan_version 错误拒绝；
    3. novel_id 缺少或错误拒绝。
    """
    ticket = plan_approval_service.create_ticket(
        step_id="step-ver-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "版本作品校验角色"},
        novel_id="9999",
        task_id="task-VER-1",
        plan_version="v2.5",
    )
    ok_appr, _ = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok_appr is True

    # 1. 缺少 plan_version
    ok1, err1, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ver-1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task-VER-1",
        plan_version="",
    )
    assert ok1 is False
    assert "缺失版本参数" in err1

    # 2. plan_version 错误
    ok2, err2, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ver-1",
        tool_name="character.create",
        novel_id="9999",
        task_id="task-VER-1",
        plan_version="v1",
    )
    assert ok2 is False
    assert "不符" in err2 or "失效" in err2

    # 3. 错误 novel_id
    ok3, err3, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-ver-1",
        tool_name="character.create",
        novel_id="8888",
        task_id="task-VER-1",
        plan_version="v2.5",
    )
    assert ok3 is False
    assert "不符" in err3


@pytest.mark.asyncio
async def test_plan_version_real_increment_and_outdated_invalidation(isolated_reproduction_db):
    """
    验证真实版本递增机制与旧版本步骤/凭据的主动失效：
    1. 计划更新时 plan_version 真实递增 (v1 -> v2)；
    2. 旧版本步骤向后端执行时，被规划版本活性门禁直接拦截。
    """
    plan_id = "test-plan-ver-sync"
    with patch("app.core.llm_helper.call_llm", AsyncMock(side_effect=RuntimeError("LLM test fallback"))):
        p1 = await generate_agent_plan("第一版计划任务", plan_id=plan_id)
        assert p1["plan_version"] == "v1"

        p2 = await generate_agent_plan("修订版计划任务", plan_id=plan_id)
        assert p2["plan_version"] == "v2"

    # 使用旧版 v1 提交执行请求：系统必须识别出该任务已演进到 v2，直接失效拦截
    step_old = {
        "id": "step-1",
        "title": "旧版步骤",
        "toolCallName": "character.create",
        "targetDomain": "character",
        "task_id": plan_id,
        "plan_version": "v1",
    }
    res = await execute_agent_plan_step(
        step_id="step-1",
        step=step_old,
        goal="执行旧版步骤",
        task_id=plan_id,
        plan_version="v1",
    )
    assert res["success"] is False
    assert "规划版本已过期" in res["error"]
    assert "最新计划版本" in res["error"]


@pytest.mark.asyncio
async def test_skill_api_db_failure_fail_closed(isolated_reproduction_db):
    """
    复现与验证 P1 (第四轮):
    当技能配置存储数据库异常/不可用时：
    1. list_all_skills 必须返回 code=500，所有技能 active=False (fail-closed)，绝不放行默认全部启用！
    2. get_active_skills 必须返回 code=500，status=CONFIG_READ_ERROR，不吞掉异常为 is_configured=False。
    """
    with patch("app.core.database.get_standalone_db", side_effect=RuntimeError("模拟数据库连接崩溃")):
        # 1. 列表接口
        res_list = await list_all_skills()
        assert res_list["code"] == 500
        assert res_list["data"]["status"] == "CONFIG_READ_ERROR"
        assert res_list["data"]["is_configured"] is None
        # 核心安全红线断言：所有技能在数据库故障时必须全部为 active=False
        assert all(s["active"] is False for s in res_list["data"]["skills"])

        # 2. 激活状态接口
        res_active = await get_active_skills()
        assert res_active["code"] == 500
        assert res_active["data"]["status"] == "CONFIG_READ_ERROR"
        assert res_active["data"]["is_configured"] is None
        assert res_active["data"]["active_skill_ids"] == []


@pytest.mark.asyncio
async def test_skill_corrupt_json_fail_closed(isolated_reproduction_db):
    """
    验证 settings 表中 active_skill_ids 出现损坏 JSON 时，系统采取 fail-closed 拦截并报告 500
    """
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES ('active_skill_ids', '{corrupt json', 'skill')"
        )
        await db.commit()

    res_list = await list_all_skills()
    assert res_list["code"] == 500
    assert res_list["data"]["status"] == "CONFIG_READ_ERROR"
    assert all(s["active"] is False for s in res_list["data"]["skills"])


@pytest.mark.asyncio
async def test_prompt_layer_assembler_db_failure_fail_closed(isolated_reproduction_db):
    """
    验证 PromptLayerAssembler / SkillContextLoader 在数据库异常时的 fail-closed 防线：
    1. Level 1 过滤在数据库故障时清空技能元数据 (metadata_list=[])，杜绝未经授权的技能提示词被加载；
    2. Level 2 正文加载在数据库故障时返回明确的安全错误提示，拒绝加载正文。
    """
    from app.core.prompt_layer_assembler import SkillContextLoader
    loader = SkillContextLoader()

    with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("模拟持久层磁盘锁死")):
        # 1. Level 1 fail-closed
        meta = loader.load_level1_metadata()
        assert meta == []

        # 2. Level 2 fail-closed
        doc = loader.load_level2_full_doc("polishing_expert")
        assert "【技能加载失败】" in doc
        assert "为保障安全已暂停加载" in doc


@pytest.mark.asyncio
async def test_ticket_persistence_failure_paths(isolated_reproduction_db):
    """
    复现与验证 P1 (第四轮):
    验证 mark_succeeded / mark_failed 真实检查数据库受影响行数与异常传递：
    1. 数据库断开时，明确返回 (False, err)；
    2. 受影响行数为 0 时，明确返回 (False, err)，严禁仅修改内存状态；
    3. 业务工具已成功执行但 Ticket 持久化失败时，返回 partial_success_persistence_failed。
    """
    # 1. DB 不可用时 mark_succeeded 返回失败
    with patch.object(plan_approval_service, "_get_db_conn", return_value=None):
        ok_succ, err_succ = plan_approval_service.mark_succeeded("appr-nonexistent")
        assert ok_succ is False
        assert "持久层不可用" in err_succ

        ok_fail, err_fail = plan_approval_service.mark_failed("appr-nonexistent", "测试错误")
        assert ok_fail is False
        assert "持久层不可用" in err_fail

    # 2. Ticket 状态非 executing (例如未进入执行态) 时，mark_succeeded 无法更新行，返回失败
    ticket = plan_approval_service.create_ticket(
        step_id="step-persist-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "持久化测试角色"},
        novel_id="9999",
        task_id="task-PST-1",
        plan_version="v1",
    )
    # ticket 当前为 pending 态，直接调 mark_succeeded 必然 rowcount=0
    ok_zero, err_zero = plan_approval_service.mark_succeeded(ticket.ticket_id)
    assert ok_zero is False
    assert "受影响行数" in err_zero or "异常" in err_zero
    # 内存状态绝不被篡改为 succeeded
    assert plan_approval_service.get_ticket(ticket.ticket_id).status == "pending"

    # 3. 模拟业务工具已入库但 mark_succeeded 数据库写入失败的完整编排返回
    ok_appr, _ = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok_appr is True

    step_pst = {
        "id": "step-persist-1",
        "title": "持久化异常测试步骤",
        "toolCallName": "character.create",
        "targetDomain": "character",
        "task_id": "task-PST-1",
        "plan_version": "v1",
    }
    save_plan_version("task-PST-1", "测试持久化失败路径", [step_pst], novel_id="9999")

    with patch.object(plan_approval_service, "mark_succeeded", return_value=(False, "模拟数据库锁超时")):
        res_exec = await execute_agent_plan_step(
            step_id="step-persist-1",
            step=step_pst,
            goal="测试持久化失败路径",
            novel_id="9999",
            approval_ticket_id=ticket.ticket_id,
            task_id="task-PST-1",
            plan_version="v1",
        )
        assert res_exec["status"] == "partial_success_persistence_failed"
        assert res_exec["businessExecuted"] is True
        assert res_exec["persistenceSuccess"] is False
        assert "请勿重复执行写操作" in res_exec["error"]


@pytest.mark.asyncio
async def test_plan_version_persistence_across_restart(isolated_reproduction_db):
    """
    验证 P0 (第五轮):
    1. 计划版本持久化落入 SQLite 表 agent_plan_versions；
    2. 进程重启模拟（内存缓存清空）：依然能从 SQLite 中读取最新计划版本；
    3. 计划递增为 v2 后，即使进程重启，v1 签发的 Ticket 在验证消费时依然被严格识别为过期失效。
    """
    from app.services.agent_plan_service import save_plan_version, get_plan_version_record

    task_id = "task-PERSIST-RESTART-001"
    steps_v1 = [
        {"id": "step-1", "stepNumber": 1, "title": "建立人设", "targetDomain": "character", "toolCallName": "character.create"},
        {"id": "step-2", "stepNumber": 2, "title": "起草大纲", "targetDomain": "novel", "toolCallName": "outline.create"},
    ]

    # 1. 保存 v1 规划到 SQLite
    ver1, hash1 = save_plan_version(task_id, "完成世界观与人设", steps_v1, novel_id="9999")
    assert ver1 == "v1"
    assert len(hash1) == 64

    # 验证 SQLite 表 agent_plan_versions 中真实存在
    rec1 = get_plan_version_record(task_id)
    assert rec1 is not None
    assert rec1["current_version"] == "v1"
    assert rec1["version_counter"] == 1
    assert rec1["snapshot_hash"] == hash1

    # 2. 为 v1 的 step-1 签发审批凭据并批准
    ticket_v1 = plan_approval_service.create_ticket(
        step_id="step-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "版本隔离测试角色"},
        novel_id="9999",
        task_id=task_id,
        plan_version="v1",
    )
    ok_appr, _ = plan_approval_service.approve_ticket(ticket_v1.ticket_id)
    assert ok_appr is True

    # 3. 计划发生变更，产生 v2 版本（持久化递增）
    steps_v2 = [
        {"id": "step-1", "stepNumber": 1, "title": "重构人设", "targetDomain": "character", "toolCallName": "character.create"},
        {"id": "step-2", "stepNumber": 2, "title": "起草细纲", "targetDomain": "novel", "toolCallName": "outline.create"},
    ]
    ver2, hash2 = save_plan_version(task_id, "重构世界观与人设", steps_v2, novel_id="9999")
    assert ver2 == "v2"
    assert hash2 != hash1

    # 4. 模拟进程重启：清空内存中所有已缓存凭据
    plan_approval_service._tickets.clear()

    # 重启后从 SQLite 读取最新记录验证
    rec2 = get_plan_version_record(task_id)
    assert rec2["current_version"] == "v2"
    assert rec2["version_counter"] == 2

    # 5. 跨进程/重启后，调用方若尝试凭旧凭证 ticket_v1 (v1) 进行消费执行，必须被持久层版本活性严格拦截！
    valid, err_msg, consumed = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket_v1.ticket_id,
        step_id="step-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "版本隔离测试角色"},
        novel_id="9999",
        task_id=task_id,
        plan_version="v1",  # 试图执行旧版本
    )
    assert valid is False
    assert consumed is None
    assert "规划版本已过期" in err_msg or "规划版本已变更" in err_msg


@pytest.mark.asyncio
async def test_execute_agent_plan_step_strictly_rejects_missing_context(isolated_reproduction_db):
    """
    验证 P0 (第五轮):
    execute_agent_plan_step 显式拒绝缺失 task_id 或缺失 plan_version 的请求，绝不默认填补 'v1' 或放行。
    """
    step = {
        "id": "step-1",
        "title": "测试步骤",
        "targetDomain": "generic",
        "toolCallName": "generic_tool",
    }

    # 1. 缺失 task_id
    res_no_task = await execute_agent_plan_step(
        step_id="step-1",
        step=step,
        goal="测试缺失 task_id",
        task_id="",
        plan_version="v1",
    )
    assert res_no_task["success"] is False
    assert res_no_task["status"] == "failed"
    assert "缺少必需的任务上下文标识" in res_no_task["error"]

    # 2. 缺失 plan_version
    res_no_ver = await execute_agent_plan_step(
        step_id="step-1",
        step=step,
        goal="测试缺失 plan_version",
        task_id="task-CTX-1",
        plan_version="",
    )
    assert res_no_ver["success"] is False
    assert res_no_ver["status"] == "failed"
    assert "缺少必需的计划版本标识" in res_no_ver["error"]


@pytest.mark.asyncio
async def test_execute_agent_plan_step_rejects_spoofed_steps(isolated_reproduction_db):
    """
    验证 P0 (第五轮):
    步骤合法性门禁：客户端传入伪造或篡改的 step_id (未包含在当前持久化规划记录中) 时，严格拦截。
    """
    from app.services.agent_plan_service import save_plan_version

    task_id = "task-SPOOF-001"
    legal_steps = [
        {"id": "step-legit-1", "stepNumber": 1, "title": "正规步骤1", "targetDomain": "novel", "toolCallName": "outline.create"},
    ]
    ver, _ = save_plan_version(task_id, "正规规划", legal_steps, novel_id="9999")

    # 传入不在 legal_steps 中的外部伪造步骤 ID
    res_spoof = await execute_agent_plan_step(
        step_id="step-malicious-attack-999",
        step={
            "id": "step-malicious-attack-999",
            "title": "伪造步骤",
            "targetDomain": "novel",
            "toolCallName": "outline.create",
            "task_id": task_id,
            "plan_version": ver,
        },
        goal="测试伪造步骤注入",
        novel_id="9999",
        task_id=task_id,
        plan_version=ver,
    )
    assert res_spoof["success"] is False
    assert res_spoof["status"] == "failed"
    assert "步骤非法拦截" in res_spoof["error"]


@pytest.mark.asyncio
async def test_plan_tool_execution_routes_through_unified_agent_runtime(isolated_reproduction_db):
    """
    验证 P0 (第五轮):
    Plan Mode 中写工具执行（已批准 Ticket 路径）严格接入统一 Agent 运行时 (Agent Runtime)：
    1. 经过 authorize_tool() 授权检查；
    2. 经过 execute_and_audit() 落地执行；
    3. 写入操作经过持久层重读核对 (_verify_write_result)；
    4. 沉淀至 tool_audit_log 审计表，且包含正确 permission_level 与执行耗时。
    """
    from app.services.agent_plan_service import save_plan_version

    task_id = "task-RUNTIME-EXEC-001"
    steps = [
        {"id": "step-1", "stepNumber": 1, "title": "创建测试角色", "targetDomain": "character", "toolCallName": "character.create"},
    ]
    ver, _ = save_plan_version(task_id, "创建角色", steps, novel_id="9999")

    ticket = plan_approval_service.create_ticket(
        step_id="step-1",
        tool_name="character.create",
        arguments={"novel_id": "9999", "name": "运行时统一角色", "description": "由Agent统一运行时创建"},
        novel_id="9999",
        task_id=task_id,
        plan_version=ver,
    )
    ok_appr, _ = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok_appr is True

    res = await execute_agent_plan_step(
        step_id="step-1",
        step={
            "id": "step-1",
            "title": "创建测试角色",
            "toolCallName": "character.create",
            "targetDomain": "character",
            "task_id": task_id,
            "plan_version": ver,
        },
        goal="测试统一运行时执行",
        novel_id="9999",
        approval_ticket_id=ticket.ticket_id,
        task_id=task_id,
        plan_version=ver,
    )
    assert res["success"] is True
    assert res["status"] == "completed"
    assert "已入库回执" in res["artifact"]["title"]

    # 验证审计表 tool_audit_log 中沉淀了此条记录
    async with aiosqlite.connect(str(isolated_reproduction_db)) as db:
        cursor = await db.execute(
            "SELECT tool_name, permission_level, success, novel_id FROM tool_audit_log WHERE tool_name = 'character.create'"
        )
        audit_rows = await cursor.fetchall()
        assert len(audit_rows) >= 1
        last_row = audit_rows[-1]
        assert last_row[0] == "character.create"
        assert last_row[1] == "WRITE"
        assert last_row[2] == 1
        assert str(last_row[3]) == "9999"


@pytest.mark.asyncio
async def test_plan_autonomous_whitelist_routes_through_unified_agent_runtime(isolated_reproduction_db):
    """
    验证 P0 (第五轮):
    Plan Mode 中极速自主白名单模式严格接入统一 Agent 运行时：
    1. 当策略开启 autonomous_whitelist 且 plan_approval_enforced=False 且工具在白名单时，
       调用 authorize_tool() 返回 EXECUTE (autonomous_whitelist_allowed)；
    2. 经 execute_and_audit() 完成落库与审计；
    3. 若白名单未包含该工具，则严禁自主落库，转为签发待审批 Ticket (pending_approval)。
    """
    from app.services.agent_plan_service import save_plan_version

    task_id = "task-AUTO-WL-001"
    steps = [
        {"id": "step-1", "stepNumber": 1, "title": "创建世界观", "targetDomain": "world", "toolCallName": "world_setting.create"},
    ]
    ver, _ = save_plan_version(task_id, "自主白名单", steps, novel_id="9999")

    # 1. 策略配置：autonomous_whitelist 包含 world_setting.create，且 plan_approval_enforced=False
    policy_req = AgentSecurityPolicyRequest(
        mutation_gate_mode="autonomous_whitelist",
        plan_approval_enforced=False,
        audit_logging_enabled=True,
        allow_terminal=False,
        autonomous_whitelist=["world_setting.create"],
    )
    await update_agent_security_policy(policy_req)

    # 注册临时 mock 工具以保证执行
    async def mock_world_tool(name="法则", category="power_system", description="", novel_id=None):
        return {"success": True, "id": 888, "data": {"name": name}}

    AgentToolRegistry.register_tool(
        name="world_setting.create",
        description="创建世界观设定",
        func=mock_world_tool,
        permission_level="WRITE",
        schema={"type": "object", "properties": {"novel_id": {"type": "integer"}}},
        category="creative"
    )

    try:
        with patch("app.core.llm_helper.call_llm", AsyncMock(return_value="```json_action\n{\"name\": \"法则\", \"category\": \"power_system\", \"description\": \"法则说明\"}\n```")):
            # 执行步骤：由于在白名单中，自动通过统一运行时执行落库
            res_auto = await execute_agent_plan_step(
                step_id="step-1",
                step={
                    "id": "step-1",
                    "title": "创建世界观",
                    "toolCallName": "world_setting.create",
                    "targetDomain": "world",
                    "task_id": task_id,
                    "plan_version": ver,
                },
                goal="设定世界观法则",
                novel_id="9999",
                task_id=task_id,
                plan_version=ver,
            )
            assert res_auto["success"] is True
            assert res_auto["status"] == "completed"
            assert "自主白名单自动完成持久化入库" in res_auto["resultSummary"]

            # 2. 当工具不在白名单中时（例如 character.create），严禁自动执行，转为 pending_approval 签发 Ticket
            steps2 = [
                {"id": "step-1", "stepNumber": 1, "title": "创建角色", "targetDomain": "character", "toolCallName": "character.create"},
            ]
            ver_b, _ = save_plan_version("task-AUTO-WL-002", "不可自主工具", steps2, novel_id="9999")
            res_gate = await execute_agent_plan_step(
                step_id="step-1",
                step={
                    "id": "step-1",
                    "title": "创建角色",
                    "toolCallName": "character.create",
                    "targetDomain": "character",
                    "task_id": "task-AUTO-WL-002",
                    "plan_version": ver_b,
                },
                goal="设定角色",
                novel_id="9999",
                task_id="task-AUTO-WL-002",
                plan_version=ver_b,
            )
            assert res_gate["status"] == "pending_approval"
            assert res_gate["require_approval"] is True
            assert "approval_ticket" in res_gate
    finally:
        AgentToolRegistry.unregister_tool("world_setting.create")



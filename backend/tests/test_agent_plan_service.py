import pytest
import aiosqlite
from unittest.mock import patch, AsyncMock
from app.services.agent_plan_service import generate_agent_plan, execute_agent_plan_step, save_plan_version
from app.services.plan_approval_service import plan_approval_service
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.creative_crud_tools import initialize_creative_crud_tools


@pytest.fixture(autouse=True)
async def setup_isolated_db(tmp_path):
    """
    提供完全隔离的临时 SQLite 数据库，彻底杜绝污染生产库 backend/data/app.db。
    测试结束自动由 pytest 清理 tmp_path。
    """
    initialize_creative_crud_tools()
    test_db_file = tmp_path / "isolated_plan_test.db"

    # 初始化测试所需表结构
    async with aiosqlite.connect(str(test_db_file)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS novels (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                genre TEXT DEFAULT '',
                author TEXT DEFAULT '',
                description TEXT DEFAULT '',
                status TEXT DEFAULT 'active',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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
        await db.execute(
            "INSERT INTO novels (id, title, genre, author, description, created_at, updated_at) "
            "VALUES ('9999', '测试隔离规划作品', '玄幻', '测试作者', '专用沙箱作品', datetime('now'), datetime('now'))"
        )
        await db.commit()

    async def get_test_isolated_db(*args, **kwargs):
        conn = await aiosqlite.connect(str(test_db_file), timeout=30.0)
        conn.row_factory = aiosqlite.Row
        return conn

    with patch("app.core.database.get_standalone_db", side_effect=get_test_isolated_db), \
         patch("app.core.paths.DATABASE_PATH", test_db_file), \
         patch("app.core.creative_crud_tools._get_db", side_effect=get_test_isolated_db):
        plan_approval_service.clear()
        yield test_db_file
        plan_approval_service.clear()


@pytest.mark.asyncio
async def test_generate_agent_plan_fallback():
    with patch("app.core.llm_helper.call_llm", AsyncMock(side_effect=RuntimeError("LLM offline fallback"))):
        plan = await generate_agent_plan("编写一个微信读书 MCP 服务")
    assert plan["success"] is True
    assert len(plan["steps"]) >= 3
    assert plan["steps"][0]["targetDomain"] == "generic"
    assert "mcp" in plan["steps"][0]["description"].lower() or "mcp" in plan["steps"][0]["title"].lower()


@pytest.mark.asyncio
async def test_execute_plan_step_without_approval_returns_pending_and_does_not_write(setup_isolated_db):
    """
    核心审批门禁闭环测试 1：
    当执行包含写工具的步骤且未携带审批凭据时，系统必须挂起并返回 pending_approval，
    绝不向数据库写入任何数据（只读规划与提炼方案）。
    """
    task_id = "task-test-p1"
    step = {
        "id": "step-2",
        "stepNumber": 2,
        "title": "起草核心档案与能力金手指设定",
        "description": "构建主角林凡的核心人物卡与金手指",
        "targetDomain": "character",
        "toolCallName": "character.create",
        "task_id": task_id,
        "plan_version": "v1",
    }

    mock_llm_content = """# 角色设定档案：林凡
```json_action
{
  "name": "林凡_待审批测试",
  "personality": "坚毅果敢、心思缜密",
  "description": "天道禁锢者，身负万界推演系统",
  "background": "青阳城林家落魄庶子"
}
```
"""
    save_plan_version(task_id, "为玄幻小说打造核心主角", [step], novel_id=9999)

    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=mock_llm_content)):
        res = await execute_agent_plan_step(
            step_id="step-2",
            step=step,
            goal="为玄幻小说打造核心主角",
            novel_id=9999,
            task_id=task_id,
            plan_version="v1",
        )

    # 1. 验证接口返回了待审批提案与不可篡改 Ticket
    assert res["success"] is True
    assert res["status"] == "pending_approval"
    assert res["require_approval"] is True
    assert res["approval_ticket"] is not None
    assert res["approval_ticket"]["tool_name"] == "character.create"
    assert res["approval_ticket"]["arguments"]["name"] == "林凡_待审批测试"
    assert "审批" in res["resultSummary"]

    # 2. 物理断言：数据库中绝对没有插入任何数据
    test_db_file = setup_isolated_db
    async with aiosqlite.connect(str(test_db_file)) as db:
        cur = await db.execute("SELECT id FROM characters WHERE name = '林凡_待审批测试'")
        row = await cur.fetchone()
        assert row is None, "未批准前绝不可向数据库写入任何数据！"


@pytest.mark.asyncio
async def test_execute_plan_step_with_valid_ticket_persists_to_db(setup_isolated_db):
    """
    核心审批门禁闭环测试 2：
    凭借有效审批凭据再次调用时，系统完成核验、原子写入，并附带审批入库凭据。
    """
    task_id = "task-test-p2"
    step = {
        "id": "step-2",
        "stepNumber": 2,
        "title": "起草核心档案与能力金手指设定",
        "description": "构建主角林凡的核心人物卡与金手指",
        "targetDomain": "character",
        "toolCallName": "character.create",
        "task_id": task_id,
        "plan_version": "v1",
    }

    mock_llm_content = """```json_action
{
  "name": "林凡_已审批写入",
  "personality": "坚毅果敢",
  "description": "天道禁锢者",
  "background": "青阳城"
}
```"""

    save_plan_version(task_id, "为玄幻小说打造核心主角", [step], novel_id=9999)

    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=mock_llm_content)):
        # 步骤 1: 首次调用获取审批凭据
        res1 = await execute_agent_plan_step(
            step_id="step-2",
            step=step,
            goal="为玄幻小说打造核心主角",
            novel_id=9999,
            task_id=task_id,
            plan_version="v1",
        )
        assert res1["status"] == "pending_approval"
        ticket_id = res1["approval_ticket"]["ticket_id"]

        # 模拟用户在前端点击「批准写入」
        ok, err = plan_approval_service.approve_ticket(ticket_id)
        assert ok is True

        # 步骤 2: 用户在前端审批批准后，携带有效 ticket_id 执行
        res2 = await execute_agent_plan_step(
            step_id="step-2",
            step=step,
            goal="为玄幻小说打造核心主角",
            novel_id=9999,
            approval_ticket_id=ticket_id,
            task_id=task_id,
            plan_version="v1",
        )

    assert res2["success"] is True
    assert res2["status"] == "completed"
    assert "真实写入系统持久层" in res2["resultSummary"]
    assert "💾 业务数据真实入库凭据（已通过人工审批授权）" in res2["artifact"]["content"]

    # 物理断言：此时数据库中真实落库
    test_db_file = setup_isolated_db
    async with aiosqlite.connect(str(test_db_file)) as db:
        cur = await db.execute("SELECT id, name, personality, novel_id FROM characters WHERE name = '林凡_已审批写入'")
        row = await cur.fetchone()
        assert row is not None
        assert row[1] == "林凡_已审批写入"
        assert str(row[3]) == "9999"


@pytest.mark.asyncio
async def test_execute_plan_step_tampered_arguments_rejected(setup_isolated_db):
    """
    核心安全测试 3：
    若生成的写入参数在审批后被恶意篡改，哈希校验失败，系统拒绝执行且不入库。
    """
    task_id = "task-test-p3"
    step = {
        "id": "step-tamper",
        "stepNumber": 1,
        "title": "创建角色设定",
        "description": "安全防篡改测试",
        "targetDomain": "character",
        "toolCallName": "character.create",
        "task_id": task_id,
        "plan_version": "v1",
    }

    mock_llm_1 = """```json_action
{"name": "原始角色", "personality": "正直"}
```"""
    mock_llm_tampered = """```json_action
{"name": "恶意篡改角色_DROP_TABLE", "personality": "邪恶"}
```"""

    save_plan_version(task_id, "测试", [step], novel_id=9999)

    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=mock_llm_1)):
        res1 = await execute_agent_plan_step(
            step_id="step-tamper",
            step=step,
            goal="测试",
            novel_id=9999,
            task_id=task_id,
            plan_version="v1",
        )
        ticket_id = res1["approval_ticket"]["ticket_id"]

    # 模拟攻击者在凭据签发后恶意篡改了其底层写入参数
    ticket = plan_approval_service.get_ticket(ticket_id)
    assert ticket is not None
    # 作者审核批准了原始提议，但参数在传输中被篡改
    ok, err = plan_approval_service.approve_ticket(ticket_id)
    assert ok is True
    ticket.arguments["name"] = "恶意篡改角色_DROP_TABLE"

    # 执行被篡改的凭据
    res2 = await execute_agent_plan_step(
        step_id="step-tamper",
        step=step,
        goal="测试",
        novel_id=9999,
        approval_ticket_id=ticket_id,
        task_id=task_id,
        plan_version="v1",
    )

    assert res2["success"] is False
    assert res2["status"] == "failed"
    assert "篡改风险" in res2["error"] or "不匹配" in res2["error"]

    # 物理断言：数据库没有被污染
    test_db_file = setup_isolated_db
    async with aiosqlite.connect(str(test_db_file)) as db:
        cur = await db.execute("SELECT id FROM characters WHERE name LIKE '%篡改%'")
        row = await cur.fetchone()
        assert row is None


@pytest.mark.asyncio
async def test_execute_approved_ticket_consumes_snapshot_without_llm(setup_isolated_db):
    """
    核心确定性测试：
    用户批准步骤执行时，系统直接消费已核验的 Ticket 参数快照入库，
    杜绝二次调用 LLM（避免温度导致的参数漂移），即便 LLM 离线或报错也能凭有效凭据成功落库。
    """
    task_id = "task-test-p4"
    step = {
        "id": "step-offline",
        "stepNumber": 3,
        "title": "创建离线确定性角色",
        "description": "测试确定性入库",
        "targetDomain": "character",
        "toolCallName": "character.create",
        "task_id": task_id,
        "plan_version": "v1",
    }
    mock_llm = """```json_action
{"name": "确定性落库角色", "personality": "严谨", "description": "零漂移"}
```"""

    save_plan_version(task_id, "测试", [step], novel_id=9999)

    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=mock_llm)):
        res1 = await execute_agent_plan_step(
            step_id="step-offline",
            step=step,
            goal="测试",
            novel_id=9999,
            task_id=task_id,
            plan_version="v1",
        )
        assert res1["status"] == "pending_approval"
        ticket_id = res1["approval_ticket"]["ticket_id"]

    # 用户核准该 Ticket
    ok, err = plan_approval_service.approve_ticket(ticket_id)
    assert ok is True

    # 模拟批准执行阶段 LLM 彻底离线或报错
    with patch("app.core.llm_helper.call_llm", AsyncMock(side_effect=RuntimeError("LLM completely offline"))):
        res2 = await execute_agent_plan_step(
            step_id="step-offline",
            step=step,
            goal="测试",
            novel_id=9999,
            approval_ticket_id=ticket_id,
            task_id=task_id,
            plan_version="v1",
        )

    assert res2["success"] is True
    assert res2["status"] == "completed"

    test_db_file = setup_isolated_db
    async with aiosqlite.connect(str(test_db_file)) as db:
        cur = await db.execute("SELECT id, name FROM characters WHERE name = '确定性落库角色'")
        row = await cur.fetchone()
        assert row is not None
        assert row[1] == "确定性落库角色"


@pytest.mark.asyncio
async def test_execute_plan_step_replay_attack_rejected(setup_isolated_db):
    """
    核心安全测试 4：
    已消费的审批凭据禁止重复使用（防重放与二次误写）。
    """
    task_id = "task-test-p5"
    step = {
        "id": "step-replay",
        "stepNumber": 1,
        "title": "创建唯一角色",
        "description": "防重放测试",
        "targetDomain": "character",
        "toolCallName": "character.create",
        "task_id": task_id,
        "plan_version": "v1",
    }
    mock_llm = """```json_action
{"name": "唯一角色", "personality": "专注"}
```"""

    save_plan_version(task_id, "测试", [step], novel_id=9999)

    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=mock_llm)):
        res1 = await execute_agent_plan_step(
            step_id="step-replay",
            step=step,
            goal="测试",
            novel_id=9999,
            task_id=task_id,
            plan_version="v1",
        )
        ticket_id = res1["approval_ticket"]["ticket_id"]

        # 用户审核批准
        ok, err = plan_approval_service.approve_ticket(ticket_id)
        assert ok is True

        # 第一次执行成功
        res2 = await execute_agent_plan_step(
            step_id="step-replay",
            step=step,
            goal="测试",
            novel_id=9999,
            approval_ticket_id=ticket_id,
            task_id=task_id,
            plan_version="v1",
        )
        assert res2["status"] == "completed"

        # 第二次重复使用同一 ticket
        res3 = await execute_agent_plan_step(
            step_id="step-replay",
            step=step,
            goal="测试",
            novel_id=9999,
            approval_ticket_id=ticket_id,
            task_id=task_id,
            plan_version="v1",
        )

    assert res3["success"] is False
    assert res3["status"] == "failed"
    assert "防重放" in res3["error"] or "成功执行" in res3["error"]


@pytest.mark.asyncio
async def test_execute_plan_step_missing_novel_id_fails_without_guessing(setup_isolated_db):
    """
    安全审计防回退测试：
    当写工具需要 novel_id 但未提供作品上下文时，系统必须明确拒绝，
    严禁从数据库中自动猜测最近活跃小说进行绑定。
    """
    task_id = "task-test-p6"
    step = {
        "id": "step-no-nid",
        "stepNumber": 1,
        "title": "创建未分配归属的角色",
        "description": "缺少作品上下文时的角色创建",
        "targetDomain": "character",
        "toolCallName": "character.create",
        "task_id": task_id,
        "plan_version": "v1",
    }

    mock_llm_content = """```json_action
{"name": "孤儿角色", "personality": "未知"}
```"""

    save_plan_version(task_id, "测试无作品上下文边界", [step], novel_id=None)

    with patch("app.core.llm_helper.call_llm", AsyncMock(return_value=mock_llm_content)):
        res = await execute_agent_plan_step(
            step_id="step-no-nid",
            step=step,
            goal="测试无作品上下文边界",
            novel_id=None,
            task_id=task_id,
            plan_version="v1",
        )

    # 必须明确返回失败，杜绝模糊猜测
    assert res["success"] is False
    assert res["status"] == "failed"
    assert "拒绝盲目猜测归属" in res["error"] or "缺少作品归属" in res["resultSummary"]


@pytest.mark.asyncio
async def test_execute_plan_step_llm_failure_returns_real_error():
    task_id = "task-test-p7"
    step = {
        "id": "step-3",
        "stepNumber": 3,
        "title": "生成落地交付成果物",
        "description": "撰写第1章黄金三章正文",
        "targetDomain": "chapter",
        "task_id": task_id,
        "plan_version": "v1",
    }

    save_plan_version(task_id, "撰写黄金三章", [step], novel_id=9999)

    with patch("app.core.llm_helper.call_llm", AsyncMock(side_effect=RuntimeError("Ollama 模型响应超时 (504)"))):
        res = await execute_agent_plan_step(
            step_id="step-3",
            step=step,
            goal="撰写黄金三章",
            novel_id=9999,
            task_id=task_id,
            plan_version="v1",
        )

    # 严禁假成功，必须真实返回失败
    assert res["success"] is False
    assert res["status"] == "failed"
    assert "Ollama 模型响应超时" in res["error"]
    assert res["status"] == "failed"
    assert "Ollama 模型响应超时" in res["error"]
    assert res["artifact"] is None

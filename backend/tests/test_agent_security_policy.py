import pytest
import aiosqlite
import json
from unittest.mock import patch, MagicMock
from app.core.agent_runtime import authorize_tool, AuthAction, Channel, SessionType
from app.api.settings import get_agent_security_policy
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.creative_crud_tools import initialize_creative_crud_tools, terminal_execute
from app.core.tool_audit import ToolAuditLog


@pytest.fixture(autouse=True)
async def isolated_security_db(tmp_path):
    """
    提供完全隔离的测试数据库，绝不修改生产库 backend/data/app.db。
    """
    test_db = tmp_path / "test_sec_policy.db"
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
        await db.commit()

    initialize_creative_crud_tools()

    async def get_test_db(db_name="app"):
        return await aiosqlite.connect(str(test_db))

    with patch("app.core.database.get_standalone_db", side_effect=get_test_db), \
         patch("app.core.paths.DATABASE_PATH", test_db), \
         patch("app.api.settings.get_standalone_db", side_effect=get_test_db):
        yield test_db


@pytest.mark.asyncio
async def test_read_only_mode_blocks_write_and_terminal(isolated_security_db):
    """验证只读保护沙箱模式 (read_only) 真实拦截写工具与终端指令"""
    async with aiosqlite.connect(str(isolated_security_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({"mutation_gate_mode": "read_only"}), "agent_security")
        )
        await db.commit()

    ctx = MagicMock()
    ctx.session_type = SessionType.CREATIVE

    # 1. 写操作在只读模式下应被阻断
    auth_write =  authorize_tool("character.create", ctx, channel=Channel.STREAM, registry=AgentToolRegistry)
    assert auth_write.action == AuthAction.DENY
    assert "read_only" in auth_write.reason

    # 2. 终端指令应被阻断
    auth_term = authorize_tool("terminal", ctx, channel=Channel.STREAM, registry=AgentToolRegistry)
    assert auth_term.action == AuthAction.DENY

    # 3. 读操作应正常放行
    auth_read = authorize_tool("file_read", ctx, channel=Channel.STREAM, registry=AgentToolRegistry)
    assert auth_read.action == AuthAction.EXECUTE


@pytest.mark.asyncio
async def test_autonomous_whitelist_mode_permits_mutating_tools(isolated_security_db):
    """验证极速自主模式 (autonomous_whitelist) 自动放行白名单写工具"""
    async with aiosqlite.connect(str(isolated_security_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({
                "mutation_gate_mode": "autonomous_whitelist",
                "plan_approval_enforced": False,
                "autonomous_whitelist": ["character.create"]
            }), "agent_security")
        )
        await db.commit()

    ctx = MagicMock()
    ctx.session_type = SessionType.CREATIVE
    ctx.allowed_tools = ["character.create"]

    auth = authorize_tool("character.create", ctx, channel=Channel.STREAM, registry=AgentToolRegistry)
    assert auth.action == AuthAction.EXECUTE
    assert "whitelist" in auth.reason


@pytest.mark.asyncio
async def test_terminal_allow_setting_enforcement(isolated_security_db):
    """验证 allow_terminal 开关在运行时对 terminal_execute 的真实阻断与放行"""
    # 1. 默认或 allow_terminal=False 时必须阻断
    async with aiosqlite.connect(str(isolated_security_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({"allow_terminal": False}), "agent_security")
        )
        await db.commit()

    res_blocked = await terminal_execute(command="echo safe")
    assert res_blocked["success"] is False
    assert "安全策略禁用" in res_blocked.get("error", "")

    # 2. allow_terminal=True 时允许受控执行
    async with aiosqlite.connect(str(isolated_security_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({"allow_terminal": True}), "agent_security")
        )
        await db.commit()

    with patch("subprocess.run") as mock_sub:
        mock_sub.return_value.returncode = 0
        mock_sub.return_value.stdout = "hello"
        mock_sub.return_value.stderr = ""
        res_ok = await terminal_execute(command="echo hello")
        assert res_ok["success"] is True
        assert res_ok["stdout"].strip() == "hello"


@pytest.mark.asyncio
async def test_audit_logging_enabled_setting(isolated_security_db):
    """验证 audit_logging_enabled 开关：关闭时跳过常规只读日志，但依然记录异常/安全拦截"""
    # 1. 开启审计时，记录成功
    async with aiosqlite.connect(str(isolated_security_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({"audit_logging_enabled": True}), "agent_security")
        )
        await db.commit()

    audit = ToolAuditLog()
    rec1 = await audit.record("file_read", {"path": "test.txt"}, {"content": "test"}, success=True, permission_level="READ")
    assert rec1 is True

    # 2. 关闭审计时，常规成功读取被跳过
    async with aiosqlite.connect(str(isolated_security_db)) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            ("agent_security_policy", json.dumps({"audit_logging_enabled": False}), "agent_security")
        )
        await db.commit()

    rec2 = await audit.record("file_read", {"path": "test.txt"}, {"content": "test"}, success=True, permission_level="READ")
    assert rec2 is False

    # 3. 关闭审计时，异常失败依然记录（风控保全）
    rec3 = await audit.record("character.create", {}, None, error="Security Blocked", success=False, permission_level="WRITE")
    assert rec3 is True

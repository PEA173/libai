import os
import tempfile
import pytest
import sqlite3
import aiosqlite
from pathlib import Path
from unittest.mock import patch

from app.core.paths import ROOT_DIR, DATABASE_PATH, assert_not_production_db
from app.core.database import get_db, get_standalone_db
from app.services.plan_approval_service import plan_approval_service
from app.services.agent_plan_service import _get_plan_db_conn
from app.core.tool_audit import ToolAuditLog


PROD_DB_PATH = (ROOT_DIR / "data" / "app.db").resolve()


def test_assert_not_production_db_raises_on_production_path():
    """验证：当数据库路径指向真实生产库 backend/data/app.db 时，assert_not_production_db 必须抛出 RuntimeError 阻断测试"""
    with pytest.raises(RuntimeError) as exc_info:
        assert_not_production_db(PROD_DB_PATH)
    assert "[DATABASE ISOLATION VIOLATION]" in str(exc_info.value)


@pytest.mark.asyncio
async def test_get_standalone_db_raises_if_pointed_to_production():
    """验证：若 get_standalone_db 指向生产数据库，立即抛出 RuntimeError"""
    with patch("app.core.paths.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError):
            await get_standalone_db("app")


@pytest.mark.asyncio
async def test_get_db_raises_if_pointed_to_production():
    """验证：若 get_db 依赖项指向生产数据库，立即抛出 RuntimeError"""
    with patch("app.core.paths.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError):
            async for _ in get_db("app"):
                pass


def test_plan_approval_service_get_db_conn_raises_if_pointed_to_production():
    """验证：若 plan_approval_service._get_db_conn 指向生产数据库，立即抛出 RuntimeError"""
    with patch("app.core.paths.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError):
            plan_approval_service._get_db_conn()


def test_agent_plan_service_get_plan_db_conn_raises_if_pointed_to_production():
    """验证：若 agent_plan_service._get_plan_db_conn 指向生产数据库，立即抛出 RuntimeError"""
    with patch("app.core.paths.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError):
            _get_plan_db_conn()


@pytest.mark.asyncio
async def test_connection_points_open_isolated_test_paths(tmp_path):
    """
    通过 SQLite 'PRAGMA database_list' 真实物理核验各连接入口实际打开的文件路径，
    证明它们连接的是临时测试数据库，绝对不是生产 backend/data/app.db。
    """
    test_db = tmp_path / "test_verify_isolation.db"

    # 初始化测试表
    async with aiosqlite.connect(str(test_db)) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS sample_data (id INTEGER PRIMARY KEY, note TEXT)")
        await db.commit()

    with patch("app.core.paths.DATABASE_PATH", test_db):
        # 1. 核验 get_standalone_db 实际打开路径
        conn_standalone = await get_standalone_db("app")
        try:
            cursor = await conn_standalone.execute("PRAGMA database_list")
            rows = await cursor.fetchall()
            opened_path = Path(rows[0][2]).resolve()
            assert opened_path == test_db.resolve()
            assert opened_path != PROD_DB_PATH
        finally:
            await conn_standalone.close()

        # 2. 核验 get_db 实际打开路径
        async for conn_dep in get_db("app"):
            cursor = await conn_dep.execute("PRAGMA database_list")
            rows = await cursor.fetchall()
            opened_path = Path(rows[0][2]).resolve()
            assert opened_path == test_db.resolve()
            assert opened_path != PROD_DB_PATH

        # 3. 核验 plan_approval_service._get_db_conn 实际打开路径
        conn_pas = plan_approval_service._get_db_conn()
        assert conn_pas is not None
        try:
            cur = conn_pas.cursor()
            cur.execute("PRAGMA database_list")
            rows = cur.fetchall()
            opened_path = Path(rows[0][2]).resolve()
            assert opened_path == test_db.resolve()
            assert opened_path != PROD_DB_PATH
        finally:
            conn_pas.close()

        # 4. 核验 agent_plan_service._get_plan_db_conn 实际打开路径
        conn_aps = _get_plan_db_conn()
        assert conn_aps is not None
        try:
            cur = conn_aps.cursor()
            cur.execute("PRAGMA database_list")
            rows = cur.fetchall()
            opened_path = Path(rows[0][2]).resolve()
            assert opened_path == test_db.resolve()
            assert opened_path != PROD_DB_PATH
        finally:
            conn_aps.close()


@pytest.mark.asyncio
async def test_tool_audit_log_writes_only_to_isolated_db(tmp_path):
    """验证 ToolAuditLog.record 写入且只写入隔离测试库，且在指向生产库时被阻断"""
    test_db = tmp_path / "test_audit_isolation.db"
    async with aiosqlite.connect(str(test_db)) as db:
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

    with patch("app.core.paths.DATABASE_PATH", test_db):
        await ToolAuditLog.record(
            tool_name="test_tool",
            arguments={"test": 123},
            result={"ok": True},
            session_id="test_sess",
            novel_id=1,
            permission_level="WRITE",
        )

        # 检查隔离测试库中有且仅有这条记录
        async with aiosqlite.connect(str(test_db)) as db:
            cursor = await db.execute("SELECT tool_name, permission_level FROM tool_audit_log")
            rows = await cursor.fetchall()
            assert len(rows) == 1
            assert rows[0][0] == "test_tool"
            assert rows[0][1] == "WRITE"

    # 验证若指向生产库，ToolAuditLog.record 立即因 assert_not_production_db 失败
    with patch("app.core.paths.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError):
            await ToolAuditLog.record(
                tool_name="rogue_tool",
                arguments={},
            )


def test_appdb_fallback_conn_raises_if_pointed_to_production():
    """验证：若 appdb_fallback._conn 指向生产数据库，立即抛出 RuntimeError 阻断执行"""
    from app.world_model.appdb_fallback import _conn
    with patch("app.world_model.appdb_fallback.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError) as exc_info:
            _conn()
        assert "[DATABASE ISOLATION VIOLATION]" in str(exc_info.value)


@pytest.mark.asyncio
async def test_agent_plan_service_policy_read_raises_if_pointed_to_production():
    """验证：若 agent_plan_service 执行过程中读取规划或策略指向生产库，立即阻断抛出 RuntimeError"""
    from app.services.agent_plan_service import execute_agent_plan_step
    with patch("app.core.paths.DATABASE_PATH", PROD_DB_PATH):
        with pytest.raises(RuntimeError) as exc_info:
            await execute_agent_plan_step(
                step_id="step_1",
                step={"id": "step_1", "toolCallName": "character.create", "title": "测试", "targetDomain": "chapter"},
                goal="打造小说",
                novel_id=1,
                task_id="task_iso_test",
                plan_version="v1",
            )
        assert "[DATABASE ISOLATION VIOLATION]" in str(exc_info.value)


def test_assert_not_production_db_respects_testing_and_e2e_env():
    """验证：即使 PYTEST_CURRENT_TEST 不存在，只要 TESTING=1 或 E2E_ISOLATED=1 依然强力拦截"""
    orig_pytest = os.environ.pop("PYTEST_CURRENT_TEST", None)
    try:
        with patch.dict(os.environ, {"TESTING": "1"}):
            with pytest.raises(RuntimeError):
                assert_not_production_db(PROD_DB_PATH)

        with patch.dict(os.environ, {"TESTING": "0", "E2E_ISOLATED": "1"}):
            with pytest.raises(RuntimeError):
                assert_not_production_db(PROD_DB_PATH)
    finally:
        if orig_pytest:
            os.environ["PYTEST_CURRENT_TEST"] = orig_pytest


def test_assert_not_production_db_covers_all_production_paths():
    """验证：assert_not_production_db 全面覆盖 app.db, novel_assistant.db, crawler.db 以及 vaults/*"""
    prod_data = (ROOT_DIR / "data").resolve()
    prod_vaults = (ROOT_DIR / "vaults").resolve()

    # 1. 覆盖 data 目录下各个 db
    for db_name in ["app.db", "novel_assistant.db", "crawler.db", "incubation.db", "reader.db"]:
        with pytest.raises(RuntimeError) as exc:
            assert_not_production_db(prod_data / db_name)
        assert "[DATABASE ISOLATION VIOLATION]" in str(exc.value)

    # 2. 覆盖 URI 形式的生产路径
    uri_path = f"file:{str(prod_data / 'app.db').replace('\\', '/')}?mode=ro"
    with pytest.raises(RuntimeError) as exc:
        assert_not_production_db(uri_path)
    assert "[DATABASE ISOLATION VIOLATION]" in str(exc.value)

    # 3. 覆盖 vaults 目录下的世界模型 db
    with pytest.raises(RuntimeError) as exc:
        assert_not_production_db(prod_vaults / "novel_123" / "world_model.db")
    assert "[DATABASE ISOLATION VIOLATION]" in str(exc.value)

    # 4. 允许内存库与隔离临时目录
    assert_not_production_db(":memory:")
    assert_not_production_db("file::memory:?cache=shared")
    assert_not_production_db(Path(tempfile.gettempdir()) / "safe_test.db")


@pytest.mark.asyncio
async def test_novel_database_isolation_and_redirection(tmp_path):
    """验证：NovelDatabase 正确响应 NOVEL_ASSISTANT_DB_PATH 并在指向生产库时 fail-closed"""
    from app.services.novel_database import NovelDatabase, get_novel_assistant_db_path

    prod_novel_db = (ROOT_DIR / "data" / "novel_assistant.db").resolve()
    test_novel_db = tmp_path / "iso_novel_assistant.db"

    # 1. 验证设置环境变量后路径正确重定向
    with patch.dict(os.environ, {"NOVEL_ASSISTANT_DB_PATH": str(test_novel_db)}):
        NovelDatabase.reset_instance()
        ndb = NovelDatabase()
        assert Path(ndb.db_path).resolve() == test_novel_db.resolve()
        assert Path(ndb.db_path).resolve() != prod_novel_db
        # 初始化并在隔离库正常工作
        await ndb.initialize()
        assert test_novel_db.exists()

    # 2. 验证若指向生产库，_get_connection 与 initialize 必须立即阻断
    with patch.dict(os.environ, {"NOVEL_ASSISTANT_DB_PATH": str(prod_novel_db)}):
        NovelDatabase.reset_instance()
        ndb_prod = NovelDatabase()
        with pytest.raises(RuntimeError) as exc:
            await ndb_prod._get_connection()
        assert "[DATABASE ISOLATION VIOLATION]" in str(exc.value)

        with pytest.raises(RuntimeError) as exc:
            await ndb_prod.initialize()
        assert "[DATABASE ISOLATION VIOLATION]" in str(exc.value)

    NovelDatabase.reset_instance()


def test_extract_tool_failure_deep_nested_and_siblings():
    """验证：extract_tool_failure 深度递归、兄弟字段扫描、环引用安全与正常业务放行"""
    from app.core.agent_runtime import extract_tool_failure

    # 1. 深层嵌套失败（3层+）
    deep_fail = {
        "status": "ok",
        "data": {
            "level1": {
                "level2": {
                    "level3": {
                        "status": "failed",
                        "error": "底层引擎超限"
                    }
                }
            }
        }
    }
    is_fail, err = extract_tool_failure(deep_fail)
    assert is_fail is True
    assert "底层引擎超限" in err

    # 2. 多个兄弟字段：一个成功，另一个失败
    sibling_fail = {
        "step_a": {"success": True, "output": "ok"},
        "step_b": {"success": False, "error": "步骤 B 写入冲突"},
    }
    is_fail, err = extract_tool_failure(sibling_fail)
    assert is_fail is True
    assert "步骤 B 写入冲突" in err

    # 3. 循环引用安全性
    cyclic_a = {"name": "node_a"}
    cyclic_b = {"name": "node_b", "a": cyclic_a}
    cyclic_a["b"] = cyclic_b
    is_fail, err = extract_tool_failure(cyclic_a)
    assert is_fail is False
    assert err is None

    # 4. 正常成功业务字段（HTTP 200 / 空字典 / 正常状态）不误报
    assert extract_tool_failure({}) == (False, None)
    assert extract_tool_failure({"code": 200, "message": "Success", "data": None}) == (False, None)
    assert extract_tool_failure({"status": "completed", "result": {"id": 123}}) == (False, None)
    assert extract_tool_failure({"error": None, "message": "一切正常"}) == (False, None)
    assert extract_tool_failure({"count": 0, "items": []}) == (False, None)


@pytest.mark.asyncio
async def test_execute_and_audit_single_truthful_audit_on_verification_failure(tmp_path):
    """验证：当后置验证失败时，execute_and_audit 只写入单条 success=False 审计，绝不产生先真后假的矛盾记录"""
    from app.core.agent_runtime import execute_and_audit
    from unittest.mock import AsyncMock, MagicMock

    test_db = tmp_path / "test_single_audit.db"
    async with aiosqlite.connect(str(test_db)) as db:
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

    with patch("app.core.paths.DATABASE_PATH", test_db):
        mock_registry = MagicMock()
        # 工具执行返回成功（表面看似成功）
        mock_registry.execute_tool = AsyncMock(return_value={"success": True, "data": {"id": "char_999"}})

        # 模拟后置验证失败（例如重读数据库未找到该记录）
        with patch("app.core.agent_runtime._verify_write_result", AsyncMock(return_value=(False, "记录未落盘"))):
            ctx = MagicMock()
            ctx.tool_errors = 0
            ctx.session_id = "test_audit_sess"
            ctx.novel_id = 1

            tr = await execute_and_audit(
                tool_call={"name": "character.create", "arguments": {"name": "测试角色"}},
                ctx=ctx,
                registry=mock_registry,
                permission_level="WRITE",
            )
            assert tr.success is False
            assert "记录未落盘" in tr.error

            # 严格断言审计数据库：有且仅有一条审计记录，且该记录必须是 success = 0，绝不存在两条相互矛盾的记录！
            async with aiosqlite.connect(str(test_db)) as db:
                cursor = await db.execute("SELECT success, error FROM tool_audit_log")
                rows = await cursor.fetchall()
                assert len(rows) == 1, f"期望只有单条审计记录，实际发现 {len(rows)} 条"
                assert rows[0][0] == 0, "审计记录的 success 状态必须为 0 (False)"
                assert "记录未落盘" in rows[0][1]

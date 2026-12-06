"""P2 确认门执行端点：/ai/agent-tool/execute 的白名单契约

钉两条：
1. 白名单内的 WRITE 工具 → 经注册表执行，返回结构化结果；
2. 白名单外（READ 工具 / 未进白名单的 WRITE 工具 / 未注册）一律 403——
   对话通道不给任何绕过确认门的口子。
"""
import pytest
import aiosqlite
from unittest.mock import patch
from fastapi import HTTPException

from app.core.agent_tool_registry import AgentToolRegistry
from app.api.ai import agent_tool_execute, issue_tool_confirm_credential

@pytest.fixture(autouse=True)
async def setup_isolated_audit_db(tmp_path):
    """
    提供完全隔离的临时 SQLite 数据库，彻底杜绝污染生产库 backend/data/app.db。
    拦截 ToolAuditLog.record 调用的 get_standalone_db。
    """
    test_db_file = tmp_path / "isolated_tool_execute_audit.db"
    async with aiosqlite.connect(str(test_db_file)) as db:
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

    async def get_test_isolated_db(*args, **kwargs):
        conn = await aiosqlite.connect(str(test_db_file), timeout=30.0)
        conn.row_factory = aiosqlite.Row
        return conn

    with patch("app.core.database.get_standalone_db", side_effect=get_test_isolated_db), \
         patch("app.core.paths.DATABASE_PATH", test_db_file):
        yield test_db_file

_CREATE_META = [{
    "name": "character.create",
    "description": "创建新角色",
    "category": "character",
    "parameters": {"type": "object",
                   "properties": {"novel_id": {"type": "string"}, "name": {"type": "string"}},
                   "required": ["novel_id", "name"]},
}]


def _patch_registry(monkeypatch):
    monkeypatch.setattr(
        AgentToolRegistry, "get_tools_metadata_by_permission",
        classmethod(lambda cls, perm: _CREATE_META if perm == "WRITE" else []),
    )

    async def fake_execute(cls, name, args, preview_mode=False):
        return {"success": True, "data": {"id": "char_1", "name": args.get("name")}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))

    # T-088：确认后的执行走内核唯一执行入口 execute_and_audit，其写操作后置重读
    # 校验会去查 characters 表；本用例的隔离库里没有业务表，故放行校验（只钉
    # 「确认凭据 → 重跑门 → 执行 + 审计」这条链，不测 S5 重读核对）。
    async def fake_verify(tool_name, arguments, registry, exec_result=None):
        return True, None

    monkeypatch.setattr("app.core.agent_runtime._verify_write_result", fake_verify)


@pytest.mark.asyncio
async def test_execute_whitelisted_write_tool(monkeypatch, setup_isolated_audit_db):
    _patch_registry(monkeypatch)
    args = {"novel_id": "123", "name": "神秘老者"}
    cred = issue_tool_confirm_credential(tool_name="character.create", arguments=args)
    r = await agent_tool_execute({
        "name": "character.create",
        "arguments": args,
        "confirm_token": cred["confirm_token"],
    })
    assert r["code"] == 0
    assert r["data"]["success"] is True
    assert r["data"]["data"]["name"] == "神秘老者"

    # 断言审计表确实记录在本次测试的隔离库中，而非污染生产库
    async with aiosqlite.connect(str(setup_isolated_audit_db)) as db:
        cursor = await db.execute("SELECT tool_name, arguments, success FROM tool_audit_log WHERE tool_name = 'character.create'")
        rows = await cursor.fetchall()
        # decide_write 决策审计 + execute_and_audit 执行审计，二者都必须成功。
        assert len(rows) == 2
        assert any("神秘老者" in row[1] for row in rows)
        assert all(row[2] == 1 for row in rows)


@pytest.mark.asyncio
async def test_execute_without_confirm_credential_is_rejected(monkeypatch):
    """T-088：确认门不是「永远通过」——没有确认时签发的凭据一律不执行。"""
    _patch_registry(monkeypatch)
    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": "character.create",
            "arguments": {"novel_id": "123", "name": "神秘老者"},
        })
    assert ei.value.status_code == 403
    assert "确认凭据" in ei.value.detail


@pytest.mark.asyncio
async def test_execute_rejects_read_tool(monkeypatch):
    _patch_registry(monkeypatch)
    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({"name": "web_search", "arguments": {"query": "x"}})
    assert ei.value.status_code == 403


@pytest.mark.asyncio
async def test_execute_rejects_write_tool_outside_whitelist(monkeypatch):
    """terminal 等WRITE 工具即使已注册，不在对话白名单也一律拒绝"""
    _patch_registry(monkeypatch)
    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({"name": "terminal", "arguments": {}})
    assert ei.value.status_code == 403


@pytest.mark.asyncio
async def test_execute_rejects_unregistered_and_empty(monkeypatch):
    _patch_registry(monkeypatch)
    with pytest.raises(HTTPException):
        await agent_tool_execute({"name": "not_a_tool", "arguments": {}})
    with pytest.raises(HTTPException):
        await agent_tool_execute({"name": "", "arguments": {}})


def test_whitelist_tools_registered_as_write_in_real_registry():
    """契约测试（真实注册表，无 mock）：对话通道 WRITE 白名单的工具必须真的
    以 WRITE 权限注册。creative_crud_tools 曾漏传 permission_level——29 个含
    create/update/delete 的工具全部默认 READ，确认门在线上永不触发
    （本文件其余用例 mock 了注册表，没能拦住这个线上缺口）。"""
    from app.core.assistant_tool_loop import ASSISTANT_WRITE_TOOL_NAMES
    from app.core.creative_crud_tools import initialize_creative_crud_tools
    from app.core.agent_tool_registry import initialize_v10_tools
    from app.core.browser_action_tools import initialize_browser_action_tools
    from app.api.plugins import register_plugin_agent_tools

    initialize_creative_crud_tools()
    initialize_v10_tools()
    # 与 main.py 生产启动顺序一致：浏览器动作与插件管理工具也在助手写面常量里，
    # 不初始化就会把“测试没注册”误报成“元数据权限标错”。
    initialize_browser_action_tools()
    register_plugin_agent_tools()
    write_names = {
        m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission("WRITE")
    } | {
        m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission("SYSTEM")
    }
    missing = [n for n in ASSISTANT_WRITE_TOOL_NAMES if n not in write_names]
    assert missing == [], f"确认门白名单工具缺少 WRITE/SYSTEM 权限: {missing}"
    # 删除类不进对话通道白名单（v1 保守设计），但必须以 DELETE 权限注册
    read_names = AgentToolRegistry.get_read_only_tool_names()
    assert "character.delete" not in read_names
    assert "character.delete" not in ASSISTANT_WRITE_TOOL_NAMES

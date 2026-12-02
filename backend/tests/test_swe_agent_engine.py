"""
Unit tests for SWE Agent Core Architecture Engine:
1. NovelMap & Blast Radius Impact Analysis (calculate_novel_blast_radius)
2. Shadow Execution & Structured Pre-commit Diff (preview_mutation_diff)
3. Autonomous Self-Healing / Reflection Loop (self_heal_tool_execution)
4. Terminal deterministic fast track with is_direct_ui_action=True and !<cmd> shorthand
5. Assistant dynamic MCP tool discovery
"""

import asyncio
import json
import pytest
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.agent_tool_registry import AgentToolRegistry
from app.core.deterministic_intent_router import DeterministicIntentRouter
from app.services.swe_agent_engine import (
    calculate_novel_blast_radius,
    preview_mutation_diff,
    self_heal_tool_execution,
    initialize_swe_agent_tools,
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Ensure tests run strictly isolated from production database and vaults."""
    fake_db = tmp_path / "test_app.db"
    fake_vaults = tmp_path / "test_vaults"
    fake_vaults.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_PATH", str(fake_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")

    # Initialize isolated schema
    with sqlite3.connect(str(fake_db)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER,
                name TEXT NOT NULL,
                alias TEXT,
                description TEXT,
                personality TEXT,
                background TEXT,
                cognitive_state TEXT,
                stress_state INTEGER DEFAULT 50,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                chapter_number INTEGER,
                title TEXT,
                content TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS outlines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER,
                title TEXT,
                content TEXT,
                chapter_range TEXT,
                sort_order INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS foreshadowings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER,
                title TEXT,
                content TEXT,
                planted_in_chapter INTEGER,
                resolved_in_chapter INTEGER,
                status TEXT DEFAULT 'pending'
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS character_relationships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER,
                source_character_id INTEGER,
                target_character_id INTEGER,
                relation_type TEXT,
                description TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS causality_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER,
                cause_event TEXT,
                effect_event TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

    with patch("app.core.paths.DATABASE_PATH", fake_db):
        yield fake_db


@pytest.mark.asyncio
async def test_calculate_novel_blast_radius_character(isolated_env):
    """Test character blast radius detection across chapters, foreshadowing, and relationships."""
    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("INSERT INTO characters (id, novel_id, name, alias) VALUES (1, 10, '林辰', '无极仙尊')")
        conn.execute("INSERT INTO characters (id, novel_id, name) VALUES (2, 10, '苏清雪')")
        conn.execute("INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES ('10', 1, '第一章', '林辰缓缓睁开双眼')")
        conn.execute("INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES ('10', 2, '第二章', '无极仙尊冷笑一声')")
        conn.execute("INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES ('10', 3, '第三章', '这一章没有他')")
        conn.execute("INSERT INTO character_relationships (novel_id, source_character_id, target_character_id, relation_type) VALUES (10, 1, 2, '道侣')")
        conn.execute("INSERT INTO foreshadowings (novel_id, title, content, planted_in_chapter, status) VALUES (10, '仙帝传承玉佩', '林辰怀里的玉佩闪闪发光', 1, 'pending')")

    res = await calculate_novel_blast_radius(novel_id=10, entity_type="character", entity_id=1, mutation_intent="删除角色")
    assert res["success"] is True
    assert res["direct_name"] == "林辰"
    assert len(res["blast_radius"]["affected_chapters"]) == 2  # Ch 1 and Ch 2
    assert len(res["blast_radius"]["affected_characters"]) == 1  # 苏清雪
    assert len(res["blast_radius"]["affected_foreshadowings"]) == 1  # 仙帝传承玉佩
    assert res["risk_assessment"]["risk_level"] in ("HIGH", "CRITICAL")
    assert "Blast Radius" in res["direct_response"]


@pytest.mark.asyncio
async def test_preview_mutation_diff(isolated_env):
    """Test structured shadow execution diff generation and invariant validation."""
    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("INSERT INTO characters (id, novel_id, name, stress_state) VALUES (1, 10, '叶天', 30)")

    # Valid update
    res = await preview_mutation_diff(
        target_type="character",
        target_id=1,
        new_data={"name": "叶天帝", "stress_state": 85},
        novel_id=10,
    )
    assert res["success"] is True
    assert res["invariants_passed"] is True
    assert res["diff_stats"]["changes"] >= 1
    assert "Shadow Execution" in res["direct_response"]

    # Invalid update violating invariant (stress_state > 100)
    res_invalid = await preview_mutation_diff(
        target_type="character",
        target_id=1,
        new_data={"stress_state": 999},
        novel_id=10,
    )
    assert res_invalid["success"] is True
    assert res_invalid["invariants_passed"] is False
    assert len(res_invalid["invariant_errors"]) > 0


@pytest.mark.asyncio
async def test_self_heal_tool_execution(isolated_env):
    """自愈只提议、不执行（T-085）：返回修复后的参数，但绝不动工具本体。

    历史行为是「反思完直接重试执行」并返回执行结果，调用方据此绕过确认门；
    现在 proposal 只有 (fixable / tool_name / arguments / reasoning) 四个字段，
    且 mock_func 必须零调用 —— 执行权回到调用方的完整链路（含确认门）。
    """
    # Register a mock tool in registry
    mock_func = AsyncMock(return_value={"success": True, "data": {"updated": True}})
    AgentToolRegistry.register_tool(
        name="test_heal_target",
        description="test tool for healing",
        func=mock_func,
        schema={"type": "object", "properties": {"character_id": {"type": "integer"}, "novel_id": {"type": "integer"}}},
        category="general",
    )

    # Initial arguments have string "123" instead of int and missing novel_id
    broken_args = {"character_id": "123"}
    proposal = await self_heal_tool_execution(
        tool_name="test_heal_target",
        arguments=broken_args,
        error_message="missing required field novel_id and character_id must be int",
        attempt=1,
        max_retries=2,
        novel_id=42,
    )

    assert proposal.fixable is True
    assert proposal.tool_name == "test_heal_target"
    assert proposal.arguments["novel_id"] == 42
    assert proposal.arguments["character_id"] == 123
    assert "可自愈" in proposal.reasoning
    # 关键：自愈函数本身绝不再执行工具
    assert mock_func.await_count == 0
    # 未改动入参：修不了就如实说修不了
    stuck = await self_heal_tool_execution(
        tool_name="test_heal_target",
        arguments={"character_id": 7},
        error_message="downstream sqlite locked",
        attempt=1,
        max_retries=2,
        novel_id=42,
    )
    assert stuck.fixable is False
    assert mock_func.await_count == 0


def test_terminal_routing_is_direct_ui_action():
    """Verify terminal commands set is_direct_ui_action=True for zero-latency direct UI response."""
    r1 = DeterministicIntentRouter.route("/terminal ls -la")
    assert r1.matched is True
    assert r1.intent_name == "terminal_command"
    assert r1.is_direct_ui_action is True
    assert r1.arguments["command"] == "ls -la"

    r2 = DeterministicIntentRouter.route("!pytest backend/tests")
    assert r2.matched is True
    assert r2.intent_name == "terminal_command"
    assert r2.is_direct_ui_action is True
    assert r2.arguments["command"] == "pytest backend/tests"

    r3 = DeterministicIntentRouter.route("终端: git status")
    assert r3.matched is True
    assert r3.intent_name == "terminal_command"
    assert r3.is_direct_ui_action is True
    assert r3.arguments["command"] == "git status"


@pytest.mark.asyncio
async def test_assistant_tool_loop_includes_dynamic_mcp_and_swe_tools(isolated_env):
    """Verify that assistant candidate tools dynamically include registered MCP tools and SWE tools."""
    # Register a mock MCP tool
    AgentToolRegistry.register_tool(
        name="mcp_sqlite_query",
        description="Query SQLite database via MCP",
        func=AsyncMock(return_value={"success": True, "rows": []}),
        schema={"type": "object", "properties": {"query": {"type": "string"}}},
        category="mcp",
        server_name="sqlite",
        permission_level="READ",
    )

    # Register SWE agent tools
    initialize_swe_agent_tools()

    from app.core.assistant_tool_loop import ASSISTANT_TOOL_NAMES
    assert "novel_blast_radius_check" in ASSISTANT_TOOL_NAMES
    assert "preview_mutation_diff" in ASSISTANT_TOOL_NAMES
    assert "mcp_call_tool" in ASSISTANT_TOOL_NAMES
    assert "mcp_read_resource" in ASSISTANT_TOOL_NAMES

    # Check that mcp_sqlite_query is discovered in registry
    m_meta = AgentToolRegistry.get_tool_metadata("mcp_sqlite_query")
    assert m_meta is not None
    assert m_meta["category"] == "mcp"
    assert m_meta["server_name"] == "sqlite"

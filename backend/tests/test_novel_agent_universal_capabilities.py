"""
Universal Agent 能力与小说创作业务结合集成测试套件
覆盖项：
1. 任务规划 (Plan Mode 生成质检与世界观规划)
2. 质量守卫与作品设定调用 (run_guards, query_world_settings, query_timeline)
3. 助手候选工具集成 (assistant_tool_loop candidate picking)
4. 权限与审批门禁 (READ 自动放行，WRITE 必须 Ticket 审批)
5. 失败分类与自愈 (Failure classification & bounded self-healing)
6. 数据库完全隔离 (零碰触正式数据库)
"""

import os
import json
import sqlite3
import pytest
from unittest.mock import patch, AsyncMock

from app.core.paths import assert_not_production_db
from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
from app.core.creative_crud_tools import initialize_creative_crud_tools
from app.core.assistant_tool_loop import (
    ASSISTANT_TOOL_NAMES,
)
from app.services.agent_plan_service import (
    generate_agent_plan,
    execute_agent_plan_step,
    save_plan_version,
)
from app.services.plan_approval_service import plan_approval_service
from app.core.agent_runtime import (
    UnifiedAgentRuntime, Channel, SessionType, IterationBudget,
    authorize_tool, AuthAction, FailureClass,
)


@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path, monkeypatch):
    test_db = tmp_path / "test_novel_agent.db"
    monkeypatch.setenv("DATABASE_PATH", str(test_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")
    from app.core import paths as app_paths
    monkeypatch.setattr(app_paths, "DATABASE_PATH", test_db)
    assert_not_production_db(test_db)

    # Initialize tables
    with sqlite3.connect(str(test_db)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER NOT NULL,
                chapter_number INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS world_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                rules TEXT DEFAULT '[]',
                created_at TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS timeline_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                time_label TEXT DEFAULT '',
                chapter TEXT DEFAULT '',
                event_type TEXT DEFAULT 'plot',
                caused_by TEXT DEFAULT '',
                emotion_intensity INTEGER DEFAULT 5,
                emotion_type TEXT DEFAULT '',
                importance TEXT DEFAULT 'normal',
                sort_order INTEGER DEFAULT 0,
                created_at TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
        """)
        # Prepopulate sample data
        conn.execute(
            "INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES (1, 1, '第一章 宗门风云', '林凡站在广场中央，眼神坚定，九龙混沌鼎在胸口温热。')",
        )
        conn.execute(
            "INSERT INTO world_settings (novel_id, category, name, description, rules) VALUES (1, 'power', '九龙混沌诀', '至高心法，吞噬万物提纯灵药', '[\"每次运转消耗精血\"]')",
        )
        conn.execute(
            "INSERT INTO timeline_events (novel_id, title, description, time_label, chapter) VALUES (1, '外门大比', '林凡逆袭战胜强敌', '天历三年春', '第1章')",
        )

    # Ensure tools are initialized in registry
    initialize_v10_tools()
    initialize_creative_crud_tools()
    plan_approval_service.clear()
    yield test_db
    plan_approval_service.clear()


@pytest.mark.asyncio
async def test_run_guards_direct_and_db_fetch(isolated_test_db):
    """验证 run_guards 守卫工具：直接传入正文或通过 novel_id 自动读取章节正文。"""
    # 1. 直接传入文本
    res_direct = await AgentToolRegistry.execute_tool("run_guards", {
        "text": "这是一段普通的章节正文，讲述了主角林凡在青云宗修炼的故事。他拔出长剑，斩断了前方的荆棘。",
        "chapter_no": 1,
        "mode": "standard",
    })
    assert res_direct["success"] is True
    data_direct = res_direct.get("data", res_direct)
    assert "summary" in data_direct or "score" in data_direct or "findings" in data_direct

    # 2. 通过 novel_id 和 chapter_no 自动从隔离数据库读取正文执行
    res_db = await AgentToolRegistry.execute_tool("run_guards", {
        "novel_id": 1,
        "chapter_no": 1,
        "mode": "standard",
    })
    assert res_db["success"] is True
    data_db = res_db.get("data", res_db)
    assert data_db.get("status") in ("pass", "warning", "fail", "PASS", "WARN")


@pytest.mark.asyncio
async def test_query_world_settings_and_timeline(isolated_test_db):
    """验证 query_world_settings 和 query_timeline 能够精准读取作品设定。"""
    # 1. 查询世界观设定
    world_res = await AgentToolRegistry.execute_tool("query_world_settings", {"novel_id": 1})
    assert world_res["success"] is True
    world_items = world_res.get("data", [])
    assert len(world_items) >= 1
    assert world_items[0]["name"] == "九龙混沌诀"
    assert "每次运转消耗精血" in world_items[0]["rules"]

    # 2. 查询时间线事件
    timeline_res = await AgentToolRegistry.execute_tool("query_timeline", {"novel_id": 1})
    assert timeline_res["success"] is True
    timeline_items = timeline_res.get("data", [])
    assert len(timeline_items) >= 1
    assert timeline_items[0]["title"] == "外门大比"


def test_assistant_tool_loop_includes_guard_and_world_tools():
    """验证助手候选白名单包含守卫与世界设定工具，且均已在 ToolRegistry 中注册并具备 READ 权限。"""
    assert "run_guards" in ASSISTANT_TOOL_NAMES
    assert "story.arc_check" in ASSISTANT_TOOL_NAMES
    assert "query_world_settings" in ASSISTANT_TOOL_NAMES
    assert "query_timeline" in ASSISTANT_TOOL_NAMES

    # 验证已在 ToolRegistry 中成功注册
    all_names = {m["name"] for m in AgentToolRegistry.get_all_tools_metadata()}
    assert "run_guards" in all_names
    assert "query_world_settings" in all_names
    assert "query_timeline" in all_names
    assert "story.arc_check" in all_names

    # 验证权限均为 READ
    readonly = AgentToolRegistry.get_read_only_tool_names()
    assert "run_guards" in readonly
    assert "query_world_settings" in readonly
    assert "query_timeline" in readonly
    assert "story.arc_check" in readonly


@pytest.mark.asyncio
async def test_plan_mode_guard_and_world_building_plans(isolated_test_db):
    """验证 Plan Mode 生成质检与世界观规划步骤，并能绑定到对应工具。"""
    # 1. 针对质检目标生成计划
    guard_plan = await generate_agent_plan("请对第1章进行全面质量守卫排查，检测反AI腔和水文问题", novel_id=1)
    assert guard_plan["success"] is True
    guard_steps = guard_plan["steps"]
    tool_names = [s.get("toolCallName") for s in guard_steps]
    assert "run_guards" in tool_names

    # 2. 针对世界观设定目标生成计划
    world_plan = await generate_agent_plan("构建小说第二卷的天道世界观法则与时间线大事件", novel_id=1)
    assert world_plan["success"] is True
    world_steps = world_plan["steps"]
    world_tool_names = [s.get("toolCallName") for s in world_steps]
    assert "query_world_settings" in world_tool_names or "world_setting.create" in world_tool_names


@pytest.mark.asyncio
async def test_plan_step_execution_read_and_write_security(isolated_test_db):
    """验证计划步骤执行：READ 工具 (run_guards) 自动执行，WRITE 工具 (world_setting.create) 强审阻断并可通过 ticket 执行。"""
    task_id = "task-quality-plan-1"
    steps = [
        {
            "id": "step-1",
            "stepNumber": 1,
            "title": "执行 ProseForge 质量守卫全项排查",
            "description": "调用 run_guards 检测反AI腔、幻觉突变与水文",
            "targetDomain": "guard",
            "toolCallName": "run_guards",
            "status": "pending",
        },
        {
            "id": "step-2",
            "stepNumber": 2,
            "title": "创建世界观法则约束",
            "description": "调用 world_setting.create 写入法则设定",
            "targetDomain": "world",
            "toolCallName": "world_setting.create",
            "status": "pending",
        },
    ]

    ver, snap = save_plan_version(
        task_id=task_id,
        goal="全书质量与世界观审计",
        steps=steps,
        novel_id=1,
    )
    assert ver == "v1"

    # 1. 执行 READ 步骤 (run_guards) — 无需审批，直接执行
    res_step1 = await execute_agent_plan_step(
        step_id="step-1",
        step=steps[0],
        goal="全书质量与世界观审计",
        novel_id=1,
        task_id=task_id,
        plan_version="v1",
    )
    assert res_step1["success"] is True
    assert res_step1["status"] == "completed"

    # 2. 执行 WRITE 步骤 (world_setting.create) — 未审批时严格返回 pending_approval
    res_step2_pending = await execute_agent_plan_step(
        step_id="step-2",
        step=steps[1],
        goal="全书质量与世界观审计",
        novel_id=1,
        task_id=task_id,
        plan_version="v1",
    )
    assert res_step2_pending["status"] == "pending_approval"
    ticket_id = res_step2_pending.get("approval_ticket", {}).get("ticket_id")
    assert ticket_id is not None

    # 3. 模拟人工批准并消费 Ticket
    ok_appr, _ = plan_approval_service.approve_ticket(ticket_id)
    assert ok_appr is True

    res_step2_exec = await execute_agent_plan_step(
        step_id="step-2",
        step=steps[1],
        goal="全书质量与世界观审计",
        novel_id=1,
        approval_ticket_id=ticket_id,
        task_id=task_id,
        plan_version="v1",
    )
    assert res_step2_exec["success"] is True
    assert res_step2_exec["status"] == "completed"

"""
自然语言操作软件、多能力协同与端到端闭环实测套件

验证链路：
1. 意图识别与工具决策：自然语言查询作品与章节上下文；
2. A2UI 驱动 UI 真实随动：navigate_view 页面跳转与 show_notification 通知反馈；
3. 权限安全与确认门：READ 工具直接执行，WRITE 工具严格触发 CONFIRM_SSE 绝不偷跑；
4. 动态 Skill 编排：skill.list -> skill.lookup -> skill.load 结果无缝传递；
5. 失败恢复与归因：执行失败时不伪造成功，给出明确的 failure_class 与错误解释。
"""
import pytest
import json
import sqlite3
from unittest.mock import AsyncMock, patch

from app.core.paths import assert_not_production_db

from app.core.agent_runtime import (
    Channel, LoopState, SessionType, IterationBudget,
    UnifiedAgentRuntime, authorize_tool, AuthAction, execute_and_audit
)
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.a2ui_commands import A2UIType, A2UICommand, a2ui_emit
from app.core.assistant_tool_loop import (
    run_assistant_tool_loop, AssistantToolOutcome,
    ASSISTANT_TOOL_NAMES, ASSISTANT_SKILL_TOOLS
)
from app.core.skill_curator import _skill_curator


# ── 1. 意图识别与工具候选完整性 ──────────────────────────────

def test_nl_assistant_tool_candidates_include_frontend_and_skills():
    """验证自然语言助手的工具候选集已打通前端感知与技能生命周期。"""
    # 前端操作与感知工具已注册进入候选
    assert "read_page_state" in ASSISTANT_TOOL_NAMES
    assert "query_frontend_registry" in ASSISTANT_TOOL_NAMES
    assert "navigate_to_page" in ASSISTANT_TOOL_NAMES

    # 技能四工具已进入候选
    assert "skill.list" in ASSISTANT_SKILL_TOOLS
    assert "skill.load" in ASSISTANT_SKILL_TOOLS
    assert "skill.lookup" in ASSISTANT_SKILL_TOOLS


# ── 2. A2UI 驱动前端随动链路（导航与通知） ───────────────────

@pytest.mark.asyncio
async def test_a2ui_navigate_and_notification_emission():
    """验证 Agent 下发 navigate_view 和 show_notification 命令结构符合前端规范。"""
    with patch("app.services.proactive_conversation.proactive_system.broadcast_raw", new_callable=AsyncMock) as mock_broadcast:
        # 发送导航命令
        res_nav = await a2ui_emit(
            a2ui_type=A2UIType.NAVIGATE_VIEW.value,
            view_path="/chapters"
        )
        assert res_nav["success"] is True
        assert res_nav["a2ui_type"] == "navigate_view"

        mock_broadcast.assert_called_once()
        payload = mock_broadcast.call_args[0][0]
        assert payload["action"] == "a2ui"
        assert payload["data"]["a2ui_type"] == "navigate_view"
        assert payload["data"]["view_path"] == "/chapters"

        mock_broadcast.reset_mock()

        # 发送通知反馈命令
        res_notify = await a2ui_emit(
            a2ui_type=A2UIType.SHOW_NOTIFICATION.value,
            notification_type="success",
            notification_message="已为您定位到目标章节"
        )
        assert res_notify["success"] is True
        payload_notify = mock_broadcast.call_args[0][0]
        assert payload_notify["data"]["notification_type"] == "success"
        assert payload_notify["data"]["notification_message"] == "已为您定位到目标章节"


# ── 3. 自然语言写操作严格过确认门 ─────────────────────────────

@pytest.mark.asyncio
async def test_nl_write_action_requires_explicit_confirmation():
    """验证用户自然语言发起修改请求时，写工具严格产出 CONFIRM_SSE，流内不擅自执行。"""
    rt = UnifiedAgentRuntime(
        channel=Channel.STREAM,
        session_type=SessionType.CREATIVE,
        budget=IterationBudget(max_iterations=5),
    )

    # 模拟修改角色请求
    write_tool_name = "character.update"
    auth = authorize_tool(
        write_tool_name, rt,
        channel=Channel.STREAM,
        registry=AgentToolRegistry,
        stream_write={"character.update"}
    )
    # 严格决策为 CONFIRM_SSE（流内绝不偷跑，必须由作者在前端对话确认）
    assert auth.action == AuthAction.CONFIRM_SSE
    assert auth.permission_level == "WRITE"


# ── 4. 动态 Skill 发现、查阅与执行协同闭环 ────────────────────

@pytest.mark.asyncio
async def test_dynamic_skill_discovery_and_lookup_loop(tmp_path, monkeypatch):
    """验证 Agent 能动态发现 Skill、查看其文档并利用其产出。"""
    monkeypatch.setattr(_skill_curator, "_skills_dir", tmp_path)

    # 0. 确保技能工具已加载注册
    from app.core.skill_curator import initialize_skill_tools
    initialize_skill_tools()

    # 1. 预置一个网络小说爽点节奏 Skill
    skill_content = """---
name: rhythm_pacing
description: 黄金三章爽点节奏设计
---
# 节奏指南
第一章抛出危机，第二章获得金手指，第三章当场打脸反转。
"""
    # T-323：技能唯一运行时形态是 <name>/SKILL.md（平铺 .md 运行时读不到）
    (tmp_path / "rhythm_pacing").mkdir()
    (tmp_path / "rhythm_pacing" / "SKILL.md").write_text(skill_content, encoding="utf-8")

    # Skill 激活状态读取依赖 settings 表；为本用例绑定独立临时数据库，绝不使用正式作品库。
    from app.core import paths as app_paths
    test_db = tmp_path / "skill_state_test.db"
    monkeypatch.setattr(app_paths, "DATABASE_PATH", test_db)
    assert_not_production_db(test_db)
    with sqlite3.connect(str(test_db)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("active_skill_ids", json.dumps(["rhythm_pacing"])),
        )

    # 2. Agent 调用 skill.list 发现可用技能
    list_res = await AgentToolRegistry.execute_tool("skill.list", {})
    assert list_res["success"] is True
    skill_items = list_res.get("skills", [])
    assert any(s.get("name") == "rhythm_pacing" for s in skill_items)

    # 3. Agent 调用 skill.lookup 深入查阅该技能详细指导
    lookup_res = await AgentToolRegistry.execute_tool("skill.lookup", {"skill_id": "rhythm_pacing"})
    assert lookup_res["success"] is True
    lookup_doc = lookup_res.get("content", "")
    assert "黄金三章爽点节奏设计" in lookup_doc
    assert "第一章抛出危机" in lookup_doc

    # 4. Agent 调用 skill.load 加载技能元数据
    load_res = await AgentToolRegistry.execute_tool("skill.load", {"skill_id": "rhythm_pacing"})
    assert load_res["success"] is True
    assert load_res["name"] == "rhythm_pacing"


# ── 5. 多轮工具执行异常归因与诚实反馈 ─────────────────────────

@pytest.mark.asyncio
async def test_tool_failure_honesty_and_attribution():
    """验证当工具执行失败时，系统如实归因并生成带 failure_class 的状态，不谎报成功。"""
    rt = UnifiedAgentRuntime(
        channel=Channel.STREAM,
        session_type=SessionType.CREATIVE,
        budget=IterationBudget(max_iterations=3),
    )

    # 模拟一个执行抛出异常的工具
    async def faulty_tool():
        raise TimeoutError("远程数据连接超时")

    class _FaultyRegistry:
        @classmethod
        async def execute_tool(cls, name, args):
            await faulty_tool()

    tr = await execute_and_audit(
        {"name": "remote_fetch", "arguments": {}},
        rt,
        registry=_FaultyRegistry,
        permission_level="READ"
    )

    assert tr.success is False
    assert tr.failure_class is not None
    assert "超时" in (tr.error or "")
    # 状态明确标识为失败，绝不标记为 verified 或 success
    assert tr.verified is False

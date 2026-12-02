"""
Unit tests for agent plan task status recovery and idempotent execution:
1. get_task_plan_status recovers persisted steps and maps ticket statuses.
2. Already succeeded write tickets mark write_succeeded = True to prevent duplicate re-execution.
3. Total database isolation: uses temporary database path, never touches production app.db.
"""

import os
import pytest

from app.services.agent_plan_service import (
    save_plan_version,
    get_task_plan_status,
)
from app.services.plan_approval_service import plan_approval_service


@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path, monkeypatch):
    test_db = tmp_path / "test_recovery.db"
    monkeypatch.setenv("DATABASE_PATH", str(test_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")
    plan_approval_service.clear()
    yield test_db
    plan_approval_service.clear()


def test_get_task_plan_status_recovery(isolated_test_db):
    task_id = "task-rec-123"
    steps = [
        {
            "id": "step-1",
            "stepNumber": 1,
            "title": "梳理角色关系网络",
            "description": "分析当前人设",
            "targetDomain": "character",
            "toolCallName": "charactersApi.list",
            "status": "pending",
        },
        {
            "id": "step-2",
            "stepNumber": 2,
            "title": "起草核心档案与人设",
            "description": "构建角色档案",
            "targetDomain": "character",
            "toolCallName": "character.create",
            "status": "pending",
        },
    ]

    # 1. 保存规划版本
    ver, snap = save_plan_version(
        task_id=task_id,
        goal="构建新角色人设档案",
        steps=steps,
        novel_id=101,
    )
    assert ver == "v1"
    assert snap != ""

    # 2. 签发 step-2 的写操作审批 Ticket
    args = {"name": "林辰", "novel_id": 101}
    ticket = plan_approval_service.create_ticket(
        step_id="step-2",
        tool_name="character.create",
        arguments=args,
        novel_id=101,
        task_id=task_id,
        plan_version="v1",
    )
    assert ticket.ticket_id.startswith("appr-")

    # 3. 模拟完整的审批生命周期: pending -> approved -> executing -> succeeded
    ok_appr, _ = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok_appr is True

    ok_consume, _, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-2",
        tool_name="character.create",
        novel_id=101,
        arguments=args,
        plan_version="v1",
        task_id=task_id,
    )
    assert ok_consume is True

    ok_succ, _ = plan_approval_service.mark_succeeded(ticket.ticket_id)
    assert ok_succ is True

    # 4. 任务状态恢复查询
    status_res = get_task_plan_status(task_id, novel_id=101)
    assert status_res["success"] is True
    assert status_res["found"] is True
    assert status_res["task_id"] == task_id
    assert status_res["goal"] == "构建新角色人设档案"

    recovered_steps = status_res["steps"]
    assert len(recovered_steps) == 2

    # Step 1 仍然是 pending
    assert recovered_steps[0]["id"] == "step-1"

    # Step 2 必须根据 Ticket 状态识别为 completed 且 write_succeeded=True，防止二次重复执行
    assert recovered_steps[1]["id"] == "step-2"
    assert recovered_steps[1]["status"] == "completed"
    assert recovered_steps[1].get("write_succeeded") is True
    assert recovered_steps[1].get("approval_ticket_id") == ticket.ticket_id


def test_rejected_ticket_marks_step_failed_and_prevents_execution(isolated_test_db):
    """When a ticket is rejected, recovering task status shows failed and consuming the ticket is rejected."""
    task_id = "task-rej-456"
    steps = [
        {
            "id": "step-rej-1",
            "stepNumber": 1,
            "title": "更新世界观",
            "description": "修改法则",
            "targetDomain": "world",
            "toolCallName": "world_setting.update",
            "status": "pending",
        }
    ]
    save_plan_version(task_id=task_id, goal="世界观重构", steps=steps, novel_id=202)
    ticket = plan_approval_service.create_ticket(
        step_id="step-rej-1",
        tool_name="world_setting.update",
        arguments={"key": "magic_law"},
        novel_id=202,
        task_id=task_id,
        plan_version="v1",
    )
    # Author explicitly rejects
    ok_rej, _ = plan_approval_service.reject_ticket(ticket.ticket_id)
    assert ok_rej is True

    # Check recovery status
    status_res = get_task_plan_status(task_id, novel_id=202)
    assert status_res["success"] is True
    step_info = status_res["steps"][0]
    assert step_info["status"] == "failed"
    assert "明确拒绝" in step_info["resultSummary"]

    # Trying to consume this ticket fails
    ok_consume, reason, _ = plan_approval_service.verify_and_consume_ticket(
        ticket_id=ticket.ticket_id,
        step_id="step-rej-1",
        tool_name="world_setting.update",
        novel_id=202,
        arguments={"key": "magic_law"},
        plan_version="v1",
        task_id=task_id,
    )
    assert ok_consume is False
    assert "rejected" in reason or "拒绝" in reason


@pytest.mark.asyncio
async def test_audit_log_migration_preserves_legacy_records(tmp_path, monkeypatch):
    """Simulate legacy database with old tool_audit_log schema, verify incremental migration preserves old records and supports new fields."""
    import sqlite3
    import json
    from app.core.tool_audit import ToolAuditLog

    legacy_db = tmp_path / "legacy_app.db"
    monkeypatch.setenv("DATABASE_PATH", str(legacy_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")

    with sqlite3.connect(str(legacy_db)) as conn:
        # Create legacy table with old schema
        conn.execute("""
            CREATE TABLE tool_audit_log (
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
        # Insert 3 legacy records
        for i in range(1, 4):
            conn.execute("""
                INSERT INTO tool_audit_log (
                    session_id, novel_id, tool_name, arguments, result,
                    error, success, duration_ms, permission_level, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (f"sess_old_{i}", 100, f"legacy_tool_{i}", "{}", "ok", None, 1, 10.0, "READ", "2026-10-01 12:00:00"))

    # Verify count is 3
    with sqlite3.connect(str(legacy_db)) as conn:
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM tool_audit_log")
        assert cur.fetchone()[0] == 3

    # Reset initialized flag
    ToolAuditLog._initialized = False

    # Record a new audit item via ToolAuditLog with trace_id and tool_call_id
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.core.paths.DATABASE_PATH", legacy_db)
        await ToolAuditLog.record(
            tool_name="new_modern_tool",
            arguments={"query": "test_q", "secret_key": "sk-1234567890abcdef"},
            result={"status": "done"},
            success=True,
            duration_ms=42.0,
            session_id="sess_modern",
            novel_id=101,
            permission_level="WRITE",
            trace_id="tr-audit-888",
            tool_call_id="call-audit-777",
        )

    # Verify that legacy records are preserved (3 + 1 = 4 total)
    with sqlite3.connect(str(legacy_db)) as conn:
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM tool_audit_log")
        assert cur.fetchone()[0] == 4

        # Verify that legacy row 1 is completely intact
        cur.execute("SELECT tool_name, session_id FROM tool_audit_log WHERE id = 1")
        row1 = cur.fetchone()
        assert row1[0] == "legacy_tool_1"
        assert row1[1] == "sess_old_1"

        # Verify that the new modern row has sanitized args and preserved correlation ids
        cur.execute("SELECT tool_name, arguments, permission_level FROM tool_audit_log WHERE id = 4")
        row4 = cur.fetchone()
        assert row4[0] == "new_modern_tool"
        assert row4[2] == "WRITE"
        saved_args = json.loads(row4[1])
        assert saved_args["_trace_id"] == "tr-audit-888"
        assert saved_args["_tool_call_id"] == "call-audit-777"
        # Secret key masked by _sanitize_data
        assert "sk-1234567890abcdef" not in row4[1]
        assert "..." in saved_args["secret_key"]



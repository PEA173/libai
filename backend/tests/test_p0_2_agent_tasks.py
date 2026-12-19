"""P0-2 持久任务对象：状态机、事件落表、重启恢复、摘要。临时库，不碰真实数据。"""
import sqlite3

import pytest

from app.core import agent_tasks


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "tasks.db")


def test_todo_event_creates_task_and_derives_status(db):
    task = agent_tasks.upsert_from_todo("s1", [
        {"content": "查仓库", "status": "completed"},
        {"content": "改代码", "status": "in_progress"},
        {"content": "跑测试", "status": "pending"},
    ], db_path=db)
    assert task["status"] == "running"
    assert [s["title"] for s in task["steps"]] == ["查仓库", "改代码", "跑测试"]


def test_all_steps_done_marks_task_done_and_next_todo_new_task(db):
    first = agent_tasks.upsert_from_todo("s1", [{"content": "a", "status": "completed"}], db_path=db)
    assert first["status"] == "done"
    second = agent_tasks.upsert_from_todo("s1", [{"content": "b", "status": "pending"}], db_path=db)
    assert second["task_id"] != first["task_id"]
    assert second["status"] == "pending"


def test_waiting_user_survives_restart_and_answer_resumes_same_task(db):
    agent_tasks.upsert_from_goal("s1", {"objective": "接微信 MCP"}, db_path=db)
    waiting = agent_tasks.set_waiting_user("s1", "call-1", [{"q": "哪个群？"}], db_path=db)
    assert waiting["status"] == "waiting_user"
    # 模拟后端重启：新连接读快照，仍是 waiting_user 且问题还在
    snap = agent_tasks.get_snapshot("s1", db_path=db)
    assert snap["status"] == "waiting_user"
    assert snap["pending_question"]["call_id"] == "call-1"
    resumed = agent_tasks.clear_waiting_user("s1", "call-1", db_path=db)
    assert resumed["task_id"] == waiting["task_id"]
    assert resumed["status"] == "running"
    assert resumed["pending_question"] is None


def test_illegal_transition_rejected_and_audited(db):
    task = agent_tasks.upsert_from_todo("s1", [{"content": "a", "status": "completed"}], db_path=db)
    assert task["status"] == "done"
    after = agent_tasks.transition(task["task_id"], "running", db_path=db)
    assert after["status"] == "done"
    conn = sqlite3.connect(db)
    events = [r[0] for r in conn.execute(
        "SELECT event FROM agent_task_events WHERE task_id = ?", (task["task_id"],))]
    assert "transition_rejected" in events


def test_pause_resume_cancel_via_transition(db):
    task = agent_tasks.upsert_from_todo("s1", [{"content": "a", "status": "in_progress"}], db_path=db)
    assert agent_tasks.transition(task["task_id"], "paused", db_path=db)["status"] == "paused"
    # paused 期间 todo 更新不抢状态
    agent_tasks.upsert_from_todo("s1", [{"content": "a", "status": "completed"}], db_path=db)
    assert agent_tasks.get_snapshot("s1", db_path=db)["status"] == "paused"
    assert agent_tasks.transition(task["task_id"], "running", db_path=db)["status"] == "running"
    assert agent_tasks.transition(task["task_id"], "cancelled", "用户取消", db_path=db)["status"] == "cancelled"


def test_failed_keeps_reason_and_snapshot_shows_it(db):
    task = agent_tasks.upsert_from_todo("s1", [{"content": "a", "status": "in_progress"}], db_path=db)
    failed = agent_tasks.transition(task["task_id"], "failed", "工具报错：连接被拒", db_path=db)
    assert failed["status"] == "failed"
    assert "连接被拒" in failed["failure_reason"]
    assert agent_tasks.get_snapshot("s1", db_path=db)["status"] == "failed"


def test_summary_for_unfinished_only_and_capped(db):
    assert agent_tasks.build_summary("nope", db_path=db) == ""
    agent_tasks.upsert_from_goal("s1", {"objective": "目标X"}, db_path=db)
    agent_tasks.upsert_from_todo("s1", [
        {"content": "已做", "status": "completed"},
        {"content": "待做", "status": "pending"},
    ], db_path=db)
    summary = agent_tasks.build_summary("s1", max_chars=200, db_path=db)
    assert "目标X" in summary and "待做" in summary and len(summary) <= 200
    agent_tasks.upsert_from_todo("s1", [{"content": "待做", "status": "completed"}], db_path=db)
    assert agent_tasks.build_summary("s1", db_path=db) == ""

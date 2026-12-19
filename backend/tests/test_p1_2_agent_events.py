"""P1-2 统一事件流：task/turn 主键、回落标注、重启恢复。临时库。"""
import pytest

from app.core import agent_events, agent_tasks


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "events.db")


def test_event_chain_by_task_id(db):
    task = agent_tasks.upsert_from_todo(
        "s1", [{"content": "改代码", "status": "in_progress"}], db_path=db)
    tid = task["task_id"]
    agent_events.record("request", session_id="s1", task_id=tid, turn_id="t1", db_path=db)
    agent_events.record("tool_call", session_id="s1", task_id=tid, turn_id="t1",
                        result={"tool": "write_file"}, db_path=db)
    agent_events.record("confirm", session_id="s1", task_id=tid, turn_id="t1",
                        result={"approved": True}, db_path=db)
    agent_events.record("execute_result", session_id="s1", task_id=tid, turn_id="t1",
                        result={"executed": True, "verified": True}, db_path=db)
    chain = agent_events.query(task_id=tid, db_path=db)
    assert [e["type"] for e in chain] == ["request", "tool_call", "confirm", "execute_result"]
    assert all(e["turn_id"] == "t1" for e in chain)
    assert chain[1]["result"]["tool"] == "write_file"


def test_task_id_backfilled_from_session(db):
    task = agent_tasks.upsert_from_goal("s1", {"objective": "目标"}, db_path=db)
    agent_events.record("tool_call", session_id="s1", result={"tool": "grep"}, db_path=db)
    chain = agent_events.query(task_id=task["task_id"], db_path=db)
    assert len(chain) == 1 and chain[0]["type"] == "tool_call"


def test_fallback_engine_marked_and_restart_recovery(db):
    agent_events.record("tool_call", session_id="s1", task_id="task-x",
                        engine="fallback", db_path=db)
    # 新连接查询 = 重启后恢复
    chain = agent_events.query(session_id="s1", db_path=db)
    assert chain[0]["engine"] == "fallback"


def test_query_requires_key(db):
    assert agent_events.query(db_path=db) == []

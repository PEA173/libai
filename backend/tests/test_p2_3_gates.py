"""P2-3 先查后写目标级 + 完成证据门。"""
from app.core import agent_guardrails as gr
from app.core import agent_tasks


def test_write_existing_file_without_reading_target_denied(tmp_path):
    target = tmp_path / "mod.py"
    target.write_text("x=1", encoding="utf-8")
    gr.record_session_discovery("s-p23", "grep")  # 读过别的也行不通
    hit = gr.check_read_before_write(
        "s-p23", "write_file", {"path": str(target), "content": "x=2"})
    assert hit is not None and hit.rule_id == "veto_write_without_reading_target"
    gr.record_session_read_path("s-p23", str(target))
    assert gr.check_read_before_write(
        "s-p23", "write_file", {"path": str(target), "content": "x=2"}) is None


def test_new_file_exempt(tmp_path):
    gr.record_session_discovery("s-p23b", "grep")
    hit = gr.check_read_before_write(
        "s-p23b", "write_file",
        {"path": str(tmp_path / "new.py"), "content": "x=1"})
    assert hit is None


def test_done_requires_evidence(tmp_path):
    db = str(tmp_path / "tasks.db")
    task = agent_tasks.upsert_from_goal("s1", {"objective": "改代码"}, db_path=db)
    tid = task["task_id"]
    agent_tasks.transition(tid, "running", db_path=db)
    result = agent_tasks.transition(tid, "done", db_path=db)
    assert result["status"] != "done"  # 无证据被拒
    assert agent_tasks.record_evidence(tid, "未验证：真机未测，单测 3 passed", db_path=db)
    result = agent_tasks.transition(tid, "done", db_path=db)
    assert result["status"] == "done"

"""P1-1：子代理 / 工作流 / 后台作业事件投影验收用例。"""
import pytest

from app.core import dsh_bridge


def test_subagent_start_end_归一化():
    start = dsh_bridge.parse_dsh_event({
        "type": "agent_child_started",
        "runId": "run-1",
        "provider": "spawn",
        "childSessionId": "child-1",
        "local": True,
    })
    assert start == [{
        "type": "agent_child_started",
        "run_id": "run-1",
        "provider": "spawn",
        "child_session_id": "child-1",
        "local": True,
        "role": "",
    }]

    end = dsh_bridge.parse_dsh_event({
        "type": "agent_child_finished",
        "runId": "run-1",
        "provider": "spawn",
        "childSessionId": "child-1",
        "stopReason": "completed",
        "lastAssistantMessage": "我是子代理",
    })
    assert end == [{
        "type": "agent_child_finished",
        "run_id": "run-1",
        "provider": "spawn",
        "child_session_id": "child-1",
        "stop_reason": "completed",
        "last_assistant_message": "我是子代理",
        "role": "",
    }]


def test_workflow_事件归一化_只保留本事件字段():
    started = dsh_bridge.parse_dsh_event({
        "type": "workflow_started",
        "workflowId": "wf-1",
        "meta": {"title": "三阶段审稿"},
    })
    assert started == [{
        "type": "workflow_started",
        "workflow_id": "wf-1",
        "meta": {"title": "三阶段审稿"},
    }]

    phase = dsh_bridge.parse_dsh_event({
        "type": "workflow_phase", "workflowId": "wf-1", "title": "第二阶段", "message": "x",
    })
    assert phase == [{"type": "workflow_phase", "workflow_id": "wf-1", "title": "第二阶段"}]

    result = dsh_bridge.parse_dsh_event({
        "type": "workflow_result", "workflowId": "wf-1",
        "stopReason": "failed", "error": "child failed", "agentsStarted": 3,
    })
    assert result == [{
        "type": "workflow_result", "workflow_id": "wf-1",
        "stop_reason": "failed", "error": "child failed", "agents_started": 3,
    }]


def test_job_event_归一化():
    event = dsh_bridge.parse_dsh_event({
        "type": "job_event", "jobType": "output", "job": {"id": "job-1", "status": "running"},
    })
    assert event == [{
        "type": "job_event", "job_type": "output", "job": {"id": "job-1", "status": "running"},
    }]


@pytest.mark.asyncio
async def test_DSH流式把子代理与工作流事件下发(tmp_path, monkeypatch):
    from app.api import ai as ai_api

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    async def fake_stream(prompt, **kwargs):
        yield {"type": "agent_child_started", "run_id": "run-1", "provider": "spawn",
               "child_session_id": "child-1", "local": True}
        yield {"type": "workflow_phase", "workflow_id": "wf-1", "title": "第二阶段"}
        yield {"type": "job_event", "job_type": "settled", "job": {"id": "job-1", "status": "done"}}
        yield {"type": "content", "content": "完成的回答"}
        yield {"type": "done", "engine": "dsh", "session_id": "s-p11", "elapsed_s": 1.0, "attempts": ()}

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    async def no_quality(user_message, answer, **kwargs):
        return {"available": False, "mode": "enforce", "rewritten": False,
                "decision": "PASS", "allow_commit": True, "commit_action": "commit"}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)
    monkeypatch.setattr(ai_api, "_assess_answer_quality_enforced", no_quality)

    response = await ai_api._ai_chat_stream_core({
        "messages": [{"role": "user", "content": "派生一个子代理"}],
        "session_id": "chat-p11",
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    for expected in ("\"type\": \"agent_child_started\"", "\"type\": \"workflow_phase\"", "\"type\": \"job_event\""):
        assert expected in body, expected
    assert "\"run_id\": \"run-1\"" in body
    assert "\"workflow_id\": \"wf-1\"" in body
    assert "\"job_type\": \"settled\"" in body


def test_命名角色从brief首行解析并按序配对():
    from app.core.dsh.events import DshStateTracker, extract_subagent_role

    assert extract_subagent_role("【角色：排查员】查语音按钮为什么消失") == "排查员"
    assert extract_subagent_role({"prompt": "【角色：审查员】复核批3"}) == "审查员"
    assert extract_subagent_role("正文里提到【角色：修复员】不算开头标记" + "x" * 300) == "修复员"  # 前200字内仍认
    assert extract_subagent_role("x" * 250 + "【角色：修复员】") == ""
    assert extract_subagent_role("没有角色标记") == ""

    tracker = DshStateTracker()
    tracker.feed({"type": "tool_call", "tool": "subagent", "tool_call_id": "c1",
                  "arguments": {"prompt": "【角色：排查员】查 A"}})
    tracker.feed({"type": "tool_call", "tool": "subagent_fork", "tool_call_id": "c2",
                  "arguments": {"prompt": "【角色：修复员】修 B"}})
    started1 = {"type": "agent_child_started", "run_id": "r1", "role": ""}
    tracker.feed(started1)
    started2 = {"type": "agent_child_started", "run_id": "r2", "role": ""}
    tracker.feed(started2)
    assert (started1["role"], started2["role"]) == ("排查员", "修复员")
    finished = {"type": "agent_child_finished", "run_id": "r1", "role": ""}
    tracker.feed(finished)
    assert finished["role"] == "排查员"

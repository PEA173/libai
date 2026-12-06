"""确定性快轨的授权分支：DENY 不签确认卡，删除面板可执行但真实删除仍需提案 token。"""
import json
from types import SimpleNamespace

import pytest

from app.api import ai as ai_api
from app.core import agent_runtime
from app.core.agent_tool_registry import AgentToolRegistry


def _ctx():
    ctx = agent_runtime.RuntimeContext(
        session_type=agent_runtime.SessionType.CONVERSATIONAL,
        novel_id=0,
    )
    ctx.session_id = "chat-fast-track"
    return ctx


def test_delete_panel_is_executable_only_in_explicit_proposal_set(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "policy.db"))
    monkeypatch.setattr(agent_runtime, "_load_runtime_policy", lambda tier: ({}, False))
    monkeypatch.setattr(agent_runtime, "tier_denied_error", lambda tier, tool: None)
    from app.core import agent_guardrails

    monkeypatch.setattr(agent_guardrails, "record_session_discovery", lambda *a, **k: None)
    monkeypatch.setattr(agent_guardrails, "hard_veto_check", lambda *a, **k: None)
    monkeypatch.setattr(agent_guardrails, "check_read_before_write", lambda *a, **k: None)
    monkeypatch.setattr(agent_guardrails, "requires_irreversible_confirmation", lambda *a, **k: None)

    meta = {
        "delete_novel": {"permission_level": "DELETE"},
        "cleanup_test_novels": {"permission_level": "DELETE"},
        "confirm_delete_novels": {"permission_level": "DELETE"},
    }
    monkeypatch.setattr(AgentToolRegistry, "_registry", meta)

    allowed = agent_runtime.authorize_tool(
        "delete_novel", _ctx(), channel=agent_runtime.Channel.STREAM,
        registry=AgentToolRegistry,
        stream_read=set(), stream_write={"terminal"},
        proposal_panel_tools={"delete_novel", "cleanup_test_novels"},
        arguments={"title": "测试作品"},
    )
    assert allowed.action == agent_runtime.AuthAction.EXECUTE
    assert allowed.reason == "stream_proposal_panel_only"

    # 同一个 DELETE 工具若不在提案面板集合里，仍必须走通用确认/拒绝路径。
    without_panel_set = agent_runtime.authorize_tool(
        "delete_novel", _ctx(), channel=agent_runtime.Channel.STREAM,
        registry=AgentToolRegistry, stream_read=set(), stream_write={"terminal"},
        arguments={"title": "测试作品"},
    )
    assert without_panel_set.action == agent_runtime.AuthAction.DENY

    real_delete = agent_runtime.authorize_tool(
        "confirm_delete_novels", _ctx(), channel=agent_runtime.Channel.STREAM,
        registry=AgentToolRegistry, stream_read=set(),
        stream_write={"confirm_delete_novels"},
        proposal_panel_tools={"delete_novel", "cleanup_test_novels"},
        arguments={"novel_ids": ["n1"]},
    )
    assert real_delete.action == agent_runtime.AuthAction.CONFIRM_SSE


async def _drive_fast_track(monkeypatch, *, message, auth_result, tool_result):
    from app.core.deterministic_intent_router import DeterministicIntentRouter

    route = DeterministicIntentRouter.route(
        message, novel_id=None, current_chapter_id=None, page_context=None,
    )
    assert route.matched

    monkeypatch.setattr(
        agent_runtime, "authorize_tool", lambda *args, **kwargs: auth_result
    )
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(
        lambda cls, name, arguments, preview_mode=False: _async_value(tool_result)
    ))

    async def _no_memory(*_args, **_kwargs):
        return "", {}

    monkeypatch.setattr(ai_api, "_memory_recall_for_turn", _no_memory)

    response = await ai_api._ai_chat_stream_core({
        "messages": [{"role": "user", "content": message}],
        "session_id": "chat-fast-track",
    }, _non_dsh_stream_loop)
    frames = []
    async for chunk in response.body_iterator:
        text = chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk)
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    frames.append(json.loads(line[5:].strip()))
                except json.JSONDecodeError:
                    pass
        if any(frame.get("type") == "done" for frame in frames):
            break
    return frames


async def _async_value(value):
    return value


async def _non_dsh_stream_loop(**_kwargs):
    if False:  # pragma: no cover - 仅用于让函数名区别于全局 DSH 入口
        yield {}


@pytest.mark.asyncio
async def test_terminal_deny_does_not_issue_confirm_credential(monkeypatch):
    deny = agent_runtime.AuthResult(
        action=agent_runtime.AuthAction.DENY,
        reason="policy_terminal_disabled",
        permission={"level": "SYSTEM"},
        error={"message": "当前不允许使用终端"},
    )
    monkeypatch.setattr(ai_api, "issue_tool_confirm_credential", _fail_if_called)
    frames = await _drive_fast_track(
        monkeypatch, message="执行命令：dir", auth_result=deny, tool_result={},
    )
    assert not [f for f in frames if f.get("type") == "tool_confirm"]
    assert any(f.get("type") == "content" and "不允许使用终端" in f.get("content", "") for f in frames)
    assert frames[-1].get("type") == "done"


async def _fail_if_called(*_args, **_kwargs):
    raise AssertionError("DENY 分支不得签发确认凭据")


@pytest.mark.asyncio
async def test_delete_panel_fast_track_emits_signed_proposal(monkeypatch):
    execute = agent_runtime.AuthResult(
        action=agent_runtime.AuthAction.EXECUTE,
        reason="stream_proposal_panel_only",
        permission={"level": "DELETE"},
    )
    panel_result = {
        "success": True,
        "action": "a2ui",
        "a2ui_type": "confirm_delete_novels",
        "novels": [{"id": "n1", "title": "待删作品"}],
        "direct_response": "请在下方确认删除",
    }
    frames = await _drive_fast_track(
        monkeypatch, message="清理测试小说", auth_result=execute,
        tool_result={"success": True, "data": panel_result},
    )
    cards = [f for f in frames if f.get("type") == "a2ui"]
    assert len(cards) == 1
    assert cards[0]["proposal_ids"] == ["n1"]
    assert cards[0]["confirm_token"]
    # 快轨本身不执行物理删除：执行的只是候选扫描/面板生成器。
    assert not [f for f in frames if f.get("type") == "tool_confirm"]

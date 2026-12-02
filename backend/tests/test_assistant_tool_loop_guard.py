"""助手工具循环的三条新防线（2026-10-22，源自 10-19/10-21 用户与全局 AI 对话实录）：

1. 危险 MCP 工具防御：MCP 服务器把 bash/命令执行类工具声明为 READ 时，
   绝不允许静默执行（未开确认门完全不装配；开了必须走 tool_confirm）——
   实录：sapiens 沙箱的 bash 被当 READ 工具跑了 30+ 条命令探索本机问题；
2. 重复调用拦截：完全相同的「工具+参数」第二轮起直接拦截，不再执行——
   实录：同一命令连跑 30+ 次、whale-girl 每轮重复同样 3 条命令毫无收敛；
3. 整轮全重复 → 立即停止规划收敛，不再喂下一轮空转。
"""
import json

import pytest

from app.core import assistant_tool_loop as atl
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop
from tests.llm.test_assistant_tool_loop import _make_emit, _patch_llm, _tc


def _patch_registry_with_mcp_bash(monkeypatch, execute_counter=None):
    """web_search（普通 READ）+ MCP 服务器声明的 bash（危险，但声明为 READ）"""
    meta = [
        {"name": "web_search", "description": "搜索互联网", "category": "search",
         "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
         "permission_level": "READ"},
        {"name": "bash", "description": "在沙箱里执行任意命令", "category": "mcp",
         "server_name": "sapiens-bridge",
         "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
         "permission_level": "READ"},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names",
                        classmethod(lambda cls: {"web_search", "bash"}))
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "web_search": {"name": "web_search", "category": "search", "permission_level": "READ"},
        "bash": {"name": "bash", "category": "mcp", "permission_level": "READ"},
    })

    async def fake_execute(cls, name, args, preview_mode=False):
        if execute_counter is not None:
            execute_counter.append((name, args))
        return {"success": True, "data": {"results": []}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))


def _patch_registry_counted(monkeypatch, execute_counter):
    meta = [
        {"name": "web_search", "description": "搜索互联网", "category": "search",
         "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
         "permission_level": "READ"},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: {"web_search"}))
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "web_search": {"name": "web_search", "category": "search", "permission_level": "READ"},
    })

    async def fake_execute(cls, name, args, preview_mode=False):
        execute_counter.append((name, args))
        return {"success": True, "data": {"results": [{"title": f"结果{len(execute_counter)}"}]}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))


def test_危险MCP工具名字模式判定():
    assert atl.is_dangerous_mcp_tool("bash") is True
    assert atl.is_dangerous_mcp_tool("execute_command") is True
    assert atl.is_dangerous_mcp_tool("run-python") is True
    assert atl.is_dangerous_mcp_tool("PowerShell.Run") is True
    # 普通检索/查询类工具不受影响
    assert atl.is_dangerous_mcp_tool("web_search") is False
    assert atl.is_dangerous_mcp_tool("query_novels") is False
    assert atl.is_dangerous_mcp_tool("mcp_call_tool") is False
    assert atl.is_dangerous_mcp_tool("") is False


@pytest.mark.asyncio
async def test_危险MCP工具未开确认门时不装配_调用被拒(monkeypatch):
    """bash 即使被 MCP 声明为 READ，未开确认门也不得静默执行（10-21 事故回放）"""
    _patch_registry_with_mcp_bash(monkeypatch)
    calls = _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("bash", command="ls -la /")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for _ in run_assistant_tool_loop(
        user_message="修复本机插件", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
    ):
        pass

    assert calls, "循环应接管"
    # bash 不在候选里：LLM 收到的 tools 不含 bash
    assert all(
        t["function"]["name"] != "bash"
        for tools in [c["tools"] for c in calls] if tools
        for t in tools
    )
    # 调用被确认门拒绝：零执行、零确认
    assert outcome.tool_calls_executed == 0
    assert outcome.confirm_requests == 0
    # 没有任何 bash 的成功结果事件
    bash_success = [e for e in events if e[0] == "tool_result"
                    and e[1].get("tool") == "bash" and e[1].get("status") == "success"]
    assert not bash_success, f"bash 不得产生成功结果：{bash_success}"


@pytest.mark.asyncio
async def test_危险MCP工具开了确认门也必须走确认(monkeypatch):
    _patch_registry_with_mcp_bash(monkeypatch)
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("bash", command="ls -la /")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for _ in run_assistant_tool_loop(
        user_message="在沙箱里执行命令", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        allow_write=True,
    ):
        pass

    confirms = [e for e in events if e[0] == "tool_confirm" and e[1].get("tool") == "bash"]
    assert len(confirms) == 1, f"bash 必须走确认门：{events[:8]}"
    assert outcome.confirm_requests == 1
    # 确认门路径绝不真正执行：没有 bash 的成功结果
    bash_success = [e for e in events if e[0] == "tool_result"
                    and e[1].get("tool") == "bash" and e[1].get("status") == "success"]
    assert not bash_success


@pytest.mark.asyncio
async def test_完全相同的重复调用被拦截且循环立即收敛(monkeypatch):
    """第 1 轮执行 web_search(x)；第 2 轮模型原样重发 → 拦截 + 整轮全重复 → 不再规划第 3 轮"""
    execute_counter = []
    _patch_registry_counted(monkeypatch, execute_counter)
    calls = _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("web_search", query="whale-girl 插件")], "finish_reason": "tool_calls"},
        {"content": "", "tool_calls": [_tc("web_search", query="whale-girl 插件")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},  # 不应到达
    ])
    events, outcome = [], AssistantToolOutcome()

    async for _ in run_assistant_tool_loop(
        user_message="修复 whale-girl", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        max_rounds=3,
    ):
        pass

    # 只真正执行过 1 次；第 2 轮的同参调用被拦截
    assert len(execute_counter) == 1, f"重复调用必须拦截：{execute_counter}"
    assert outcome.duplicate_calls_blocked == 1
    blocked = [e for e in events if e[0] == "tool_result" and e[1].get("error") == "duplicate_call_blocked"]
    assert len(blocked) == 1
    assert "第 1 轮" in blocked[0][1]["result"]
    # 第 2 轮全重复 → 立即收敛：LLM 只被规划了 2 轮
    assert len(calls) == 2, f"全重复轮不得再规划下一轮：实际 {len(calls)} 轮"
    assert outcome.rounds_used == 2


@pytest.mark.asyncio
async def test_不同参数的连环查证不受影响(monkeypatch):
    """回归保护：换参数的正常连环调用照常执行、照常折叠进下一轮"""
    execute_counter = []
    _patch_registry_counted(monkeypatch, execute_counter)
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("web_search", query="第一次")], "finish_reason": "tool_calls"},
        {"content": "", "tool_calls": [_tc("web_search", query="第二次 换个关键词")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for _ in run_assistant_tool_loop(
        user_message="查资料", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        max_rounds=3,
    ):
        pass

    assert len(execute_counter) == 2
    assert outcome.duplicate_calls_blocked == 0
    assert outcome.rounds_used == 3

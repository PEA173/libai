"""P2 助手工具循环：原生 function calling 多轮工具执行的契约

钉六条：
1. 多轮接管：round1 工具调用 → 执行 → round2 <DONE> → took_over=True，
   kb_extra_context/kb_sources 与冻结管线同形，SSE 事件齐全；
2. 模型首轮拒绝用工具 → 不 yield 任何事件、took_over=False（调用方回退冻结路径）；
3. 工具执行失败 → error 事件 + 「执行失败」块，循环继续不中断；
4. 轮数预算封顶（max_rounds）；
5. ollama / 白名单外异常 → 诚实回退；
6. web_search 空结果 →「暂无相关结果（已尝试联网检索…）」诚实归一（阶段三·步骤一）。
"""
import json

import pytest

from app.core import assistant_tool_loop as atl
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop


def _make_emit(events):
    """emit 工厂：捕获 (event_type, payload) 并产出与 ai.py 同形的 SSE 字符串"""
    async def emit(event_type, data):
        events.append((event_type, data))
        yield f"data: {json.dumps({'type': event_type, **data}, ensure_ascii=False)}\n\n"
    return emit


def _patch_registry(monkeypatch, execute_results=None):
    """把注册表换成双工具假注册表（web_search + query_characters，均 READ）"""
    meta = [
        {"name": "web_search", "description": "搜索互联网", "category": "search",
         "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
         "permission_level": "READ"},
        {"name": "query_characters", "description": "查询角色", "category": "narrative",
         "parameters": {"type": "object", "properties": {"novel_id": {"type": "string"}}, "required": ["novel_id"]},
         "permission_level": "READ"},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names",
                        classmethod(lambda cls: {"web_search", "query_characters"}))
    # S2/S4: authorize_tool 读取 _registry.permission_level，需同步补齐
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "web_search": {"name": "web_search", "category": "search", "permission_level": "READ"},
        "query_characters": {"name": "query_characters", "category": "narrative", "permission_level": "READ"},
    })

    async def fake_execute(cls, name, args, preview_mode=False):
        if execute_results is not None:
            return execute_results(name, args)
        if name == "web_search":
            return {"success": True, "data": {"results": [
                {"title": "圣墟", "url": "https://example.com/shengxu", "snippet": "高武经典"},
            ]}}
        return {"success": True, "data": {"characters": [{"name": "江贺"}]}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))


def _patch_llm(monkeypatch, rounds):
    """call_llm_structured 依序返回预设轮次；记录每轮收到的 tools"""
    calls = []

    async def fake_llm(messages, **kwargs):
        calls.append({"messages": [m.get("content", "") for m in messages], "tools": kwargs.get("tools")})
        return rounds[min(len(calls) - 1, len(rounds) - 1)]

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)
    return calls


def _tc(name, **args):
    return {"id": f"call_{name}", "name": name, "arguments": args or {"q": "x"}}


@pytest.mark.asyncio
async def test_two_round_takeover_produces_kb_sources_and_events(monkeypatch):
    _patch_registry(monkeypatch)
    calls = _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("web_search", query="圣墟 高武")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="搜一下高武小说", history_messages=[], novel_id="123",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
    ):
        pass

    assert outcome.took_over is True
    assert outcome.rounds_used == 2
    assert outcome.tool_calls_executed == 1
    assert outcome.tool_decision["mode"] == "AGENT_TOOL"
    assert any("【工具结果：web_search】" in b for b in outcome.kb_extra_context)
    # web_search 的 kb 块必须带证据策略头（防止模型拿记忆里的旧日期作答）
    assert any(b.startswith("WEB SEARCH EVIDENCE POLICY") for b in outcome.kb_extra_context)
    shengxu = next((s for s in outcome.kb_sources if s["url"] == "https://example.com/shengxu"), None)
    assert shengxu is not None
    # 来源标题取 JSON 结构里的真实标题，而不是重复的工具名（引用芯片可读性）
    assert shengxu["title"] == "圣墟"
    kinds = [e[0] for e in events]
    assert "tool_start" in kinds and "tool_progress" in kinds and "tool_result" in kinds
    assert kinds.count("tool_result") == 1
    # 每轮都带 tools schema；第二轮规划上下文里有上一轮结果
    assert calls[0]["tools"] and calls[1]["tools"]
    assert any("工具结果汇总" in c for c in calls[1]["messages"])


@pytest.mark.asyncio
async def test_round1_decline_falls_back_silently(monkeypatch):
    _patch_registry(monkeypatch)
    _patch_llm(monkeypatch, [{"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"}])
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="你好", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
    ):
        pass

    assert outcome.took_over is False
    assert events == []  # 未接管就一个事件都不许发，调用方静默回退


@pytest.mark.asyncio
async def test_tool_failure_continues_loop(monkeypatch):
    _patch_registry(monkeypatch, execute_results=lambda name, args: {"success": False, "error": "网络超时"})
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("web_search", query="x")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="搜一下", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
    ):
        pass

    assert outcome.took_over is True
    err_events = [d for t, d in events if t == "tool_result" and d.get("status") == "error"]
    assert len(err_events) == 1
    assert any("执行失败" in b for b in outcome.kb_extra_context)


@pytest.mark.asyncio
async def test_max_rounds_budget(monkeypatch):
    _patch_registry(monkeypatch)
    # 2026-10-22 防打转：完全相同的「工具+参数」第二轮起会被拦截，
    # 所以这里两轮必须换不同参数，才能各自执行、验证轮数预算。
    alternating_tools = [
        {"content": "", "tool_calls": [_tc("query_characters", novel_id="1")], "finish_reason": "tool_calls"},
        {"content": "", "tool_calls": [_tc("query_characters", novel_id="2")], "finish_reason": "tool_calls"},
    ]
    calls = _patch_llm(monkeypatch, alternating_tools)
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="连环查", history_messages=[], novel_id="123",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
        max_rounds=2,
    ):
        pass

    assert len(calls) == 2
    assert outcome.rounds_used == 2
    assert outcome.tool_calls_executed == 2
    assert outcome.duplicate_calls_blocked == 0
    assert outcome.took_over is True


@pytest.mark.asyncio
async def test_allow_web_false_excludes_web_tools(monkeypatch):
    captured = {}

    async def fake_llm(messages, **kwargs):
        captured["tool_names"] = [t["function"]["name"] for t in (kwargs.get("tools") or [])]
        return {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setenv("ASSISTANT_PRIMITIVE_TOOLS", "0")
    _patch_registry(monkeypatch)
    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)
    outcome = AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="查一下角色", history_messages=[], novel_id="123",
        emit=_make_emit([]), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
        allow_web=False,
    ):
        pass

    assert outcome.took_over is False  # 首轮拒绝 → 回退
    assert "web_search" not in captured["tool_names"]
    assert "query_characters" in captured["tool_names"]
    assert "hybrid_search" not in captured["tool_names"]  # 白名单里有，但假注册表没注册 → 不出现


@pytest.mark.asyncio
async def test_primitive_mode_exposes_9_compact_tools_and_skips_chitchat_with_dou(monkeypatch):
    from app.core.assistant_tool_loop import _should_skip_tool_loop_for_chitchat

    assert _should_skip_tool_loop_for_chitchat("你都会做什么？") is True
    assert _should_skip_tool_loop_for_chitchat("你都可以干什么呢") is True
    assert _should_skip_tool_loop_for_chitchat("帮我查一下第3章的角色") is False

    captured = {}

    async def fake_llm(messages, **kwargs):
        captured["tool_names"] = [t["function"]["name"] for t in (kwargs.get("tools") or [])]
        return {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setenv("ASSISTANT_PRIMITIVE_TOOLS", "1")
    _patch_registry(monkeypatch)
    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)
    outcome = AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="查一下角色", history_messages=[], novel_id="123",
        emit=_make_emit([]), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
        allow_web=False,
    ):
        pass

    assert len(captured["tool_names"]) == 9
    assert "novel_read" in captured["tool_names"]
    assert "domain_help" in captured["tool_names"]


@pytest.mark.asyncio
async def test_ollama_returns_without_anything(monkeypatch):
    outcome = AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="x", history_messages=[], novel_id=None,
        emit=_make_emit([]), outcome=outcome,
        provider="ollama", api_key="ollama", base_url="http://localhost:11434", model="q",
    ):
        pass

    assert outcome.took_over is False


@pytest.mark.asyncio
async def test_llm_crash_falls_back(monkeypatch):
    _patch_registry(monkeypatch)

    async def broken_llm(messages, **kwargs):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", broken_llm)
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="x", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
    ):
        pass

    assert outcome.took_over is False
    assert events == []


@pytest.mark.asyncio
async def test_write_tool_emits_confirm_and_never_executes(monkeypatch):
    """WRITE 调用流内绝不执行：发 tool_confirm 事件 + novel_id 透明补全，
    注册表 execute_tool 不被触碰；下一轮规划上下文告知模型「已提交作者确认」"""
    executed = []

    async def fake_execute(cls, name, args, preview_mode=False):
        executed.append(name)
        return {"success": True, "data": "不应被调用"}

    meta = [
        {"name": "character.update", "description": "更新角色", "category": "character",
         "parameters": {"type": "object",
                        "properties": {"novel_id": {"type": "string"}, "name": {"type": "string"}},
                        "required": ["novel_id"]}},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: set()))
    monkeypatch.setattr(AgentToolRegistry, "get_tools_metadata_by_permission",
                        classmethod(lambda cls, perm: meta if perm == "WRITE" else []))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))
    calls = _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("character.update", role="女性角色")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="把江贺改成女性角色", history_messages=[], novel_id="123",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
        allow_web=False, allow_write=True,
    ):
        pass

    assert executed == []  # 流内绝不执行
    confirms = [d for t, d in events if t == "tool_confirm"]
    assert len(confirms) == 1
    assert confirms[0]["tool"] == "character.update"
    assert confirms[0]["arguments"]["novel_id"] == "123"  # 模型漏填 → 透明补上
    assert outcome.confirm_requests == 1
    assert outcome.took_over is True
    # 下一轮规划上下文告知模型：该调用已提交作者确认
    assert any("已提交作者确认" in c for c in calls[1]["messages"])
    # 收尾决策仍是 AGENT_TOOL
    assert outcome.tool_decision["mode"] == "AGENT_TOOL"


@pytest.mark.asyncio
async def test_empty_web_search_falls_back_honestly(monkeypatch):
    """web_search 空结果 →「暂无相关结果（已尝试联网检索…）」诚实归一（阶段三·步骤一）：
    kb 块 / SSE result / 下一轮 fold 三处同文案；事件结构顺序不变；
    空结果不产 source、不发 retrieval_chunk。"""
    _patch_registry(monkeypatch, execute_results=lambda name, args: {"success": True, "data": []})
    calls = _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("web_search", query="冷门题材趋势")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()

    async for evt in run_assistant_tool_loop(
        user_message="搜一下冷门题材趋势", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
    ):
        pass

    assert outcome.took_over is True
    # 诚实兜底文案三处同源：kb 块、SSE success result、下一轮规划 fold
    assert any("暂无相关结果" in b and "已尝试联网检索" in b for b in outcome.kb_extra_context)
    ok_results = [d for t, d in events if t == "tool_result" and d.get("status") == "success"]
    assert len(ok_results) == 1 and "暂无相关结果" in ok_results[0]["result"]
    assert any("暂无相关结果" in c for c in calls[1]["messages"])
    # 事件结构顺序不变；空结果不产 source / retrieval_chunk
    kinds = [e[0] for e in events]
    assert kinds.index("tool_start") < kinds.index("tool_progress") < kinds.index("tool_result")
    assert "retrieval_chunk" not in kinds
    assert outcome.kb_sources == []

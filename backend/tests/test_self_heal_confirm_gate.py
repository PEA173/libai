"""T-085：自愈重试不得绕过确认门（裁定方案 A）。

缺陷（实测复现）：工具失败后 self_heal_tool_execution 内部**直接执行**重试并把执行结果
当成功返回，循环里直接采用 ⇒ 事件流为 tool_start → tool_progress(healed) →
tool_result(success)，tool_confirm 数量为 0。第一次调用即使被工作区围栏/确认门挡下，
改个参数就能原地执行；同一条路径可用于任意命令。

方案 A：自愈只提议（fixable / arguments / reasoning），修复后的参数当作一次**新的**
调用，重新过 权限档位 → 工作区围栏 → 确认门 → 执行。

本文件钉四件事：
  a. 需确认的工具失败 → 自愈重试必须重新发 tool_confirm，且带的是修复后的参数；
  b. 作者没确认（拒绝）时，改后的命令真的没执行（marker 文件为证）；
  c. 只读工具失败自愈 → 不产生 tool_confirm，照旧自动完成（不给用户加点击）；
  d. agent_plan_service 那条入口同样不绕过（只提议 + 需重新审批，绝不直接执行）。
"""
import sqlite3

import pytest

from app.core import assistant_tool_loop as atl
from app.core.agent_runtime import ToolCallResult
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop
from app.services.agent_plan_service import execute_agent_plan_step, save_plan_version
from app.services.plan_approval_service import plan_approval_service
from tests.llm.test_assistant_tool_loop import _make_emit, _patch_llm, _tc


# ============================================================
# 假注册表：把元数据 + 执行器一起换掉（与 tests/llm 同一手法）
# ============================================================

def _patch_registry(monkeypatch, meta, readonly, executor):
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: set(readonly)))
    monkeypatch.setattr(
        AgentToolRegistry, "get_tools_metadata_by_permission",
        classmethod(lambda cls, perm: [m for m in meta if m.get("permission_level") == perm]),
    )
    monkeypatch.setattr(AgentToolRegistry, "_registry", {m["name"]: m for m in meta})

    async def fake_execute(cls, name, args, preview_mode=False):
        return executor(name, args)

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))


_WRITE_META = [{
    "name": "character.update",
    "description": "更新角色档案",
    "category": "character",
    "parameters": {
        "type": "object",
        "properties": {
            "novel_id": {"type": "string"},
            "name": {"type": "string"},
            "timeout": {"type": "integer"},
        },
        "required": ["novel_id"],
    },
    "permission_level": "WRITE",
}]


def _patch_write_scenario(monkeypatch, tmp_path):
    """WRITE 工具 + preset 允许自动执行（workspace-write）= 缺陷现场。

    首次调用带 timeout="30"（字符串）→ 真的被执行、真的失败；自愈会把 timeout 改成 int。
    执行器落两个 marker：ram_first 证明「首次调用确实跑过」（正控），
    ran_healed 只在「改后的命令被直接执行」时出现 —— 它出现即等于确认门被绕过。
    """
    calls = []
    ran_first = tmp_path / "ran_first.txt"
    ran_healed = tmp_path / "ran_healed.txt"

    def executor(name, args):
        calls.append((name, dict(args)))
        if isinstance(args.get("timeout"), str):
            ran_first.write_text("首次调用（preset 自动执行）真的跑过", encoding="utf-8")
            return {"success": False, "error": "timeout 参数类型必须为整数 (integer)"}
        ran_healed.write_text("改后的命令被直接执行了", encoding="utf-8")
        return {"success": True, "data": {"updated": True}}

    _patch_registry(monkeypatch, _WRITE_META, set(), executor)
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: "workspace-write")
    return calls, ran_first, ran_healed


async def _run_write_loop(monkeypatch):
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("character.update", novel_id="123", title="江贺", timeout="30")],
         "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()
    async for _ in run_assistant_tool_loop(
        user_message="把江贺的档案更新一下", history_messages=[], novel_id="123",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        allow_write=True,
    ):
        pass
    return events, outcome


# ============================================================
# a. 需确认的工具失败 → 自愈 → 重新发 tool_confirm（带修复后的参数）
# ============================================================

@pytest.mark.asyncio
async def test_需确认工具自愈重试必须重新发确认门(monkeypatch, tmp_path):
    calls, ran_first, ran_healed = _patch_write_scenario(monkeypatch, tmp_path)
    events, outcome = await _run_write_loop(monkeypatch)

    confirms = [d for t, d in events if t == "tool_confirm"]
    assert len(confirms) == 1, f"自愈重试必须重新走确认门：{[(t, d.get('status')) for t, d in events]}"
    confirm = confirms[0]
    assert confirm["tool"] == "character.update"
    # 确认框里是**修复后**的参数，且与首次调用明显不同
    assert confirm["arguments"]["timeout"] == 30
    assert confirm["arguments"] != calls[0][1], "确认框必须是改过的参数"
    assert confirm["previous_arguments"]["timeout"] == "30"
    assert confirm["retry"] is True and confirm["retry_attempt"] == 1
    assert confirm.get("heal_note"), "确认框必须说明这是自愈重试"

    # 批准前绝不执行：只有首次调用进过注册表，改后的命令一次都没跑
    assert len(calls) == 1, f"自愈重试不得自行执行：{calls}"
    assert ran_first.exists(), "正控：首次调用在 preset 自动执行下确实跑过"
    assert not ran_healed.exists(), "自愈重试在批准前就被执行了（确认门被绕过）"
    assert outcome.confirm_requests == 1
    # 事件流里能看出「这是一次重试、还没执行」
    retry_progress = [d for t, d in events if t == "tool_progress" and d.get("status") == "heal_retry"]
    assert len(retry_progress) == 1
    assert retry_progress[0]["arguments"]["timeout"] == 30
    assert retry_progress[0]["previous_arguments"]["timeout"] == "30"
    # 旧账：绝不能出现「自愈成功」的假结果
    assert [d for t, d in events
            if t == "tool_result" and d.get("tool") == "character.update"] == []


# ============================================================
# b. 作者拒绝（不点允许）→ 改后的命令真的没执行
# ============================================================

@pytest.mark.asyncio
async def test_拒绝确认后自愈命令真的没执行(monkeypatch, tmp_path):
    calls, ran_first, ran_healed = _patch_write_scenario(monkeypatch, tmp_path)
    events, outcome = await _run_write_loop(monkeypatch)

    # 拒绝 = 确认请求发出后**什么都不点**：整条链路必须停在门外
    assert outcome.confirm_requests == 1
    assert [d for t, d in events if t == "tool_confirm"]
    assert not ran_healed.exists(), f"拒绝后命令仍被执行：{list(tmp_path.iterdir())}"
    assert len(calls) == 1 and calls[0][1]["timeout"] == "30", calls
    assert [d for t, d in events
            if t == "tool_result" and d.get("tool") == "character.update" and d.get("status") == "success"] == []


# ============================================================
# c. 只读工具失败自愈 → 不产生确认门，照旧自动完成
# ============================================================

@pytest.mark.asyncio
async def test_只读工具自愈重试不产生确认门(monkeypatch):
    calls = []
    meta = [{
        "name": "web_search",
        "description": "搜索互联网",
        "category": "search",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["query"],
        },
        "permission_level": "READ",
    }]

    def executor(name, args):
        calls.append(dict(args))
        if isinstance(args.get("limit"), str):
            return {"success": False, "error": "limit 参数类型必须为整数 (integer)"}
        return {"success": True, "data": {"results": [{"title": "圣墟", "url": "https://example.com/shengxu"}]}}

    _patch_registry(monkeypatch, meta, {"web_search"}, executor)
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: "read-only")
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("web_search", query="高武小说", limit="5")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])
    events, outcome = [], AssistantToolOutcome()
    async for _ in run_assistant_tool_loop(
        user_message="搜索一下高武小说", history_messages=[], novel_id=None,
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
    ):
        pass

    # 只读自愈不额外弹确认框，行为与改动前一致：自动重试并拿到结果
    assert [d for t, d in events if t == "tool_confirm"] == []
    assert outcome.confirm_requests == 0
    assert len(calls) == 2, f"只读工具应自动重试一次：{calls}"
    assert calls[1]["limit"] == 5
    results = [d for t, d in events if t == "tool_result" and d.get("tool") == "web_search"]
    assert len(results) == 1 and results[0]["status"] == "success"
    assert any("自愈重试" in b for b in outcome.kb_extra_context)


# ============================================================
# d. agent_plan_service 入口同样不绕过：只提议，需重新审批
# ============================================================

@pytest.fixture
def plan_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t085_plan.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    plan_approval_service.clear()
    yield db_path
    plan_approval_service.clear()


@pytest.mark.asyncio
async def test_plan_service入口自愈不绕过审批门(plan_db, monkeypatch):
    step = {
        "id": "step-1",
        "title": "起草核心档案",
        "description": "创建主角",
        "targetDomain": "character",
        "toolCallName": "character.create",
    }
    save_plan_version("task_t085", "创建主角", [step], novel_id="9999")

    approved_args = {"novel_id": "9999", "name": "萧炎", "character_id": "42"}
    ticket = plan_approval_service.create_ticket(
        step_id="step-1",
        tool_name="character.create",
        arguments=approved_args,
        novel_id="9999",
        task_id="task_t085",
        plan_version="v1",
    )
    ok, err = plan_approval_service.approve_ticket(ticket.ticket_id)
    assert ok, err

    executed = []

    async def fake_execute_tool_call(tool_call, ctx, registry=None, **kwargs):
        args = dict(tool_call.get("arguments") or {})
        executed.append(args)
        return ToolCallResult(
            tool_name=tool_call.get("name", ""),
            arguments=args,
            result={"success": False, "error": "character_id 参数类型必须为 int"},
            error="character_id 参数类型必须为 int",
            success=False,
        )

    monkeypatch.setattr("app.core.agent_runtime.execute_tool_call", fake_execute_tool_call)

    res = await execute_agent_plan_step(
        step_id="step-1", step=step, goal="创建主角", novel_id="9999",
        task_id="task_t085", plan_version="v1", approval_ticket_id=ticket.ticket_id,
    )

    # 只执行过作者批准的原始参数，一次；改后的参数一次都没执行
    assert len(executed) == 1, f"自愈不得在计划链路里自行执行：{executed}"
    assert executed[0]["character_id"] == "42"
    assert res["success"] is False
    proposal = res["heal_proposal"]
    assert proposal is not None, "应给出自愈提议"
    assert proposal["arguments"]["character_id"] == 42
    assert proposal["needs_reapproval"] is True
    assert "未执行" in res["error"] and "重新提交审批" in res["error"]

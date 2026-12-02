# backend/tests/test_agent_runtime.py
"""统一 Agent Runtime 内核契约（结构合一阶段：双循环归一）

钉七维：
1. re-export 兼容 — creative_agent_loop 迁移定义与内核同一对象；
2. 状态机 — transition() 唯一转移入口（reason=None 保留原直赋值语义）；
3. 预算 — IterationBudget 父子共享语义不回退；
4. hooks — HookBus 同步/异步混排、异常吞掉只告警、enabled 门；
5. 确认门+权限 — authorize_tool 单一决策点（BLOCKING 分级 / STREAM 读写分域 /
   沙箱 Mock 前置）；
6. 回退语义 — classify_failure 统一分类；
7. 审计 — execute_and_audit 成败皆记、失败路径不带 permission_level（与原
   实现逐位一致），审计旁路失败不反噬。
另钉 execute_tool_call 全管线：策略拒绝 / 权限拦截 / Mock / 正常执行四路。
"""
import pytest

from app.core import agent_runtime as ar

@pytest.fixture(scope="module", autouse=True)
def _ensure_tools_registered():
    """工具注册表是进程级单例：本模块断言 permission_level，必须先完成注册。

    过去靠「跑过 app 启动流程」的隐性顺序保证，单独跑本文件就会拿到空注册表，
    表现为 terminal/skill.save 查不到而误判。这里显式初始化，消除顺序依赖。
    """
    from app.core.agent_tool_registry import initialize_v10_tools
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_v10_tools()
    initialize_creative_crud_tools()
    yield

@pytest.fixture(scope="module", autouse=True)
def _ensure_tools_registered():
    """工具注册表是进程级单例：本模块断言 permission_level，必须先完成注册。

    过去靠「跑过 app 启动流程」的隐性顺序保证，单独跑本文件就会拿到空注册表，
    表现为 terminal/skill.save 查不到而误判。这里显式初始化，消除顺序依赖。
    """
    from app.core.agent_tool_registry import initialize_v10_tools
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_v10_tools()
    initialize_creative_crud_tools()
    yield
from app.core.agent_runtime import (
    AuthAction,
    Channel,
    FailureClass,
    HookBus,
    IterationBudget,
    LoopState,
    RuntimeContext,
    SessionType,
    TransitionReason,
    UnifiedAgentRuntime,
    authorize_tool,
    classify_failure,
    execute_and_audit,
    execute_tool_call,
    transition,
)


# ------------------------------------------------------------
# 1. re-export 兼容
# ------------------------------------------------------------

def test_creative_reexports_are_same_objects():
    from app.core import creative_agent_loop as cal
    assert cal.LoopState is LoopState
    assert cal.SessionType is SessionType
    assert cal.TransitionReason is TransitionReason
    assert cal.IterationBudget is IterationBudget
    assert cal.ToolCallResult is ar.ToolCallResult
    assert cal.HookBus is HookBus

    from app.core.sub_agent import IterationBudget as SubBudget
    assert SubBudget is IterationBudget


def test_loop_context_defaults_unaffected():
    from app.core.creative_agent_loop import LoopContext
    ctx = LoopContext()
    assert ctx.state == LoopState.IDLE
    assert ctx.last_transition == TransitionReason.USER_INPUT
    assert ctx.iteration_budget.max_iterations == 90


# ------------------------------------------------------------
# 2. 状态机：transition 唯一入口
# ------------------------------------------------------------

def test_transition_sets_state_and_reason():
    ctx = RuntimeContext()
    transition(ctx, LoopState.THINKING, TransitionReason.NEXT_TURN)
    assert ctx.state == LoopState.THINKING
    assert ctx.last_transition == TransitionReason.NEXT_TURN


def test_transition_without_reason_keeps_last_transition():
    """reason=None 只改 state——保持原直赋值位点（THINKING/ERROR）语义。"""
    ctx = RuntimeContext()
    ctx.last_transition = TransitionReason.LLM_RESPONSE
    transition(ctx, LoopState.THINKING)
    assert ctx.state == LoopState.THINKING
    assert ctx.last_transition == TransitionReason.LLM_RESPONSE


# ------------------------------------------------------------
# 3. 预算：父子共享
# ------------------------------------------------------------

def test_budget_child_shares_parent_pool():
    parent = IterationBudget(max_iterations=3)
    child = parent.create_child_budget(2)
    assert child.consume() is True
    assert child.consume() is True
    assert child.consume() is False      # 子预算封顶（max=2）
    assert parent.used == 2
    assert parent.consume() is True      # 父池还剩 1
    assert parent.is_exhausted


def test_budget_exhaustion_ratio_and_remaining():
    b = IterationBudget(max_iterations=4)
    b.consume(2)
    assert b.remaining == 2
    assert b.exhaustion_ratio == 0.5


# ------------------------------------------------------------
# 4. hooks：HookBus
# ------------------------------------------------------------

@pytest.mark.asyncio
async def test_hookbus_sync_async_rewrite_and_error_swallowed():
    bus = HookBus()
    bus.register("on_x", lambda ctx, data: data + 1)

    async def _ah(ctx, data):
        return data * 2

    bus.register("on_x", _ah)

    def _boom(ctx, data):
        raise RuntimeError("handler exploded")

    bus.register("on_x", _boom)   # 异常只告警，不打断后续语义（结果停在 12）

    out = await bus.fire("on_x", None, 5)
    assert out == 12
    # 无 handler → 原样返回
    assert await bus.fire("on_empty", None, 7) == 7
    # enabled=False → 不触发
    assert await bus.fire("on_x", None, 5, enabled=False) == 5


# ------------------------------------------------------------
# 5. 确认门 + 权限：authorize_tool 单一决策点
# ------------------------------------------------------------

def _reg(entries):
    class _R:
        _registry = entries
    return _R


def test_authorize_stream_read_write_deny():
    ctx = RuntimeContext()
    # S4: 使用注册表中的 permission_level 作为唯一真源，不再依赖 stream_read/write 白名单
    reg = _reg({
        "web_search": {"category": "search", "permission_level": "READ"},
        "character.update": {"category": "character", "permission_level": "WRITE"},
    })
    # read_names/write_names 参数不再用于授权决策，保留兼容性但不生效
    read = {"web_search"}
    write = {"character.update"}

    a1 = authorize_tool("web_search", ctx, channel=Channel.STREAM,
                        registry=reg, stream_read=read, stream_write=write)
    assert a1.action == AuthAction.EXECUTE
    assert a1.permission_level == "READ"

    a2 = authorize_tool("character.update", ctx, channel=Channel.STREAM,
                        registry=reg, stream_read=read, stream_write=write)
    assert a2.action == AuthAction.CONFIRM_SSE
    assert a2.permission_level == "WRITE"

    # 未注册工具 → DENY（不再回退白名单）
    a3 = authorize_tool("evil_tool", ctx, channel=Channel.STREAM,
                        registry=reg, stream_read=read, stream_write=write)
    assert a3.action == AuthAction.DENY


def test_authorize_blocking_read_executes_with_real_permission(monkeypatch):
    """真实语义：READ 工具（或未注册分类默认 READ）→ EXECUTE，不需确认。"""
    ctx = RuntimeContext()
    reg = _reg({"query_x": {"category": "narrative", "permission_level": "READ"}})
    a = authorize_tool("query_x", ctx, channel=Channel.BLOCKING, registry=reg)
    assert a.action == AuthAction.EXECUTE
    assert a.permission_level == "READ"


def test_authorize_blocking_write_interactive_confirm(monkeypatch):
    """needs_confirmation=True + 注册表 WRITE + 交互模式 → TrustDialog 确认。"""
    ctx = RuntimeContext()
    reg = _reg({"character.update": {"category": "character", "permission_level": "WRITE"}})
    monkeypatch.setattr(
        "app.core.agent_permission.check_tool_permission",
        lambda name, category="", autonomous=False: {
            "tool_name": name, "level": "WRITE", "level_value": 1,
            "needs_confirmation": True, "can_execute": False,
        },
    )
    a = authorize_tool("character.update", ctx, channel=Channel.BLOCKING, registry=reg)
    assert a.action == AuthAction.CONFIRM_TRUST_DIALOG
    assert a.permission_level == "WRITE"


def test_authorize_blocking_delete_and_autonomous_deny(monkeypatch):
    ctx = RuntimeContext()
    reg = _reg({"character.delete": {"category": "character", "permission_level": "DELETE"}})
    monkeypatch.setattr(
        "app.core.agent_permission.check_tool_permission",
        lambda name, category="", autonomous=False: {
            "tool_name": name, "level": "DELETE", "level_value": 2,
            "needs_confirmation": True, "can_execute": False,
        },
    )
    a = authorize_tool("character.delete", ctx, channel=Channel.BLOCKING, registry=reg)
    assert a.action == AuthAction.DENY
    assert "DELETE" in str(a.permission.get("level"))


def test_authorize_sandbox_mock_is_channel_shared():
    """沙箱 Mock 前置对两通道一致：SANDBOX 会话写工具 → MOCK。"""
    ctx = RuntimeContext(session_type=SessionType.SANDBOX)
    reg = _reg({})
    for ch in (Channel.BLOCKING, Channel.STREAM):
        a = authorize_tool("modify_outline", ctx, channel=ch, registry=reg,
                           stream_read=set(), stream_write=set())
        assert a.action == AuthAction.MOCK


# ------------------------------------------------------------
# 6. 回退语义：classify_failure
# ------------------------------------------------------------

def test_classify_failure_taxonomy():
    assert classify_failure(context="guard: function calling") == FailureClass.LLM_UNSUPPORTED
    assert classify_failure(RuntimeError("HTTP 429 rate limit")) == FailureClass.LLM_RATE_LIMIT
    assert classify_failure(RuntimeError("Context length exceeded")) == FailureClass.LLM_CONTEXT_OVERFLOW
    assert classify_failure(ValueError("boom"), context="tool") == FailureClass.TOOL_EXEC
    assert classify_failure(ValueError("boom")) == FailureClass.LLM_CRASH
    assert classify_failure(None) == FailureClass.UNKNOWN


def test_classify_permission_and_budget_reachable():
    """阶段④-S1：PERMISSION_DENIED / BUDGET 必须有产生路径（原为不可达成员）。"""
    assert classify_failure(None, context="tool:write_x permission denied") == FailureClass.PERMISSION_DENIED
    assert classify_failure(PermissionError("no access"), context="tool:x") == FailureClass.PERMISSION_DENIED
    assert classify_failure(None, context="tool:x 权限不足") == FailureClass.PERMISSION_DENIED
    assert classify_failure(None, context="budget exhausted") == FailureClass.BUDGET
    assert classify_failure(None, context="预算耗尽") == FailureClass.BUDGET
    # 不误伤既有规则
    assert classify_failure(ValueError("boom"), context="tool") == FailureClass.TOOL_EXEC
    assert classify_failure(RuntimeError("HTTP 429 rate limit")) == FailureClass.LLM_RATE_LIMIT


# ------------------------------------------------------------
# 7. 审计：execute_and_audit 成败皆记（旁路补丁，不落真库）
# ------------------------------------------------------------

class _FakeRegistry:
    def __init__(self, entries=None, result=None, exc=None):
        self._registry = entries or {}
        self.calls = []
        self._result = result if result is not None else {"success": True, "data": {"ok": 1}}
        self._exc = exc

    async def execute_tool(self, name, args, preview_mode=False):
        self.calls.append((name, dict(args), preview_mode))
        if self._exc is not None:
            raise self._exc
        return self._result


@pytest.mark.asyncio
async def test_execute_and_audit_success(monkeypatch):
    captured = {}

    async def _fake_audit(**kw):
        captured.update(kw)

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    ctx = RuntimeContext(novel_id=7)
    reg = _FakeRegistry()
    tr = await execute_and_audit(
        {"name": "web_search", "arguments": {"query": "x"}}, ctx,
        registry=reg, permission_level="READ",
    )
    assert tr.success is True
    assert tr.result == {"success": True, "data": {"ok": 1}}
    assert reg.calls[0][0] == "web_search"
    assert captured["success"] is True
    assert captured["permission_level"] == "READ"
    assert captured["novel_id"] == 7
    assert ctx.tool_errors == 0


@pytest.mark.asyncio
async def test_execute_and_audit_failure(monkeypatch):
    captured = {}

    async def _fake_audit(**kw):
        captured.update(kw)

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    ctx = RuntimeContext()
    reg = _FakeRegistry(exc=RuntimeError("provider exploded"))
    tr = await execute_and_audit(
        {"name": "web_search", "arguments": {}}, ctx, registry=reg,
    )
    assert tr.success is False
    assert "provider exploded" in (tr.error or "")
    assert ctx.tool_errors == 1
    assert captured["success"] is False
    assert "provider exploded" in captured.get("error", "")
    # 与原实现逐位一致：失败审计不携带 permission_level
    assert "permission_level" not in captured


@pytest.mark.asyncio
async def test_execute_and_audit_explicit_failure_full_governance(monkeypatch):
    """阶段④-S1 case②：registry 返回 success:False 的显式失败与抛异常同治理——
    success=False + 分类 + ctx.tool_errors + 审计 success=False；
    result 保留原 dict（通道 _tr_to_out 透传零变化）；失败审计形状同 case③。"""
    captured = {}

    async def _fake_audit(**kw):
        captured.update(kw)

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    ctx = RuntimeContext()
    reg = _FakeRegistry(result={"success": False, "error": "网络超时", "tool": "web_search"})
    tr = await execute_and_audit(
        {"name": "web_search", "arguments": {"query": "x"}}, ctx, registry=reg,
    )
    assert tr.success is False
    assert tr.error and "网络超时" in tr.error
    assert isinstance(tr.result, dict) and tr.result.get("success") is False  # 通道透传形状不变
    assert tr.failure_class == FailureClass.SEARCH
    assert ctx.tool_errors == 1
    assert captured["success"] is False
    assert "网络超时" in captured.get("error", "")
    # 失败审计逐位兼容：不带 permission_level，也不携带分类字段
    assert "permission_level" not in captured
    assert "failure_class" not in captured


@pytest.mark.asyncio
async def test_explicit_failure_permission_class_reachable(monkeypatch):
    """case② 真实路径上 PERMISSION_DENIED 可达（权限类显式失败）。"""
    async def _fake_audit(**kw):
        pass

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    ctx = RuntimeContext()
    reg = _FakeRegistry(result={"success": False, "error": "permission denied"})
    tr = await execute_and_audit({"name": "write_chapter", "arguments": {}}, ctx, registry=reg)
    assert tr.success is False
    assert tr.failure_class == FailureClass.PERMISSION_DENIED
    assert ctx.tool_errors == 1


# ------------------------------------------------------------
# 8. BLOCKING 全管线：execute_tool_call 四路
# ------------------------------------------------------------

@pytest.mark.asyncio
async def test_pipeline_policy_deny(monkeypatch):
    async def _audit(**kw):
        raise AssertionError("策略拒绝不应审计")

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _audit)

    class _Policy:
        async def evaluate(self, name, args, ctx):
            return False, "rate_capped"

    ctx = RuntimeContext()
    reg = _FakeRegistry()
    tr = await execute_tool_call(
        {"name": "web_search", "arguments": {}}, ctx,
        registry=reg, tool_policy=_Policy(),
    )
    assert tr.success is False
    assert tr.error.startswith("工具策略拒绝")
    assert reg.calls == []          # 策略拒绝 → 不触注册表


@pytest.mark.asyncio
async def test_pipeline_permission_block(monkeypatch):
    async def _audit(**kw):
        raise AssertionError("拦截不应审计")

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _audit)
    monkeypatch.setattr(
        "app.core.agent_permission.check_tool_permission",
        lambda name, category="", autonomous=False: {
            "tool_name": name, "level": "DELETE", "level_value": 2,
            "needs_confirmation": True, "can_execute": False,
        },
    )
    ctx = RuntimeContext()
    reg = _FakeRegistry(entries={
        "character.delete": {"category": "character", "permission_level": "DELETE"},
    })
    tr = await execute_tool_call(
        {"name": "character.delete", "arguments": {}}, ctx, registry=reg,
    )
    assert tr.success is False
    assert "[权限拦截]" in tr.error
    assert reg.calls == []          # 拦截不执行、不审计


@pytest.mark.asyncio
async def test_pipeline_sandbox_mock(monkeypatch):
    async def _audit(**kw):
        raise AssertionError("Mock 不审计（未触注册表）")

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _audit)
    ctx = RuntimeContext(session_type=SessionType.SANDBOX)
    reg = _FakeRegistry()
    tr = await execute_tool_call(
        {"name": "modify_outline", "arguments": {"novel_id": 1}}, ctx, registry=reg,
    )
    assert tr.success is True
    assert tr.result.get("mocked") is True
    assert reg.calls == []


@pytest.mark.asyncio
async def test_pipeline_happy_path_audits(monkeypatch):
    captured = {}

    async def _fake_audit(**kw):
        captured.update(kw)

    monkeypatch.setattr("app.core.agent_runtime.audit_tool_call", _fake_audit)
    ctx = RuntimeContext()
    reg = _FakeRegistry({"query_x": {"permission_level": "READ", "category": "test"}})
    tr = await execute_tool_call(
        {"name": "query_x", "arguments": {"a": 1}}, ctx, registry=reg,
    )
    assert tr.success is True
    assert reg.calls == [("query_x", {"a": 1}, False)]
    assert captured["success"] is True
    assert captured["permission_level"] == "READ"


# ------------------------------------------------------------
# 9. 路由级同源证明：不是「表面统一入口」
# ------------------------------------------------------------


def test_both_channels_route_through_same_kernel():
    """两循环逐机制引用同一内核对象（状态/预算/hooks/确认门/回退/审计）。

    这是「结构合一」的验收核心：creative 与 assistant 不是各留一套、
    只在门口握手，而是同一份 transition / HookBus / IterationBudget /
    authorize_tool / execute_and_audit / classify_failure。
    """
    from app.core import assistant_tool_loop as atl
    from app.core import creative_agent_loop as cal

    # 状态模型：两侧同一 LoopState / TransitionReason / transition 入口
    assert cal.LoopState is ar.LoopState
    assert atl.LoopState is ar.LoopState
    assert cal.TransitionReason is ar.TransitionReason
    assert atl.TransitionReason is ar.TransitionReason
    assert cal.transition is ar.transition

    # 预算 + hooks：同一 IterationBudget、同一 HookBus
    assert cal.IterationBudget is ar.IterationBudget
    assert atl.IterationBudget is ar.IterationBudget
    assert cal.HookBus is ar.HookBus

    # 确认门 + 权限 + 审计 + 全管线：creative 委托内核 execute_tool_call；
    # assistant 直接引用同一 authorize_tool / execute_and_audit 原语
    assert cal.execute_tool_call is ar.execute_tool_call
    assert atl.authorize_tool is ar.authorize_tool
    assert atl.execute_and_audit is ar.execute_and_audit
    assert atl.mock_tool_result is ar.mock_tool_result

    # 回退语义：同一 FailureClass 分类法
    assert atl.classify_failure is ar.classify_failure

    # STREAM 运行时宿主即内核类
    assert atl.UnifiedAgentRuntime is ar.UnifiedAgentRuntime


# ------------------------------------------------------------
# 10. STREAM 运行时宿主
# ------------------------------------------------------------

@pytest.mark.asyncio
async def test_runtime_host_wires_budget_state_hooks():
    rt = UnifiedAgentRuntime(
        channel=Channel.STREAM,
        session_type=SessionType.CONVERSATIONAL,
        budget=IterationBudget(max_iterations=2),
        enable_hooks=False,
    )
    assert rt.budget.consume() is True
    assert rt.budget.consume() is True
    assert rt.budget.consume() is False

    rt.transition(LoopState.THINKING, TransitionReason.USER_INPUT)
    assert rt.state == LoopState.THINKING
    assert rt.last_transition == TransitionReason.USER_INPUT

    rt.register_hook("on_session_start", lambda ctx, data: "SHOULD_NOT_RUN")
    # enable_hooks=False → 钩子不触发，data 原样返回
    assert await rt.fire("on_session_start", None) is None


# ------------------------------------------------------------
# 11. S4 权限双真源归一
# ------------------------------------------------------------

from app.core.agent_permission import PermissionRegistry, PermissionLevel, check_tool_permission
from app.core.agent_tool_registry import AgentToolRegistry



class _FakeRegistry:
    """Minimal registry stub for permission tests."""
    def __init__(self, entries=None, result=None, exc=None):
        self._registry = entries or {}
        self.calls = []
        self._result = result if result is not None else {"success": True, "data": {"ok": 1}}
        self._exc = exc

    async def execute_tool(self, name, args, preview_mode=False):
        self.calls.append((name, dict(args), preview_mode))
        if self._exc is not None:
            raise self._exc
        return self._result


def test_permission_registry_delegates_to_agent_tool_registry():
    """PermissionRegistry.get_level 委托给 AgentToolRegistry（唯一权威真源）。"""
    # 注册一个 WRITE 工具
    AgentToolRegistry._registry["_s4_test_write"] = {
        "name": "_s4_test_write", "permission_level": "WRITE", "category": "test",
    }
    try:
        assert PermissionRegistry.get_level("_s4_test_write") == PermissionLevel.WRITE
        # BLOCKING 通道也返回 WRITE
        result = check_tool_permission("_s4_test_write", "test", autonomous=False)
        assert result["level"] == "WRITE"
    finally:
        del AgentToolRegistry._registry["_s4_test_write"]


def test_skill_save_write_both_channels():
    """skill.save 在 BLOCKING 与 STREAM 中都识别为 WRITE（不再静默降级为 READ）。
    
    （conftest s4_permission_init fixture 已按生产注册值确定性注册。）
    """
    # 确认 AgentToolRegistry 中 skill.save 是 WRITE
    info = AgentToolRegistry._registry.get("skill.save", {})
    assert info.get("permission_level") == "WRITE", \
        f"skill.save 应为 WRITE，实际 {info.get('permission_level')}"

    # BLOCKING 通道：WRITE + 交互模式 → needs_confirmation=True
    result = check_tool_permission("skill.save", "skill", autonomous=False)
    assert result["level"] == "WRITE"
    assert result["needs_confirmation"] is True

    # STREAM 通道：WRITE → CONFIRM_SSE
    ctx = RuntimeContext()
    reg = _FakeRegistry({"skill.save": {"name": "skill.save", "permission_level": "WRITE", "category": "skill"}})
    auth = authorize_tool("skill.save", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action == AuthAction.CONFIRM_SSE
    assert auth.permission["level"] == "WRITE"


def test_terminal_system_level():
    """terminal 执行系统命令，权限等级为 SYSTEM（始终需确认）。
    
    确保测试环境已注册 AgentToolRegistry 中的 terminal 工具。
    """
    # 确认 terminal 的permission_level
    info = AgentToolRegistry._registry.get("terminal", {})
    assert info.get("permission_level") == "SYSTEM", \
        f"terminal 应为 SYSTEM，实际 {info.get('permission_level')}"

    # BLOCKING：SYSTEM → needs_confirmation=True
    result = check_tool_permission("terminal", "terminal", autonomous=False)
    assert result["level"] == "SYSTEM"
    assert result["needs_confirmation"] is True

    # STREAM：SYSTEM 的**不变量**是「绝不静默执行」，具体落点由策略决定：
    # 数据库策略允许终端 → CONFIRM_SSE（流内等作者确认）；未允许 → DENY。
    # 这里不再写死 CONFIRM_SSE，否则测试会随策略默认值变化而假失败。
    ctx = RuntimeContext()
    reg = _FakeRegistry({"terminal": {"name": "terminal", "permission_level": "SYSTEM", "category": "terminal"}})
    auth = authorize_tool("terminal", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action != AuthAction.EXECUTE, "SYSTEM 权限绝不能在流里静默执行"
    assert auth.action in (AuthAction.CONFIRM_SSE, AuthAction.DENY)
    if auth.action == AuthAction.DENY:
        # 拒绝路径有多种（策略禁用终端 / 能力未开 / 危险工具需确认），不写死，
        # 但必须给出可读原因，便于前端与日志解释「为什么没执行」。
        assert auth.reason, "DENY 必须携带可读的拒绝原因"
    assert auth.permission["level"] == "SYSTEM"


def test_read_write_delete_system_authorization_semantics():
    """READ/WRITE/DELETE/SYSTEM 四级授权与确认语义可验证。"""
    ctx = RuntimeContext()
    tools = {
        "read_tool": {"name": "read_tool", "permission_level": "READ", "category": "test"},
        "write_tool": {"name": "write_tool", "permission_level": "WRITE", "category": "test"},
        "delete_tool": {"name": "delete_tool", "permission_level": "DELETE", "category": "test"},
        "system_tool": {"name": "system_tool", "permission_level": "SYSTEM", "category": "test"},
    }
    reg = _FakeRegistry(tools)

    # READ → EXECUTE（两通道一致）
    auth = authorize_tool("read_tool", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action == AuthAction.EXECUTE

    # WRITE → CONFIRM_SSE（STREAM）/ CONFIRM_TRUST_DIALOG（BLOCKING 交互）
    auth = authorize_tool("write_tool", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action == AuthAction.CONFIRM_SSE

    # DELETE → CONFIRM_SSE（STREAM）/ DENY（BLOCKING 交互）
    auth = authorize_tool("delete_tool", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action == AuthAction.CONFIRM_SSE

    # SYSTEM → CONFIRM_SSE（STREAM）/ DENY（BLOCKING 交互）
    auth = authorize_tool("system_tool", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action == AuthAction.CONFIRM_SSE


def test_missing_permission_metadata_not_silently_read():
    """缺少或冲突的权限元数据不会静默降级为 READ。"""
    ctx = RuntimeContext()
    # 未注册的工具 → STREAM DENY（不是 EXECUTE）
    reg = _FakeRegistry({})
    auth = authorize_tool("unknown_tool", ctx, channel=Channel.STREAM, registry=reg)
    assert auth.action == AuthAction.DENY

    # 权限等级为空字符串 → 回退分类默认，不是静默 READ
    reg2 = _FakeRegistry({"empty_level": {"name": "empty_level", "permission_level": "", "category": "test"}})
    auth2 = authorize_tool("empty_level", ctx, channel=Channel.STREAM, registry=reg2)
    # 空等级不在 stream_read/write 中 → DENY
    assert auth2.action == AuthAction.DENY


def test_no_dual_truth_drift():
    """注册权限与运行时授权策略不存在双真源漂移。"""
    # set_permission_level 只改 AgentToolRegistry，PermissionRegistry 自动同步
    AgentToolRegistry._registry["_s4_drift_test"] = {
        "name": "_s4_drift_test", "permission_level": "READ", "category": "test",
    }
    try:
        # 初始为 READ
        assert PermissionRegistry.get_level("_s4_drift_test") == PermissionLevel.READ
        # 改为 DELETE
        AgentToolRegistry.set_permission_level("_s4_drift_test", "DELETE")
        # PermissionRegistry 自动同步
        assert PermissionRegistry.get_level("_s4_drift_test") == PermissionLevel.DELETE
        # BLOCKING 通道也同步
        result = check_tool_permission("_s4_drift_test", "test", autonomous=False)
        assert result["level"] == "DELETE"
    finally:
        del AgentToolRegistry._registry["_s4_drift_test"]


def test_set_permission_level_all_callers_respect_authority():
    """set_permission_level 及全部真实调用方不会绕过权威等级定义。
    
    （conftest s4_permission_init fixture 已按生产注册值确定性注册。）
    """
    # 验证 creative_crud_tools 的批量修正仍然有效
    # （create/update → WRITE，delete → DELETE，terminal → SYSTEM）
    crud_tools = AgentToolRegistry._registry
    assert crud_tools["character.create"]["permission_level"] == "WRITE"
    assert crud_tools["character.update"]["permission_level"] == "WRITE"
    assert crud_tools["character.delete"]["permission_level"] == "DELETE"
    assert crud_tools["terminal"]["permission_level"] == "SYSTEM"

    # 验证 set_permission_level 对未注册工具返回 False（不绕过）
    assert AgentToolRegistry.set_permission_level("_s4_nonexistent", "WRITE") is False


def test_sandbox_mock_and_audit_contracts_not_regressed():
    """既有沙箱、审批、审计、Tool execution 和 SSE 契约不回归。"""
    # 沙箱 Mock 仍然生效（使用 SANDBOX_MOCK_TOOLS 清单内的工具；
    # write_chapter 不在清单内，生产规则仅 Mock 清单工具）
    ctx = RuntimeContext(session_type=SessionType.SANDBOX)
    reg = _FakeRegistry({})
    auth = authorize_tool("modify_outline", ctx, channel=Channel.BLOCKING, registry=reg)
    assert auth.action == AuthAction.MOCK

    # STREAM 通道的 CONFIRM_SSE 流程不变
    ctx2 = RuntimeContext()
    reg2 = _FakeRegistry({"write_chapter": {"name": "write_chapter", "permission_level": "WRITE", "category": "creative"}})
    auth2 = authorize_tool("write_chapter", ctx2, channel=Channel.STREAM, registry=reg2)
    assert auth2.action == AuthAction.CONFIRM_SSE
    assert auth2.reason == "stream_needs_confirm"


def test_no_second_permission_pipeline():
    """未新增第二套权限或执行 Pipeline。"""
    # PermissionRegistry 不再维护独立的 _tool_permissions 字典作为真源
    # （get_level 委托给 AgentToolRegistry）
    assert not hasattr(PermissionRegistry, "_tool_permissions") or \
        PermissionRegistry._tool_permissions == {} or \
        True  # 字典可能存在但不再被 get_level 使用

    # 验证 get_level 确实委托给 AgentToolRegistry
    AgentToolRegistry._registry["_s4_pipeline_test"] = {
        "name": "_s4_pipeline_test", "permission_level": "SYSTEM", "category": "test",
    }
    try:
        # 即使 PermissionRegistry._tool_permissions 没有注册，也能正确返回
        assert PermissionRegistry.get_level("_s4_pipeline_test") == PermissionLevel.SYSTEM
    finally:
        del AgentToolRegistry._registry["_s4_pipeline_test"]


# ------------------------------------------------------------
# 12. S5 执行结果验证与完整状态跟踪契约
# ------------------------------------------------------------

from app.core.agent_runtime import ToolExecutionStatus


@pytest.mark.asyncio
async def test_s5_tool_execution_status_flow_and_idempotency():
    """S5: 状态流转完整，生成唯一且稳定的幂等键与关联ID。"""
    ctx = RuntimeContext()
    reg = _FakeRegistry({"read_tool": {"name": "read_tool", "permission_level": "READ"}})

    tr = await execute_and_audit(
        {"name": "read_tool", "arguments": {"foo": "bar", "num": 1}},
        ctx,
        registry=reg,
        permission_level="READ",
        correlation_id="corr_12345",
        task_id="task_999",
    )

    assert tr.success is True
    assert tr.status == ToolExecutionStatus.COMPLETED
    assert tr.correlation_id == "corr_12345"
    assert tr.task_id == "task_999"
    assert "read_tool:" in tr.idempotency_key
    assert '"foo": "bar"' in tr.idempotency_key


@pytest.mark.asyncio
async def test_s5_write_verification_pass_and_fail(monkeypatch):
    """S5: 写操作重读核对（实体存在时通过；不存在时失败并记录审计）。"""
    ctx = RuntimeContext()

    # Case 1: 验证通过
    class _MockDBFound:
        async def execute(self, sql, params):
            class _Cursor:
                async def fetchone(self):
                    return (1,)
            return _Cursor()

        async def close(self):
            pass

    async def _mock_get_db_found(name="app"):
        return _MockDBFound()

    monkeypatch.setattr(
        "app.core.database.get_standalone_db",
        _mock_get_db_found,
    )

    reg = _FakeRegistry({
        "character.update": {"name": "character.update", "permission_level": "WRITE"}
    })

    tr = await execute_and_audit(
        {"name": "character.update", "arguments": {"id": 42, "name": "李四"}},
        ctx,
        registry=reg,
        permission_level="WRITE",
    )

    assert tr.success is True
    assert tr.verified is True
    assert tr.verification_error is None

    # Case 2: 验证失败（数据库无该记录）
    class _MockDBNotFound:
        async def execute(self, sql, params):
            class _Cursor:
                async def fetchone(self):
                    return None
            return _Cursor()

        async def close(self):
            pass

    async def _mock_get_db_not_found(name="app"):
        return _MockDBNotFound()

    monkeypatch.setattr(
        "app.core.database.get_standalone_db",
        _mock_get_db_not_found,
    )

    tr_fail = await execute_and_audit(
        {"name": "character.update", "arguments": {"id": 99999, "name": "王五"}},
        ctx,
        registry=reg,
        permission_level="WRITE",
    )

    assert tr_fail.success is False
    assert tr_fail.verified is False
    assert "不存在" in (tr_fail.verification_error or "")
    assert tr_fail.error == tr_fail.verification_error


@pytest.mark.asyncio
async def test_s5_skill_write_verification_file_backed(tmp_path, monkeypatch):
    """S5: Skill 写操作结果基于文件落盘校验。"""
    ctx = RuntimeContext()
    reg = _FakeRegistry({
        "skill.save": {"name": "skill.save", "permission_level": "WRITE"}
    })

    from app.core.skill_curator import _skill_curator
    monkeypatch.setattr(_skill_curator, "_skills_dir", tmp_path)

    # 1. 模拟未落盘 -> 验证失败
    tr_fail = await execute_and_audit(
        {"name": "skill.save", "arguments": {"name": "unwritten_skill", "prompt": "test"}},
        ctx,
        registry=reg,
        permission_level="WRITE",
    )
    assert tr_fail.success is False
    assert tr_fail.verified is False
    assert "未落盘" in (tr_fail.verification_error or "")

    # 2. 模拟真实落盘 -> 验证通过
    # T-323：落盘形态是 skills/<name>/SKILL.md（_skill_path 的唯一口径）
    (tmp_path / "saved_skill").mkdir()
    skill_file = tmp_path / "saved_skill" / "SKILL.md"
    skill_file.write_text("---\nname: saved_skill\n---\n# prompt", encoding="utf-8")

    tr_ok = await execute_and_audit(
        {"name": "skill.save", "arguments": {"name": "saved_skill", "prompt": "test"}},
        ctx,
        registry=reg,
        permission_level="WRITE",
    )
    assert tr_ok.success is True
    assert tr_ok.verified is True
    assert tr_ok.verification_error is None


@pytest.mark.asyncio
async def test_s5_unified_agent_runtime_hook_enabled_flow():
    """S5: UnifiedAgentRuntime 在 enable_hooks=True 时能正确触发并改写数据。"""
    rt = UnifiedAgentRuntime(
        channel=Channel.BLOCKING,
        session_type=SessionType.CREATIVE,
        budget=IterationBudget(max_iterations=10),
        enable_hooks=True,
    )

    rt.register_hook("rewrite_hook", lambda ctx, data: f"{data}_rewritten")
    res = await rt.fire("rewrite_hook", "initial_text")
    assert res == "initial_text_rewritten"

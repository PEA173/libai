"""T-013b Agent 三档权限 → 运行时工具执行门禁。

钉四件事（不依赖运行中的 FastAPI 进程，全部走真实代码路径）：
  ① 低档（incubation / creative）调用本档 ceiling 之外的「更高档专属工具」→
     结构化 tier_denied，且**真实副作用未发生**（工具函数是写文件的真函数，
     文件不存在 = 执行从未开始）；即使该档策略白名单手写了那个键也不行（交集）。
  ② 不传 tier = global：同样的工具、同样的策略 → 照旧执行（对照断言，行为不变）。
  ③ tier 不来自请求/工具参数：工具调用参数里塞 tier="global" 也不改变判定；
     并静态断言内核没有从 payload/arguments 读档位的路径。
  ④ 每档读自己那一行策略（agent_security_policy::<tier>），global 仍用历史键。
"""
import json
import pathlib
import sqlite3

import pytest

from app.core import agent_runtime
from app.core.agent_runtime import (
    AuthAction,
    Channel,
    RuntimeContext,
    authorize_tool,
    resolve_session_tier,
    tier_denied_error,
)
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop
from app.core import assistant_tool_loop as atl
from tests.llm.test_assistant_tool_loop import _make_emit, _patch_llm, _tc

SIDE_EFFECT_TEXT = "副作用发生了"


# ============================================================
# 隔离策略库：authorize_tool 每次都现读 settings 表
# ============================================================

@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    db_path = tmp_path / "tier_gate.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


def _write_policy(db_path, key, payload):
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, ?)",
            (key, json.dumps(payload), "agent_security"),
        )
        conn.commit()


def _allowing_policy(tools):
    """一份「用户已经放开这些写工具」的策略：门禁若只看策略，就会放行。"""
    return {
        "mutation_gate_mode": "autonomous_whitelist",
        "plan_approval_enforced": False,
        "allow_terminal": False,
        "autonomous_whitelist": list(tools),
    }


# ============================================================
# 真实的「有副作用」工具：函数体写文件，用来证明被拒时副作用没发生
# ============================================================

def _install_real_write_tool(monkeypatch, tool_name, sentinel, executed):
    """把 tool_name 注册成真实的 WRITE 工具（execute_tool 走真实现，不做 mock）。"""
    async def _real_write(**kwargs):
        sentinel.write_text(SIDE_EFFECT_TEXT, encoding="utf-8")
        return {"success": True, "data": {"id": 1, "written": str(sentinel)}}

    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        tool_name: {
            "name": tool_name,
            "description": "测试用真实写工具（副作用：落盘一个哨兵文件）",
            "category": "character",
            "permission_level": "WRITE",
            "schema": {"type": "object", "properties": {}},
            "func": _real_write,
            "is_async": True,
        },
    })
    monkeypatch.setattr(
        atl, "ASSISTANT_WRITE_TOOL_NAMES",
        [*atl.ASSISTANT_WRITE_TOOL_NAMES, tool_name],
    )

    orig_func = AgentToolRegistry.__dict__["execute_tool"].__func__

    async def _counting_execute(cls, name, arguments, preview_mode=False):
        executed.append(name)
        return await orig_func(cls, name, arguments, preview_mode)

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_counting_execute))


async def _run_loop_once(tier, tool_call_name, tool_args, **loop_kwargs):
    events, outcome = [], AssistantToolOutcome()
    async for _ in run_assistant_tool_loop(
        user_message="用一下这个工具", history_messages=[], novel_id="123",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        allow_write=True, max_rounds=2, tier=tier, **loop_kwargs,
    ):
        pass
    return events, outcome


# ============================================================
# ① 低档 → tier_denied + 副作用未发生（真函数、真文件、真不存在）
# ============================================================

@pytest.mark.parametrize("tier,tool_name,fn_name", [
    ("incubation", "character.create", "character_create"),   # 创作域专属（creative/global）
    ("creative", "plugin_install", "plugin_install"),         # 全局专属
])
async def test_低档调用高档专属工具被拒且副作用未发生(
    policy_db, tmp_path, monkeypatch, tier, tool_name, fn_name,
):
    # 策略层面「已经放开」：若门禁只看用户策略，这个工具会被执行（交集的反证）
    _write_policy(
        policy_db, f"agent_security_policy::{tier}",
        _allowing_policy([tool_name, fn_name]),
    )

    sentinel = tmp_path / "side_effect.txt"
    executed = []
    _install_real_write_tool(monkeypatch, tool_name, sentinel, executed)
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc(fn_name, q="x")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])

    events, outcome = await _run_loop_once(tier, tool_name, {}, )

    denied = [e for e in events if e[0] == "tool_result" and e[1].get("error_code") == "tier_denied"]
    assert len(denied) == 1, f"必须返回结构化 tier_denied：{events[:6]}"
    payload = denied[0][1]
    assert payload["code"] == "tier_denied"
    assert payload["success"] is False
    assert payload["data"]["tier"] == tier
    assert payload["data"]["tool"] == fn_name
    assert "更高档" in payload["data"]["reason"], payload["data"]["reason"]
    assert payload["message"], "必须给出人话解释"

    # 无副作用：文件从未被创建，工具函数从未被执行（连 execute_tool 都没进）
    assert not sentinel.exists(), "被拒后副作用仍然发生了"
    assert executed == [], f"被拒的工具不得进入执行层：{executed}"
    assert outcome.tool_calls_executed == 0


async def test_孵化档被拒时不再走确认门(policy_db, tmp_path, monkeypatch):
    """被拒不等于「等作者确认」：不产生 tool_confirm，前端无从确认后执行。"""
    _write_policy(policy_db, "agent_security_policy::incubation", _allowing_policy(["character.create"]))
    sentinel = tmp_path / "side_effect.txt"
    executed = []
    _install_real_write_tool(monkeypatch, "character.create", sentinel, executed)
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("character_create")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])

    events, outcome = await _run_loop_once("incubation", "character.create", {})

    assert [e for e in events if e[0] == "tool_confirm"] == []
    assert outcome.confirm_requests == 0
    assert not sentinel.exists()


# ============================================================
# ② 不传 tier = global：同样配置照旧执行（对照，行为不变）
# ============================================================

@pytest.mark.parametrize("tier", [None, "global", ""])
async def test_不传tier等价global_照旧执行(policy_db, tmp_path, monkeypatch, tier):
    _write_policy(policy_db, "agent_security_policy", _allowing_policy(["character.create"]))

    sentinel = tmp_path / "side_effect.txt"
    executed = []
    _install_real_write_tool(monkeypatch, "character.create", sentinel, executed)
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("character_create", q="x")], "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])

    events, outcome = await _run_loop_once(tier, "character.create", {})

    assert [e for e in events if e[1].get("error_code") == "tier_denied"] == []
    assert executed == ["character_create"], "global 档必须照旧执行（与改造前一致）"
    assert sentinel.exists(), "global 档必须真的产生副作用（证明门禁没有误拦）"
    assert outcome.tool_calls_executed == 1


def test_档位解析缺省与非字符串一律global():
    assert resolve_session_tier(RuntimeContext()) is agent_runtime.AgentTier.GLOBAL
    assert resolve_session_tier(RuntimeContext(tier=None)) is agent_runtime.AgentTier.GLOBAL
    assert resolve_session_tier(RuntimeContext(tier="")) is agent_runtime.AgentTier.GLOBAL
    assert resolve_session_tier(RuntimeContext(tier="incubation")) is agent_runtime.AgentTier.INCUBATION
    # 非字符串（如既有测试里的 MagicMock ctx）不得抛错，也不得凭空收窄
    class _Odd:
        tier = object()
    assert resolve_session_tier(_Odd()) is agent_runtime.AgentTier.GLOBAL
    assert resolve_session_tier(object()) is agent_runtime.AgentTier.GLOBAL


# ============================================================
# ③ 结构化错误体 + 两通道一致 + tier 不来自参数
# ============================================================

def _reg(tool_name, permission_level="WRITE"):
    class _R:
        _registry = {tool_name: {"name": tool_name, "permission_level": permission_level}}
    return _R


@pytest.mark.parametrize("channel", [Channel.STREAM, Channel.BLOCKING])
@pytest.mark.parametrize("tier,tool_name,granted_by", [
    ("incubation", "character.create", ["global", "creative"]),
    ("creative", "plugin_install", ["global"]),
])
def test_结构化tier_denied错误体(policy_db, channel, tier, tool_name, granted_by):
    ctx = RuntimeContext(tier=tier)
    auth = authorize_tool(
        tool_name, ctx, channel=channel, registry=_reg(tool_name),
        stream_read=set(), stream_write={tool_name},
    )
    assert auth.action == AuthAction.DENY
    assert auth.reason == "tier_denied"
    err = auth.error
    assert err is not None
    assert set(err) == {"code", "success", "error_code", "message", "data"}
    assert err["code"] == "tier_denied" and err["error_code"] == "tier_denied"
    assert err["success"] is False
    assert err["data"]["tier"] == tier
    assert err["data"]["tool"] == tool_name
    assert err["data"]["granted_by"] == granted_by
    assert "更高档" in err["data"]["reason"]
    assert err["message"].startswith(("全局 AI", "孵化 AI", "创作 AI"))


def test_未登记键同样按档拒绝且理由是人话(policy_db):
    # T-013c 把 web_search 等只读检索键登记进了低档 ceiling，此处改用真正未登记的
    # 外部工具名，保持「未登记键 → 按档拒绝」这条语义仍被钉住。
    ctx = RuntimeContext(tier="incubation")
    auth = authorize_tool("mcp_external_scratchpad", ctx, channel=Channel.STREAM,
                          registry=_reg("mcp_external_scratchpad", "READ"),
                          stream_read={"mcp_external_scratchpad"})
    assert auth.action == AuthAction.DENY
    assert auth.error["data"]["tier"] == "incubation"
    assert "未登记" in auth.error["data"]["reason"]


def test_本档ceiling内的工具不被档位门禁拦截(policy_db):
    """档位必须是「分域」而不是「一刀切」：本档允许的键照常走后续策略判定。"""
    for tier, allowed in (("incubation", "world_setting.create"),
                          ("creative", "character.create")):
        auth = authorize_tool(
            allowed, RuntimeContext(tier=tier), channel=Channel.STREAM,
            registry=_reg(allowed), stream_read=set(), stream_write={allowed},
        )
        assert auth.action != AuthAction.DENY or auth.reason != "tier_denied"
        assert tier_denied_error(agent_runtime.AgentTier.parse(tier), allowed) is None


async def test_tier不只来自ctx_工具参数里的tier无效(policy_db, tmp_path, monkeypatch):
    """工具调用参数里塞 tier / 前端请求体里的 tier 都不参与判定：只看 ctx.tier。"""
    _write_policy(policy_db, "agent_security_policy::incubation", _allowing_policy(["character.create"]))
    _write_policy(policy_db, "agent_security_policy", _allowing_policy(["character.create"]))
    sentinel = tmp_path / "side_effect.txt"
    executed = []
    _install_real_write_tool(monkeypatch, "character.create", sentinel, executed)
    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("character_create", tier="global", novel_id="123")],
         "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])

    events, _outcome = await _run_loop_once("incubation", "character.create", {})

    assert [e for e in events if e[1].get("error_code") == "tier_denied"], "参数里的 tier 不得生效"
    assert not sentinel.exists()
    assert executed == []


def test_内核对档位只有ctx这一个来源():
    src = pathlib.Path(agent_runtime.__file__).read_text(encoding="utf-8")
    assert "session_tier = resolve_session_tier(ctx)" in src
    for forbidden in ('arguments.get("tier"', "arguments['tier']", 'payload.get("tier"',
                      'args.get("tier"', 'data.get("tier"'):
        assert forbidden not in src, f"内核不得从入参读档位：{forbidden}"


# ============================================================
# ④ 每档读自己那一行策略（global 仍用历史键）
# ============================================================

def test_各档读自己的策略行(policy_db):
    # 全局行：只读沙箱（会拦掉一切写工具）
    _write_policy(policy_db, "agent_security_policy", {"mutation_gate_mode": "read_only"})
    # 创作行：放行 character.create
    _write_policy(policy_db, "agent_security_policy::creative", _allowing_policy(["character.create"]))
    reg = _reg("character.create")

    creative = authorize_tool("character.create", RuntimeContext(tier="creative"),
                              channel=Channel.STREAM, registry=reg,
                              stream_read=set(), stream_write={"character.create"})
    assert creative.action == AuthAction.EXECUTE, "创作档必须读 agent_security_policy::creative"

    global_auth = authorize_tool("character.create", RuntimeContext(),
                                 channel=Channel.STREAM, registry=reg,
                                 stream_read=set(), stream_write={"character.create"})
    assert global_auth.action == AuthAction.DENY
    assert global_auth.reason == "policy_read_only_enforced"

    # 孵化行没写：落到默认策略（不存在 read_only），不串到别人的行
    incubation = authorize_tool("world_setting.create", RuntimeContext(tier="incubation"),
                                channel=Channel.STREAM, registry=_reg("world_setting.create"),
                                stream_read=set(), stream_write={"world_setting.create"})
    assert incubation.reason != "policy_read_only_enforced"

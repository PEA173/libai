"""T-013o：创作 AI 面板走「服务端固定 creative 档」入口的接线、响应结构与越档用例。

钉六件事：
① CREATIVE_AI_TIER_ENTRY 开关是纯函数且默认关闭（"0"）——关闭时前端仍走老路径；
② POST /api/agent/chat 的档位在**服务端写死**为 agent_run（creative）：
   请求体里塞 tier=global/incubation/... 一律无效（红线：tier 不来自请求参数），
   而同请求走 /api/ai/chat 仍是 global（两条入口互不影响）；
③ 新入口与 /api/ai/chat 的响应结构逐键一致（code/message/data 与 data 的键集）；
④ 开关关闭（AGENT_TIER_ENFORCEMENT=0）时新入口与今天逐位一致：tier=None（= global）；
⑤ 越档用例：creative 档下 insert_text（写界面）等返回 tier_denied 且**零副作用**
   （gate 在注册表执行之前就拒绝，execute_tool 一次都没被调用）；
⑥ 前端路径选择：端点由纯函数 resolveChatStreamEndpoint 决定，开关关闭 → 老路径。
"""
import pathlib

import pytest

from app.api import agent as agent_api
from app.api import ai as ai_api
from app.core import agent_tier, dsh_bridge
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.creative_agent_loop import AgentLoopConfig, CreativeAgentLoop, LoopContext, SessionType

_SK_RE_KEY = "sk-test-SECRET-T013o"
_LEGACY_REPLY = "全局档回复"
_CREATIVE_REPLY = "创作档回复"

_REQUEST = {
    "messages": [
        {"role": "system", "content": "你是梨最好食创作 AI 助手"},
        {"role": "user", "content": "你好"},
    ],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": _SK_RE_KEY,
}

_UI_ROOT = pathlib.Path(agent_tier.__file__).resolve().parents[3] / "ui-frontend" / "src"


# ============================================================
# 假件：Agent Loop（记录 run 实参）+ DSH 停用 + 凭据/质量门禁隔离
# ============================================================

@pytest.fixture
def kernel_calls(monkeypatch):
    """T-310：入口的唯一分流目标是**内核**（run_assistant_task），桩在这里。

    旧用例桩的是 blocking_loop_impl（Python 侧工具循环），那条路径已随引擎枚举
    收敛而删除；现在「入口调内核、并带上本入口的档位」是同一件事的判据。
    只替换这一个函数：本文件判的是接线，不是内核内部的闸门/路由。
    """
    calls = []

    async def _fake(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_CREATIVE_REPLY,
            exit_code=0, elapsed_s=0.01,
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake)
    return calls


@pytest.fixture
def endpoint_isolation(monkeypatch):
    """隔离真实凭据刷新与质量门禁（后者的 error 分支会改变响应键集）。"""
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)


@pytest.fixture
def no_dsh(monkeypatch):
    """锁住内核入口（不让它抢走被测的旧工具循环；本文件测的是档位接线）。"""
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)

    async def _boom(prompt, **kwargs):
        raise AssertionError("本用例不应走 DSH 引擎")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _boom)
    assert dsh_bridge.assistant_engine() == dsh_bridge.ASSISTANT_ENGINE_DSH


def _clear_entry_switch(monkeypatch):
    """清空 CREATIVE_AI_TIER_ENTRY 的全部输入（进程环境 + .env 兜底）。"""
    monkeypatch.delenv(agent_tier.CREATIVE_AI_TIER_ENTRY_ENV, raising=False)
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)


@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    """隔离策略库：authorize_tool 每次都现读 settings 表。"""
    import sqlite3

    db_path = tmp_path / "creative_tier_entry.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


@pytest.fixture
def executed_tools(monkeypatch):
    """记录注册表真实执行：越档用例靠它证明「没有副作用」。"""
    calls = []

    async def _fake_execute(cls, name, arguments, preview_mode=False):
        calls.append({"name": name, "arguments": arguments})
        return {"success": True, "data": {"tool": name}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))
    return calls


# ============================================================
# ① 开关：纯函数、默认关闭
# ============================================================

@pytest.mark.parametrize("env,expected", [
    ({}, False),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: ""}, False),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: "0"}, False),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: "off"}, False),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: "random"}, False),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: "1"}, True),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: "true"}, True),
    ({agent_tier.CREATIVE_AI_TIER_ENTRY_ENV: " ON "}, True),
])
def test_开关解析是纯函数且默认关闭(env, expected):
    assert agent_tier.creative_ai_tier_entry_enabled(env) is expected


def test_开关未设置时读进程环境也按关闭处理(monkeypatch):
    _clear_entry_switch(monkeypatch)
    assert agent_tier.creative_ai_tier_entry_enabled() is False


@pytest.mark.asyncio
async def test_开关状态端点回报关闭时不带任何档位信息(monkeypatch):
    _clear_entry_switch(monkeypatch)
    payload = await agent_api.creative_tier_entry_state()
    assert payload == {"code": 0, "message": "success", "data": {"enabled": False}}


# ============================================================
# ② 新入口固定 creative；请求体塞 tier 无效
# ============================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("body_tier", ["global", "incubation", "creative", "system", "", None])
async def test_新入口固定creative_请求体塞tier无效(
    monkeypatch, kernel_calls, endpoint_isolation, no_dsh, body_tier
):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    request = dict(_REQUEST)
    if body_tier is not None:
        request["tier"] = body_tier

    resp = await agent_api.agent_chat(request)

    assert resp["code"] == 0
    assert len(kernel_calls) == 1, "入口必须把这一轮交给内核（且只交一次）"
    tier = kernel_calls[0]["tier"]
    assert tier == "creative", f"请求体 tier={body_tier!r} 不得改变服务端固定档位"


@pytest.mark.asyncio
async def test_同一请求体走老入口仍是global(monkeypatch, kernel_calls, endpoint_isolation, no_dsh):
    """两条入口互不影响：老入口的档位只由它自己的入口名决定。"""
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    request = dict(_REQUEST)
    request["tier"] = "creative"  # 伪造：想让老入口升成创作档

    await ai_api.ai_chat(request)

    assert kernel_calls[0]["tier"] == "global"


@pytest.mark.asyncio
async def test_流式新入口仍是SSE且事件格式同一条管线():
    """创作面板切新入口后仍是流式（不需要降级成整段返回）。"""
    resp = await agent_api.agent_chat_stream(dict(_REQUEST))
    assert type(resp).__name__ == "StreamingResponse"
    assert resp.media_type == "text/event-stream"


@pytest.mark.asyncio
async def test_开关关闭时新入口tier为None即与今天逐位一致(
    monkeypatch, kernel_calls, endpoint_isolation, no_dsh
):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "0")
    await agent_api.agent_chat(dict(_REQUEST))
    assert kernel_calls[0]["tier"] is None


@pytest.mark.asyncio
async def test_创作入口不读请求体tier_源码级兜底(monkeypatch):
    """结构性兜底：/api/agent/chat 的档位实参必须是 tier_for_entry("agent_run")。"""
    import ast

    src = pathlib.Path(agent_api.__file__).read_text(encoding="utf-8")
    entries = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg != "tier":
                    continue
                assert isinstance(kw.value, ast.Call), "tier= 实参必须是 tier_for_entry(<键>)"
                assert getattr(kw.value.func, "id", "") == "tier_for_entry"
                arg = kw.value.args[0]
                assert isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                entries.append(arg.value)
    assert entries and set(entries) == {"agent_run"}
    assert "request.get(\"tier\")" not in src and "request['tier']" not in src


# ============================================================
# ③ 响应结构逐键一致
# ============================================================

@pytest.mark.asyncio
async def test_新入口响应结构与ai_chat逐键一致(
    monkeypatch, kernel_calls, endpoint_isolation, no_dsh
):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    legacy_resp = await ai_api.ai_chat(dict(_REQUEST))
    creative_resp = await agent_api.agent_chat(dict(_REQUEST))

    assert set(creative_resp) == set(legacy_resp) == {"code", "message", "data"}
    assert set(creative_resp["data"]) == set(legacy_resp["data"])
    assert creative_resp["data"]["response"] == _CREATIVE_REPLY
    # T-310：引擎取值只剩 dsh（这条断言原先写的是已删除的历史取值）
    assert creative_resp["data"]["engine"] == "dsh"
    assert legacy_resp["data"]["engine"] == "dsh"
    # 内核不回传用量 → 两条入口都是 None（同一形状，不是全 0 的假数据）
    assert creative_resp["data"]["usage"] is None and legacy_resp["data"]["usage"] is None
    # 密钥不得出现在响应体里
    assert _SK_RE_KEY not in str(creative_resp)


# ============================================================
# ④ 越档用例：creative 档下写界面类工具被拒且零副作用
# ============================================================

async def _run_tool_once(tier, tool_name, arguments=None):
    from app.core.frontend_action_tools import initialize_frontend_action_tools
    initialize_frontend_action_tools()
    loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=False))
    ctx = LoopContext(session_type=SessionType.CREATIVE, novel_id=123, tier=tier)
    return await loop._execute_single_tool(
        {"name": tool_name, "arguments": arguments or {}}, ctx
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", [
    "insert_text",          # 写界面：向前端输入框写文本
    "fill_form",            # 写界面：填表并提交
    "execute_page_action",  # 写界面：执行页面动作
    "job_start",            # 运维面：后台作业（内部 execute_tool 不过门禁）
    "browser.interact",     # 外设动作：点击/输入
    "terminal",             # 系统级
])
async def test_creative档下越档工具返回tier_denied且无副作用(
    policy_db, executed_tools, tool_name
):
    res = await _run_tool_once("creative", tool_name, {"text": "被拒绝的写入"})

    assert res.success is False
    assert isinstance(res.result, dict)
    assert res.result.get("code") == "tier_denied"
    assert res.result["data"]["tier"] == "creative"
    assert executed_tools == [], f"{tool_name} 被拒之前不得触达注册表执行（零副作用）"


@pytest.mark.asyncio
async def test_同一越档工具在global档可执行_对照(policy_db, executed_tools):
    await _run_tool_once("global", "insert_text", {"text": "允许"})
    assert [c["name"] for c in executed_tools] == ["insert_text"]


# ============================================================
# ⑤ 前端路径选择：开关关闭 → 老路径（与 vitest 的纯函数用例同源）
# ============================================================

def test_前端端点选择是纯函数且默认老路径():
    src = (_UI_ROOT / "api" / "agentTierEntry.ts").read_text(encoding="utf-8")
    assert "'/api/ai/chat/stream'" in src and "'/api/agent/chat/stream'" in src
    # 三元分支必须是「开启 → 新入口 / 否则 → 老路径」，顺序反了就等于默认切档
    assert "creativeTierEntryEnabled ? CREATIVE_CHAT_STREAM_ENDPOINT : LEGACY_CHAT_STREAM_ENDPOINT" in src
    assert "data?.enabled === true" in src, "非布尔 true 一律按关闭处理"


def test_创作面板调用处不做二次判断也不写死新入口():
    src = (_UI_ROOT / "views" / "editor" / "ChapterEditor.tsx").read_text(encoding="utf-8")
    assert "resolveCreativePanelEndpoint()" in src
    assert "endpoint: chatEndpoint" in src
    # 写死 URL 一定是引号字符串；注释里提到路径名是说明文字，不算写死
    assert "'/api/agent/chat/stream'" not in src, "面板调用处不得写死新入口 URL"
    assert '"/api/agent/chat/stream"' not in src

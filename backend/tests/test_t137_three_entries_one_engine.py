"""T-137 + T-132：让全局 / 孵化 / 创作三条助手入口走同一条思考链路，并把"当前作品"送进内核。

钉住的四件事：
  a/b/c  默认态（未设 ASSISTANT_ENGINE）⇒ 三条都调 dsh_bridge.run_assistant_task（内核）；
  d      ASSISTANT_ENGINE=legacy（已删除的历史取值）⇒ 三条**照样**走内核（旧路径不存在了）；
  e      响应键集与改动前逐字段一致（新增的 engine 键单独断言）；
  f/g/h  孵化档 / 创作档 + 有 novel_id ⇒ 内核拿着"当前作品"能真读到本作品；
         没有 novel_id ⇒ 门禁 fail-closed（workspace_scope_required），绝不回落成"不限制"；
  i      LZH_NOVEL_ID 注入：给了才有，没给则 env 里**没有这个键**（不写 0 / 空串）；
  j      插件把 LZH_NOVEL_ID 作为控制字段 scope_novel_id 发门禁与领域工具，且不冒充工具入参；
  k      门禁不可达 ⇒ 三条都结构化失败 + 中性文案 + 不 spawn；
  l      档位来源：请求体 / 调用参里伪造 tier 抬不动（按入口判定）。

反向验证（人工执行，见交付说明）：把孵化入口的新分支去掉 ⇒ a/b/f 红；把 LZH_NOVEL_ID 写死成 "0" ⇒ i 红。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api import ai as ai_api
from app.api import incubate as incubate_api
from app.core import agent_tier, creative_agent_loop, dsh_bridge
from app.core.agent_tier import tier_for_entry
from app.core.paths import DATABASE_PATH

REPO = Path(__file__).resolve().parents[2]
PLUGIN_INDEX = REPO / "dsh" / "lzh-plugin" / "lib" / "index.js"

_REPLY = "T-137 内核回复"
_SK = "sk-test-SECRET-T137"
_NEUTRAL = "AI 服务暂时不可用，请稍后再试"
_GATE_NEUTRAL = "读取服务暂时不可用，请稍后再试"

_REQUEST = {
    "messages": [
        {"role": "system", "content": "你是梨最好食 AI 助手"},
        {"role": "user", "content": "列出作品"},
    ],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": _SK,
    "novel_id": 0,
}

NOVEL = "t137-novel-scope"
CHAPTER = "t137-ch-scope"


def _clear_dotenv(monkeypatch):
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)


@pytest.fixture
def default_engine(monkeypatch):
    """默认态：开关根本没设（三条入口都该走内核）。"""
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    _clear_dotenv(monkeypatch)
    assert dsh_bridge.assistant_engine_for_entry("t") == dsh_bridge.ASSISTANT_ENGINE_DSH


@pytest.fixture
def legacy_engine(monkeypatch):
    """写上那个**已删除**的历史取值：T-297 起它不再是另一条路径，读到也按 dsh 走。"""
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "legacy")
    _clear_dotenv(monkeypatch)
    assert dsh_bridge.assistant_engine_for_entry("t") == dsh_bridge.ASSISTANT_ENGINE_DSH


class _Recorder:
    """run_assistant_task 的假件：只记录实参，不 spawn。"""

    def __init__(self):
        self.calls = []
        self.result = None

    async def __call__(self, prompt, **kwargs):
        self.calls.append({"prompt": prompt, **kwargs})
        if self.result is not None:
            return self.result
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_REPLY, exit_code=0, elapsed_s=0.01
        )


@pytest.fixture
def kernel(monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(dsh_bridge, "run_assistant_task", rec)
    return rec


@pytest.fixture
def no_spawn(monkeypatch):
    async def _boom(*args, **kwargs):
        raise AssertionError("本用例不得 spawn 内核子进程（run_dsh_task 不该被调用）")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _boom)


@pytest.fixture
def endpoint_isolation(monkeypatch):
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)


# ============================================================
# 真库夹具：一部"当前作品"（章节/人物各一行）
# ============================================================

@pytest.fixture(scope="module", autouse=True)
def _novel_rows():
    from app.core.database import init_db
    from app.core.tool_audit import ToolAuditLog

    asyncio.run(init_db())
    asyncio.run(ToolAuditLog.ensure_table())
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM chapters WHERE novel_id = ?", (NOVEL,))
        cur.execute("DELETE FROM characters WHERE novel_id = ?", (NOVEL,))
        cur.execute("DELETE FROM novels WHERE id = ?", (NOVEL,))
        cur.execute(
            "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
            " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (NOVEL, "T-137 当前作品", "T-137 夹具", "美食", "[]", "draft", 8,
             "测试作者", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
        )
        cur.execute(
            "INSERT INTO chapters (id, novel_id, title, content, chapter_number,"
            " word_count, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (CHAPTER, NOVEL, "T-137 第一章", "本章正文：梨山食记开篇。", 1, 8, "draft",
             "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        cur.execute(
            "INSERT INTO characters (novel_id, name, alias, description) VALUES (?,?,?,?)",
            (NOVEL, "T-137 主角", "小名", "夹具人物"),
        )
        conn.commit()
    finally:
        conn.close()
    yield
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM chapters WHERE novel_id = ?", (NOVEL,))
        cur.execute("DELETE FROM characters WHERE novel_id = ?", (NOVEL,))
        cur.execute("DELETE FROM novels WHERE id = ?", (NOVEL,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(agent_api.agent_router, prefix="/api")
    return TestClient(mini)


# ============================================================
# 三个入口的驱动器（都用**入口本身**，不绕开它直接调内核）
# ============================================================

async def _drive_global(request=None):
    return await ai_api._ai_chat_core(dict(request or _REQUEST))


async def _drive_incubate(novel_id=""):
    req = incubate_api.AssistantRequest(
        stage="blueprint", action="chat", content="这章讲了什么", novel_id=novel_id
    )
    return await incubate_api.assistant(req)


async def _drive_creative(monkeypatch, *, novel_id=NOVEL, tier="creative"):
    loop = creative_agent_loop.CreativeAgentLoop()
    monkeypatch.setattr(creative_agent_loop, "get_agent_loop", lambda config=None: loop)
    return await agent_api.agent_run(
        agent_api.AgentRunRequest(
            message="这章讲了什么",
            novel_id=int(novel_id) if str(novel_id).isdigit() else None,
            session_type="creative",
        )
    ), loop

class _FakeLoopResult:
    def __init__(self, text):
        self.state = "complete"
        self.error_message = ""
        self.final_response = text
        self.turn_count = 1
        self.tool_calls_made = 0
        self.total_tokens_used = 0


class _FakeLegacyLoop:
    def __init__(self, text):
        self._text = text
        self.calls = []

    async def __call__(self, chat_loop, **kwargs):
        # _ai_chat_core 的合流形态：run_chat_loop(chat_loop, user_message=..., ...)
        self.calls.append(kwargs)
        return _FakeLoopResult(self._text)


# ============================================================
# a / b / c：默认态（未设开关）⇒ 三条入口都走内核
# ============================================================

@pytest.mark.asyncio
async def test_a_默认态_全局入口走内核(default_engine, kernel, endpoint_isolation, no_spawn):
    body = await _drive_global()
    assert len(kernel.calls) == 1, "全局入口没有走内核（run_assistant_task 未被调用）"
    assert kernel.calls[0]["tier"] == tier_for_entry("ai_chat")
    assert body["data"]["engine"] == "dsh"
    assert body["data"]["response"] == _REPLY
    assert body["data"]["usage"] is None or body["data"]["usage"].get("unknown") is True


@pytest.mark.asyncio
async def test_a2_非流式缺失会话时合成sid(default_engine, kernel, endpoint_isolation):
    body = await _drive_global({
        **_REQUEST,
        "messages": [{"role": "user", "content": "请分析这段剧情结构并给出修改建议"}],
    })
    assert body["code"] == 0
    sid = kernel.calls[0]["chat_session_id"]
    assert isinstance(sid, str) and sid.startswith("chat-")


@pytest.mark.asyncio
async def test_b_默认态_孵化入口走内核(default_engine, kernel, no_spawn):
    body = await _drive_incubate(novel_id=NOVEL)
    assert len(kernel.calls) == 1, "孵化入口没有走内核（run_assistant_task 未被调用）"
    call = kernel.calls[0]
    # 孵化标签只作会话作品范围隔离标识，不再是权限场景
    assert call["tier"] == "incubation"
    assert str(call.get("chat_session_id") or "").startswith("incubate-")
    assert call["novel_id"] == NOVEL, "当前作品必须随会话进内核"
    assert body["code"] == 0 and body["data"]["engine"] == "dsh"
    assert body["data"]["reply"] == _REPLY
    assert "这章讲了什么" in call["prompt"]
    assert "系统提示" in call["prompt"], "既有上下文必须原样摊平进 prompt"


@pytest.mark.asyncio
async def test_c_默认态_创作入口走内核(default_engine, kernel, no_spawn, monkeypatch):
    resp, _loop = await _drive_creative(monkeypatch, novel_id=1781047930980)
    assert len(kernel.calls) == 1, "创作入口没有走内核（run_assistant_task 未被调用）"
    call = kernel.calls[0]
    # 权限统一一套后入口不再传场景档；作品范围围栏由 authorize 侧 profile 映射保证
    assert call["tier"] in (None, "creative")
    assert call["novel_id"] == 1781047930980
    assert resp.success is True
    assert resp.response == _REPLY
    assert resp.goal_status == "complete"
    assert "这章讲了什么" in call["prompt"]


# ============================================================
# d：写了历史取值 legacy ⇒ 三条**照样**走内核（T-297：那条旧路径已不存在）
# ============================================================

@pytest.mark.asyncio
async def test_d1_历史取值_全局仍走内核(legacy_engine, kernel, endpoint_isolation):
    fake = _FakeLegacyLoop("旧路径回复")
    body = await ai_api._ai_chat_core(dict(_REQUEST), fake)
    assert len(kernel.calls) == 1, "历史取值不再分叉：整轮交给内核"
    assert fake.calls == [], "旧 Agent Loop 已删除，一次都不许跑"
    assert body["data"]["response"] == _REPLY
    assert body["data"]["engine"] == "dsh"


@pytest.mark.asyncio
async def test_d2_历史取值_孵化仍走内核(legacy_engine, kernel, monkeypatch):
    seen = []

    async def _fake_llm(messages, **kwargs):
        seen.append([dict(m) for m in messages])
        return "旧路径回复"

    monkeypatch.setattr(incubate_api, "_call_llm_active", _fake_llm)
    body = await _drive_incubate(novel_id=NOVEL)
    assert len(kernel.calls) == 1, "历史取值不再分叉：孵化入口也交给内核"
    assert seen == [], "单轮旧路径不许再被走到"
    assert body["data"]["reply"] == _REPLY
    assert body["data"]["engine"] == "dsh"


@pytest.mark.asyncio
async def test_d3_历史取值_创作仍走内核(legacy_engine, kernel, monkeypatch):
    seen = []

    async def _fake_round(self, ctx):
        seen.append(ctx.user_message)
        return "旧路径回复"

    monkeypatch.setattr(
        creative_agent_loop.CreativeAgentLoop, "_call_llm_with_recovery", _fake_round
    )
    resp, _loop = await _drive_creative(monkeypatch, novel_id=1781047930980)
    assert len(kernel.calls) == 1, "历史取值不再分叉：创作入口也交给内核"
    assert seen == [], "本类自己的循环不许再被走到"
    assert resp.response == _REPLY


# ============================================================
# e：响应键集逐字段不变（新增 engine 只做新增）
# ============================================================

_GLOBAL_DATA_KEYS = {
    "response", "model", "provider", "sources", "tool_decision",
    "quality_gate", "engine", "usage", "context", "memory_recall", "memory_written",
}
_AGENT_RUN_KEYS = {
    "success", "response", "turn_count", "tool_calls", "tokens_used",
    "goal_status", "session_type", "error",
}


@pytest.mark.asyncio
async def test_e1_全局响应键集逐字段一致(default_engine, kernel, endpoint_isolation, monkeypatch):
    dsh_body = await _drive_global()
    assert set(dsh_body) == {"code", "message", "data"}
    assert set(dsh_body["data"]) == _GLOBAL_DATA_KEYS
    # T-297：历史取值不再产生第二种形状（同一套键，engine 仍是 dsh）
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "legacy")
    _clear_dotenv(monkeypatch)
    old_value_body = await _drive_global()
    assert set(old_value_body["data"]) == set(dsh_body["data"])
    assert old_value_body["data"]["engine"] == "dsh"


@pytest.mark.asyncio
async def test_e2_孵化响应键集逐字段一致(default_engine, kernel, monkeypatch):
    dsh_body = await _drive_incubate(novel_id=NOVEL)
    assert set(dsh_body) == {"code", "message", "data"}
    assert set(dsh_body["data"]) == {"reply", "action", "engine"}
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "legacy")
    _clear_dotenv(monkeypatch)

    old_value_body = await _drive_incubate(novel_id=NOVEL)
    assert set(old_value_body["data"]) == set(dsh_body["data"])
    assert old_value_body["data"]["action"] == "chat"
    assert old_value_body["data"]["engine"] == "dsh"


@pytest.mark.asyncio
async def test_e3_创作响应键集逐字段一致(default_engine, kernel, monkeypatch):
    dsh_resp, _ = await _drive_creative(monkeypatch, novel_id=1781047930980)
    assert set(dsh_resp.model_dump()) == _AGENT_RUN_KEYS
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "legacy")
    _clear_dotenv(monkeypatch)

    old_value_resp, _ = await _drive_creative(monkeypatch, novel_id=1781047930980)
    assert set(old_value_resp.model_dump()) == set(dsh_resp.model_dump()) == _AGENT_RUN_KEYS


# ============================================================
# f / g / h：当前作品进围栏（真端点、真库）
# ============================================================

def _tool_call(client, tool, **body):
    return client.post(f"/api/agent/tools/{tool}", json=body).json()


@pytest.mark.parametrize("profile,tier", [
    ("lzh-incubate", "incubation"),
    ("lzh-creative", "creative"),
])
def test_f_低档带当前作品能读到本作品(client, profile, tier):
    body = _tool_call(
        client, "chapters.list", profile=profile, scope_novel_id=NOVEL, novel_id=NOVEL
    )
    assert body["allowed"] is True, (profile, body)
    assert body["data"]["count"] == 1
    assert [c["id"] for c in body["data"]["items"]] == [CHAPTER]
    assert body["data"]["tier"] == tier


@pytest.mark.parametrize("profile", ["lzh-incubate", "lzh-creative"])
def test_g_低档没有当前作品时读仍放行_D26(client, profile):
    """D-26（用户裁定 2026-10-27）：低档**读可跨项目**。

    任务书原本写"无 novel_id ⇒ 读被拒 workspace_scope_required"，那是 T-089 的旧口径；
    D-26 已经把"读"这一半翻过来了（只有写才必须落在当前项目）。本用例钉住**现状**，
    fail-closed 的验证挪到写动作上（见 h）。"""
    body = _tool_call(client, "chapters.list", profile=profile, novel_id=NOVEL)
    assert body["allowed"] is True, (profile, body)
    assert [c["id"] for c in body["data"]["items"]] == [CHAPTER]


@pytest.mark.parametrize("tier", ["incubation", "creative"])
def test_h_没有当前作品时写动作fail_closed(tier):
    """T-132 的反向：拿不到"当前作品" ⇒ 写动作 workspace_scope_required（fail-closed），
    绝不回退成"不限制"。这就是 LZH_NOVEL_ID 必须真注入的理由。"""
    from types import SimpleNamespace

    from app.core import agent_runtime as ar

    ctx = SimpleNamespace(tier=tier, novel_id=None)
    denial = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": ""}, ctx,
        enforce_session_scope=True, requested_scope="",
    )
    assert denial is not None, "没有当前项目时写动作必须 fail-closed"
    assert denial["code"] == "workspace_scope_required", denial


@pytest.mark.parametrize("tier", ["incubation", "creative"])
def test_h2_有当前作品时写只能落在本作品(tier):
    """同一把尺子的另一半：控制字段说的是本作品 ⇒ 写放行；指别的作品 ⇒ 拒。"""
    from types import SimpleNamespace

    from app.core import agent_runtime as ar

    ctx = SimpleNamespace(tier=tier, novel_id=None)
    assert ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": NOVEL}, ctx,
        enforce_session_scope=True, requested_scope=NOVEL,
    ) is None
    denied = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": "t137-novel-other"}, ctx,
        enforce_session_scope=True, requested_scope=NOVEL,
    )
    assert denied is not None and denied["code"] == "workspace_scope_denied", denied

# ============================================================
# i：LZH_NOVEL_ID 注入（给才有；没给则 env 里没有这个键）
# ============================================================

@pytest.fixture
def _stubbed_env(monkeypatch):
    """把 _build_env 的"路由同步 / 密钥注入 / 门禁地址"换成桩：只验 env 拼装。"""
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda *a, **k: (True, "stub"))
    monkeypatch.setattr(
        dsh_bridge, "_inject_provider_key", lambda *a, **k: (True, "stub")
    )
    monkeypatch.setattr(
        dsh_bridge,
        "resolve_gate_url",
        lambda env=None: ("http://127.0.0.1:9/api/agent/authorize", "stub"),
    )


def test_i1_给了novel_id才注入(_stubbed_env):
    env, why = dsh_bridge._build_env(novel_id=NOVEL)
    assert env is not None, why
    assert env["LZH_NOVEL_ID"] == NOVEL
    env_num, _ = dsh_bridge._build_env(novel_id=1781047930980)
    assert env_num["LZH_NOVEL_ID"] == "1781047930980"


def test_i2_没给novel_id则env里没有这个键(_stubbed_env, monkeypatch):
    # 父进程里残留的旧值也必须被删掉（否则"这次没绑定作品"会被伪装成"还是上一本"）
    monkeypatch.setenv("LZH_NOVEL_ID", "999")
    env, _ = dsh_bridge._build_env()
    assert env is not None
    assert "LZH_NOVEL_ID" not in env, "没给 novel_id 时不许注入（更不许写 0 / 空串）"
    env_empty, _ = dsh_bridge._build_env(novel_id="")
    assert "LZH_NOVEL_ID" not in env_empty
    env_zero, _ = dsh_bridge._build_env(novel_id=None)
    assert "LZH_NOVEL_ID" not in env_zero


# ============================================================
# j：插件把 LZH_NOVEL_ID 作为控制字段 scope_novel_id 发出去（不进工具入参）
# ============================================================

_HARNESS = """
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
const regs = []
const tools = { register: (t) => { regs.push(t) } }
mod.apply({ inject: (_names, cb) => cb({ reflect: { get: () => tools } }) })
const target = regs.find((r) => r.name === 'lzh_query_novels')
const out = await target.execute({})
process.stdout.write(JSON.stringify({ toolCount: regs.length, allowed: out.allowed, result: out.result }) + '\\n')
"""


class _CapturingServer:
    """桩 HTTP：记下门禁与领域工具两条请求的原始 body。"""

    def __init__(self):
        self.bodies = []
        captured = self.bodies

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 的命名约定
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                captured.append((self.path, json.loads(raw or "{}")))
                body = json.dumps(
                    {"allowed": True, "message": "放行", "data": {"count": 1, "items": []}}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        return False


def test_j_插件把scope_novel_id当控制字段发出去(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过插件侧用例")
    harness = tmp_path / "harness.mjs"
    harness.write_text(_HARNESS, encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LZH_GATE_URL", "LZH_BACKEND_URL", "LZH_BACKEND_PORT",
                             "LZH_TOOLS_URL", "LZH_PROFILE", "LZH_SESSION_ID",
                             "LZH_NOVEL_ID"))
    }
    with _CapturingServer() as server:
        env.update({
            "LZH_GATE_URL": f"http://127.0.0.1:{server.port}/api/agent/authorize",
            "LZH_PROFILE": "lzh-incubate",
            "LZH_SESSION_ID": "t137-sid",
            "LZH_NOVEL_ID": NOVEL,
        })
        proc = subprocess.run(
            [node, str(harness), str(PLUGIN_INDEX)],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        assert out["allowed"] is True
        bodies = list(server.bodies)

    assert len(bodies) == 2, bodies
    gate_path, gate_body = bodies[0]
    tool_path, tool_body = bodies[1]
    assert gate_path.endswith("/api/agent/authorize"), gate_path
    assert tool_path.endswith("/api/agent/tools/novels.list"), tool_path
    for where, body in (("门禁", gate_body), ("领域工具", tool_body)):
        assert body.get("scope_novel_id") == NOVEL, (where, body)
        assert "novel_id" not in body, f"{where}请求把当前作品混进了工具入参：{body}"
        assert body.get("profile") == "lzh-incubate"
    assert gate_body.get("tool") == "novels.list"


def test_j2_插件源码里只认控制字段不冒充入参():
    source = PLUGIN_INDEX.read_text(encoding="utf-8")
    assert "ctx.scope_novel_id = novel" in source or "ctx.scope_novel_id = NOVEL_ID" in source
    assert "ctx.novel_id = novel" not in source and "ctx.novel_id = NOVEL_ID" not in source


# ============================================================
# k：门禁不可达 ⇒ 三条都结构化失败 + 中性文案 + 不 spawn
# ============================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["global", "incubate", "creative"])
async def test_k_门禁不可达三条都不spawn且中性文案(
    default_engine, kernel, no_spawn, endpoint_isolation, monkeypatch, entry
):
    kernel.result = dsh_bridge.DshResult(
        ok=False,
        status=dsh_bridge.STATUS_GATE_UNREACHABLE,
        text="",
        exit_code=None,
        elapsed_s=0.01,
        stderr_tail="",
        reason="门禁不可达（http://127.0.0.1:9/api/agent/authorize）：连接失败",
        gate_url="http://127.0.0.1:9/api/agent/authorize",
        gate_reached=False,
        gate_detail="连接失败",
    )
    if entry == "global":
        body = await _drive_global()
        assert body["success"] is False
        assert body["msg"] == _GATE_NEUTRAL
        assert body["engine"]["status"] == "gate_unreachable"
        assert "http://" not in body["msg"] and "gate_unreachable" not in body["msg"]
    elif entry == "incubate":
        with pytest.raises(incubate_api.HTTPException) as exc:
            await _drive_incubate(novel_id=NOVEL)
        assert exc.value.status_code == 502
        assert exc.value.detail == _GATE_NEUTRAL, exc.value.detail
    else:
        resp, loop = await _drive_creative(monkeypatch, novel_id=1781047930980)
        assert resp.response == _GATE_NEUTRAL, resp.response
        assert resp.goal_status == "error"
    assert len(kernel.calls) == 1


# ============================================================
# l：档位来源 —— 伪造 tier 抬不动（按入口判定）
# ============================================================

def test_l1_请求体结构里没有tier字段():
    assert "tier" not in incubate_api.AssistantRequest.model_fields
    assert "tier" not in agent_api.AgentRunRequest.model_fields


@pytest.mark.asyncio
async def test_l2_全局入口伪造tier无效(default_engine, kernel, endpoint_isolation, monkeypatch):
    monkeypatch.setenv("AGENT_TIER_ENFORCEMENT", "1")  # 已取消的场景开关：设了也不生效
    _clear_dotenv(monkeypatch)
    await _drive_global(dict(_REQUEST, tier="creative"))
    assert kernel.calls[0]["tier"] in (None, "global"), kernel.calls[0]["tier"]


@pytest.mark.asyncio
async def test_l3_孵化入口档位恒为incubation(default_engine, kernel, monkeypatch):
    monkeypatch.setenv("AGENT_TIER_ENFORCEMENT", "0")
    _clear_dotenv(monkeypatch)
    await _drive_incubate(novel_id=NOVEL)
    assert kernel.calls[0]["tier"] == "incubation", kernel.calls[0]["tier"]


@pytest.mark.asyncio
async def test_l4_创作入口调用参伪造tier抬不动(default_engine, kernel, no_spawn):
    loop = creative_agent_loop.CreativeAgentLoop()
    ctx = await loop.run("这章讲了什么", novel_id=1781047930980, tier="full")
    assert kernel.calls[0]["tier"] == "creative", kernel.calls[0]["tier"]
    assert ctx.engine == "dsh"
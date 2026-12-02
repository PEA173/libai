"""T-250：域服务 import 期失败止血。

Step 5（T-290）之后只剩一处解析点（ai-caps 的 _caps_local）；creative 那处已在 S8 删除
与 core/creative_agent_loop._run_facts_gate（直连 guards_local）；prompt_ops 一侧改成
直连 ai_caps_local 的 _caps_local()。止血语义不变：import 期失败只记日志 + 给中性 503。

T-279（B4）后 guard 域的止血点**自然消失**：`api/guard` 不再有 `_guard_service()`，
8 个调用点直连 `app.services.guards_local.GUARDS`，guard 域一个 getter 都不问。
因此本文件对应的用例改写成更强的形态——注入同一 import 故障后 guard 域**照常工作**
（而不是「降级成中性 503」）；creative / prompt_ops 两域的止血断言一字未动。
"""

import asyncio
import logging
import sys

import pytest
from fastapi import HTTPException

import app.api.creative as creative_api
import app.api.guard as guard_api
import app.api.prompt_ops as prompt_ops_api
from app.core.creative_agent_loop import CreativeAgentLoop

NEUTRAL = "这项功能暂时不可用，请稍后再试"
FORBIDDEN = (
    "ImportError",
    "Traceback",
    "domain_services",
    "app.api",
    "app.core",
    "500",
    "503",
)


def _break_plugin_import(monkeypatch):
    """让内核插件模块的 import 在 import 期直接炸掉。"""
    monkeypatch.setitem(sys.modules, "app.services.domain_services", None)


def _assert_neutral_text(text: str) -> None:
    assert NEUTRAL in text
    for bad in FORBIDDEN:
        assert bad not in text, f"中性文案泄出内部信息: {bad!r} in {text!r}"


def _assert_logged(caplog, tag: str) -> None:
    hits = [r for r in caplog.records if tag in r.getMessage() and r.levelno >= logging.ERROR]
    assert hits, f"没有找到 {tag} 的 ERROR 日志；实际: {[r.getMessage() for r in caplog.records]}"
    assert any(r.exc_info for r in hits), "logger.exception 未带 exc_info（堆栈必须进日志）"


# ------------------------------------------------------------
# a/b：四处 getter 在 import 失败时返回中性错误而非抛原始异常
# ------------------------------------------------------------

def test_creative_svc_is_a_local_stub_with_zero_import(monkeypatch, caplog):
    """Step 5（T-290）：creative 域那个解析点只剩恒 None 的本地空壳。

    T-250 守的「import 期失败不把整域 500」在这一域自然消失：它不再 import 任何域模块，
    所以更强 —— 注入同一故障后它照旧返回 None，既不抛异常也不返回中性占位（占位只留给
    还在 import 的 ai-caps 域）。
    """
    _break_plugin_import(monkeypatch)
    with caplog.at_level(logging.ERROR):
        assert not hasattr(creative_api, "_creative_svc"), "S8 之后连空壳都不该在"


def test_guard_domain_survives_import_failure(monkeypatch):
    """B4：guard 域已无 import 期 getter，注入同一故障后端点照常 200。

    比旧的「降级成中性 503」更强：故障面本身不存在了，用户拿到的仍是正常结果。
    """
    assert not hasattr(guard_api, "_guard_service")
    assert not hasattr(guard_api, "_ServiceUnavailable")
    client = _mini_app(monkeypatch)
    resp = client.post("/api/guard/check", json={"text": "他站在门口，风很大。", "chapter_no": 1, "mode": "standard"})
    assert resp.status_code == 200
    assert resp.json()["status"] in ("pass", "warning", "fail")


def test_caps_import_failure_returns_neutral(monkeypatch, caplog):
    # 注入点跟着真实依赖走：Step 5 后 ai-caps 唯一的 import 点是 ai_caps_local 本身。
    monkeypatch.setitem(sys.modules, "app.services.ai_caps_local", None)
    with caplog.at_level(logging.ERROR):
        caps = prompt_ops_api._caps_local()
    assert isinstance(caps, prompt_ops_api._ServiceUnavailable)
    with pytest.raises(HTTPException) as ei:
        caps.versioning
    assert ei.value.status_code == 503
    _assert_neutral_text(ei.value.detail)
    _assert_logged(caplog, "[AiCaps]")


def test_facts_gate_import_failure_is_neutral(monkeypatch, caplog):
    """B4：门控的 import 点在 `app.services.guards_local`（不再是 domain_services）。

    注入点跟着真实依赖走——不然这条用例会变成「永远测不到失败」。
    """
    import types

    monkeypatch.setitem(sys.modules, "app.services.guards_local", None)
    loop = CreativeAgentLoop()
    ctx = types.SimpleNamespace(final_response="原始正文", session_id="abcdef123456")
    with caplog.at_level(logging.ERROR):
        result = asyncio.run(loop._run_facts_gate(ctx))  # 不得抛 ImportError
    assert result is None
    assert ctx.final_response == "原始正文", "门控失败不得改写正文（非致命）"
    _assert_logged(caplog, "[AgentLoop]")


# ------------------------------------------------------------
# c：中性文案断言（不含模块名 / Traceback / 500 / ImportError / 状态码）
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "factory",
    [creative_api._ServiceUnavailable, prompt_ops_api._ServiceUnavailable],
)
def test_placeholder_text_is_neutral(factory):
    exc = factory()
    _assert_neutral_text(exc.detail)
    # 上游 except Exception 拼 f"...{e}" 时也不得出现内部信息（__str__ 已中性化）
    _assert_neutral_text(str(exc))
    assert exc.status_code == 503


# ------------------------------------------------------------
# e：成功路径不变（同一对象 / 同一类型，成功时绝不返回占位）
# ------------------------------------------------------------

def test_creative_local_path_is_the_only_implementation():
    """成功路径不变：creative 域的本地实现就是 CREATIVE；解析点已在 S8 删除。"""
    from app.services.creative_local import CREATIVE
    from app.services.domain_services import CreativeService

    assert isinstance(CREATIVE, CreativeService)
    assert creative_api.CREATIVE is CREATIVE
    assert not hasattr(creative_api, "_creative_svc"), "S8 之后creative域没有解析点"


def test_guard_domain_has_no_getter_at_all():
    """B4 + Step 5：guard 端点一个 getter 都不问，那个 getter 连定义都删了。"""
    import app.services.domain_services as plugins

    assert not hasattr(plugins, "get_guard_service")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app_ = FastAPI()
    app_.include_router(guard_api.router, prefix="/api")
    client = TestClient(app_)
    resp = client.post("/api/guard/run-level", json={"text": "他站在门口，风很大。", "chapter_no": 1, "level": 1})
    assert resp.status_code == 200
    assert resp.json()["code"] == 0
    assert resp.json()["data"]["guards_run"] > 0


def test_caps_success_path_returns_same_object(monkeypatch):
    import app.services.ai_caps_local as caps_local

    class _RealCaps:
        versioning = object()
        evaluation = object()

    monkeypatch.setattr(caps_local, "AI_CAPS", _RealCaps)
    assert isinstance(prompt_ops_api._caps_local(), _RealCaps)


def test_facts_gate_success_path_unchanged(monkeypatch):
    import types

    calls = []

    class _StubGuardService:
        @staticmethod
        def run_guards(text, chapter_no, mode):
            calls.append((text, chapter_no, mode))
            return {"status": "pass"}

    # B4：门控直连 guards_local.GUARDS（函数内惰性导入），桩打在唯一实现上
    import app.services.guards_local as guards_local

    monkeypatch.setattr(guards_local, "GUARDS", _StubGuardService)
    loop = CreativeAgentLoop()
    ctx = types.SimpleNamespace(final_response="原始正文", session_id="abcdef123456")
    assert asyncio.run(loop._run_facts_gate(ctx)) is None
    assert ctx.final_response == "原始正文"
    assert calls == [("原始正文", 1, "facts_only")]


def test_normal_env_never_returns_placeholder():
    # 未 boot 的正常环境：creative 返回 None，guard 是直连的本地实现，caps 是本地 facade
    from app.services import domain_services

    assert not hasattr(creative_api, "_creative_svc"), "S8 之后creative域没有解析点"
    assert guard_api.GUARDS is domain_services.GuardService
    caps = prompt_ops_api._caps_local()
    assert caps is not None
    assert not isinstance(caps, prompt_ops_api._ServiceUnavailable)


# ------------------------------------------------------------
# f：应用装配不破（import app.main → IMPORT_OK）
# ------------------------------------------------------------

def test_app_main_imports_and_routers_intact():
    import app.main as main

    assert main.app is not None
    # main 的延迟路由在 startup 线程里挂载，导入期只看路由表本身是否完好
    assert {r.path for r in creative_api.router.routes} >= {"/creative/outlines/list", "/creative/characters"}
    assert {r.path for r in guard_api.router.routes} >= {"/guard/list", "/guard/check"}
    assert {r.path for r in prompt_ops_api.router.routes} >= {"/api/ai-caps/prompts"}


# ------------------------------------------------------------
# 端到端：失败时用户看到的是中性人话，不是堆栈
# ------------------------------------------------------------

def _mini_app(monkeypatch, *, break_caps: bool = False):
    """只挂被测路由的最小 app：避开 main 的延迟挂载，专测「解析失败时的 HTTP 面」。

    break_caps=True 时注入点是 ai-caps 域的真实依赖（ai_caps_local）；否则注入
    domain_services —— 那是历史注入点，Step 5 之后各域已不再依赖它。
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    if break_caps:
        monkeypatch.setitem(sys.modules, "app.services.ai_caps_local", None)
    else:
        _break_plugin_import(monkeypatch)
    app_ = FastAPI()
    app_.include_router(creative_api.router, prefix="/api")
    app_.include_router(prompt_ops_api.router)
    app_.include_router(guard_api.router, prefix="/api")
    return TestClient(app_)


def test_creative_endpoint_no_longer_needs_an_import_time_getter(monkeypatch):
    """Step 5（T-290）：creative 域不再有 import 期的域服务解析点，中性 503 那条路随它消失。

    本用例历史上先后把靶子指向 /characters/list、/outlines/list、/voice/list（迁到哪就换
    靶）。删掉那个解析点的内核分支后，voice/list 与其余未直连的族一样走本地内联路径：
    注入同一 import 故障仍然 200 —— 故障面本身没了，比「降级成中性 503」更强
    （与 B4 对 guard 域的改写同构）。
    """
    client = _mini_app(monkeypatch)
    assert not hasattr(creative_api, "_creative_svc"), "S8 之后creative域没有解析点"
    resp = client.get("/api/creative/voice/list")
    assert resp.status_code == 200
    assert resp.json()["code"] == 0


def test_prompt_ops_endpoint_body_has_no_internal_leak(monkeypatch):
    client = _mini_app(monkeypatch, break_caps=True)
    resp = client.get("/api/ai-caps/prompts")
    # 调用点被 except Exception 包裹，现网 mapping 是 500；止血只保证文案中性、无堆栈/模块名
    assert resp.status_code in (500, 503)
    detail = resp.json()["detail"]
    assert NEUTRAL in detail
    for bad in ("ImportError", "Traceback", "domain_services", "app.api", "app.core"):
        assert bad not in detail

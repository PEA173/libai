"""T-279（B4）：guard 域 8 个调用点收敛到本地实现直连，元内核依赖删空。

证据门：
a. backend/app 下那个过渡 getter 已连定义一起删除（Step 5 / T-290）；
b. 三个端点与**改前真身**快照（fixtures/t279_guard_endpoints_before.json，改动前经
   uvicorn 真发 HTTP 抓取）同状态码、全字段一致；
c. core/creative_agent_loop._run_facts_gate 仍走 asyncio.to_thread（线程真执行）；
d. 端点结果只由本地实现决定，与任何已删的底座状态无关；
e. 反向灵敏度：把端点看到的服务换掉，d 的快照断言必须变红。
"""

from __future__ import annotations

import ast
import asyncio
import json
import threading
import types
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.guard as guard_api
import app.core.creative_agent_loop as loop_module
from app.services import domain_services, guards_local
from app.services.guards import guard_registry
from app.services.guards.meme_overuse_guard import run_meme_overuse_check

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"
FIXTURE = Path(__file__).with_name("fixtures") / "t279_guard_endpoints_before.json"

#: B4 的 8 个调用点（改前位置）→ 改后每个文件至少这么多处 GUARDS. 直连
DIRECT_CALL_SITES = {
    "api/guard.py": 6,
    "core/agent_tool_registry.py": 1,
    "core/creative_agent_loop.py": 1,
}

TEXT = "他站在门口，风很大。远处传来狗叫声，让他想起了小时候的院子。"


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _client() -> TestClient:
    app_ = FastAPI()
    app_.include_router(guard_api.router, prefix="/api")
    return TestClient(app_)


def _key_fields(body: dict) -> dict:
    data = body["data"] if isinstance(body, dict) and "data" in body else body
    return {k: data.get(k) for k in ("status", "score", "guards_run", "mode")}


# ------------------------------------------------------------
# a：8 个调用点全部直连，内核 getter 在 app 侧只剩定义与过渡注释
# ------------------------------------------------------------

def test_a_guard_getter_is_gone_from_app() -> None:
    """Step 5（T-290）：guard 域的过渡 getter 连定义一起删了，app 下零残留。"""
    hits: dict = {}
    for path in APP_ROOT.rglob("*.py"):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "get_" + "guard_service" in line:
                key = str(path.relative_to(APP_ROOT)).replace(chr(92), "/")
                hits.setdefault(key, []).append(lineno)

    assert hits == {}, hits


def test_a_call_sites_have_no_getter_and_no_ternary_left() -> None:
    for rel, min_guards in DIRECT_CALL_SITES.items():
        src = (APP_ROOT / rel).read_text(encoding="utf-8")
        assert "get_guard_service" not in src, rel + " 仍在问内核 getter"
        assert "_guard_service" not in src, rel + " 仍留着 _guard_service() 壳"
        assert "run_guards if" not in src, rel + " 仍留着 run_guards 三元"
        assert "if _svc is not None" not in src, rel + " 仍留着 _svc is not None 回退"
        assert src.count("GUARDS.") >= min_guards, rel + " 直连点少于 " + str(min_guards)

    assert not hasattr(guard_api, "_ServiceUnavailable")
    assert not hasattr(guard_api, "_guard_service")


def test_a_guard_module_imports_no_removed_base() -> None:
    """guard 域必须直连本地实现：已删底座的模块名不许出现在它的 import 里。"""
    for rel in ("api/guard.py",):
        tree = ast.parse((APP_ROOT / rel).read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
            elif isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
        assert not any("harness_boot" in m or ".kernel_" in m for m in mods), (rel, mods)


# ------------------------------------------------------------
# b：行为等价 —— 三个端点对改前真身快照
# ------------------------------------------------------------

def test_b_endpoints_match_pre_change_snapshot() -> None:
    fx = _fixture()
    client = _client()
    for name, path, wrapped in (
        ("check", "/api/guard/check", False),
        ("run_level", "/api/guard/run-level", True),
        ("run_single", "/api/guard/run-single", True),
    ):
        before = fx["before"][name]
        assert before["status"] == 200, "改前快照 " + name + " 不是 200，快照无效"
        resp = client.post(path, json=fx["payloads"][name])
        assert resp.status_code == before["status"], (name, resp.status_code)
        body = resp.json()
        assert body == before["body"], name + " 响应与改前真身不一致"
        if wrapped:
            assert "data" in body and body["code"] == 0
        keys, before_keys = _key_fields(body), _key_fields(before["body"])
        assert keys == before_keys, (name, keys, before_keys)
        assert keys["guards_run"] == before_keys["guards_run"]
        assert keys["score"] == before_keys["score"]
        assert keys["status"] == before_keys["status"]


def test_b_service_face_is_the_single_local_implementation() -> None:
    assert guards_local.GUARDS is domain_services.GuardService
    assert guards_local.GUARDS.run_guards(text=TEXT, chapter_no=1, mode="standard") == (
        guard_registry.run_guards(text=TEXT, chapter_no=1, mode="standard")
    )
    assert guards_local.GUARDS.run_guard("anti_ai", TEXT, 1) == guard_registry.run_guard("anti_ai", TEXT, 1)
    assert guards_local.GUARDS.list_guards() == guard_registry.list_guards()
    assert guards_local.GUARDS.registry() is guard_registry.GUARD_REGISTRY
    assert guards_local.GUARDS.modes() is guard_registry.GUARD_MODES
    assert guards_local.GUARDS.run_meme_overuse(text=TEXT, stage="standard") == (
        run_meme_overuse_check(text=TEXT, stage="standard")
    )


# ------------------------------------------------------------
# c：asyncio.to_thread 仍是事实门控的执行方式（真线程）
# ------------------------------------------------------------

def test_c_facts_gate_still_executes_via_to_thread(monkeypatch) -> None:
    seen_calls: list = []
    worker_thread_ids: list[int] = []
    loop_thread_ids: list[int] = []

    real_to_thread = asyncio.to_thread

    async def spy(func, /, *args, **kwargs):
        seen_calls.append((func, args))
        return await real_to_thread(func, *args, **kwargs)

    class _Stub:
        @staticmethod
        def run_guards(text, chapter_no, mode):
            worker_thread_ids.append(threading.get_ident())
            return {"status": "pass", "findings": []}

    monkeypatch.setattr(guards_local, "GUARDS", _Stub)
    monkeypatch.setattr(loop_module.asyncio, "to_thread", spy)

    loop = loop_module.CreativeAgentLoop()
    ctx = types.SimpleNamespace(final_response="原始正文", session_id="abcdef123456")

    async def _drive():
        loop_thread_ids.append(threading.get_ident())
        return await loop._run_facts_gate(ctx)

    assert asyncio.run(_drive()) is None

    assert len(seen_calls) == 1, "事实门控必须且只能经 asyncio.to_thread 一次"
    func, args = seen_calls[0]
    assert func is _Stub.run_guards
    assert args == ("原始正文", 1, "facts_only")
    assert worker_thread_ids and loop_thread_ids
    assert worker_thread_ids[0] != loop_thread_ids[0], "守卫必须在别的线程里跑，不能阻塞事件循环线程"
    assert worker_thread_ids[0] != threading.main_thread().ident


# ------------------------------------------------------------
# d：内核 boot 与否不再影响 guard 行为
# ------------------------------------------------------------

class _FakeGuardService:
    """假内核 guards 服务：任何调用都给出与本地实现截然不同的结果。"""

    def __init__(self) -> None:
        self.calls: list = []

    def run_guards(self, *args, **kwargs):
        self.calls.append("run_guards")
        return {"status": "fail", "mode": "kernel", "score": 0.0, "guards_run": 0,
                "findings": [], "findings_count": {"error": 1, "warning": 0, "info": 0},
                "summary": "kernel-service"}

    def run_guard(self, *args, **kwargs):
        self.calls.append("run_guard")
        return {"status": "fail", "score": -1, "findings": [], "summary": "kernel-service"}

    def list_guards(self):
        self.calls.append("list_guards")
        return []

    def modes(self):
        self.calls.append("modes")
        return {}

    def registry(self):
        self.calls.append("registry")
        return {}

    def run_meme_overuse(self, *args, **kwargs):
        self.calls.append("run_meme_overuse")
        return {"status": "fail", "metrics": {"density": -1.0, "flat_chapters": -1},
                "findings": [], "summary": "kernel-service"}


def test_d_guard_endpoints_match_snapshot_without_any_kernel() -> None:
    """Step 5（T-290）：没有内核可问之后，guard 三端点仍逐字节等于改前真身快照。"""
    fx = _fixture()
    client = _client()
    for name, path in (("check", "/api/guard/check"),
                       ("run_level", "/api/guard/run-level"),
                       ("run_single", "/api/guard/run-single")):
        resp = client.post(path, json=fx["payloads"][name])
        assert resp.status_code == 200
        assert resp.json() == fx["before"][name]["body"], name + " 与改前快照不一致"


def test_d_guards_local_is_the_only_service_face() -> None:
    assert guards_local.GUARDS.run_guards(text=TEXT, chapter_no=1, mode="standard") == (
        guard_registry.run_guards(text=TEXT, chapter_no=1, mode="standard")
    )
    assert guards_local.GUARDS.run_guard("anti_ai", TEXT, 1) == guard_registry.run_guard("anti_ai", TEXT, 1)
    assert guards_local.GUARDS.list_guards() == guard_registry.list_guards()
    assert guards_local.GUARDS.modes() is guard_registry.GUARD_MODES
    assert guards_local.GUARDS.registry() is guard_registry.GUARD_REGISTRY
    assert guards_local.GUARDS.run_meme_overuse(text=TEXT, stage="standard") == (
        run_meme_overuse_check(text=TEXT, stage="standard")
    )


# ------------------------------------------------------------
# e：反向灵敏度 —— 把端点看到的服务换掉，d 的对照断言必须红
# ------------------------------------------------------------

def test_e_snapshot_assertion_catches_service_drift(monkeypatch) -> None:
    """反向灵敏度：d 的对照断言抓得住「端点结果被别的服务带偏」。"""
    fx = _fixture()
    monkeypatch.setattr(guard_api, "GUARDS", _FakeGuardService())
    client = _client()
    resp = client.post("/api/guard/check", json=fx["payloads"]["check"])
    assert resp.status_code == 200
    assert resp.json() != fx["before"]["check"]["body"], (
        "把端点看到的 GUARDS 换成假服务后结果居然没变，d 的对照断言没有灵敏度"
    )


def test_e_no_svc_or_ternary_tokens_left_in_the_eight_sites() -> None:
    for rel in DIRECT_CALL_SITES:
        src = (APP_ROOT / rel).read_text(encoding="utf-8")
        assert "_svc" not in src, rel + " 仍残留 _svc"
        assert "is not None else" not in src, rel + " 仍残留 is not None else 三元"

"""T-315 回归：run_pipeline 的两个真 bug。

bug ①：顶层 overall_score 恒为 0（取 results["agents"]["score"]，而真键叫 overall_score）。
bug ②：run_guards 是同步函数却被 await ⇒ TypeError 被 except 吞掉，guards 分支恒为 {"error": ...}。

每条用例都对应任务书 a–e 中的一条；PRE 行为由 test_a_reverse_old_logic_still_returns_zero 反向演示。
"""
import asyncio
import inspect
import threading
from typing import Any, Dict

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.services.proseforge.pipeline_router as pipeline_router
from app.services.guards.guard_registry import run_guards

TEXT = "他推门而入，雨声骤停。长老没有回头。"


def _stub_review(payload: Dict[str, Any]):
    async def _fake(*_args, **_kwargs):
        return payload
    return _fake


def _run(mode: str = "light", chapter_no: int = 7) -> Dict[str, Any]:
    return asyncio.run(pipeline_router.run_pipeline(TEXT, chapter_no, mode=mode, novel_id=""))


# ---------------------------------------------------------------
# a. bug ①：真键 overall_score=88 必须落到顶层
# ---------------------------------------------------------------
def test_a_overall_score_from_overall_score(monkeypatch) -> None:
    monkeypatch.setattr(pipeline_router, "run_agent_review",
                        _stub_review({"overall_score": 88, "status": "WARNING"}))
    assert _run()["overall_score"] == 88


def test_a_reverse_old_logic_still_returns_zero() -> None:
    """反向验证：用修复前的取分逻辑（只认 "score"）跑同一份桩数据，仍是 0。"""
    agents = {"overall_score": 88}

    def _old_pick(agents_result):
        return agents_result["score"] if "score" in agents_result else 0

    assert _old_pick(agents) == 0, "修复前顶层总分恒为 0（本用例即当时的现场）"


# ---------------------------------------------------------------
# b. bug ①：旧键兼容 + 两键不一致时以 overall_score 为准
# ---------------------------------------------------------------
def test_b_legacy_score_only(monkeypatch) -> None:
    monkeypatch.setattr(pipeline_router, "run_agent_review", _stub_review({"score": 70}))
    assert _run()["overall_score"] == 70


def test_b_both_keys_inconsistent_prefers_overall_score(monkeypatch) -> None:
    monkeypatch.setattr(pipeline_router, "run_agent_review",
                        _stub_review({"score": 70, "overall_score": 88}))
    assert _run()["overall_score"] == 88


def test_b_falls_back_to_guard_score(monkeypatch) -> None:
    monkeypatch.setattr(pipeline_router, "run_agent_review",
                        _stub_review({"error": "agent blew up"}))
    result = _run()
    assert result["overall_score"] == result["guards"]["score"]
    assert result["overall_score"] != 0


# ---------------------------------------------------------------
# c. bug ②：guards 分支必须真的跑出守卫结果
# ---------------------------------------------------------------
def test_c_guards_branch_has_no_error(monkeypatch) -> None:
    monkeypatch.setattr(pipeline_router, "run_agent_review", _stub_review({"overall_score": 88}))
    guards = _run()["guards"]
    assert "error" not in guards, guards
    assert guards["status"] in {"pass", "warning", "fail"}
    assert isinstance(guards["score"], (int, float))
    assert guards["guards_run"] >= 1
    assert guards["results"], "至少要有一条守卫明细"


def test_c_reverse_awaiting_sync_guards_yields_error() -> None:
    """反向验证：对同步 run_guards 用 await，拿到的就是修复前那个 error 文案。"""
    async def _old_branch() -> Any:
        return await run_guards(TEXT, 7, mode="draft")

    with pytest.raises(TypeError, match="can't be used in 'await' expression"):
        asyncio.run(_old_branch())


# ---------------------------------------------------------------
# d. bug ②：选「去掉 await」而不是 to_thread —— 断言同线程同步执行
# ---------------------------------------------------------------
def test_d_guards_run_synchronously_on_caller_thread(monkeypatch) -> None:
    """run_guards 是纯内存正则/词表检查，与 /api/guard/* 同线程同步调用即可，
    不必付线程池跳转的代价（也不必担心跨线程上下文）。"""
    assert not inspect.iscoroutinefunction(run_guards)

    seen = {}
    real = pipeline_router.run_guards

    def _probe(*args, **kwargs):
        seen["thread"] = threading.get_ident()
        seen["result"] = real(*args, **kwargs)
        return seen["result"]

    monkeypatch.setattr(pipeline_router, "run_guards", _probe)
    monkeypatch.setattr(pipeline_router, "run_agent_review", _stub_review({"overall_score": 88}))
    result = _run()

    assert seen["thread"] == threading.get_ident(), "守卫应跑在调用线程，没有线程池跳转"
    assert result["guards"] == seen["result"], "guards 必须是同步返回的原样结果"
    assert result["guards"] == run_guards(TEXT, 7, mode="draft")


# ---------------------------------------------------------------
# e. 端点回归：两个 HTTP 端点各一次
# ---------------------------------------------------------------
REVIEW_STUB = {
    "chapter": 7,
    "mode": "light",
    "overall_score": 88,
    "status": "WARNING",
    "agents": [],
    "chief_editor": {"must_fix": [], "should_fix": []},
    "summary": {"total_agents": 0},
}


@pytest.fixture
def client(monkeypatch):
    import app.api.creative as creative_api
    import app.services.proseforge.agents as agents_pkg

    monkeypatch.setattr(agents_pkg, "run_agent_review", _stub_review(REVIEW_STUB))
    monkeypatch.setattr(pipeline_router, "run_agent_review", _stub_review(REVIEW_STUB))

    app = FastAPI()
    app.include_router(creative_api.router, prefix="/api")
    return TestClient(app)


def test_e_endpoint_pipeline_review(client) -> None:
    resp = client.post("/api/creative/pipeline/review", json={
        "content": TEXT, "chapter_no": 7, "mode": "light", "context": None,
    })
    assert resp.status_code == 200, resp.text[:400]
    data = resp.json()["data"]
    assert data["overall_score"] == 88


def test_e_endpoint_run_unified(client) -> None:
    resp = client.post("/api/creative/pipeline/run-unified", json={
        "text": TEXT, "chapter_no": 7, "mode": "light", "novel_id": "",
    })
    assert resp.status_code == 200, resp.text[:400]
    data = resp.json()["data"]
    assert data["overall_score"] == 88, "当桩给 88 时顶层不许是 0"
    assert "error" not in data["guards"], data["guards"]
    assert data["guards"]["guards_run"] >= 1

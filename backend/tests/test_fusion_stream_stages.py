"""T-068 百书熔炉：流式生成的「真进度」契约。

覆盖（铁律：进度必须来自真实事件，不许假计时 / 假阶段）：
1) 阶段只有 read_sources 与 generate，**不存在** analyze/fuse/compose 这类空跑阶段；
2) 首个 stage（read_sources）的 detail 带真实 assets 数量与字数——建流前资产确实已读入；
3) generate 先 running 后 done，done 里带真实耗时与已填模块数（不是预估）；
4) 异常时发 error 且**不发 done**；
5) 客户端断开（should_abort 为真）时：不调用模型、不写库、不返回方案。
"""
from __future__ import annotations

import asyncio
import json
import uuid
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

FAKE_STAGES = {"analyze", "fuse", "compose"}

MOCK_BLUEPRINT = {k: f"AI {k}" for k in (
    "positioning", "target_reader", "selling_points", "story_core", "worldview",
    "characters", "main_conflict", "plot_framework", "opening_hook",
    "pleasure_mechanism", "rhythm", "commercial_strategy", "writing_rules",
)}


def _ensure_db() -> None:
    from app.core.database import init_db

    asyncio.run(init_db())


def _probe_client() -> TestClient:
    """只挂 fusion 路由的测试 app（主 app 的 /api/v1 在 startup 后才挂载）。"""
    from fastapi import FastAPI
    from app.api.v1.fusion import router as fusion_router

    app = FastAPI()
    app.include_router(fusion_router, prefix="/api/v1")
    return TestClient(app)


def _session_with_assets(client: TestClient, tag: str) -> str:
    session = client.post(
        "/api/v1/fusion/sessions", json={"name": f"T068-{tag}-{uuid.uuid4().hex[:6]}"}
    ).json()["session"]
    sid = session["id"]
    for title, content, asset_type in (
        ("凡骨", "灵石即寿命：寿元可被抽取交易", "power_system"),
        ("神通者", "多法合一：多套功法并行运转", "pleasure_mechanism"),
    ):
        client.post(
            f"/api/v1/fusion/sessions/{sid}/assets",
            json={
                "source_work_title": title,
                "asset_type": asset_type,
                "title": content.split("：")[0],
                "content": content,
                "selected": True,
            },
        )
    return sid


def _read_events(client: TestClient, sid: str) -> list[dict]:
    body = {"recipe": {"operator": "collision", "template": "double_deep"}}
    events: list[dict] = []
    with client.stream(
        "POST", f"/api/v1/fusion/sessions/{sid}/generate/stream", json=body
    ) as resp:
        assert resp.status_code == 200, resp.read()
        for line in resp.iter_lines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            events.append(json.loads(line[len("data:"):].strip()))
    return events


def test_stream_has_only_real_stages():
    """阶段只有 read_sources / generate：四个空跑阶段的假进度必须消失。"""
    _ensure_db()
    client = _probe_client()
    sid = _session_with_assets(client, "真进度")

    async def mock_llm(*args, **kwargs):
        return json.dumps(MOCK_BLUEPRINT, ensure_ascii=False)

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
        events = _read_events(client, sid)

    stages = [e for e in events if e.get("type") == "stage"]
    keys = [e["key"] for e in stages]
    assert not (set(keys) & FAKE_STAGES), f"出现了空跑阶段：{set(keys) & FAKE_STAGES}"
    assert keys == ["read_sources", "generate", "generate"], keys

    # 首个 stage：建流前资产已真的读入，detail 是可核对的事实（不是"正在读取"的安慰话）
    first = stages[0]
    assert first["state"] == "done"
    assert first["detail"]["assets"] == 2
    assert first["detail"]["chars"] > 0
    assert first["detail"]["sources"] == 2

    # generate：先 running（真实调用开始），再 done（真实返回后带耗时/模块数）
    running = [e for e in stages if e["key"] == "generate" and e["state"] == "running"]
    done_stage = [e for e in stages if e["key"] == "generate" and e["state"] == "done"]
    assert len(running) == 1 and len(done_stage) == 1
    assert running[0]["at"] <= done_stage[0]["at"]
    assert done_stage[0]["detail"]["modules"] == len(MOCK_BLUEPRINT)
    assert done_stage[0]["detail"]["modules_total"] == len(MOCK_BLUEPRINT)
    assert done_stage[0]["detail"]["elapsed_ms"] >= 0
    assert done_stage[0]["detail"]["ai_available"] is True

    # 最后一个事件是 done，带结果摘要
    assert events[-1]["type"] == "done"
    assert events[-1]["data"]["blueprint"]["positioning"] == "AI positioning"
    assert events[-1]["data"]["assets"] == 2


def test_stream_error_has_no_done():
    """生成炸了：发 error 事件，且绝不发 done（否则前端会显示成功）。"""
    _ensure_db()
    client = _probe_client()
    sid = _session_with_assets(client, "异常")

    boom = AsyncMock(side_effect=RuntimeError("模型网关炸了"))
    with patch("app.api.v1.fusion.svc.generate_blueprint", new=boom):
        events = _read_events(client, sid)

    types = [e.get("type") for e in events]
    assert "error" in types, events
    assert "done" not in types, events
    error_evt = [e for e in events if e.get("type") == "error"][0]
    assert "模型网关炸了" in error_evt["detail"]
    # 失败的那一步在步骤面板里也要标红
    err_stage = [e for e in events if e.get("type") == "stage" and e.get("state") == "error"]
    assert err_stage and err_stage[0]["key"] == "generate"


def test_client_disconnect_skips_llm_and_db_write():
    """客户端断开 → 不调模型、不写库（长调用期间断开也不能留半成品方案）。"""
    from app.services import fusion_workspace_service as svc

    _ensure_db()

    async def scenario():
        session = await svc.create_session(name=f"T068-断开-{uuid.uuid4().hex[:6]}")
        sid = session["id"]
        assets = [{
            "source_work_title": "凡骨", "asset_type": "power_system",
            "title": "灵石即寿命", "content": "寿元可被抽取交易", "selected": True,
        }]

        async def gone() -> bool:
            return True

        llm = AsyncMock(return_value=json.dumps(MOCK_BLUEPRINT, ensure_ascii=False))
        with patch("app.core.llm_helper.call_llm", new=llm):
            result = await svc.generate_blueprint(sid, assets, {"operator": "collision"},
                                                  should_abort=gone)
        assert result["aborted"] is True
        assert result["blueprint"] is None
        assert llm.await_count == 0, "客户端已断开却仍然调用了模型"
        assert await svc.list_blueprints(sid) == [], "客户端已断开却仍然写库了"

    asyncio.run(scenario())


def test_disconnect_after_call_does_not_write_blueprint():
    """模型已经跑完但客户端在落库前断开：照样不写库。"""
    from app.services import fusion_workspace_service as svc

    _ensure_db()

    async def scenario():
        session = await svc.create_session(name=f"T068-断2-{uuid.uuid4().hex[:6]}")
        sid = session["id"]
        assets = [{
            "source_work_title": "凡骨", "asset_type": "power_system",
            "title": "灵石即寿命", "content": "寿元可被抽取交易", "selected": True,
        }]
        probes = {"n": 0}

        async def gone_after_first_call() -> bool:
            # 第一次探针（调用模型前）为假，之后的探针为真：模拟"长调用中途断开"
            probes["n"] += 1
            return probes["n"] > 1

        async def mock_llm(*args, **kwargs):
            return json.dumps(MOCK_BLUEPRINT, ensure_ascii=False)

        with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
            result = await svc.generate_blueprint(sid, assets, {"operator": "collision"},
                                                  should_abort=gone_after_first_call)
        assert result["aborted"] is True
        assert await svc.list_blueprints(sid) == []

    asyncio.run(scenario())

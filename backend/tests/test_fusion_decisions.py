"""T-066 百书熔炉：与 AI 讨论 → 逐条拍板 → 生成方案（取代"设各书占比"）。

覆盖：
1) propose 返回结构化主张（topic/recommendation/why/options/risk），且不含任何百分比字段；
2) decisions 追加（同议题以最新裁决为准）+ 版本快照固化 + 版本恢复回滚；
3) generate 的 prompt 同时含"已拍板"与"已否决"约束，且不再有书级权重；
4) 旧版本没有 decisions 时兼容（恢复不报错，决策清空）。
"""
from __future__ import annotations

import asyncio
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

PROPOSAL_KEYS = {"topic", "recommendation", "why", "options", "risk"}

# 故意让模型输出百分比与 weight 字段：接口必须把它们清掉/丢掉
MOCK_PROPOSALS = [
    {
        "topic": "金手指",
        "recommendation": "借《凡骨》的『灵石即寿命』，占 35% 的篇幅",
        "why": "代价可量化，冲突天然存在",
        "options": ["只借代价机制", "代价+多法合一"],
        "risk": "与『多法合一』叠加会让升级曲线过快（约 20% 风险）",
        "weight": 0.35,
        "percent": 35,
    },
    {
        "topic": "开篇钩子",
        "recommendation": "开局就交代寿命余额（3%）不足",
        "why": "读者第一屏就知道代价",
        "options": ["余额不足开场"],
        "risk": "交代过密会变成设定说明",
    },
]

MOCK_BLUEPRINT = {k: f"AI {k}" for k in (
    "positioning", "target_reader", "selling_points", "story_core", "worldview",
    "characters", "main_conflict", "plot_framework", "opening_hook",
    "pleasure_mechanism", "rhythm", "commercial_strategy", "writing_rules",
)}


def _all_text(payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _assert_no_percentage(payload) -> None:
    """主张里不允许出现百分比数字，也不允许出现 weight/percent/ratio 这类字段。"""
    text = _all_text(payload)
    assert "%" not in text and "％" not in text, text
    for key in ("weight", "percent", "ratio", "share"):
        assert key not in text.lower(), f"主张里出现了占比字段 {key}: {text}"


def _ensure_db() -> None:
    from app.core.database import init_db

    asyncio.run(init_db())


def test_propose_returns_structured_claims_without_percentages():
    """POST /propose → 逐条融合主张；任何百分比/权重都被剔除。"""
    _ensure_db()

    # 只挂 fusion 路由的测试 app：主 app 的 /api/v1 路由在 startup 后才挂载，
    # 直接打 TestClient(app) 会拿到 503 warming_up（与本次改动无关）。
    from fastapi import FastAPI
    from app.api.v1.fusion import router as fusion_router

    probe_app = FastAPI()
    probe_app.include_router(fusion_router, prefix="/api/v1")
    client = TestClient(probe_app)

    async def mock_llm(*args, **kwargs):
        return json.dumps(MOCK_PROPOSALS, ensure_ascii=False)

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
        session = client.post(
            "/api/v1/fusion/sessions", json={"name": f"T066-主张-{uuid.uuid4().hex[:6]}"}
        ).json()["session"]
        sid = session["id"]
        client.post(
            f"/api/v1/fusion/sessions/{sid}/assets",
            json={
                "source_work_title": "凡骨",
                "asset_type": "power_system",
                "title": "灵石即寿命",
                "content": "寿元可被抽取交易",
                "selected": True,
            },
        )
        resp = client.post(
            f"/api/v1/fusion/sessions/{sid}/propose",
            json={"need": "想写一个代价明确的力量体系"},
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ai_available"] is True
    proposals = body["proposals"]
    assert len(proposals) >= 2
    for p in proposals:
        assert set(p.keys()) == PROPOSAL_KEYS, p
        assert p["topic"] and p["recommendation"] and p["risk"]
    _assert_no_percentage(proposals)


def test_decisions_append_override_and_version_rollback():
    """拍板记录：追加 / 同议题覆盖 / 随版本固化 / 恢复时回滚。"""
    from app.services import fusion_workspace_service as svc

    _ensure_db()

    async def scenario():
        session = await svc.create_session(name=f"T066-决策-{uuid.uuid4().hex[:6]}")
        sid = session["id"]
        await svc.create_asset(sid, {
            "source_work_title": "凡骨", "asset_type": "power_system",
            "title": "灵石即寿命", "content": "寿元可被抽取交易", "selected": True,
        })

        decided = await svc.append_decision(sid, {
            "topic": "金手指", "verdict": "adopt", "chosen": "灵石即寿命",
        })
        assert [d["topic"] for d in decided] == ["金手指"]

        decided = await svc.append_decision(sid, {
            "topic": "升级曲线", "verdict": "reject", "rationale": "两套并行会失控",
        })
        assert {d["topic"] for d in decided} == {"金手指", "升级曲线"}

        # 同议题再拍一次 = 覆盖（作者改主意，不留两条矛盾约束）
        decided = await svc.append_decision(sid, {
            "topic": "金手指", "verdict": "revise", "chosen": "灵石即寿命，但只能反向透支",
        })
        assert len(decided) == 2
        revised = [d for d in decided if d["topic"] == "金手指"][0]
        assert revised["verdict"] == "revise" and "反向透支" in revised["chosen"]

        assets = (await svc.get_session(sid))["assets"]
        bp = (await svc.generate_blueprint(sid, assets, {"operator": "collision"}))["blueprint"]
        version = await svc.create_version(sid, bp["id"])
        assert {d["topic"] for d in version["recipe"]["decisions"]} == {"金手指", "升级曲线"}

        # 拍板继续推进后再回滚到该版本
        await svc.append_decision(sid, {"topic": "世界观", "verdict": "adopt", "chosen": "地脉枯竭"})
        assert len(await svc.get_decisions(sid)) == 3

        restored = await svc.restore_version(sid, version["id"])
        assert restored is not None
        rolled = await svc.get_decisions(sid)
        assert {d["topic"] for d in rolled} == {"金手指", "升级曲线"}
        assert [d for d in rolled if d["topic"] == "金手指"][0]["verdict"] == "revise"

    async def mock_llm(*args, **kwargs):
        return json.dumps(MOCK_BLUEPRINT, ensure_ascii=False)

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
        asyncio.run(scenario())


def test_generate_prompt_contains_adopted_and_rejected():
    """生成提示词必须同时写进"已拍板"与"已否决"，且不再有书级权重。"""
    from app.services import fusion_workspace_service as svc

    _ensure_db()
    captured: dict[str, str] = {}

    async def mock_llm(*args, **kwargs):
        messages = kwargs.get("messages") or (args[0] if args else [])
        captured["user"] = "\n".join(str(m.get("content", "")) for m in messages)
        return json.dumps(MOCK_BLUEPRINT, ensure_ascii=False)

    async def scenario():
        session = await svc.create_session(name=f"T066-生成-{uuid.uuid4().hex[:6]}")
        sid = session["id"]
        assets = [{
            "source_work_title": "凡骨", "asset_type": "power_system",
            "title": "灵石即寿命", "content": "寿元可被抽取交易", "selected": True,
        }]
        decisions = [
            {"topic": "金手指", "verdict": "adopt", "chosen": "灵石即寿命"},
            {"topic": "多法合一", "verdict": "reject", "rationale": "会让升级曲线过快"},
            {"topic": "节奏", "verdict": "revise", "chosen": "前三章每章一个反转"},
        ]
        result = await svc.generate_blueprint(sid, assets, {
            "operator": "collision",
            "books": [{"title": "凡骨", "weight": 0.35}],
            "decisions": decisions,
        })
        assert result["ai_available"] is True
        bp = result["blueprint"]
        assert [d["topic"] for d in bp["traceability"]["decisions"]] == ["金手指", "多法合一", "节奏"]
        assert "weights" not in bp["traceability"]

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
        asyncio.run(scenario())

    prompt = captured["user"]
    assert "灵石即寿命" in prompt                      # 已采纳项进 prompt
    assert "不得改成别的机制" in prompt or "必须照此写" in prompt
    assert "多法合一" in prompt and "升级曲线过快" in prompt  # 否决项 + 理由进 prompt
    assert "禁止使用" in prompt
    # 「让我改」不是被忽略：改写版必须以「已拍板」语义进正向约束块（不是塞进否决块）
    adopted_block = prompt.split("【作者已明确否决的机制")[0]
    assert "前三章每章一个反转" in adopted_block
    # 不再按占比加权（提示词里连"书级权重/百分比"都不该出现）
    assert "书级权重" not in prompt and "%" not in prompt and "％" not in prompt


def test_legacy_version_without_decisions_restores():
    """旧版本 recipe 里没有 decisions（甚至还有 books.weight）：恢复不报错，决策清空。"""
    from app.services import fusion_workspace_service as svc

    _ensure_db()

    async def scenario():
        session = await svc.create_session(name=f"T066-旧版-{uuid.uuid4().hex[:6]}")
        sid = session["id"]
        assets = [{
            "source_work_title": "凡骨", "asset_type": "power_system",
            "title": "灵石即寿命", "content": "寿元可被抽取交易", "selected": True,
        }]
        bp = (await svc.generate_blueprint(sid, assets, {}))["blueprint"]
        await svc.append_decision(sid, {"topic": "金手指", "verdict": "adopt", "chosen": "灵石即寿命"})

        # 手工插入一条"旧版快照"：recipe 只有模板与书级权重（本功能之前固化的版本）
        db = await svc._connect()
        try:
            await db.execute(
                """INSERT INTO fusion_versions
                   (id, session_id, version, blueprint_id, assets_snapshot, blueprint_snapshot,
                    recipe, originality_report, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "fver_legacy_" + uuid.uuid4().hex[:8], sid, "V99", bp["id"],
                    json.dumps(assets, ensure_ascii=False),
                    json.dumps({"positioning": "旧版定位"}, ensure_ascii=False),
                    json.dumps({"template": "double_deep", "books": [{"title": "凡骨", "weight": 0.35}]},
                               ensure_ascii=False),
                    json.dumps({}, ensure_ascii=False),
                    "2026-01-01 00:00:00",
                ),
            )
            await db.commit()
            cur = await db.execute(
                "SELECT id FROM fusion_versions WHERE session_id = ? AND version = 'V99'", (sid,)
            )
            legacy_id = (await cur.fetchone())["id"]
        finally:
            await db.close()

        restored = await svc.restore_version(sid, legacy_id)
        assert restored is not None
        assert restored["positioning"] == "旧版定位"
        assert await svc.get_decisions(sid) == []

    async def mock_llm(*args, **kwargs):
        return json.dumps(MOCK_BLUEPRINT, ensure_ascii=False)

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
        asyncio.run(scenario())

def test_propose_tells_ai_which_topics_were_rejected():
    """已否决的议题必须回显给 AI（propose 入参带「已否决」文本），避免重复提案。"""
    from app.services import fusion_workspace_service as svc

    _ensure_db()
    captured: dict[str, str] = {}

    async def mock_llm(*args, **kwargs):
        messages = kwargs.get("messages") or (args[0] if args else [])
        captured["user"] = "\n".join(str(m.get("content", "")) for m in messages)
        return json.dumps(MOCK_PROPOSALS, ensure_ascii=False)

    async def scenario():
        session = await svc.create_session(name=f"T068-否决回显-{uuid.uuid4().hex[:6]}")
        sid = session["id"]
        assets = [{
            "source_work_title": "凡骨", "asset_type": "power_system",
            "title": "灵石即寿命", "content": "寿元可被抽取交易", "selected": True,
        }]
        await svc.append_decision(sid, {
            "topic": "多法合一", "verdict": "reject", "rationale": "会让升级曲线过快",
        })
        res = await svc.propose_decisions(sid, assets, need="代价明确的力量体系")
        assert res["ai_available"] is True

    with patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=mock_llm)):
        asyncio.run(scenario())

    prompt = captured["user"]
    assert "多法合一" in prompt, "已否决的议题没有回显给 AI，会被重复提案"
    assert "已否决" in prompt
    assert "升级曲线过快" in prompt          # 否决理由也要带上，AI 才知道"为什么不要"
    assert "禁止使用" in prompt              # 生成/讨论共用的否决块

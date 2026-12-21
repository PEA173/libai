"""D域铁律严查回归：假成功/分数虚高/正文自动进模型/重复路由。"""
import inspect

import pytest


def test_fusion_structure_score_no_floor():
    from app.services.fusion_workspace_service import _structure_score_candidate
    empty, _ = _structure_score_candidate({}, [], [])
    assert empty < 30, f"空候选不许及格分，got {empty}"
    full = {
        "title": "规则执法者", "tagline": "罚单开到武协头上", "genre_tags": ["都市"],
        "core_hook": "触发条件明确、代价是寿命、限制每日三次的规则执法机制，" * 2,
        "fusion_rationale": "把规则执法与职场晋升嫁接，冲突落到具体人账上。" * 2,
        "opening_10_chapters_preview": "第1-3章：主角被诬陷后当众开罚单；第4-10章：武协反扑。" * 2,
    }
    sc, _ = _structure_score_candidate(full, [], [])
    assert 60 <= sc <= 99


def test_breakout_and_drama_no_floor():
    from app.services.entity_resolution_service import (
        _compute_breakout_score, _score_short_drama_adaptation)
    assert _compute_breakout_score(0, 999, 0, 0) < 35
    r = _score_short_drama_adaptation("无信号题材xyz", "unknown", "unknown", [])
    assert r["dramaScore"] < 60, r


def test_three_tier_empty_not_high(monkeypatch):
    from app.services import three_tier_outline_service as svc
    empty = svc.ThreeTierOutline(novel_id="x", book_title="", core_conflict="",
                                 narrative_arc="", master_causal_statement="", volumes=[])
    monkeypatch.setattr(svc, "get_three_tier_outline", lambda nid: empty)
    res = svc.verify_three_tier_integrity("x")
    assert res["integrity_score"] == 0 and res["is_healthy"] is False


@pytest.mark.asyncio
async def test_update_check_not_fake_success():
    from app.api.settings import check_for_updates
    res = await check_for_updates()
    assert res["success"] is False
    assert res["data"]["checked"] is False
    assert res["data"]["has_update"] is None


def test_context_enabled_default_off_and_humanize_no_autoload():
    import app.api.ai as ai
    src = inspect.getsource(ai)
    assert "context_enabled = True" not in src.split("context_enabled = request.get")[1][:300]
    humanize_src = inspect.getsource(ai.ai_humanize)
    assert "SELECT content FROM chapters" not in humanize_src
    assert '"total_score": 25' not in humanize_src


def test_no_duplicate_state_snapshot_route():
    import app.api.creation as creation
    paths = [(r.path, sorted(r.methods or [])) for r in creation.router.routes]
    assert paths.count(("/novels/{novel_id}/state-snapshot", ["GET"])) == 1

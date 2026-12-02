"""今日创作风向标：JSON 契约 / 兜底 / 缓存。"""
from __future__ import annotations

import json

import pytest

from app.services import creation_trend_service as svc


BOOKS = [
    {
        "name": "废土枪神", "author": "甲", "tags": ["废土", "枪械", "囤积"],
        "weeklyClicks": 120000, "collectionCount": 8000,
        "description": "机械系退役工匠在地下黑市卖军火。",
    },
    {
        "name": "万族入侵", "author": "乙", "tags": ["武道", "永久Buff", "面板"],
        "weeklyClicks": 98000, "collectionCount": 7000,
        "description": "武道平民把临时增益叠成永久被动。",
    },
    {
        "name": "全球求生", "author": "丙", "tags": ["求生", "交易", "两界"],
        "weeklyClicks": 87000, "collectionCount": 6000,
        "description": "跨世界交易面板，现实物资换异界神物。",
    },
    {
        "name": "不可名状", "author": "丁", "tags": ["克苏鲁", "调查员", "反差"],
        "weeklyClicks": 76000, "collectionCount": 5000,
        "description": "特调局新人其实是不可名状本身。",
    },
]


def _valid_payload() -> str:
    return json.dumps({
        "headline": "反内耗与降维收割主导",
        "thesis": "废土、武道、求生三条线都在做即时反馈。",
        "reader_emotion": "读者要当场拿回主动权。",
        "market_opportunity": "把规则反转做成可视化机制。",
        "writing_advice": ["书名直给", "简介写事件", "前三章兑现"],
        "risk_alerts": ["不要长铺垫", "不要圣母"],
        "hot_terms": [{"term": "数值贬值", "why": "标签高频", "evidence": "3 本命中"}],
        "inspirations": [{
            "title": "废土枪神：我的军火无限叠",
            "one_liner": "卖一把枪，叠一层永久火力。",
            "protagonist": "地下黑市退役工匠",
            "mechanism": "每笔交易把临时收益转成永久被动",
            "opening": ["被帮派收保护费", "当场试枪反杀", "军方上门下大单"],
            "tags": ["废土", "枪械", "永久叠层"],
        }],
        "title_patterns": ["从[手艺]开始，我垄断了[体系]"],
        "opening_hooks": ["开局被规则惩罚"],
        "plot_devices": ["隔空交易面板"],
        "pitfalls": ["前三章不要铺世界观"],
    }, ensure_ascii=False)


@pytest.mark.asyncio
async def test_generate_uses_llm_json_and_normalizes(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    calls = {"n": 0}

    async def fake_llm(**kwargs):
        calls["n"] += 1
        return "```json\n" + _valid_payload() + "\n```"

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="新书榜", gender="male",
        category="都市", data_as_of="2026-10-23",
    )
    assert out["success"] is True
    assert out["source"] == "llm"
    assert out["headline"].startswith("反内耗")
    assert out["report"]["headline"].startswith("反内耗")
    assert len(out["inspirations"]) == 1
    assert out["inspirations"][0]["sellingPoints"][0] == "废土"
    assert calls["n"] == 1

    # 同榜单同日期第二次走缓存，不再调 LLM
    out2 = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="新书榜", gender="male",
        category="都市", data_as_of="2026-10-23",
    )
    assert out2["cached"] is True
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_llm_failure_falls_back_to_heuristic(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)

    async def boom(**kwargs):
        raise RuntimeError("model down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", boom)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻", data_as_of="2026-10-23",
    )
    assert out["success"] is True
    assert out["source"] == "heuristic"
    assert 1 <= len(out["inspirations"]) <= 3
    assert out["hot_terms"], "兜底也必须给出热词"
    assert out["writing_advice"] and out["risk_alerts"]


@pytest.mark.asyncio
async def test_empty_books_returns_honest_failure(monkeypatch):
    out = await svc.generate_creation_trend(
        [], platform="fanqie", rank_type="阅读榜", gender="male", category="玄幻",
    )
    assert out["success"] is False
    assert out["source"] == "empty"

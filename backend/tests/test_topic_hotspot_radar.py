"""验证题材潜力差额挖掘服务（网文题材本地聚类 + 通用热点 JSON 解析）。"""
from __future__ import annotations

from app.services.topic_hotspot_radar import _parse_general_json, mine_novel_topic_gaps


def test_mine_novel_topic_gaps_ranks_blue_ocean_above_crowded():
    books = [
        {"title": "蓝海神作1", "rank": 1, "tags": ["规则怪谈"]},
        {"title": "蓝海神作2", "rank": 2, "tags": ["规则怪谈"]},
        {"title": "红海书1", "rank": 10, "tags": ["传统玄幻"]},
        {"title": "红海书2", "rank": 12, "tags": ["传统玄幻"]},
        {"title": "红海书3", "rank": 15, "tags": ["传统玄幻"]},
        {"title": "红海书4", "rank": 18, "tags": ["传统玄幻"]},
        {"title": "红海书5", "rank": 20, "tags": ["传统玄幻"]},
        {"title": "红海书6", "rank": 22, "tags": ["传统玄幻"]},
    ]
    res = mine_novel_topic_gaps(books)
    assert res["total_books"] == 8
    assert len(res["topics"]) == 2
    assert res["topics"][0]["topic"] == "规则怪谈"
    assert res["topics"][0]["gap_score"] > res["topics"][1]["gap_score"]
    assert len(res["topics"][0]["trend"]) == 7


def test_mine_novel_topic_gaps_empty_safe():
    res = mine_novel_topic_gaps([])
    assert res["total_books"] == 0
    assert res["topics"] == []


def test_parse_general_json_fenced_and_invalid():
    ok = _parse_general_json('```json\n{"summary":"ok","topics":[{"topic":"AI Agent"}]}\n```')
    assert ok and ok["topics"][0]["topic"] == "AI Agent"
    assert _parse_general_json("not json at all") is None

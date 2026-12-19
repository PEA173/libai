# -*- coding: utf-8 -*-
"""2026-12-19 风向标改版：硬指标/无历史降级/证据/候选制。"""
import asyncio

from app.services.creation_trend_service import (
    build_candidates,
    build_scope,
    candidate_diversity,
    compute_hard_metrics,
    evidence_hot_words,
    generate_creation_trend,
)


def _book(name, rank, tags, heat=1000, words=800000):
    return {"name": name, "author": "作者", "rank": rank, "tags": tags,
            "heat": heat, "words": words, "description": f"{name}简介",
            "bookId": f"fanqie_{rank}"}


def _day_books(offset=0):
    tags_pool = [["词条", "合成"], ["规则怪谈", "副本"], ["系统", "面板"],
                 ["重生", "年代"], ["御兽", "进化"], ["直播", "国运"]]
    return [_book(f"书{i + offset}", i + 1, tags_pool[i % len(tags_pool)],
                  heat=10000 - i * 100, words=500000 + i * 10000)
            for i in range(30)]


def test_scope_text_labels_single_board():
    scope = build_scope("fanqie", "阅读榜", "male", "悬疑脑洞",
                        _day_books(), "2026-12-19")
    assert scope["platformLabel"] == "番茄小说"
    assert scope["sampleTopN"] == 30
    assert "悬疑脑洞" in scope["scopeText"]
    assert "不是全网风向" in scope["scopeText"]


def test_hard_metrics_with_7day_history():
    history = []
    for d in range(7):
        books = _day_books()
        # 第 0 天：书29 不在榜、书0 在第 10 名、词条标签更少
        if d == 0:
            books = [b for b in books if b["name"] != "书29"]
            books[0] = _book("书0", 10, ["系统"])
            books.append(_book("旧书", 30, ["系统"]))
        history.append({"date": f"2026-12-{12 + d:02d}", "books": books})
    metrics = compute_hard_metrics(_day_books(), history, "2026-12-18")
    assert metrics["hasHistory"] is True
    assert metrics["snapshotCount"] == 7
    base = metrics["vsBaseline"]
    assert base["newEntriesTotal"] >= 1
    assert any(e["name"] == "书29" for e in base["newEntries"])
    assert any(e["name"] == "旧书" for e in base["dropouts"])
    assert metrics["current"]["wordsMedian"] is not None
    assert metrics["current"]["heatTop3Share"] is not None


def test_no_history_degrades_to_cross_section():
    metrics = compute_hard_metrics(_day_books(), [], "2026-12-19")
    assert metrics["hasHistory"] is False
    assert metrics["vsBaseline"] is None
    assert "仅当日截面" in metrics["historyNote"]
    assert metrics["current"]["bookCount"] == 30


def test_evidence_hot_words_have_representatives():
    books = _day_books()
    metrics = compute_hard_metrics(books, [], "2026-12-19")
    ev = evidence_hot_words(books, metrics)
    assert ev
    assert ev[0]["hitCount"] >= 5
    assert ev[0]["representatives"]
    assert ev[0]["representatives"][0]["rank"] >= 1


def test_candidates_8_to_12_with_expansion_and_diversity():
    books = _day_books()
    metrics = compute_hard_metrics(books, [], "2026-12-19")
    cands = build_candidates(books, metrics, "悬疑脑洞")
    assert 8 <= len(cands) <= 12
    for c in cands:
        assert c["marketEvidence"]["scoreBasis"]
        assert len(c["expansion"]["title"]) <= 15
        assert len(c["expansion"]["openingHooks"]) == 3
        assert c["expansion"]["goldenFingerCost"]
        assert c["expansion"]["cognitionChecks"]
    assert candidate_diversity(cands)["ok"] is True


def test_generate_heuristic_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CREATION_TREND_MODEL", "")
    # 无 AI 通道时走本地兜底，契约字段仍齐全
    import app.services.creation_trend_service as svc
    monkeypatch.setattr(svc, "_ai_channel_ready", lambda *a, **k: False)
    history = [{"date": f"2026-12-{12 + d:02d}", "books": _day_books()}
               for d in range(7)]
    result = asyncio.run(generate_creation_trend(
        _day_books(), platform="fanqie", rank_type="阅读榜", gender="male",
        category="悬疑脑洞", data_as_of="2026-12-18", force=True,
        history_snapshots=history))
    assert result["contractVersion"] == 2
    assert result["scope"]["scopeText"]
    assert result["hardMetrics"]["hasHistory"] is True
    assert result["evidenceHotWords"]
    assert 8 <= len(result["candidates"]) <= 12
    assert result["report"]["readerMood"].startswith("无评论")
    assert result["sentimentKeywords"] == []
    assert result["source"] == "heuristic"

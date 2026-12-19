# -*- coding: utf-8 -*-
"""双模型交叉终审服务：解析加固 / 分段不截断 / 双模型选取 / 防劣化 / 输出清洗。"""
import json

import pytest

from app.services import cross_review_service as crs


def test_parse_json_items_strips_think_and_fence():
    raw = "```json\n<think>先想一下</think>[{\"issue\":\"A\",\"chapter_no\":2}]\n```"
    items = crs.parse_json_items(raw)
    assert len(items) == 1
    assert items[0]["issue"] == "A"
    assert items[0]["chapter_no"] == 2


def test_parse_single_object_wrapped():
    raw = '{"issue":"单条","chapter_no":1}'
    items = crs.parse_json_items(raw)
    assert len(items) == 1
    assert items[0]["issue"] == "单条"


def test_parse_trailing_comma():
    raw = '[{"issue":"尾逗号","chapter_no":1},]'
    items = crs.parse_json_items(raw)
    assert items[0]["issue"] == "尾逗号"


def test_parse_garbage_returns_empty():
    assert crs.parse_json_items("模型今天不想输出 JSON") == []


def test_split_all_chunks_within_budget():
    text = "\n".join([f"第{i}段" + "字" * 1500 for i in range(6)])
    parts = crs.split_text_by_paragraphs(text, 3000)
    assert len(parts) >= 3
    assert all(len(p) <= 3000 for p in parts)
    joined = "\n".join(parts)
    assert "第0段" in joined and "第5段" in joined


def test_build_units_long_chapter_not_truncated():
    content = "\n".join([f"段落{i}" + "文" * 1200 for i in range(10)])
    chapters = [{"id": "c1", "title": "第1章", "chapter_no": 1, "content": content}]
    units = crs.build_units(chapters, batch_chars=5000, every_20=False)
    assert len(units) > 1
    assert sum(len(u["text"]) for u in units) >= len(content)


def test_build_units_transition_pair():
    chapters = [
        {"id": "c20", "title": "第20章", "chapter_no": 20, "content": "A" * 2000},
        {"id": "c21", "title": "第21章", "chapter_no": 21, "content": "B" * 2000},
    ]
    units = crs.build_units(chapters, batch_chars=3000, every_20=True)
    transition = [u for u in units if u["kind"] == "transition"]
    assert len(transition) == 1
    assert "A" in transition[0]["text"] and "B" in transition[0]["text"]


def test_resolve_models_prefers_distinct_provider(monkeypatch):
    cfg = {"models": [
        {"id": "m1", "provider": "p1", "modelId": "x1", "name": "X1", "enabled": True},
        {"id": "m2", "provider": "p2", "modelId": "x2", "name": "X2", "enabled": True},
    ]}
    monkeypatch.setattr("app.core.llm_helper.load_model_config", lambda: cfg)
    monkeypatch.setattr("app.core.llm_helper.get_active_model_id", lambda: "m1")
    specs = crs.resolve_model_specs()
    assert specs["a"]["id"] == "m1"
    assert specs["b"]["provider"] == "p2"
    assert specs["same_model"] is False


def test_resolve_models_single_model_marks_same(monkeypatch):
    cfg = {"models": [{"id": "m1", "provider": "p1", "modelId": "x1", "enabled": True}]}
    monkeypatch.setattr("app.core.llm_helper.load_model_config", lambda: cfg)
    monkeypatch.setattr("app.core.llm_helper.get_active_model_id", lambda: "m1")
    specs = crs.resolve_model_specs()
    assert specs["same_model"] is True
    assert specs["note"]


def test_quality_gate_accepts_normal_and_rejects_short(monkeypatch):
    old = "正文。" * 500
    assert crs.quality_gate(old, old)[0] is True
    ok, reason = crs.quality_gate(old, "太短")
    assert ok is False and "偏短" in reason


def test_quality_gate_rejects_explosion():
    old = "正文。" * 500
    ok, reason = crs.quality_gate(old, old * 4)
    assert ok is False and "暴涨" in reason


def test_quality_gate_rejects_new_cliche(monkeypatch):
    old = "正文。" * 500
    monkeypatch.setattr(crs, "_count_cliches", lambda text: 3 if "新增套话" in text else 0)
    ok, reason = crs.quality_gate(old, old + "新增套话")
    assert ok is False and "套话" in reason


def test_clean_fix_output_strips_title_and_preface():
    raw = "第3章 雨夜\n\n我会保留所有事件、人物关系，主要补入对话：\n\n正文第一段。"
    out = crs.clean_fix_output(raw, 3)
    assert out.startswith("正文第一段")
    assert "我会保留" not in out


def test_apply_verdicts_keeps_unverified_separate():
    findings = [
        {"id": "f1", "chapter_no": 1, "category": "逻辑", "issue": "A", "evidence": "e"},
        {"id": "f2", "chapter_no": 1, "category": "节奏", "issue": "B", "evidence": "e"},
    ]
    verdicts = [{"id": "f1", "verdict": "confirm", "reason": "确实存在"}]
    confirmed, dismissed, unverified = crs._apply_verdicts(findings, verdicts)
    assert len(confirmed) == 1
    assert dismissed == []
    assert len(unverified) == 1 and unverified[0]["id"] == "f2"


def test_normalize_findings_caps_and_requires_issue():
    unit = {"unit_id": "ch1", "chapter_nos": [1]}
    items = [{"issue": "", "chapter_no": 1}] + [{"issue": f"问题{i}", "chapter_no": 1} for i in range(20)]
    out = crs._normalize_findings(items, unit)
    assert len(out) == crs.MAX_FINDINGS_PER_UNIT
    assert out[0]["id"].startswith("ch1_f")


@pytest.mark.asyncio
async def test_apply_fixes_and_rollback_with_temp_db(tmp_path, monkeypatch):
    import aiosqlite

    db_path = tmp_path / "cr.db"

    async def _connect(*_args, **_kwargs):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr("app.core.database.get_standalone_db", _connect)

    db = await _connect()
    await db.execute(
        "CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, "
        "chapter_num INTEGER, chapter_number INTEGER, content TEXT, word_count INTEGER, updated_at TEXT)"
    )
    await db.execute(
        "CREATE TABLE pf_chapter_versions (novel_id TEXT, chapter_no INTEGER, chapter_id TEXT, "
        "version_no INTEGER, content TEXT, source TEXT, revision_id TEXT, word_count INTEGER, "
        "published INTEGER DEFAULT 0, created_at TEXT)"
    )
    old = "原始正文。" * 50
    await db.execute(
        "INSERT INTO chapters VALUES ('c1','n1','第1章',1,1,?,?,'2026-01-01')",
        (old, len(old)),
    )
    await db.commit()
    await db.close()

    async def _fake_call(_spec, _messages, **_kwargs):
        return "精修后的正文。" * 50

    monkeypatch.setattr(crs, "_call_model", _fake_call)
    chapters = [{"id": "c1", "title": "第1章", "chapter_no": 1, "content": old}]
    confirmed = [{"chapter_no": 1, "category": "逻辑", "issue": "x", "evidence": "y", "fix": "z"}]
    fixes = await crs.apply_fixes(
        "n1", chapters, confirmed,
        {"model_id": "m", "provider": "p", "base_url": "", "api_key": ""},
    )
    assert fixes[0]["status"] == "fixed"
    assert fixes[0]["pre_version"] == 1

    db = await _connect()
    cur = await db.execute("SELECT content FROM chapters WHERE id='c1'")
    assert (await cur.fetchone())[0].startswith("精修后的正文")
    cur = await db.execute("SELECT COUNT(*) FROM pf_chapter_versions")
    assert (await cur.fetchone())[0] == 2
    await db.close()

    restored = await crs.rollback_chapter("n1", "c1", 1)
    assert restored["content"].startswith("原始正文")

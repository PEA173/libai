"""三视图数据层：导入自动补全抽取单测（粗扫 / 分段预算 / 授权门禁 / 失败明示 / 预览入库 / 完整度上涨）。"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from unittest.mock import AsyncMock, patch

import aiosqlite
import pytest

from app.services.import_auto_complete import (
    apply_auto_complete,
    build_sampling_plan,
    coarse_scan_novel,
    deep_extract_novel,
)


def _init_schema(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, description TEXT, genre TEXT, tags TEXT, status TEXT, word_count INTEGER, created_at TEXT, updated_at TEXT);
        CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT, chapter_number INTEGER, word_count INTEGER, status TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE characters (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, name TEXT, alias TEXT, description TEXT, personality TEXT, background TEXT, faction TEXT, identity TEXT, importance TEXT, status TEXT DEFAULT 'active', deleted_at TIMESTAMP, created_at TEXT, updated_at TEXT);
        CREATE TABLE character_relationships (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, source_character_id INTEGER, target_character_id INTEGER, relation_type TEXT, affinity_score INTEGER, description TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE world_entities (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, entity_type TEXT, name TEXT, canonical_name TEXT, summary TEXT, description TEXT, map_x REAL, map_y REAL, importance INTEGER, auto_extracted BOOLEAN, user_confirmed BOOLEAN, entity_status TEXT DEFAULT 'active', provenance TEXT, confidence REAL, created_at TEXT, updated_at TEXT);
        CREATE TABLE world_relationships (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, source_id INTEGER, target_id INTEGER, relation_type TEXT, label TEXT, predicate TEXT, weight REAL, description TEXT, auto_extracted BOOLEAN, user_confirmed INTEGER, status TEXT DEFAULT 'active', provenance TEXT, confidence REAL, created_at TEXT, updated_at TEXT);
        CREATE TABLE timeline_events (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT, description TEXT, time_label TEXT, chapter TEXT, event_type TEXT, sort_order INTEGER, importance TEXT, status TEXT DEFAULT 'active', deleted_at TIMESTAMP, linked_entities TEXT, is_turning_point BOOLEAN, auto_extracted BOOLEAN, source TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE foreshadowings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT, description TEXT, category TEXT, plant_chapter TEXT, resolve_chapter TEXT, status TEXT DEFAULT 'open', priority INTEGER, importance TEXT, is_revealed INTEGER, reveal_chapter TEXT, deleted_at TIMESTAMP, created_at TEXT, updated_at TEXT);
        CREATE TABLE world_settings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, category TEXT, name TEXT, description TEXT, status TEXT DEFAULT 'active', deleted_at TIMESTAMP, created_at TEXT, updated_at TEXT);
        CREATE TABLE outlines (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, title TEXT, content TEXT, status TEXT DEFAULT 'active', deleted_at TIMESTAMP);
        """
    )
    conn.execute("INSERT INTO novels VALUES ('n1', '迷雾调查录', '', '悬疑', '[]', 'writing', 0, '2026-12-21', '2026-12-21')")
    for i in range(1, 7):
        content = (
            f"<p>林深走进青雾城旧档案局，见到了老搭档苏晴。林深问道：‘青铜怀表的秘密查清了吗？’</p>"
            f"<p>苏晴低声说道：‘黑鸦联盟在雾港码头设了埋伏，第{i}份密档指向钟楼遗址的禁令。’</p>"
        )
        conn.execute(
            "INSERT INTO chapters VALUES (?, 'n1', ?, ?, ?, 80, 'draft', '2026-12-21', '2026-12-21')",
            (f"ch{i}", f"第{i}章 迷雾线索", content, i),
        )
    conn.commit()
    conn.close()


def test_106_chapter_sampling_budget_stays_in_30k_to_50k_tokens():
    """106 章、27 万字长篇书的抽样计划输入 token 必须落在 3~5 万 token 甜点区。"""
    base_para = "林深与苏晴在青雾城旧档案局翻查黑鸦联盟留下的密档，发现雾港码头与钟楼遗址之间隐藏着古老禁忌。"
    chapters = [
        {
            "id": str(i),
            "chapter_number": i,
            "title": f"第{i}章 风起青雾",
            "text": "\n".join([f"第{i}章第{j}段：{base_para}" for j in range(55)]),
            "chars": 2650,
        }
        for i in range(1, 107)
    ]
    density = {i: (i % 7) + 3 for i in range(1, 107)}
    plan = build_sampling_plan(chapters, density, ["林深", "苏晴", "青雾城", "雾港码头"], target_input_tokens=40000)

    assert 6 <= plan["segment_count"] <= 8
    assert 30000 <= plan["estimated_input_tokens"] <= 50000, f"got {plan['estimated_input_tokens']}"
    assert plan["sampled_chapter_count"] >= 30


@pytest.mark.asyncio
async def test_coarse_scan_zero_token_and_consent_gate():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        _init_schema(db_path)
        db = await aiosqlite.connect(db_path)
        try:
            coarse = await coarse_scan_novel(db, "n1")
            assert coarse["token_usage"]["total_tokens"] == 0
            assert coarse["chapters_scanned"] == 6
            names = [c["name"] for c in coarse["characters"]]
            locs = [l["name"] for l in coarse["locations"]]
            assert "林深" in names or "苏晴" in names
            assert any("青雾城" in l or "码头" in l or "遗址" in l for l in locs)
            assert coarse["deep_extract_estimate"]["requires_explicit_consent"] is True

            # 未勾选显式授权：严禁调用模型
            with pytest.raises(PermissionError):
                await deep_extract_novel(db, "n1", confirm_send_text=False)
        finally:
            await db.close()
    finally:
        os.remove(db_path)


@pytest.mark.asyncio
async def test_deep_extract_failure_is_explicit_no_fake_success():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        _init_schema(db_path)
        db = await aiosqlite.connect(db_path)
        try:
            with patch(
                "app.services.import_auto_complete._resolve_model_and_provider",
                return_value=("ollama", "qwen2.5:7b", "", "http://127.0.0.1:11434"),
            ), patch(
                "app.core.llm_helper.call_llm",
                new=AsyncMock(side_effect=RuntimeError("本地模型服务连接超时")),
            ):
                res = await deep_extract_novel(db, "n1", confirm_send_text=True, provider="ollama", model="qwen2.5:7b")
                assert res["success"] is False
                assert "失败" in res["error"]
                assert len(res["failed_segments"]) == res["segments_total"]
                assert res["preview_id"] is None
        finally:
            await db.close()
    finally:
        os.remove(db_path)


@pytest.mark.asyncio
async def test_deep_extract_preview_apply_and_completeness_increase():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        _init_schema(db_path)
        db = await aiosqlite.connect(db_path)
        try:
            fake_payload = {
                "characters": [
                    {
                        "name": "林深",
                        "description": "旧档案局首席调查员",
                        "personality": "冷静缜密",
                        "background": "十年前钟楼事件幸存者",
                        "faction": "旧档案局",
                        "identity": "调查员",
                        "importance": "main",
                    },
                    {
                        "name": "苏晴",
                        "description": "林深的搭档，擅长情报分析",
                        "personality": "果断敏锐",
                        "background": "前警局刑侦顾问",
                        "faction": "旧档案局",
                        "identity": "情报分析员",
                        "importance": "main",
                    },
                ],
                "relationships": [
                    {
                        "source": "林深",
                        "target": "苏晴",
                        "relation_type": "搭档",
                        "description": "共同调查黑鸦联盟与青铜怀表真相",
                        "affinity_score": 80,
                    }
                ],
                "locations": [
                    {"name": "青雾城", "description": "常年被海雾笼罩的沿海都市", "parent_name": ""},
                    {"name": "雾港码头", "description": "黑鸦联盟秘密交易据点", "parent_name": "青雾城"},
                ],
                "events": [
                    {
                        "title": "雾港码头密档伏击",
                        "description": "林深与苏晴在雾港码头发现黑鸦联盟埋伏与密档线索",
                        "chapter": "第1章",
                        "time_label": "秋夜",
                        "event_type": "conflict",
                        "importance": "major",
                        "linked_entities": ["角色:林深", "角色:苏晴", "地点:雾港码头"],
                    }
                ],
                "foreshadowings": [
                    {
                        "title": "青铜怀表的秘密",
                        "description": "指向十年前钟楼遗址禁令的关键信物",
                        "plant_chapter": "第1章",
                        "resolve_chapter": "第6章",
                        "status": "resolved",
                    }
                ],
                "world_settings": [
                    {"category": "势力", "name": "黑鸦联盟", "description": "盘踞青雾城暗面的神秘组织"},
                    {"category": "规则禁忌", "name": "钟楼禁令", "description": "午夜后严禁踏入钟楼遗址"},
                ],
            }

            async def _fake_call_llm(*args, **kwargs):
                usage_out = kwargs.get("usage_out")
                if isinstance(usage_out, dict):
                    usage_out.update({"prompt_tokens": 1200, "completion_tokens": 450})
                return f"<think>分析中</think>\n```json\n{json.dumps(fake_payload, ensure_ascii=False)}\n```"

            with patch(
                "app.services.import_auto_complete._resolve_model_and_provider",
                return_value=("ollama", "qwen2.5:7b", "", "http://127.0.0.1:11434"),
            ), patch("app.core.llm_helper.call_llm", new=AsyncMock(side_effect=_fake_call_llm)):
                preview = await deep_extract_novel(db, "n1", confirm_send_text=True, provider="ollama", model="qwen2.5:7b")
                assert preview["success"] is True
                assert preview["preview_id"]
                assert preview["token_usage"]["input_tokens"] == 1200
                assert preview["token_usage"]["output_tokens"] == 450
                assert preview["token_usage"]["total_tokens"] == 1650
                assert preview["token_usage"]["provider"] == "ollama"
                assert preview["completeness_before"]["overall_score"] == 0

                # 确认入库
                applied = await apply_auto_complete(db, "n1", preview_id=preview["preview_id"])
                assert applied["success"] is True
                assert applied["applied"]["characters_inserted"] == 2
                assert applied["applied"]["relationships_inserted"] == 1
                assert applied["applied"]["locations_inserted"] == 2
                assert applied["applied"]["location_links_inserted"] == 1
                assert applied["applied"]["events_inserted"] == 1
                assert applied["applied"]["foreshadowings_inserted"] == 1
                assert applied["applied"]["world_settings_inserted"] == 2
                assert applied["completeness_before"]["overall_score"] == 0
                assert applied["completeness_after"]["overall_score"] >= 70
                assert applied["score_delta"] >= 70

                # 幂等去重：重复提交不新增重复条
                applied2 = await apply_auto_complete(db, "n1", preview_id=preview["preview_id"])
                assert applied2["applied"]["characters_inserted"] == 0
                assert applied2["applied"]["relationships_inserted"] == 0
                assert applied2["applied"]["locations_inserted"] == 0
                assert applied2["applied"]["events_inserted"] == 0
                assert applied2["applied"]["foreshadowings_inserted"] == 0
        finally:
            await db.close()
    finally:
        os.remove(db_path)

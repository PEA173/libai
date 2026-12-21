"""导入 AI 分析回归：提示词必须带正文（曾漏正文只给标题，模型超时且零结果）。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.discovery_engine import (
    DiscoveryHub,
    _build_import_analysis_prompt,
    _build_incremental_analysis_prompt,
)

BODY = "陈然推开密室的门，墙上写着：说谎者会被枪杀。"


def test_import_prompt_contains_body():
    prompt = _build_import_analysis_prompt(BODY, "第1章 你说谎了！", "head", "")
    assert BODY in prompt


def test_incremental_prompt_contains_body():
    prompt = _build_incremental_analysis_prompt(BODY, "第1章 你说谎了！", "")
    assert BODY in prompt


def test_merge_results_lands_in_db():
    async def run():
        import aiosqlite

        db = await aiosqlite.connect(":memory:")
        await db.executescript(
            """
            CREATE TABLE characters (id INTEGER PRIMARY KEY, novel_id TEXT, name TEXT, alias TEXT,
              description TEXT, personality TEXT, background TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE world_settings (id INTEGER PRIMARY KEY, novel_id TEXT, category TEXT,
              name TEXT, description TEXT, rules TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE foreshadowings (id INTEGER PRIMARY KEY, novel_id TEXT, title TEXT,
              description TEXT, category TEXT, recovery_level TEXT, plant_chapter TEXT,
              status TEXT, priority INTEGER, created_at TEXT, updated_at TEXT);
            """
        )
        hub = DiscoveryHub(db)
        data = {
            "characters": [{"name": "陈然", "description": "主角", "personality": "冷静", "role": "protagonist"}],
            "world_settings": [{"title": "密室规则", "content": "说谎者会被枪杀", "category": "rule"}],
            "foreshadowings": [{"title": "墙上的字", "description": "规则来源未明", "category": "mainline",
                                "recovery_level": "A", "plant_chapter": "第1章", "status": "planted", "priority": 3}],
        }
        results = await hub.merge_import_results("n1", data, "第1章")
        assert sum(len(r.items) for r in results) == 3
        for table in ("characters", "world_settings", "foreshadowings"):
            async with db.execute(f"SELECT COUNT(*) FROM {table} WHERE novel_id='n1'") as cur:
                assert (await cur.fetchone())[0] == 1, table
        await db.close()

    asyncio.run(run())

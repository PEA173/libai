# backend/tests/test_event_sync_bridge.py
"""断点1 修复验证：timeline_events 写入后同步桥接 world_model.db events。

覆盖（融合契约四「事件唯一写入路径」）：
- 知识引擎写时间线事件 → world_model.db events 表同步出现记录（M2.10 因果链数据源打通）
- 同步桥失败不阻断主流程（容错）
"""
import asyncio
import json
import sqlite3

import aiosqlite
import pytest

from app.services.knowledge_engine import KnowledgeEngine
from app.world_model.init_db import init_world_model_db


@pytest.fixture
def world_model_db(tmp_path, monkeypatch):
    """临时 world_model.db + novel 上下文。"""
    db_path = tmp_path / "world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")
    return db_path


def run(coro):
    return asyncio.run(coro)


async def _engine(db_path):
    """注入临时 app.db 的 KnowledgeEngine。"""
    app_db = await aiosqlite.connect(":memory:")
    await app_db.execute(
        """CREATE TABLE timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT, title TEXT, description TEXT,
            time_label TEXT, chapter TEXT, event_type TEXT, sort_order INTEGER
        )"""
    )
    engine = KnowledgeEngine(app_db)
    return app_db, engine


class TestTimelineToWorldEventsSync:
    def test_timeline_event_creates_world_event(self, world_model_db):
        """时间线事件写入后，world_model.db events 表同步出现记录。"""
        async def scenario():
            app_db, engine = await _engine(world_model_db)
            await engine._write_timeline_event(
                novel_id="test_novel",
                title="唐僧被妖怪抓走",
                description="白骨精将唐僧掳至白骨洞",
                time_label="第3回",
                chapter="ch_003",
                event_type="turning_point",
            )
            await app_db.close()

        run(scenario())

        conn = sqlite3.connect(str(world_model_db))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM events WHERE novel_id = 'test_novel'"
        ).fetchone()
        conn.close()

        assert row is not None, "world_model.db events 应同步出现事件记录"
        assert row["event_type"] == "turning_point"
        assert "唐僧被妖怪抓走" in row["description"]
        assert row["branch_id"] == "main"
        assert row["status"] == "active"
        # 章节信息进入 story_position（M2.10 版本投影按章节过滤的基础）
        story_position = json.loads(row["story_position"]) if row["story_position"] else {}
        assert story_position.get("chapter") == "ch_003"

    def test_sync_bridge_tolerates_world_db_missing(self, tmp_path):
        """world_model.db 不存在时同步桥记日志跳过，不抛异常、不阻断时间线写入。"""
        async def scenario():
            app_db, engine = await _engine(tmp_path / "nonexistent.db")
            # 无 world_model.db → create_event 返回 None，桥接应静默跳过
            await engine._write_timeline_event(
                novel_id="test_novel",
                title="孤立事件",
                description="无世界库时主流程不受影响",
                time_label="第1回",
                chapter="ch_001",
            )
            cursor = await app_db.execute(
                "SELECT COUNT(*) FROM timeline_events WHERE novel_id = 'test_novel'"
            )
            count = (await cursor.fetchone())[0]
            await app_db.close()
            return count

        assert run(scenario()) == 1, "时间线事件本身必须写入成功"

    def test_multiple_events_sequence(self, world_model_db):
        """同一小说连续两个事件，event_sequence 单调递增（分支内排序基础）。"""
        async def scenario():
            app_db, engine = await _engine(world_model_db)
            await engine._write_timeline_event(
                novel_id="test_novel", title="事件甲",
                description="第一件事", time_label="第1回", chapter="ch_001",
            )
            await engine._write_timeline_event(
                novel_id="test_novel", title="事件乙",
                description="第二件事", time_label="第2回", chapter="ch_002",
            )
            await app_db.close()

        run(scenario())

        conn = sqlite3.connect(str(world_model_db))
        rows = conn.execute(
            "SELECT description, event_sequence FROM events "
            "WHERE novel_id = 'test_novel' ORDER BY event_sequence"
        ).fetchall()
        conn.close()
        assert len(rows) == 2
        assert rows[0][1] < rows[1][1], "事件序号必须单调递增"

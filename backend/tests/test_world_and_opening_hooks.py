"""
test_world_and_opening_hooks.py
阶段 N (世界观公理与时空体系沙盒) 与 阶段 O (黄金前三章抓手与认知负荷评测) 专项单测
"""

from unittest.mock import patch
import aiosqlite
import pytest
from app.services.world_axiom_service import WorldAxiomService
from app.services.spacetime_continuity_service import SpacetimeContinuityService
from app.services.opening_hook_evaluator_service import OpeningHookEvaluatorService


@pytest.fixture
async def setup_test_db(tmp_path):
    """创建隔离的 SQLite 测试数据库并建表"""
    db_file = tmp_path / "test_world_hooks.db"
    async with aiosqlite.connect(str(db_file)) as db:
        await db.execute("""
            CREATE TABLE novels (
                id TEXT PRIMARY KEY,
                title TEXT,
                description TEXT,
                genre TEXT,
                tags TEXT,
                status TEXT,
                word_count INTEGER,
                author TEXT,
                cover_url TEXT,
                settings TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                title TEXT,
                content TEXT,
                chapter_number INTEGER,
                word_count INTEGER,
                status TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE world_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                category TEXT,
                title TEXT,
                name TEXT,
                description TEXT,
                content TEXT,
                rules TEXT,
                created_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                name TEXT,
                role TEXT,
                description TEXT,
                personality TEXT,
                appearance TEXT,
                background TEXT,
                avatar_url TEXT
            )
        """)
        await db.commit()

    async def _mock_get_db():
        return await aiosqlite.connect(str(db_file))

    with patch("app.services.world_axiom_service.get_standalone_db", side_effect=_mock_get_db), \
         patch("app.services.spacetime_continuity_service.get_standalone_db", side_effect=_mock_get_db), \
         patch("app.services.opening_hook_evaluator_service.get_standalone_db", side_effect=_mock_get_db):
        yield str(db_file)


@pytest.mark.asyncio
async def test_world_axiom_conflict_detection(setup_test_db):
    """测试世界观公理冲突自检与否定词排除机制"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute("INSERT INTO novels (id, title, genre) VALUES ('novel_axiom_1', '太虚仙宗', '仙侠')")
        # 插入禁空法则公理
        await db.execute(
            """INSERT INTO world_settings (novel_id, category, title, description, rules)
               VALUES ('novel_axiom_1', '法则', '全城禁空', '上古禁法，不可凌空飞行', '严禁御剑飞行')"""
        )
        await db.commit()

    # 1. 测试违规冲突捕获
    text_conflict = "林尘一步踏出，在这座古城上空御剑飞行，引得万人瞩目。"
    res_conflict = await WorldAxiomService.check_conflicts("novel_axiom_1", text_conflict)
    assert res_conflict["conflicts_count"] >= 1
    assert any("御剑飞行" in f["matched_term"] for f in res_conflict["findings"])

    # 2. 测试否定句智能排除（作者写“无法御剑飞行”，不应误判为冲突）
    text_safe = "由于城内禁制压迫，他此刻根本无法御剑飞行，只能徒步前行。"
    res_safe = await WorldAxiomService.check_conflicts("novel_axiom_1", text_safe)
    assert res_safe["conflicts_count"] == 0

    # 3. bridge- 容错测试
    res_bridge = await WorldAxiomService.check_conflicts("bridge-novel_axiom_1", text_conflict)
    assert res_bridge["conflicts_count"] >= 1


@pytest.mark.asyncio
async def test_spacetime_continuity(setup_test_db):
    """测试地理空间距离与时空合理性推演"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute("INSERT INTO novels (id, title) VALUES ('novel_space_1', '山海修仙')")
        # 插入地标设定
        await db.execute(
            """INSERT INTO world_settings (novel_id, category, name, description)
               VALUES ('novel_space_1', '地点', '极北雪原', '苦寒之地')"""
        )
        await db.execute(
            """INSERT INTO world_settings (novel_id, category, name, description)
               VALUES ('novel_space_1', '地点', '南海龙宫', '相隔亿万里')"""
        )
        # 插入第 1 章（极北雪原）
        await db.execute(
            """INSERT INTO chapters (novel_id, title, chapter_number, content)
               VALUES ('novel_space_1', '第一章：冰封', 1, '风雪漫天，林远驻足在极北雪原之巅。')"""
        )
        # 插入第 2 章（直接瞬移到南海龙宫，无行路或传送阵描述）
        await db.execute(
            """INSERT INTO chapters (novel_id, title, chapter_number, content)
               VALUES ('novel_space_1', '第二章：深渊', 2, '海水蔚蓝，他在南海龙宫大殿内品茶。')"""
        )
        await db.commit()

    res = await SpacetimeContinuityService.analyze_spacetime("novel_space_1")
    assert res["chapters_analyzed"] == 2
    assert res["conflicts_count"] >= 1
    assert "极北雪原" in res["conflicts"][0]["from_location"]
    assert "南海龙宫" in res["conflicts"][0]["to_location"]
    assert res["score"] < 100


@pytest.mark.asyncio
async def test_opening_hook_evaluator(setup_test_db):
    """测试黄金前三章商业抓手与认知负荷深度评测"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute("INSERT INTO novels (id, title, genre) VALUES ('novel_hook_1', '万界至尊', '玄幻')")
        # 插入前三章
        await db.execute(
            """INSERT INTO chapters (novel_id, title, chapter_number, content, word_count)
               VALUES ('novel_hook_1', '第1章：绝境重生', 1, '林风濒死之际，眼前突然金光大作，至尊系统觉醒！究竟谁能挡我？', 2000)"""
        )
        await db.execute(
            """INSERT INTO chapters (novel_id, title, chapter_number, content, word_count)
               VALUES ('novel_hook_1', '第2章：冷笑与对决', 2, '长老冷笑嘲讽，逼迫他交出神兵。下一刻只见天崩地裂！', 2200)"""
        )
        await db.execute(
            """INSERT INTO chapters (novel_id, title, chapter_number, content, word_count)
               VALUES ('novel_hook_1', '第3章：首战大捷', 3, '逆天机缘融合完成，反手镇压强敌。难道这就是宿命？！', 2500)"""
        )
        await db.commit()

    res = await OpeningHookEvaluatorService.evaluate_opening("novel_hook_1")
    assert res["chapters_evaluated"] == 3
    assert res["hook_score"] >= 70
    assert "radar_metrics" in res
    assert res["radar_metrics"]["crisis_intensity"] > 0
    assert res["radar_metrics"]["golden_finger_timing"] > 0
    assert res["radar_metrics"]["cliffhanger_hook"] > 0
    assert res["commercial_rating"] in ["爆款潜力 (S级)", "主线紧凑 (A级)"]

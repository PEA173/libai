"""
test_analytics_and_infogap.py
阶段 L (生产力大盘) 与 阶段 M (知情差沙盘、平行分支推演、伏笔闭环校验) 专项测试
"""

from unittest.mock import patch
import aiosqlite
import pytest
from app.services.writing_analytics_service import WritingAnalyticsService
from app.services.information_asymmetry_service import InformationAsymmetryService
from app.services.plot_branch_service import PlotBranchService
from app.services.foreshadowing_lifecycle_service import ForeshadowingLifecycleService


@pytest.fixture
async def setup_test_db(tmp_path):
    """创建隔离的 SQLite 测试数据库并建表"""
    db_file = tmp_path / "test_analytics_suite.db"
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
        await db.execute("""
            CREATE TABLE foreshadowings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                title TEXT,
                content TEXT,
                planted_chapter INTEGER,
                resolved_chapter INTEGER,
                status TEXT,
                created_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE causality_chains (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                cause TEXT,
                effect TEXT,
                trigger_condition TEXT,
                chapter_id INTEGER,
                status TEXT
            )
        """)
        await db.commit()

    async def _mock_get_db():
        return await aiosqlite.connect(str(db_file))

    with patch("app.services.writing_analytics_service.get_standalone_db", side_effect=_mock_get_db), \
         patch("app.services.information_asymmetry_service.get_standalone_db", side_effect=_mock_get_db), \
         patch("app.services.plot_branch_service.get_standalone_db", side_effect=_mock_get_db), \
         patch("app.services.foreshadowing_lifecycle_service.get_standalone_db", side_effect=_mock_get_db):
        yield str(db_file)


@pytest.mark.asyncio
async def test_writing_analytics_service(setup_test_db):
    """测试生产力与心流时段统计引擎"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute(
            "INSERT INTO novels (id, title, author, word_count) VALUES ('test_analytics_1', '深空孤舰', '陈墨', 12000)"
        )
        await db.execute(
            """INSERT INTO chapters (id, novel_id, title, chapter_number, word_count, content, created_at, updated_at)
               VALUES (99001, 'test_analytics_1', '第一章：起航', 1, 4000, '起航正文...', '2026-11-20T14:30:00', '2026-11-20T14:30:00')"""
        )
        await db.execute(
            """INSERT INTO chapters (id, novel_id, title, chapter_number, word_count, content, created_at, updated_at)
               VALUES (99002, 'test_analytics_1', '第二章：航道偏离', 2, 8000, '偏离正文...', '2026-11-20T21:00:00', '2026-11-20T21:00:00')"""
        )
        await db.commit()

    # 原生 ID 测试
    stats = await WritingAnalyticsService.get_productivity_stats("test_analytics_1")
    assert stats["total_words"] == 12000
    assert stats["total_chapters"] == 2
    assert stats["avg_chapter_words"] == 6000
    assert stats["peak_hour"] in [14, 21]
    assert stats["estimated_reading_minutes"] == 30

    # bridge- ID 兼容测试
    stats_bridge = await WritingAnalyticsService.get_productivity_stats("bridge-test_analytics_1")
    assert stats_bridge["total_words"] == 12000
    assert stats_bridge["novel_title"] == "深空孤舰"


@pytest.mark.asyncio
async def test_information_asymmetry_service(setup_test_db):
    """测试多角色知情差沙盘推演服务"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute("INSERT INTO novels (id, title) VALUES ('test_info_gap_1', '智械黎明')")
        await db.execute(
            "INSERT INTO characters (id, novel_id, name, role) VALUES (8801, 'test_info_gap_1', '林远', 'protagonist')"
        )
        await db.execute(
            "INSERT INTO characters (id, novel_id, name, role) VALUES (8802, 'test_info_gap_1', '智脑艾娃', 'antagonist')"
        )
        await db.execute(
            """INSERT INTO foreshadowings (id, novel_id, title, content, planted_chapter, status)
               VALUES (7701, 'test_info_gap_1', '黑匣子自毁密码', '密码其实是主角母亲的生日', 3, 'planted')"""
        )
        await db.commit()

    res = await InformationAsymmetryService.analyze_gap("test_info_gap_1")
    assert len(res["characters"]) == 2
    assert res["secrets_count"] >= 1
    assert "matrix" in res
    assert res["conflict_points"] >= 0

    # bridge- ID 容错测试
    res_b = await InformationAsymmetryService.analyze_gap("bridge-test_info_gap_1")
    assert len(res_b["characters"]) == 2


@pytest.mark.asyncio
async def test_plot_branch_service(setup_test_db):
    """测试平行剧情分支推演、合流与快照保护"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute(
            """INSERT INTO chapters (id, novel_id, title, chapter_number, word_count, content)
               VALUES (99111, 'test_branch_novel', '决战前夕', 10, 100, '主干原正文：主角决定妥协隐忍。')"""
        )
        await db.commit()

    # 1. 创建平行分支
    branch = await PlotBranchService.create_branch(
        chapter_id=99111,
        novel_id="test_branch_novel",
        branch_name="分支走向：拔剑死战",
        content="分支新正文：主角拔出重剑，誓死不退！",
        description="推演作者不妥协路线",
    )
    assert branch["id"] is not None
    assert branch["branch_name"] == "分支走向：拔剑死战"

    # 2. 列出分支
    branch_list = await PlotBranchService.list_branches(99111)
    assert len(branch_list) == 1
    assert branch_list[0]["branch_name"] == "分支走向：拔剑死战"

    # 3. 合流分支到主干章节
    merge_res = await PlotBranchService.merge_branch(chapter_id=99111, branch_id=branch["id"])
    assert merge_res["merged_branch_id"] == branch["id"]

    # 校验主干章节已被更新，且原正文已备份为快照分支
    async with aiosqlite.connect(setup_test_db) as db:
        cur = await db.execute("SELECT content FROM chapters WHERE id = 99111")
        c_row = await cur.fetchone()
        assert "主角拔出重剑" in c_row[0]

        branches_after = await PlotBranchService.list_branches(99111)
        # 应有 2 个分支：刚才合并的分支（标记为 is_merged）+ 原主干备份分支
        assert len(branches_after) == 2
        backup_branch = next(b for b in branches_after if "主干备份" in b["branch_name"])
        assert "妥协隐忍" in backup_branch["content"]

    # 4. 删除分支
    del_ok = await PlotBranchService.delete_branch(chapter_id=99111, branch_id=branch["id"])
    assert del_ok is True


@pytest.mark.asyncio
async def test_foreshadowing_lifecycle_service(setup_test_db):
    """测试伏笔生命周期状态机自检与违规拦截"""
    async with aiosqlite.connect(setup_test_db) as db:
        await db.execute("INSERT INTO novels (id, title) VALUES ('test_lifecycle_novel', '时空闭环')")
        # 插入 35 个章节
        for ch in range(1, 36):
            await db.execute(
                "INSERT INTO chapters (id, novel_id, title, chapter_number, word_count, content) VALUES (?, 'test_lifecycle_novel', ?, ?, 1000, '正文')",
                (10000 + ch, f"第{ch}章", ch),
            )

        # 插入伏笔 1：超长休眠伏笔（第 1 章埋设，第 35 章仍未回收）
        await db.execute(
            """INSERT INTO foreshadowings (id, novel_id, title, content, planted_chapter, status)
               VALUES (881, 'test_lifecycle_novel', '传家古玉的秘密', '内藏储物戒', 1, 'planted')"""
        )
        # 插入伏笔 2：时序因果倒置（埋设第 10 章，回收第 5 章）
        await db.execute(
            """INSERT INTO foreshadowings (id, novel_id, title, content, planted_chapter, resolved_chapter, status)
               VALUES (882, 'test_lifecycle_novel', '毒酒之谜', '提前解毒', 10, 5, 'resolved')"""
        )
        # 插入伏笔 3：正常已闭环伏笔
        await db.execute(
            """INSERT INTO foreshadowings (id, novel_id, title, content, planted_chapter, resolved_chapter, status)
               VALUES (883, 'test_lifecycle_novel', '神秘客身份', '其实是掌门', 3, 8, 'resolved')"""
        )
        await db.commit()

    res = await ForeshadowingLifecycleService.check_lifecycle("test_lifecycle_novel")
    assert res["total_count"] == 3
    assert res["status_distribution"]["resolved"] == 2
    assert res["dormant_count"] == 1
    # 至少检测出 2 个问题（休眠警告、时序倒置错误）
    issue_codes = [iss["code"] for iss in res["issues"]]
    assert "LONG_DORMANT" in issue_codes
    assert "RESOLVED_BEFORE_PLANTED" in issue_codes

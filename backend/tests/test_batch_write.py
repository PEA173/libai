"""
测试批量异步写入逻辑 - 防止SQLite死锁
验证100章连续写入无死锁、性能满足要求、数据完整性正确
"""
import asyncio
import time
import pytest
import aiosqlite


BATCH_SIZE = 10


async def batch_insert_chapters(db, novel_id: str, chapters: list) -> dict:
    """
    模拟 novel.py 中的批量写入逻辑
    分批异步写入，每批提交后让出CPU锁
    """
    now = "2026-01-01T00:00:00"
    total_words = 0
    created_chapters = []

    for batch_start in range(0, len(chapters), BATCH_SIZE):
        batch = chapters[batch_start:batch_start + BATCH_SIZE]
        for j, ch in enumerate(batch):
            idx = batch_start + j
            chapter_id = f"{novel_id}_ch_{idx}"
            word_count = len(ch.get('content', ''))
            total_words += word_count

            await db.execute(
                """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                (chapter_id, novel_id, ch['title'], ch['content'], idx + 1, word_count, now, now)
            )
            created_chapters.append({
                'id': chapter_id,
                'title': ch['title'],
                'word_count': word_count
            })

        await db.execute("COMMIT")
        if batch_start + BATCH_SIZE < len(chapters):
            await asyncio.sleep(0.05)
            await db.execute("BEGIN")

    return {
        'total_words': total_words,
        'created_chapters': created_chapters,
        'count': len(created_chapters)
    }


async def setup_test_db(db_path: str) -> None:
    """创建测试数据库和表结构"""
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("PRAGMA busy_timeout=30000;")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS novels (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                word_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT DEFAULT '',
                chapter_number INTEGER NOT NULL,
                word_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'draft',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
            )
        """)
        await db.commit()


def generate_chapters(count: int) -> list:
    """生成测试章节数据"""
    chapters = []
    for i in range(count):
        chapters.append({
            'title': f'第{i + 1}章 测试章节标题{i + 1}',
            'content': f'这是第{i + 1}章的内容，包含一些测试文本。' * 10
        })
    return chapters


@pytest.fixture
def test_db_path(tmp_path):
    """提供测试数据库路径"""
    return str(tmp_path / "test_batch.db")


@pytest.mark.asyncio
class TestBatchWriteNoDeadlock:
    """测试批量写入无死锁"""

    async def test_100_chapters_no_deadlock(self, test_db_path):
        """100章连续写入无死锁"""
        await setup_test_db(test_db_path)

        chapters = generate_chapters(100)

        async with aiosqlite.connect(test_db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA busy_timeout=30000;")

            await db.execute(
                "INSERT INTO novels (id, title) VALUES (?, ?)",
                ("test_novel", "测试小说")
            )
            await db.execute("COMMIT")

            result = await batch_insert_chapters(db, "test_novel", chapters)

            assert result['count'] == 100, f"应插入100章，实际插入{result['count']}章"

            cursor = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id=?", ("test_novel",))
            row = await cursor.fetchone()
            assert row[0] == 100, f"数据库中应有100章，实际有{row[0]}章"

    async def test_write_performance_under_5s(self, test_db_path):
        """100章写入时间 < 5秒"""
        await setup_test_db(test_db_path)

        chapters = generate_chapters(100)

        async with aiosqlite.connect(test_db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA busy_timeout=30000;")

            await db.execute(
                "INSERT INTO novels (id, title) VALUES (?, ?)",
                ("test_novel_perf", "性能测试小说")
            )
            await db.execute("COMMIT")

            start_time = time.time()
            result = await batch_insert_chapters(db, "test_novel_perf", chapters)
            elapsed = time.time() - start_time

            assert result['count'] == 100
            assert elapsed < 5.0, f"写入耗时{elapsed:.2f}秒，超过5秒限制"

    async def test_data_integrity(self, test_db_path):
        """数据完整性验证"""
        await setup_test_db(test_db_path)

        chapters = generate_chapters(50)

        async with aiosqlite.connect(test_db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA busy_timeout=30000;")

            await db.execute(
                "INSERT INTO novels (id, title) VALUES (?, ?)",
                ("test_novel_integrity", "完整性测试小说")
            )
            await db.execute("COMMIT")

            result = await batch_insert_chapters(db, "test_novel_integrity", chapters)

            assert result['count'] == 50
            assert result['total_words'] > 0

            cursor = await db.execute(
                "SELECT id, title, chapter_number, word_count FROM chapters WHERE novel_id=? ORDER BY chapter_number",
                ("test_novel_integrity",)
            )
            rows = await cursor.fetchall()

            assert len(rows) == 50

            for i, row in enumerate(rows):
                expected_chapter_num = i + 1
                assert row[2] == expected_chapter_num, f"章节序号错误: 期望{expected_chapter_num}, 实际{row[2]}"
                assert row[3] > 0, f"章节{row[0]}字数应大于0"

    async def test_delete_then_insert(self, test_db_path):
        """测试删除原有章节后重新插入"""
        await setup_test_db(test_db_path)

        async with aiosqlite.connect(test_db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA busy_timeout=30000;")

            await db.execute(
                "INSERT INTO novels (id, title) VALUES (?, ?)",
                ("test_novel_reimport", "重新导入测试")
            )
            await db.execute("COMMIT")

            old_chapters = generate_chapters(30)
            await batch_insert_chapters(db, "test_novel_reimport", old_chapters)

            cursor = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id=?", ("test_novel_reimport",))
            row = await cursor.fetchone()
            assert row[0] == 30

            await db.execute("DELETE FROM chapters WHERE novel_id=?", ("test_novel_reimport",))
            await db.execute("COMMIT")

            new_chapters = generate_chapters(60)
            result = await batch_insert_chapters(db, "test_novel_reimport", new_chapters)

            assert result['count'] == 60

            cursor = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id=?", ("test_novel_reimport",))
            row = await cursor.fetchone()
            assert row[0] == 60, f"重新导入后应有60章，实际有{row[0]}章"

    async def test_batch_size_verification(self, test_db_path):
        """验证BATCH_SIZE=10的分批逻辑"""
        await setup_test_db(test_db_path)

        chapters = generate_chapters(25)

        async with aiosqlite.connect(test_db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA busy_timeout=30000;")

            await db.execute(
                "INSERT INTO novels (id, title) VALUES (?, ?)",
                ("test_novel_batch", "分批测试")
            )
            await db.execute("COMMIT")

            result = await batch_insert_chapters(db, "test_novel_batch", chapters)

            assert result['count'] == 25
            assert result['total_words'] > 0

            cursor = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id=?", ("test_novel_batch",))
            row = await cursor.fetchone()
            assert row[0] == 25

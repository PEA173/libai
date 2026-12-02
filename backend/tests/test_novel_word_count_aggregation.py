import pytest
import aiosqlite
from unittest.mock import patch, AsyncMock
from app.api.novel import get_novel_list, get_novel_detail


@pytest.mark.asyncio
async def test_novel_list_and_detail_word_count_realtime_aggregation():
    """验证书架列表与小说详情中的总字数能够实时聚合章节字数，彻底修复脏数据与脱节"""
    # 使用内存 SQLite 数据库模拟
    async with aiosqlite.connect(":memory:") as db:
        db.row_factory = aiosqlite.Row

        # 建表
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
                created_at TEXT,
                updated_at TEXT,
                platform TEXT,
                source_platform TEXT,
                source_book_id TEXT
            )
        """)

        await db.execute("""
            CREATE TABLE chapters (
                id TEXT PRIMARY KEY,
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

        # 插入一本小说，故意将其 word_count 设为 0 (模拟历史脏数据/未触发更新)
        now = "2026-11-12T12:00:00"
        await db.execute(
            """INSERT INTO novels (id, title, description, genre, tags, status, word_count, author, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("test_novel_1", "测试书架字数聚合", "描述", "玄幻", "[]", "draft", 0, "测试作者", now, now)
        )

        # 插入两章，第一章 1200 字，第二章 1800 字
        await db.execute(
            """INSERT INTO chapters (id, novel_id, title, chapter_number, word_count, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("ch_1", "test_novel_1", "第一章 启程", 1, 1200, "draft", now, now)
        )
        await db.execute(
            """INSERT INTO chapters (id, novel_id, title, chapter_number, word_count, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("ch_2", "test_novel_1", "第二章 突破", 2, 1800, "draft", now, now)
        )
        await db.commit()

        # 屏蔽 close 避免函数内调用 db.close() 把内存库关了
        original_close = db.close
        db.close = AsyncMock()

        # 拦截 get_db 返回此内存数据库
        with patch("app.api.novel.get_db", return_value=db):
            # 1. 验证 get_novel_list 聚合字数
            list_resp = await get_novel_list()
            assert list_resp["code"] == 0
            novels = list_resp["data"]["novels"]
            assert len(novels) == 1
            n = novels[0]
            assert n["id"] == "test_novel_1"
            assert n["chapter_count"] == 2
            # 关键：即使 novels.word_count 库里是 0，实时聚合必须是 3000
            assert n["word_count"] == 3000

            # 2. 验证 get_novel_detail 聚合字数
            detail_resp = await get_novel_detail("test_novel_1")
            assert detail_resp["code"] == 0
            detail = detail_resp["data"]
            assert detail["id"] == "test_novel_1"
            assert detail["chapter_count"] == 2
            assert detail["word_count"] == 3000
            assert len(detail["chapters"]) == 2

        # 还原 close
        db.close = original_close

import pytest
import aiosqlite
from pathlib import Path
from unittest.mock import patch, AsyncMock
from app.api.novel import get_novel_list, get_novel_detail


@pytest.mark.asyncio
async def test_novel_cover_url_auto_healing(tmp_path):
    """验证封面图片在数据库记录为空时能够从磁盘自动自愈回填，且路径前缀统一对齐 /api/uploads/"""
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
                source_book_id TEXT,
                cover_url TEXT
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

        # 插入作品，cover_url 故意留空
        now = "2026-11-13T00:00:00"
        await db.execute(
            """INSERT INTO novels (id, title, description, genre, tags, status, word_count, author, created_at, updated_at, cover_url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("novel_cover_test", "测试封面自愈作品", "简介", "玄幻", "[]", "draft", 100, "作者", now, now, None)
        )
        await db.commit()

        # 屏蔽 close
        original_close = db.close
        db.close = AsyncMock()

        # 模拟 uploads 目录下存在真实的封面文件
        fake_upload_dir = tmp_path / "uploads"
        fake_upload_dir.mkdir(parents=True, exist_ok=True)
        cover_file = fake_upload_dir / "cover_novel_cover_test.jpg"
        cover_file.write_bytes(b"\xFF\xD8\xFF\xE0FakeJpgHeader")

        with patch("app.api.novel.get_db", return_value=db):
            with patch("app.api.novel.UPLOAD_DIR", fake_upload_dir):
                # 1. 验证 get_novel_list 自动自愈发现封面并注入 cover_url
                list_resp = await get_novel_list()
                assert list_resp["code"] == 0
                novels = list_resp["data"]["novels"]
                assert len(novels) == 1
                assert novels[0]["cover_url"] == "/api/uploads/cover_novel_cover_test.jpg"

                # 2. 验证 get_novel_detail 统一对齐 /api/uploads/
                detail_resp = await get_novel_detail("novel_cover_test")
                assert detail_resp["code"] == 0
                assert detail_resp["data"]["cover_url"] == "/api/uploads/cover_novel_cover_test.jpg"

        db.close = original_close

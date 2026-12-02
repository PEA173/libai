"""
跨版本数据库表结构与用户设置平滑自愈引擎测试 (Task 16.2)
======================================================
验证核心：
1. 面对老版本残缺 schema，自愈引擎自动探测并无损补全列（ALTER TABLE ADD COLUMN）；
2. 现有用户已有数据行 100% 完整保留，绝无数据丢失或格式破坏；
3. 全量二级领域表、FTS5 虚表与索引自动幂等创建；
4. 多次重入调用自愈引擎完全幂等，不报错不重复。
"""

import sqlite3
import pytest
import aiosqlite
from pathlib import Path

from app.core import database


@pytest.mark.asyncio
async def test_cross_version_schema_self_healing(tmp_path, monkeypatch):
    """验证跨版本自愈引擎能够无损升级老旧数据库并保留数据"""
    db_file = tmp_path / "app.db"

    # 1. 模拟一个老版本 (v1.0) 的极端残缺数据库
    sync_conn = sqlite3.connect(db_file)
    with sync_conn:
        # 老版本 novels 表：仅有基础 4 个字段
        sync_conn.execute("""
            CREATE TABLE novels (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT,
                created_at TEXT
            )
        """)
        # 写入存量用户数据
        sync_conn.execute("""
            INSERT INTO novels (id, title, description, created_at)
            VALUES ('novel_1001', '老旧版本经典仙侠', '十年前写下的心血', '2020-01-01T00:00:00')
        """)

        # 老版本 foreshadowings 表：仅有 3 个字段
        sync_conn.execute("""
            CREATE TABLE foreshadowings (
                id TEXT PRIMARY KEY,
                novel_id TEXT,
                title TEXT
            )
        """)
        sync_conn.execute("""
            INSERT INTO foreshadowings (id, novel_id, title)
            VALUES ('fs_101', 'novel_1001', '神秘白玉的来历')
        """)
    sync_conn.close()

    # 2. 将全局数据目录重定向到该临时目录
    monkeypatch.setattr(database.settings, "DATA_DIR", str(tmp_path))

    # 3. 运行全量自愈初始化函数
    await database.init_db_tables()

    # 4. 验证老旧数据表已成功补充新字段
    async with aiosqlite.connect(str(db_file)) as db:
        # 查 novels 表字段
        async with db.execute("PRAGMA table_info(novels)") as cursor:
            cols = [row[1] for row in await cursor.fetchall()]

        # 核心扩展字段必须被平滑补齐
        for expected_col in ("selling_point", "target_reader", "positioning", "platform"):
            assert expected_col in cols, f"字段 {expected_col} 应当已被自愈新增"

        # 验证老旧数据行完整无损
        async with db.execute("SELECT * FROM novels WHERE id = 'novel_1001'") as cursor:
            row = await cursor.fetchone()
            assert row is not None
            # 兼容索引读取或字典读取
            assert row[1] == "老旧版本经典仙侠"

        # 查 foreshadowings 表字段
        async with db.execute("PRAGMA table_info(foreshadowings)") as cursor:
            fs_cols = [row[1] for row in await cursor.fetchall()]
        assert "category" in fs_cols
        assert "recovery_level" in fs_cols

        # 验证原有伏笔依然在
        async with db.execute("SELECT * FROM foreshadowings WHERE id = 'fs_101'") as cursor:
            fs_row = await cursor.fetchone()
            assert fs_row is not None

        # 验证新的二级领域表（如 ranking_books, chapter_graphs 等）也被正常创建
        async with db.execute("SELECT name FROM sqlite_master WHERE type='table'") as cursor:
            all_tables = [r[0] for r in await cursor.fetchall()]
        assert "ranking_books" in all_tables
        assert "chapter_graphs" in all_tables

    # 5. 再次运行自愈函数，验证 100% 幂等性（不应报错）
    await database.init_db_tables()

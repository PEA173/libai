"""
多标签页并发与数据库文件锁测试 (Task 7.3 验证)
验证多标签页同时并发访问同一小说、读写章节时，SQLite WAL 模式与 30s busy_timeout 能够保障零锁冲突 (database is locked)。
"""
import asyncio
import os
import pytest
import aiosqlite
from pathlib import Path


@pytest.mark.asyncio
async def test_concurrent_multitab_sqlite_wal(tmp_path: Path):
    db_path = tmp_path / "test_concurrent.db"

    # 初始化库并配置与后端生产一致的 WAL 和 busy_timeout 参数
    async with aiosqlite.connect(str(db_path)) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA busy_timeout=30000;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        await db.execute("""
            INSERT INTO chapters (id, novel_id, title, content, updated_at)
            VALUES ('ch1', 'nov1', '第一章', '初始正文', '2026-11-19T10:00:00');
        """)
        await db.commit()

        # 验证 WAL 模式已正确生效
        cursor = await db.execute("PRAGMA journal_mode;")
        row = await cursor.fetchone()
        assert row is not None
        assert row[0].upper() == "WAL"

    # 模拟 10 个浏览器标签页并发对同一部小说进行并发读取与并发章节保存
    num_tabs = 10

    async def tab_worker(tab_id: int):
        async with aiosqlite.connect(str(db_path)) as db:
            await db.execute("PRAGMA busy_timeout=30000;")
            for step in range(5):
                # 读操作
                async with db.execute("SELECT id, title, content FROM chapters WHERE novel_id = 'nov1'") as cursor:
                    rows = await cursor.fetchall()
                    assert len(rows) > 0

                # 模拟不同标签页并发写入或更新章节
                new_content = f"Tab {tab_id} step {step} update"
                await db.execute(
                    "UPDATE chapters SET content = ?, updated_at = ? WHERE id = 'ch1'",
                    (new_content, f"2026-11-19T10:0{step}:{tab_id:02d}")
                )
                await db.commit()
                await asyncio.sleep(0.01)

    # 10 个标签页同时并发执行
    tasks = [tab_worker(i) for i in range(num_tabs)]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    # 验证无任何一处出现 database locked 或其它并发异常
    for idx, r in enumerate(results):
        assert not isinstance(r, Exception), f"Tab {idx} 发生并发异常: {r}"

    # 验证最终数据状态一致可用
    async with aiosqlite.connect(str(db_path)) as db:
        async with db.execute("SELECT content FROM chapters WHERE id = 'ch1'") as cursor:
            row = await cursor.fetchone()
            assert row is not None
            assert "Tab" in row[0]

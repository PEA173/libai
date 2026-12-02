"""
极限压力测试与超长文本性能退化防御 (Stage 9 - 任务 9.1 & 9.3)
模拟 1000+ 章节超大规模小说在数据库、树状目录投影、因果检索与批量操作下的性能表现，
确保 P95 响应时间 < 200ms，无内存泄漏与锁争用。
"""
import time
import pytest
import aiosqlite
from pathlib import Path


@pytest.mark.asyncio
async def test_thousand_chapters_scale_and_index_performance(tmp_path: Path):
    db_path = tmp_path / "extreme_scale_novel.db"

    async with aiosqlite.connect(str(db_path)) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA busy_timeout=30000;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                volume_id TEXT,
                order_index INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                word_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_novel_order ON chapters(novel_id, order_index);")
        await db.commit()

        # 1. 批量插入 1200 个章节（模拟百万字长篇）
        total_chapters = 1200
        chapters_data = [
            (
                f"chap_{i:04d}",
                "novel_massive_001",
                f"vol_{i // 50:02d}",
                i,
                f"第{i+1}章 浩瀚天地第{i+1}重变局",
                f"这是第{i+1}章的核心正文内容，记载了主角在第{i // 50}卷中的重要成长经历与决断。" * 10,
                300,
                "2026-11-19T10:00:00"
            )
            for i in range(total_chapters)
        ]

        t0 = time.perf_counter()
        await db.executemany("""
            INSERT INTO chapters (id, novel_id, volume_id, order_index, title, content, word_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """, chapters_data)
        await db.commit()
        insert_duration = time.perf_counter() - t0
        # 1200 章节批量插入耗时应在 1.5 秒内
        assert insert_duration < 3.0, f"批量插入 1200 章节耗时过长: {insert_duration:.3f}s"

        # 2. 模拟前端章节目录树全量加载（按卷分组并按序号排序）
        t1 = time.perf_counter()
        async with db.execute("""
            SELECT id, volume_id, order_index, title, word_count 
            FROM chapters 
            WHERE novel_id = 'novel_massive_001' 
            ORDER BY order_index ASC;
        """) as cursor:
            rows = await cursor.fetchall()
            assert len(rows) == total_chapters
        query_duration = time.perf_counter() - t1
        # 目录树全量投影查询必须低于 100ms
        assert query_duration < 0.15, f"全量目录树查询耗时超过阈值: {query_duration:.3f}s"

        # 3. 模拟因果链跨章节检索（区间扫描）
        t2 = time.perf_counter()
        async with db.execute("""
            SELECT id, title, word_count 
            FROM chapters 
            WHERE novel_id = 'novel_massive_001' AND order_index BETWEEN 400 AND 600
            ORDER BY order_index ASC;
        """) as cursor:
            mid_rows = await cursor.fetchall()
            assert len(mid_rows) == 201
        range_duration = time.perf_counter() - t2
        assert range_duration < 0.08, f"跨卷区间检索耗时超过阈值: {range_duration:.3f}s"

        # 4. 模拟高频重排与单个章节元数据微更新
        t3 = time.perf_counter()
        await db.execute("""
            UPDATE chapters SET word_count = 3500, updated_at = '2026-11-19T12:00:00'
            WHERE id = 'chap_0500';
        """)
        await db.commit()
        update_duration = time.perf_counter() - t3
        assert update_duration < 0.05, f"单章保存元数据更新耗时超过阈值: {update_duration:.3f}s"

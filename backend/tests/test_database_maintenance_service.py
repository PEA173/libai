import pytest
import aiosqlite
from datetime import datetime, timedelta
from app.services.database_maintenance_service import DatabaseMaintenanceService


@pytest.mark.asyncio
async def test_database_maintenance_log_rotation():
    """验证数据库日志轮转：只清理 retention_days 之前的旧日志，近期日志安全保留"""
    async with aiosqlite.connect(":memory:") as db:
        # 创建待维护的日志表结构
        await db.execute("""
            CREATE TABLE cloud_usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                model_id TEXT,
                total_tokens INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE local_inference_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                model_name TEXT,
                total_duration_ms INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE llm_token_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_utc TEXT NOT NULL,
                model_name TEXT,
                request_count INTEGER
            )
        """)

        now = datetime.now()
        old_45d = (now - timedelta(days=45)).isoformat()
        old_45d_date = (now - timedelta(days=45)).strftime("%Y-%m-%d")
        recent_10d = (now - timedelta(days=10)).isoformat()
        recent_10d_date = (now - timedelta(days=10)).strftime("%Y-%m-%d")
        today_iso = now.isoformat()
        today_date = now.strftime("%Y-%m-%d")

        # 插入 45 天前的过期日志（各 2 条）
        await db.execute("INSERT INTO cloud_usage_logs (timestamp, model_id, total_tokens) VALUES (?, 'gpt-4', 100)", (old_45d,))
        await db.execute("INSERT INTO cloud_usage_logs (timestamp, model_id, total_tokens) VALUES (?, 'gpt-4', 200)", (old_45d,))
        await db.execute("INSERT INTO local_inference_logs (timestamp, model_name) VALUES (?, 'qwen')", (old_45d,))
        await db.execute("INSERT INTO llm_token_logs (date_utc, model_name, request_count) VALUES (?, 'deepseek', 5)", (old_45d_date,))

        # 插入 10 天前及当天的有效日志（各 1 条）
        await db.execute("INSERT INTO cloud_usage_logs (timestamp, model_id, total_tokens) VALUES (?, 'gpt-4', 500)", (recent_10d,))
        await db.execute("INSERT INTO local_inference_logs (timestamp, model_name) VALUES (?, 'qwen')", (today_iso,))
        await db.execute("INSERT INTO llm_token_logs (date_utc, model_name, request_count) VALUES (?, 'deepseek', 10)", (today_date,))
        await db.commit()

        # 1. 验证 dry_run 模式：仅统计，不实际删除
        dry_stats = await DatabaseMaintenanceService.rotate_logs(db, retention_days=30, dry_run=True)
        assert dry_stats["dry_run"] is True
        assert dry_stats["total_deleted"] == 4  # 2 + 1 + 1 = 4 条过期
        
        # 确认未删除
        async with db.execute("SELECT COUNT(*) FROM cloud_usage_logs") as c:
            row = await c.fetchone()
            assert row[0] == 3

        # 2. 实际执行轮转
        real_stats = await DatabaseMaintenanceService.rotate_logs(db, retention_days=30, dry_run=False)
        assert real_stats["total_deleted"] == 4
        assert real_stats["deleted_rows"]["cloud_usage_logs"] == 2
        assert real_stats["deleted_rows"]["local_inference_logs"] == 1
        assert real_stats["deleted_rows"]["llm_token_logs"] == 1

        # 验证数据库中仅剩余近期记录
        async with db.execute("SELECT COUNT(*) FROM cloud_usage_logs") as c:
            row = await c.fetchone()
            assert row[0] == 1  # 仅剩 10 天前那条

        async with db.execute("SELECT COUNT(*) FROM local_inference_logs") as c:
            row = await c.fetchone()
            assert row[0] == 1  # 仅剩今天那条

        async with db.execute("SELECT COUNT(*) FROM llm_token_logs") as c:
            row = await c.fetchone()
            assert row[0] == 1  # 仅剩今天那条


@pytest.mark.asyncio
async def test_database_maintenance_vacuum():
    """验证 VACUUM 安全执行"""
    async with aiosqlite.connect(":memory:") as db:
        await db.execute("CREATE TABLE t (id INT)")
        await db.execute("INSERT INTO t VALUES (1)")
        await db.commit()
        res = await DatabaseMaintenanceService.perform_vacuum(db)
        assert res["success"] is True

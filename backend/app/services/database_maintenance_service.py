"""
梨最好食小说创作软件 - 数据库轮转与空间自愈维护服务
解决 app.db 历史日志（cloud_usage_logs, local_inference_logs, llm_token_logs）无轮转无限膨胀导致的性能下降。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Dict, Any, Optional

logger = logging.getLogger("db_maintenance")


class DatabaseMaintenanceService:
    @staticmethod
    async def rotate_logs(
        db,
        retention_days: int = 30,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        对 app.db 中的高频调用与日志表执行轮转清理，保留指定天数内的记录。

        Args:
            db: aiosqlite 连接
            retention_days: 日志保留天数（默认 30 天）
            dry_run: 是否仅统计不实际删除
        """
        cutoff_dt = datetime.now() - timedelta(days=retention_days)
        cutoff_iso = cutoff_dt.isoformat()
        cutoff_date = cutoff_dt.strftime("%Y-%m-%d")

        stats = {
            "retention_days": retention_days,
            "cutoff_iso": cutoff_iso,
            "deleted_rows": {},
            "total_deleted": 0,
            "dry_run": dry_run,
        }

        # 待轮转的日志表及其时间字段
        target_tables = [
            ("cloud_usage_logs", "timestamp", cutoff_iso),
            ("local_inference_logs", "timestamp", cutoff_iso),
            ("llm_token_logs", "date_utc", cutoff_date),
            ("llm_learn_task_logs", "created_at", cutoff_iso),
        ]

        for table_name, time_col, cutoff_val in target_tables:
            try:
                # 检查表是否存在
                async with db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table_name,),
                ) as cursor:
                    exists = await cursor.fetchone()
                if not exists:
                    continue

                if dry_run:
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {time_col} < ?"
                    async with db.execute(query, (cutoff_val,)) as cursor:
                        row = await cursor.fetchone()
                        cnt = row[0] if row else 0
                        stats["deleted_rows"][table_name] = cnt
                        stats["total_deleted"] += cnt
                else:
                    query = f"DELETE FROM {table_name} WHERE {time_col} < ?"
                    cursor = await db.execute(query, (cutoff_val,))
                    cnt = cursor.rowcount if cursor.rowcount > 0 else 0
                    stats["deleted_rows"][table_name] = cnt
                    stats["total_deleted"] += cnt
            except Exception as e:
                logger.warning(f"[数据库轮转维护] 清理表 {table_name} 失败: {e}")
                stats["deleted_rows"][table_name] = f"ERROR: {e}"

        if not dry_run:
            try:
                await db.commit()
            except Exception as e:
                logger.error(f"[数据库轮转维护] 提交事务失败: {e}")

        logger.info(
            f"[数据库轮转维护] 轮转完成，保留最近 {retention_days} 天数据，"
            f"共清理/释放 {stats['total_deleted']} 条历史日志记录"
        )
        return stats

    @staticmethod
    async def perform_vacuum(db) -> Dict[str, Any]:
        """执行 VACUUM 释放物理磁盘碎片空间"""
        try:
            # 注意：SQLite VACUUM 需要在无开启事务下运行
            await db.execute("VACUUM")
            return {"success": True, "message": "数据库碎片整理完成 (VACUUM)"}
        except Exception as e:
            logger.warning(f"[数据库维护] VACUUM 失败: {e}")
            return {"success": False, "error": str(e), "message": f"碎片整理失败: {e}"}

    @classmethod
    async def run_full_maintenance(
        cls,
        db,
        retention_days: int = 30,
        vacuum: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """执行完整维护流程：过期日志清理 + 物理空间收缩。

        只清四张日志表（cloud_usage_logs / local_inference_logs /
        llm_token_logs / llm_learn_task_logs）中超过保留期的行，绝不触碰
        正文与作品数据。dry_run=True 只统计将清多少行，不删、不收缩。
        任一表清理报错或 VACUUM 失败时 success=False，不假成功。
        """
        rotate_res = await cls.rotate_logs(
            db, retention_days=retention_days, dry_run=dry_run)
        vacuum_res = None
        if vacuum and not dry_run:
            vacuum_res = await cls.perform_vacuum(db)
        table_errors = {
            k: v for k, v in (rotate_res.get("deleted_rows") or {}).items()
            if isinstance(v, str) and v.startswith("ERROR")
        }
        ok = not table_errors and (vacuum_res is None or vacuum_res.get("success"))
        return {
            "success": bool(ok),
            "dry_run": dry_run,
            "table_errors": table_errors,
            "rotate_stats": rotate_res,
            "vacuum_stats": vacuum_res,
            "executed_at": datetime.now().isoformat(),
        }

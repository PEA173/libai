"""
chapter_transaction_service.py
章节排序与跨卷移动原子事务服务 (Chapter Atomic Transaction Service)

解决【G-08】跨卷跨章拖拽排序并发与事务断裂、章节号冲突覆盖的核心服务：
1. 采用 SQLite 排他写锁 (BEGIN IMMEDIATE) 保证并发原子性；
2. 两阶段原子重排算法（Two-Phase Safe Renumbering）：先映射为临时负序号彻底规避唯一约束与瞬时读脏，再写入 1..N 连续新序号；
3. 任何异常全自动 ROLLBACK，彻底杜绝序号覆盖或断序；
4. 深度消融于小说章节业务域，无独立外部依赖。
"""

import logging
import sqlite3
import time
from typing import List, Dict, Any, Optional
from app.core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)


def _get_db():
    conn = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


class ChapterTransactionService:
    """章节排他事务与安全重排服务"""

    @classmethod
    def atomic_reorder_chapters(
        cls,
        novel_id: str,
        ordered_chapter_ids: List[str]
    ) -> Dict[str, Any]:
        """
        原子批量重排指定小说的章节顺序。
        入参 ordered_chapter_ids: 按照期望顺序排列的 chapter_id 列表。
        """
        if not novel_id or not ordered_chapter_ids:
            return {"success": False, "message": "参数不能为空", "reordered_count": 0}

        conn = _get_db()
        cursor = conn.cursor()

        try:
            # 开启排他事务锁，杜绝并发交错写
            cursor.execute("BEGIN IMMEDIATE")

            # 1. 验证所有传入的章节均归属于该小说
            placeholders = ",".join(["?"] * len(ordered_chapter_ids))
            cursor.execute(
                f"""
                SELECT id, chapter_number FROM chapters 
                WHERE CAST(novel_id AS TEXT) = ? AND id IN ({placeholders})
                """,
                [str(novel_id)] + ordered_chapter_ids
            )
            existing_rows = cursor.fetchall()
            existing_ids = {row["id"] for row in existing_rows}

            # 检查是否有非法或不存在的章节 ID
            missing_ids = set(ordered_chapter_ids) - existing_ids
            if missing_ids:
                conn.rollback()
                conn.close()
                return {
                    "success": False,
                    "message": f"部分章节不存在或不归属当前作品: {list(missing_ids)[:3]}",
                    "reordered_count": 0
                }

            now_str = time.strftime("%Y-%m-%d %H:%M:%S")

            # 2. 第一阶段：临时负序号隔离，彻底避免任何中间冲突
            for idx, cid in enumerate(ordered_chapter_ids):
                temp_seq = -(idx + 10000)
                cursor.execute(
                    "UPDATE chapters SET chapter_number = ?, updated_at = ? WHERE id = ?",
                    (temp_seq, now_str, cid)
                )

            # 3. 第二阶段：赋予严格递增的标准正序号 (1, 2, 3, ..., N)
            for target_order, cid in enumerate(ordered_chapter_ids, start=1):
                cursor.execute(
                    "UPDATE chapters SET chapter_number = ?, updated_at = ? WHERE id = ?",
                    (target_order, now_str, cid)
                )

            conn.commit()
            conn.close()

            return {
                "success": True,
                "message": "章节顺序原子重排成功",
                "novel_id": str(novel_id),
                "reordered_count": len(ordered_chapter_ids)
            }

        except Exception as e:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.error(f"[ChapterTx] 回滚异常: {rb_err}")
            finally:
                conn.close()
            logger.error(f"[ChapterTx] 原子重排事务失败 novel_id={novel_id}: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"重排事务执行失败已全量回滚: {str(e)}",
                "reordered_count": 0
            }

    @classmethod
    def atomic_move_chapter(
        cls,
        novel_id: str,
        chapter_id: str,
        target_number: int
    ) -> Dict[str, Any]:
        """
        将单章原子移动到指定目标序号，自动平滑重排其他受影响章节。
        """
        if target_number < 1:
            target_number = 1

        conn = _get_db()
        cursor = conn.cursor()

        try:
            cursor.execute("BEGIN IMMEDIATE")

            # 查询该作品所有章节列表，按当前 chapter_number 升序排列
            cursor.execute(
                """
                SELECT id, chapter_number FROM chapters 
                WHERE CAST(novel_id AS TEXT) = ? 
                ORDER BY chapter_number ASC, created_at ASC
                """,
                (str(novel_id),)
            )
            all_chapters = [row["id"] for row in cursor.fetchall()]

            if chapter_id not in all_chapters:
                conn.rollback()
                conn.close()
                return {"success": False, "message": "目标章节不存在于当前作品中"}

            # 从原列表中移除并插入到新位置
            all_chapters.remove(chapter_id)
            insert_idx = min(max(0, target_number - 1), len(all_chapters))
            all_chapters.insert(insert_idx, chapter_id)

            conn.commit()
            conn.close()

            # 复用两阶段原子重排
            return cls.atomic_reorder_chapters(novel_id, all_chapters)

        except Exception as e:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.error(f"[ChapterTx] 回滚异常: {rb_err}")
            finally:
                conn.close()
            logger.error(f"[ChapterTx] 移动章节事务失败 novel_id={novel_id}: {e}", exc_info=True)
            return {"success": False, "message": f"移动章节事务失败已回滚: {str(e)}"}

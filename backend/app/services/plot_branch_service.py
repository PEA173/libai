"""
plot_branch_service.py
平行剧情分支推演与选择支沙盒服务（阶段 M.2）

支持作者为指定章节开辟平行分支（A/B走向）：
1. 创建平行推演分支（不污染主干正文）
2. 章节分支列表检索与内容差分预览
3. 一键合流分支到主干正文（主干自动产生回退快照）
4. 分支安全废弃与清理
"""

from datetime import datetime
import json
import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class PlotBranchService:
    """章节平行分支推演服务"""

    @classmethod
    async def _ensure_table(cls, db) -> None:
        """确保分支存储表存在"""
        await db.execute(
            """CREATE TABLE IF NOT EXISTS chapter_plot_branches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id INTEGER NOT NULL,
                novel_id TEXT NOT NULL,
                branch_name TEXT NOT NULL,
                description TEXT DEFAULT '',
                content TEXT NOT NULL,
                base_word_count INTEGER DEFAULT 0,
                branch_word_count INTEGER DEFAULT 0,
                is_merged INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        await db.commit()

    @classmethod
    async def create_branch(
        cls,
        chapter_id: int,
        novel_id: str,
        branch_name: str,
        content: str,
        description: str = "",
    ) -> Dict[str, Any]:
        """为章节创建新的平行剧情分支。"""
        db = await get_standalone_db()
        try:
            await cls._ensure_table(db)

            # 查询原章节字数
            cur = await db.execute(
                "SELECT word_count FROM chapters WHERE id = ?",
                (chapter_id,),
            )
            c_row = await cur.fetchone()
            base_wc = c_row[0] if c_row else 0
            branch_wc = len(content.strip())
            now_iso = datetime.now().isoformat()

            cur = await db.execute(
                """INSERT INTO chapter_plot_branches
                   (chapter_id, novel_id, branch_name, description, content, base_word_count, branch_word_count, is_merged, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (chapter_id, str(novel_id), branch_name, description, content, base_wc, branch_wc, now_iso, now_iso),
            )
            branch_id = cur.lastrowid
            await db.commit()

            return {
                "id": branch_id,
                "chapter_id": chapter_id,
                "novel_id": str(novel_id),
                "branch_name": branch_name,
                "description": description,
                "base_word_count": base_wc,
                "branch_word_count": branch_wc,
                "is_merged": False,
                "created_at": now_iso,
            }
        finally:
            await db.close()

    @classmethod
    async def list_branches(cls, chapter_id: int) -> List[Dict[str, Any]]:
        """获取指定章节的所有平行分支。"""
        db = await get_standalone_db()
        try:
            await cls._ensure_table(db)
            cur = await db.execute(
                """SELECT id, chapter_id, novel_id, branch_name, description, content,
                          base_word_count, branch_word_count, is_merged, created_at, updated_at
                   FROM chapter_plot_branches
                   WHERE chapter_id = ?
                   ORDER BY id DESC""",
                (chapter_id,),
            )
            rows = await cur.fetchall()
            results = []
            for r in rows:
                results.append({
                    "id": r[0],
                    "chapter_id": r[1],
                    "novel_id": r[2],
                    "branch_name": r[3],
                    "description": r[4],
                    "content": r[5],
                    "base_word_count": r[6],
                    "branch_word_count": r[7],
                    "is_merged": bool(r[8]),
                    "created_at": r[9],
                    "updated_at": r[10],
                })
            return results
        finally:
            await db.close()

    @classmethod
    async def merge_branch(cls, chapter_id: int, branch_id: int) -> Dict[str, Any]:
        """将指定平行分支内容合流合并至主干章节正文。"""
        db = await get_standalone_db()
        try:
            await cls._ensure_table(db)

            # 1. 查询分支内容
            cur = await db.execute(
                "SELECT content, branch_word_count, branch_name FROM chapter_plot_branches WHERE id = ? AND chapter_id = ?",
                (branch_id, chapter_id),
            )
            b_row = await cur.fetchone()
            if not b_row:
                raise ValueError(f"指定分支不存在 (ID: {branch_id})")

            branch_content = b_row[0]
            new_word_count = b_row[1] or len(branch_content.strip())
            branch_name = b_row[2]

            # 2. 查询章节旧内容，创建回退快照记录
            cur = await db.execute(
                "SELECT novel_id, title, content FROM chapters WHERE id = ?",
                (chapter_id,),
            )
            c_row = await cur.fetchone()
            if not c_row:
                raise ValueError(f"章节不存在 (ID: {chapter_id})")

            novel_id = c_row[0]
            now_iso = datetime.now().isoformat()

            # 将原正文另存为一个备份分支（标签：合并前快照）
            await db.execute(
                """INSERT INTO chapter_plot_branches
                   (chapter_id, novel_id, branch_name, description, content, base_word_count, branch_word_count, is_merged, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (chapter_id, str(novel_id), f"主干备份 (合流前)", f"合流分支「{branch_name}」前的正文备份", c_row[2] or "", len((c_row[2] or "").strip()), len((c_row[2] or "").strip()), now_iso, now_iso),
            )

            # 3. 更新章节正文
            await db.execute(
                """UPDATE chapters
                   SET content = ?, word_count = ?, updated_at = ?
                   WHERE id = ?""",
                (branch_content, new_word_count, now_iso, chapter_id),
            )

            # 4. 标记当前分支为已合并
            await db.execute(
                "UPDATE chapter_plot_branches SET is_merged = 1, updated_at = ? WHERE id = ?",
                (now_iso, branch_id),
            )

            await db.commit()

            return {
                "chapter_id": chapter_id,
                "merged_branch_id": branch_id,
                "branch_name": branch_name,
                "new_word_count": new_word_count,
                "merged_at": now_iso,
            }
        finally:
            await db.close()

    @classmethod
    async def delete_branch(cls, chapter_id: int, branch_id: int) -> bool:
        """删除指定的平行分支。"""
        db = await get_standalone_db()
        try:
            await cls._ensure_table(db)
            cur = await db.execute(
                "DELETE FROM chapter_plot_branches WHERE id = ? AND chapter_id = ?",
                (branch_id, chapter_id),
            )
            await db.commit()
            return cur.rowcount > 0
        finally:
            await db.close()

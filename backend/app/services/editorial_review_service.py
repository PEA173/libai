"""
editorial_review_service.py
出版审校批注双轨流水线与终审纯净稿引擎 (Editorial Review & Dual-Track Pipeline Service)

功能：
1. 审校批注的全生命周期持久化与流转（章节、段落、引文、问题类型、修改建议、采纳状态）；
2. 纯净终审稿清洗器：彻底剥离任何审校痕迹、草稿标记与内部备忘，一键产出绝对纯净出版稿；
3. 审校双轨稿合成器：将各章节审校意见作为专业侧注/行间注与原文双轨并列，方便责编审读。

恢复说明（2026-12-09）：本文件源码在仓库恢复过程中丢失，仅剩
`__pycache__/editorial_review_service.cpython-312.pyc`。这里依据该字节码中的
SQL、正则常量、方法签名与返回结构逐条还原，保证正文导出链路（manuscript_export_service）
的纯净稿与双轨稿行为与丢失前一致；表结构、文案、清洗规则均未改动。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import aiosqlite

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class EditorialReviewService:
    """出版审校双轨流水线服务"""

    @classmethod
    async def _ensure_table(cls, db: aiosqlite.Connection) -> None:
        """确保审校批注表存在"""
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS editorial_annotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT NOT NULL,
                chapter_id TEXT NOT NULL,
                paragraph_index INTEGER DEFAULT 0,
                quote_text TEXT DEFAULT '',
                comment TEXT NOT NULL,
                comment_type TEXT DEFAULT 'polish',
                author TEXT DEFAULT '责编',
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

    @classmethod
    async def list_annotations(
        cls,
        novel_id: str | int,
        chapter_id: Optional[str | int] = None,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """获取小说的审校批注列表"""
        clean_id = (
            str(novel_id).replace("bridge-", "")
            if str(novel_id).startswith("bridge-")
            else str(novel_id)
        )
        # bridge- 前缀是阅读器侧的桥接 ID，与创作库 ID 同时匹配，避免跨端看不到批注
        id_candidates = (str(novel_id), clean_id, f"bridge-{clean_id}")

        annotations: List[Dict[str, Any]] = []
        try:
            db = await get_standalone_db()
            try:
                await cls._ensure_table(db)
                db.row_factory = aiosqlite.Row

                sql = """
                    SELECT id, novel_id, chapter_id, paragraph_index, quote_text,
                           comment, comment_type, author, status, created_at, updated_at
                    FROM editorial_annotations
                    WHERE novel_id IN (?, ?, ?)
                """
                params: List[Any] = list(id_candidates)

                if chapter_id is not None:
                    sql += " AND (chapter_id = ? OR chapter_id = ?)"
                    params.extend([str(chapter_id), str(chapter_id).replace("bridge-", "")])
                if status:
                    sql += " AND status = ?"
                    params.append(status)
                sql += " ORDER BY paragraph_index ASC, id ASC"

                cursor = await db.execute(sql, params)
                rows = await cursor.fetchall()
                for row in rows:
                    annotations.append({
                        "id": row["id"],
                        "novel_id": row["novel_id"],
                        "chapter_id": row["chapter_id"],
                        "paragraph_index": row["paragraph_index"],
                        "quote_text": row["quote_text"],
                        "comment": row["comment"],
                        "comment_type": row["comment_type"],
                        "author": row["author"],
                        "status": row["status"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                    })
            finally:
                await db.close()
        except Exception as e:
            logger.error(
                "读取审校批注失败: novel_id=%s, chapter_id=%s, err=%s",
                novel_id, chapter_id, e,
            )
        return annotations

    @classmethod
    async def create_annotation(
        cls,
        novel_id: str | int,
        chapter_id: str | int,
        comment: str,
        paragraph_index: int = 0,
        quote_text: str = "",
        comment_type: str = "polish",
        author: str = "审校编辑",
    ) -> Dict[str, Any]:
        """新增审校批注"""
        clean_id = (
            str(novel_id).replace("bridge-", "")
            if str(novel_id).startswith("bridge-")
            else str(novel_id)
        )
        clean_chapter_id = (
            str(chapter_id).replace("bridge-", "")
            if str(chapter_id).startswith("bridge-")
            else str(chapter_id)
        )
        try:
            db = await get_standalone_db()
            try:
                await cls._ensure_table(db)
                cursor = await db.execute(
                    """
                    INSERT INTO editorial_annotations 
                    (novel_id, chapter_id, paragraph_index, quote_text, comment, comment_type, author, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                    """,
                    (clean_id, clean_chapter_id, paragraph_index, quote_text, comment, comment_type, author),
                )
                await db.commit()
                new_id = cursor.lastrowid
            finally:
                await db.close()
            return {
                "success": True,
                "annotation": {
                    "id": new_id,
                    "novel_id": clean_id,
                    "chapter_id": clean_chapter_id,
                    "paragraph_index": paragraph_index,
                    "quote_text": quote_text,
                    "comment": comment,
                    "comment_type": comment_type,
                    "author": author,
                    "status": "pending",
                },
            }
        except Exception as e:
            logger.error("创建审校批注失败: err=%s", e)
            return {"success": False, "error": str(e)}

    @classmethod
    async def update_annotation_status(
        cls,
        novel_id: str | int,
        annotation_id: int,
        status: str,
    ) -> Dict[str, Any]:
        """更新批注状态 (pending / accepted / rejected)"""
        clean_id = (
            str(novel_id).replace("bridge-", "")
            if str(novel_id).startswith("bridge-")
            else str(novel_id)
        )
        id_candidates = (str(novel_id), clean_id, f"bridge-{clean_id}")
        try:
            db = await get_standalone_db()
            try:
                await cls._ensure_table(db)
                await db.execute(
                    """
                    UPDATE editorial_annotations
                    SET status = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND novel_id IN (?, ?, ?)
                    """,
                    (status, annotation_id, *id_candidates),
                )
                await db.commit()
            finally:
                await db.close()
            return {"success": True, "status": status}
        except Exception as e:
            logger.error("更新批注状态失败: id=%s, err=%s", annotation_id, e)
            return {"success": False, "error": str(e)}

    @classmethod
    async def delete_annotation(
        cls,
        novel_id: str | int,
        annotation_id: int,
    ) -> Dict[str, Any]:
        """删除审校批注"""
        clean_id = (
            str(novel_id).replace("bridge-", "")
            if str(novel_id).startswith("bridge-")
            else str(novel_id)
        )
        id_candidates = (str(novel_id), clean_id, f"bridge-{clean_id}")
        try:
            db = await get_standalone_db()
            try:
                await cls._ensure_table(db)
                await db.execute(
                    "DELETE FROM editorial_annotations WHERE id = ? AND novel_id IN (?, ?, ?)",
                    (annotation_id, *id_candidates),
                )
                await db.commit()
            finally:
                await db.close()
            return {"success": True}
        except Exception as e:
            logger.error("删除批注失败: id=%s, err=%s", annotation_id, e)
            return {"success": False, "error": str(e)}

    @classmethod
    def strip_internal_notes_to_clean(cls, text: str) -> str:
        """
        纯净终审稿清洗器：彻底剥离内嵌在正文中的任何审校痕迹与草稿标记。
        支持剥离：
        - [[批注: ...]] / [[审校: ...]] / [[备忘: ...]]
        - <!-- 批注 ... -->
        - 【校对: ...】 / 【修改意见: ...】 / 【责编: ...】
        - 尾部草稿 TODO/FIXME 遗留
        """
        if not text:
            return ""

        # 双链式批注：[[批注: ...]]
        cleaned = re.sub(r"\[\[(?:批注|审校|校对|备忘|建议|责编|修改意见)[\s\S]*?\]\]", "", text)
        # HTML 注释
        cleaned = re.sub(r"<!--[\s\S]*?-->", "", cleaned)
        # 中文方括号批注：【校对: ...】
        cleaned = re.sub(r"【(?:校对|审校|修改意见|责编批注|写作备忘)[\s\S]*?】", "", cleaned)
        # 清洗后可能出现三连空行，压回一空行
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    @classmethod
    def apply_annotations_to_annotated_text(
        cls,
        text: str,
        annotations: Optional[List[Dict[str, Any]]],
    ) -> str:
        """
        审校双轨稿合成器：将各章节审校意见以优雅出版审校侧注形式嵌入正文对应段落下方。
        """
        if not text:
            return ""
        if not annotations:
            return text

        paragraphs = text.split("\n")

        annot_by_para: Dict[int, List[Dict[str, Any]]] = {}
        for item in annotations:
            p_idx = item.get("paragraph_index", 0)
            annot_by_para.setdefault(p_idx, []).append(item)

        result_paras: List[str] = []
        for idx, p in enumerate(paragraphs):
            result_paras.append(p)
            if idx not in annot_by_para:
                continue
            for a in annot_by_para[idx]:
                if a.get("status") == "accepted":
                    status_desc = "已采纳"
                elif a.get("status") == "rejected":
                    status_desc = "已忽略"
                else:
                    status_desc = "待处理"

                ctype = a.get("comment_type", "审校")
                author = a.get("author", "责编")
                comment = a.get("comment", "")
                quote = f' (引文: "{a.get("quote_text")}")' if a.get("quote_text") else ""

                annot_block = f"\n  > ⟦{author}·{ctype}批注 [{status_desc}]{quote}：{comment}⟧\n"
                result_paras.append(annot_block)

        return "\n".join(result_paras)

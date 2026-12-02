"""
梨最好食小说创作软件 - FTS5 全文搜索引擎
使用 SQLite FTS5 + trigram tokenizer 实现章节全文搜索
支持重建索引、混合搜索（FTS5 + 语义搜索）
"""

import aiosqlite
import logging
from typing import List, Dict, Any, Optional
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)


class FTS5SearchEngine:
    """
    FTS5 全文搜索引擎

    功能：
    - ensure_index(novel_id): 创建/更新指定小说的 FTS5 索引
    - search(query, novel_id, limit=20): 执行 FTS5 全文搜索
    - rebuild_index(novel_id): 重建指定小说的 FTS5 索引
    - rebuild_all(): 重建所有章节的 FTS5 索引
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or settings.data_path / "app.db"

    async def _get_db(self) -> aiosqlite.Connection:
        """获取独立的数据库连接"""
        db = await aiosqlite.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
        )
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("PRAGMA busy_timeout=30000;")
        return db

    async def ensure_index(self, novel_id: str) -> bool:
        """
        确保指定小说的章节已被索引到 FTS5 虚拟表中。

        逻辑：
        1. 检查该小说是否有章节尚未被索引（通过 rowid 对比）
        2. 如果有缺失，执行增量插入

        参数:
            novel_id: 小说ID

        返回:
            bool: 是否成功
        """
        db = await self._get_db()
        try:
            # 检查该小说在 chapters_fts 中已有的记录数
            async with db.execute(
                """
                SELECT COUNT(*) FROM chapters_fts fts
                JOIN chapters c ON c.rowid = fts.rowid
                WHERE c.novel_id = ?
                """,
                (novel_id,),
            ) as cursor:
                row = await cursor.fetchone()
                fts_count = row[0] if row else 0

            # 检查 chapters 表中该小说的总记录数
            async with db.execute(
                "SELECT COUNT(*) FROM chapters WHERE novel_id = ?",
                (novel_id,),
            ) as cursor:
                row = await cursor.fetchone()
                total_count = row[0] if row else 0

            if fts_count >= total_count:
                logger.debug(f"[FTS5] 小说 {novel_id} 索引已是最新 ({fts_count}/{total_count})")
                return True

            # 增量插入：只插入尚未在 FTS 中的章节
            await db.execute("BEGIN")
            await db.execute(
                """
                INSERT INTO chapters_fts(rowid, title, content)
                SELECT c.rowid, c.title, c.content
                FROM chapters c
                LEFT JOIN chapters_fts fts ON fts.rowid = c.rowid
                WHERE c.novel_id = ? AND fts.rowid IS NULL
                """,
                (novel_id,),
            )
            await db.execute("COMMIT")
            logger.info(f"[FTS5] 小说 {novel_id} 索引增量更新完成 (+{total_count - fts_count})")
            return True
        except Exception as e:
            try:
                await db.execute("ROLLBACK")
            except Exception as exc:
                logger.debug("[fts5_search] Suppressed: %s", exc)
            logger.warning(f"[FTS5] ensure_index 失败: {e}")
            return False
        finally:
            await db.close()

    async def search(
        self,
        query: str,
        novel_id: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
        db: Optional[aiosqlite.Connection] = None,
    ) -> Dict[str, Any]:
        """
        执行 FTS5 全文搜索。

        参数:
            query: 搜索关键词（支持 FTS5 查询语法）
            novel_id: 可选，限制搜索范围到指定小说
            limit: 最大返回结果数（默认20）
            offset: 分页偏移（默认0）
            db: 可选，复用外部数据库连接（批量搜索时减少建连开销；
                传入时由调用方负责关闭）

        返回:
            {
                "query": 原始查询,
                "total": 结果总数,
                "results": [
                    {
                        "id": 章节ID,
                        "novel_id": 小说ID,
                        "title": 章节标题,
                        "chapter_number": 章节号,
                        "word_count": 字数,
                        "status": 状态,
                        "created_at": 创建时间,
                        "updated_at": 更新时间,
                        "snippet": 匹配片段（带高亮标记）,
                        "score": 匹配分数,
                    }
                ]
            }
        """
        if not query or not query.strip():
            return {"query": "", "total": 0, "results": []}

        own_db = db is None
        if own_db:
            db = await self._get_db()
        try:
            # 转义 FTS5 特殊字符，防止查询语法错误
            safe_query = self._escape_fts5_query(query.strip())

            if novel_id:
                # 搜索指定小说
                sql = """
                    SELECT
                        c.id, c.novel_id, c.title, c.chapter_number,
                        c.word_count, c.status, c.created_at, c.updated_at,
                        snippet(chapters_fts, 1, '<mark>', '</mark>', '...', 64) as snippet,
                        rank
                    FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ? AND c.novel_id = ?
                    ORDER BY rank
                    LIMIT ? OFFSET ?
                """
                params = (safe_query, novel_id, limit, offset)

                # 统计总数
                count_sql = """
                    SELECT COUNT(*) FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ? AND c.novel_id = ?
                """
                count_params = (safe_query, novel_id)
            else:
                # 全局搜索
                sql = """
                    SELECT
                        c.id, c.novel_id, c.title, c.chapter_number,
                        c.word_count, c.status, c.created_at, c.updated_at,
                        snippet(chapters_fts, 1, '<mark>', '</mark>', '...', 64) as snippet,
                        rank
                    FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ?
                    ORDER BY rank
                    LIMIT ? OFFSET ?
                """
                params = (safe_query, limit, offset)

                count_sql = """
                    SELECT COUNT(*) FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ?
                """
                count_params = (safe_query,)

            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()

            async with db.execute(count_sql, count_params) as cursor:
                count_row = await cursor.fetchone()
                total = count_row[0] if count_row else 0

            results = []
            for row in rows:
                results.append({
                    "id": row[0],
                    "novel_id": row[1],
                    "title": row[2],
                    "chapter_number": row[3],
                    "word_count": row[4],
                    "status": row[5],
                    "created_at": row[6],
                    "updated_at": row[7],
                    "snippet": row[8] or "",
                    "score": abs(row[9]) if row[9] is not None else 0,
                })

            # FTS 无命中时走 LIKE 兜底：trigram 对 <3 字符短词（如人名）
            # 及含空格多词查询是盲区，直接返回空会导致"搜不到"（见 inspiration_box 同款逻辑）
            if not results:
                logger.debug("[FTS5] 无命中，走 LIKE 兜底: query=%s novel_id=%s", query, novel_id)
                return await self._fallback_like_search(db, query, novel_id, limit, offset)

            return {
                "query": query,
                "total": total,
                "results": results,
            }
        except Exception as e:
            logger.warning(f"[FTS5] 搜索失败: {e}")
            # 降级为 LIKE 搜索
            return await self._fallback_like_search(db, query, novel_id, limit, offset,
                                                   _own_db=own_db)
        finally:
            if own_db:
                await db.close()

    async def _fallback_like_search(
        self,
        db: aiosqlite.Connection,
        query: str,
        novel_id: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
        _own_db: bool = False,
    ) -> Dict[str, Any]:
        """
        FTS5 不可用或无命中时的降级搜索：使用 LIKE 模糊匹配。

        多词查询（含空格/标点）按切分后的词条 OR 匹配，任一词条命中即返回，
        避免整句含空格导致零匹配。
        """
        import re
        try:
            tokens = [t for t in re.split(r"[\s\n\r\t，。！？、；：\"'（）《》·—…]+", query.strip()) if t]
            if not tokens:
                return {"query": query, "total": 0, "results": [], "fallback": True}
            like_conds = []
            params_tail: list = []
            for tok in tokens:
                like_conds.append("(title LIKE ? OR content LIKE ?)")
                params_tail.append(f"%{tok}%")
                params_tail.append(f"%{tok}%")
            where_body = " OR ".join(like_conds)
            first_tok = tokens[0]
            if novel_id:
                sql = f"""
                    SELECT id, novel_id, title, chapter_number, word_count, status,
                           created_at, updated_at, content
                    FROM chapters
                    WHERE novel_id = ? AND ({where_body})
                    ORDER BY chapter_number ASC
                    LIMIT ? OFFSET ?
                """
                params = [novel_id, *params_tail, limit, offset]
                count_sql = f"""
                    SELECT COUNT(*) FROM chapters
                    WHERE novel_id = ? AND ({where_body})
                """
                count_params = [novel_id, *params_tail]
            else:
                sql = f"""
                    SELECT id, novel_id, title, chapter_number, word_count, status,
                           created_at, updated_at, content
                    FROM chapters
                    WHERE {where_body}
                    ORDER BY chapter_number ASC
                    LIMIT ? OFFSET ?
                """
                params = [*params_tail, limit, offset]
                count_sql = f"""
                    SELECT COUNT(*) FROM chapters
                    WHERE {where_body}
                """
                count_params = list(params_tail)

            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()

            async with db.execute(count_sql, count_params) as cursor:
                count_row = await cursor.fetchone()
                total = count_row[0] if count_row else 0

            results = []
            for row in rows:
                content = row[8] or ""
                title = row[2] or ""
                # 用首个命中的词条提取片段
                hit = next((t for t in tokens if t.lower() in content.lower() or t.lower() in title.lower()), first_tok)
                idx = content.lower().find(hit.lower())
                if idx >= 0:
                    start = max(0, idx - 30)
                    end = min(len(content), idx + len(hit) + 30)
                    snippet = content[start:end]
                    if start > 0:
                        snippet = "..." + snippet
                    if end < len(content):
                        snippet = snippet + "..."
                else:
                    # 标题匹配
                    snippet = content[:60] + "..." if len(content) > 60 else content

                results.append({
                    "id": row[0],
                    "novel_id": row[1],
                    "title": row[2],
                    "chapter_number": row[3],
                    "word_count": row[4],
                    "status": row[5],
                    "created_at": row[6],
                    "updated_at": row[7],
                    "snippet": snippet,
                    "score": 0,
                })

            return {
                "query": query,
                "total": total,
                "results": results,
                "fallback": True,
            }
        except Exception as e:
            logger.error(f"[FTS5] LIKE 降级搜索也失败: {e}")
            return {"query": query, "total": 0, "results": [], "error": str(e)}

    async def rebuild_index(self, novel_id: Optional[str] = None) -> Dict[str, Any]:
        """
        重建 FTS5 索引。

        参数:
            novel_id: 可选，仅重建指定小说的索引；为 None 时重建全部

        返回:
            {"success": bool, "indexed_count": int, "message": str}
        """
        db = await self._get_db()
        try:
            await db.execute("BEGIN")

            if novel_id:
                # 先删除该小说在 FTS 中的记录
                await db.execute(
                    """
                    DELETE FROM chapters_fts
                    WHERE rowid IN (
                        SELECT c.rowid FROM chapters c WHERE c.novel_id = ?
                    )
                    """,
                    (novel_id,),
                )
                # 重新插入
                await db.execute(
                    """
                    INSERT INTO chapters_fts(rowid, title, content)
                    SELECT rowid, title, content FROM chapters WHERE novel_id = ?
                    """,
                    (novel_id,),
                )
                # 统计
                async with db.execute(
                    "SELECT COUNT(*) FROM chapters WHERE novel_id = ?", (novel_id,)
                ) as cursor:
                    row = await cursor.fetchone()
                    indexed_count = row[0] if row else 0
            else:
                # 重建全部索引
                await db.execute("DELETE FROM chapters_fts")
                await db.execute(
                    """
                    INSERT INTO chapters_fts(rowid, title, content)
                    SELECT rowid, title, content FROM chapters
                    """
                )
                async with db.execute("SELECT COUNT(*) FROM chapters") as cursor:
                    row = await cursor.fetchone()
                    indexed_count = row[0] if row else 0

            await db.execute("COMMIT")
            msg = f"FTS5 索引重建完成，共索引 {indexed_count} 条章节记录"
            if novel_id:
                msg = f"小说 {novel_id} 的 FTS5 索引重建完成，共 {indexed_count} 条章节记录"
            logger.info(f"[FTS5] {msg}")
            return {"success": True, "indexed_count": indexed_count, "message": msg}
        except Exception as e:
            try:
                await db.execute("ROLLBACK")
            except Exception as exc:
                logger.debug("[fts5_search] Suppressed: %s", exc)
            logger.error(f"[FTS5] 重建索引失败: {e}")
            return {"success": False, "indexed_count": 0, "message": f"重建索引失败: {e}"}
        finally:
            await db.close()

    async def rebuild_all(self) -> Dict[str, Any]:
        """重建所有章节的 FTS5 索引（rebuild_index 的别名）"""
        return await self.rebuild_index(novel_id=None)

    async def delete_novel_index(self, novel_id: str) -> bool:
        """
        删除指定小说的 FTS5 索引记录（小说删除时调用）

        参数:
            novel_id: 小说ID

        返回:
            bool: 是否成功
        """
        db = await self._get_db()
        try:
            await db.execute(
                """
                DELETE FROM chapters_fts
                WHERE rowid IN (
                    SELECT c.rowid FROM chapters c WHERE c.novel_id = ?
                )
                """,
                (novel_id,),
            )
            await db.commit()
            logger.info(f"[FTS5] 已删除小说 {novel_id} 的索引")
            return True
        except Exception as e:
            logger.warning(f"[FTS5] 删除索引失败: {e}")
            return False
        finally:
            await db.close()

    @staticmethod
    def _escape_fts5_query(query: str) -> str:
        """
        转义 FTS5 查询中的特殊字符，防止查询语法错误。

        FTS5 特殊字符: " * ( ) ^ \
        策略：将查询用双引号包裹，内部的双引号替换为两个双引号
        """
        # 去除首尾空白
        query = query.strip()
        if not query:
            return query
        # 如果查询已经包含双引号，进行转义
        escaped = query.replace('"', '""')
        return f'"{escaped}"'


# ========== 混合搜索（FTS5 + 语义搜索） ==========

async def hybrid_search(
    query: str,
    novel_id: Optional[str] = None,
    limit: int = 20,
    semantic_weight: float = 0.3,
    fts_weight: float = 0.7,
) -> Dict[str, Any]:
    """
    混合搜索：先查 FTS5，再补充语义搜索结果。

    参数:
        query: 搜索关键词
        novel_id: 可选，限制搜索范围
        limit: 最大返回结果数
        semantic_weight: 语义搜索结果的权重（0~1）
        fts_weight: FTS5 搜索结果的权重（0~1）

    返回:
        {
            "query": 原始查询,
            "total": 结果总数,
            "results": [...],
            "fts_count": FTS5结果数,
            "semantic_count": 语义结果数,
        }
    """
    engine = FTS5SearchEngine()

    # 1. FTS5 搜索
    fts_results = await engine.search(query, novel_id=novel_id, limit=limit)
    fts_items = fts_results.get("results", [])

    # 2. 语义搜索（如果 FTS5 结果不足，用语义搜索补充）
    semantic_items = []
    semantic_count = 0

    if len(fts_items) < limit:
        semantic_limit = limit - len(fts_items)
        try:
            semantic_items = await _semantic_search(query, novel_id, limit=semantic_limit)
            semantic_count = len(semantic_items)
        except Exception as e:
            logger.warning(f"[混合搜索] 语义搜索失败: {e}")

    # 3. 合并结果（去重：以章节ID为键）
    seen_ids = set()
    merged = []

    # 先放 FTS5 结果
    for item in fts_items:
        ch_id = item["id"]
        if ch_id not in seen_ids:
            seen_ids.add(ch_id)
            item["source"] = "fts5"
            item["hybrid_score"] = fts_weight * (1.0 / (1.0 + item.get("score", 0)))
            merged.append(item)

    # 补充语义搜索结果
    for item in semantic_items:
        ch_id = item["id"]
        if ch_id not in seen_ids:
            seen_ids.add(ch_id)
            item["source"] = "semantic"
            item["hybrid_score"] = semantic_weight * item.get("similarity", 0.5)
            merged.append(item)

    # 按 hybrid_score 降序排序
    merged.sort(key=lambda x: x.get("hybrid_score", 0), reverse=True)

    return {
        "query": query,
        "total": len(merged),
        "results": merged[:limit],
        "fts_count": len(fts_items),
        "semantic_count": semantic_count,
    }


async def _semantic_search(
    query: str,
    novel_id: Optional[str] = None,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    """
    语义搜索占位实现。

    实际项目中可接入：
    - OpenAI Embedding API
    - 本地 sentence-transformers
    - ChromaDB / Milvus 等向量数据库

    当前实现：基于关键词的扩展 LIKE 搜索作为语义补充。
    """
    db_path = settings.data_path / "app.db"
    db = await aiosqlite.connect(str(db_path), timeout=30.0, isolation_level=None)
    db.row_factory = aiosqlite.Row
    try:
        # 提取查询中的关键词（简单分词：按空格/标点分割）
        import re
        keywords = [k for k in re.split(r"[\s\n\r\t，。！？、；：\"'（）《》]+", query) if len(k) >= 2]

        if not keywords:
            return []

        # 构建 OR 条件的 LIKE 查询
        conditions = []
        params = []
        for kw in keywords:
            conditions.append("(title LIKE ? OR content LIKE ?)")
            params.append(f"%{kw}%")
            params.append(f"%{kw}%")

        where_clause = " OR ".join(conditions)

        if novel_id:
            sql = f"""
                SELECT id, novel_id, title, chapter_number, word_count, status,
                       created_at, updated_at, content
                FROM chapters
                WHERE novel_id = ? AND ({where_clause})
                ORDER BY chapter_number ASC
                LIMIT ?
            """
            params = [novel_id] + params + [limit]
        else:
            sql = f"""
                SELECT id, novel_id, title, chapter_number, word_count, status,
                       created_at, updated_at, content
                FROM chapters
                WHERE {where_clause}
                ORDER BY chapter_number ASC
                LIMIT ?
            """
            params = params + [limit]

        async with db.execute(sql, params) as cursor:
            rows = await cursor.fetchall()

        results = []
        for row in rows:
            content = row[8] or ""
            # 计算简单相似度：匹配关键词数量 / 总关键词数
            match_count = sum(1 for kw in keywords if kw in content or kw in row[2])
            similarity = match_count / len(keywords) if keywords else 0

            results.append({
                "id": row[0],
                "novel_id": row[1],
                "title": row[2],
                "chapter_number": row[3],
                "word_count": row[4],
                "status": row[5],
                "created_at": row[6],
                "updated_at": row[7],
                "snippet": content[:120] + "..." if len(content) > 120 else content,
                "similarity": similarity,
            })

        # 按相似度降序
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results
    except Exception as e:
        logger.warning(f"[语义搜索] 失败: {e}")
        return []
    finally:
        await db.close()


# ========== 单例 ==========

fts_engine = FTS5SearchEngine()

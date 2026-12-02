"""
混合搜索引擎 (HybridSearchEngine)
FTS5 全文检索 + ChromaDB 向量语义检索 + RRF 融合排序
"""

import re
import logging
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)


class HybridSearchEngine:
    """
    混合搜索引擎：FTS5 精确匹配 + ChromaDB 语义匹配 + RRF 倒排 Rank 融合。

    Args:
        db_session: aiosqlite 异步数据库连接
        chroma_collection: ChromaDB Collection 实例
    """

    def __init__(self, db_session: aiosqlite.Connection, chroma_collection: Any):
        self.db = db_session
        self.chroma = chroma_collection

    async def fts5_trigram_search(
        self, novel_id: str, query: str, limit: int = 10
    ) -> list[dict]:
        """
        使用 FTS5 trigram 虚表 chapters_fts 执行全文搜索。

        Args:
            novel_id: 小说 ID
            query: 搜索关键词
            limit: 最大返回数

        Returns:
            [{"id": chapter_id, "score": float, "text": str}, ...]
        """
        if not query or not query.strip():
            return []

        safe_query = self._escape_fts5_query(query.strip())

        sql = """
            SELECT c.id, rank, c.content
            FROM chapters_fts fts
            JOIN chapters c ON c.rowid = fts.rowid
            WHERE chapters_fts MATCH ? AND c.novel_id = ?
            ORDER BY rank
            LIMIT ?
        """
        cursor = await self.db.execute(sql, (safe_query, novel_id, limit))
        rows = await cursor.fetchall()

        results = []
        for row in rows:
            results.append({
                "id": row[0],
                "score": abs(row[1]) if row[1] is not None else 0.0,
                "text": row[2] or "",
            })
        return results

    async def vector_search(
        self, novel_id: str, query_text: str, limit: int = 10
    ) -> list[dict]:
        """
        使用 ChromaDB 语义向量检索。

        Args:
            novel_id: 小说 ID (过滤条件)
            query_text: 查询文本
            limit: 最大返回数

        Returns:
            [{"id": doc_id, "score": float, "text": str}, ...]
            score = 1 / (1 + distance)，距离越小分越高
        """
        if not query_text or not query_text.strip():
            return []

        try:
            results = self.chroma.query(
                query_texts=[query_text],
                n_results=limit,
                where={"novel_id": novel_id},
                include=["documents", "metadatas", "distances"],
            )
        except Exception as e:
            logger.warning(f"[HybridSearch] vector_search 失败: {e}")
            return []

        items: list[dict] = []
        if results and results.get("ids") and results["ids"][0]:
            ids = results["ids"][0]
            docs = results["documents"][0] if results.get("documents") else [""] * len(ids)
            dists = results["distances"][0] if results.get("distances") else [0.0] * len(ids)
            for doc_id, doc, dist in zip(ids, docs, dists):
                score = 1.0 / (1.0 + dist) if dist is not None else 0.0
                items.append({
                    "id": doc_id,
                    "score": score,
                    "text": doc or "",
                })
        return items

    @staticmethod
    def rrf_fusion(
        fts_results: list[dict], vec_results: list[dict], k: int = 60
    ) -> list[dict]:
        """
        Reciprocal Rank Fusion (RRF) 融合两个排序列表。

        RRF 公式: score(d) = Σ 1/(k + rank_i(d))
        k=60 是标准参数，用于抑制高 rank 文档的分数膨胀。

        Args:
            fts_results: FTS5 搜索结果 (已按 rank 排序)
            vec_results: 向量搜索结果 (已按 score 降序)
            k: RRF 常数参数 (默认 60)

        Returns:
            融合后的结果列表，按 rrf_score 降序排列
        """
        doc_scores: dict[str, dict] = {}

        for rank, item in enumerate(fts_results, start=1):
            doc_id = str(item["id"])
            if doc_id not in doc_scores:
                doc_scores[doc_id] = {"id": item["id"], "text": item.get("text", ""), "rrf_score": 0.0}
            doc_scores[doc_id]["rrf_score"] += 1.0 / (k + rank)

        for rank, item in enumerate(vec_results, start=1):
            doc_id = str(item["id"])
            if doc_id not in doc_scores:
                doc_scores[doc_id] = {"id": item["id"], "text": item.get("text", ""), "rrf_score": 0.0}
            doc_scores[doc_id]["rrf_score"] += 1.0 / (k + rank)

        merged = sorted(doc_scores.values(), key=lambda x: x["rrf_score"], reverse=True)
        return merged

    async def check_and_wakeup_foreshadowing(
        self, novel_id: int | str, active_chunk: str
    ) -> list[dict]:
        """
        检测活跃区文本是否触发了未揭示的伏笔，返回唤醒提示列表。

        对每个 is_revealed=0 的伏笔，若其标题字面出现在 active_chunk 中，
        即生成一条唤醒建议。

        Args:
            novel_id: 小说 ID
            active_chunk: 当前活跃区文本

        Returns:
            [{"foreshadowing_id": int, "title": str, "category": str,
              "suggestion": str}, ...]
        """
        if not active_chunk or not active_chunk.strip():
            return []

        sql = """
            SELECT id, title, description, category, status
            FROM foreshadowings
            WHERE novel_id = ? AND is_revealed = 0
        """
        cursor = await self.db.execute(sql, (novel_id,))
        rows = await cursor.fetchall()

        suggestions = []
        for row in rows:
            foreshadowing_id, title, description, category, status = row
            if not title:
                continue

            matched = False
            # 1. 标题直接匹配
            if title in active_chunk:
                matched = True
            else:
                # 2. 标点符号与修饰词剔除匹配
                clean_title = re.sub(r"[【】\[\]（）()《》\"'“”‘’：:\s]", "", title)
                if len(clean_title) >= 2 and clean_title in active_chunk:
                    matched = True
                elif len(clean_title) >= 4:
                    # 3. 核心实体词提取匹配
                    parts = re.findall(r"[\u4e00-\u9fa5]{2,}", title)
                    for p in parts:
                        if len(p) >= 2 and p in active_chunk:
                            matched = True
                            break

            if matched:
                suggestions.append({
                    "foreshadowing_id": foreshadowing_id,
                    "title": title,
                    "category": category or "mainline",
                    "suggestion": (
                        f"伏笔「{title}」在当前内容中被提及，"
                        "是否需要唤醒回忆或展开相关情节？"
                    ),
                })

        return suggestions

    @staticmethod
    def _escape_fts5_query(query: str) -> str:
        """将查询用双引号包裹，防止 FTS5 语法错误。"""
        escaped = query.replace('"', '""')
        return f'"{escaped}"'

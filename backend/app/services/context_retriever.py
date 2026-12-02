"""
语义上下文检索器 (Context Retriever)
基于 ChromaDB 的向量语义检索，为 AI 创作提供上下文召回。

核心功能:
1. 索引角色、伏笔、世界观设定到向量库
2. 按语义相似度 + novel_id 过滤检索相关上下文
3. 支持按小说清空索引
"""

import logging
from typing import List, Dict, Any, Optional

# chromadb 惰性导入，加速系统启动

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

CHROMA_PATH = DATA_DIR / "chromadb"
COLLECTION_NAME = "novel_context"


class ContextRetriever:
    """
    基于 ChromaDB 的语义上下文检索器。

    将小说的角色、伏笔、世界观等创作要素编码为向量，
    在 AI 生成时通过语义检索提供最相关的上下文片段。
    """

    def __init__(self):
        import chromadb
        from chromadb.config import Settings as ChromaSettings
        self._client = chromadb.PersistentClient(
            path=str(CHROMA_PATH),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        self._collection = self._client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info(
            f"[ContextRetriever] 初始化完成, collection={COLLECTION_NAME}, "
            f"count={self._collection.count()}"
        )

    # ------------------------------------------------------------------
    # 索引方法
    # ------------------------------------------------------------------

    def index_characters(self, novel_id: int, characters: List[Dict[str, Any]]) -> int:
        """
        索引角色列表到向量库。

        Args:
            novel_id: 小说 ID
            characters: 角色列表, 每项至少包含 name, 可选 description/personality/role

        Returns:
            成功索引的数量
        """
        docs, ids, metas = [], [], []
        for ch in characters:
            name = ch.get("name", "").strip()
            if not name:
                continue
            doc = self._build_character_text(ch)
            doc_id = f"novel{novel_id}_char_{name}"
            meta = {"novel_id": novel_id, "type": "character", "name": name}
            docs.append(doc)
            ids.append(doc_id)
            metas.append(meta)

        if docs:
            self._collection.upsert(documents=docs, ids=ids, metadatas=metas)
            logger.info(f"[ContextRetriever] 索引角色 {len(docs)} 个 (novel_id={novel_id})")
        return len(docs)

    def index_foreshadows(self, novel_id: int, foreshadows: List[Dict[str, Any]]) -> int:
        """
        索引伏笔列表到向量库。

        Args:
            novel_id: 小说 ID
            foreshadows: 伏笔列表, 每项至少包含 name/description

        Returns:
            成功索引的数量
        """
        docs, ids, metas = [], [], []
        for fs in foreshadows:
            name = fs.get("name", "").strip()
            desc = fs.get("description", "").strip()
            if not name and not desc:
                continue
            doc = self._build_foreshadow_text(fs)
            safe_name = name or desc[:20]
            doc_id = f"novel{novel_id}_fs_{safe_name}"
            meta = {
                "novel_id": novel_id,
                "type": "foreshadow",
                "name": safe_name,
                "status": fs.get("status", "open"),
            }
            docs.append(doc)
            ids.append(doc_id)
            metas.append(meta)

        if docs:
            self._collection.upsert(documents=docs, ids=ids, metadatas=metas)
            logger.info(f"[ContextRetriever] 索引伏笔 {len(docs)} 条 (novel_id={novel_id})")
        return len(docs)

    def index_world_settings(self, novel_id: int, settings_list: List[Dict[str, Any]]) -> int:
        """
        索引世界观设定到向量库。

        Args:
            novel_id: 小说 ID
            settings_list: 设定列表, 每项至少包含 name/description

        Returns:
            成功索引的数量
        """
        docs, ids, metas = [], [], []
        for ws in settings_list:
            name = ws.get("name", "").strip()
            desc = ws.get("description", "").strip()
            if not name and not desc:
                continue
            doc = self._build_world_text(ws)
            safe_name = name or desc[:20]
            doc_id = f"novel{novel_id}_ws_{safe_name}"
            meta = {
                "novel_id": novel_id,
                "type": "world_setting",
                "name": safe_name,
                "category": ws.get("category", ""),
            }
            docs.append(doc)
            ids.append(doc_id)
            metas.append(meta)

        if docs:
            self._collection.upsert(documents=docs, ids=ids, metadatas=metas)
            logger.info(f"[ContextRetriever] 索引世界观设定 {len(docs)} 条 (novel_id={novel_id})")
        return len(docs)

    # ------------------------------------------------------------------
    # 检索方法
    # ------------------------------------------------------------------

    def retrieve(
        self,
        query: str,
        novel_id: int,
        n_results: int = 5,
        type_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        语义检索与 novel_id 相关的上下文。

        Args:
            query: 语义查询文本
            novel_id: 小说 ID (必填)
            n_results: 返回结果数上限
            type_filter: 可选类型过滤 ("character" / "foreshadow" / "world_setting")

        Returns:
            匹配结果列表, 每项包含 document, metadata, distance
        """
        if not query.strip():
            return []

        where = {"novel_id": novel_id}
        if type_filter:
            where["type"] = type_filter

        try:
            results = self._collection.query(
                query_texts=[query],
                n_results=n_results,
                where=where,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as e:
            logger.error(f"[ContextRetriever] 检索失败: {e}")
            return []

        items: List[Dict[str, Any]] = []
        if results and results.get("documents"):
            docs = results["documents"][0]
            metas = results["metadatas"][0] if results.get("metadatas") else [{}] * len(docs)
            dists = results["distances"][0] if results.get("distances") else [0.0] * len(docs)
            for doc, meta, dist in zip(docs, metas, dists):
                items.append({
                    "document": doc,
                    "metadata": meta,
                    "distance": dist,
                })

        logger.debug(
            f"[ContextRetriever] 检索 '{query[:30]}' → {len(items)} 条 (novel_id={novel_id})"
        )
        return items

    # ------------------------------------------------------------------
    # 清理方法
    # ------------------------------------------------------------------

    def clear_novel(self, novel_id: int) -> int:
        """
        清空指定小说的全部索引条目。

        Args:
            novel_id: 小说 ID

        Returns:
            被删除的条目数
        """
        try:
            before = self._collection.count()
            self._collection.delete(where={"novel_id": novel_id})
            after = self._collection.count()
            removed = before - after
            logger.info(
                f"[ContextRetriever] 清空小说 {novel_id} 索引, "
                f"删除 {removed} 条 (before={before}, after={after})"
            )
            return removed
        except Exception as e:
            logger.error(f"[ContextRetriever] 清空失败 (novel_id={novel_id}): {e}")
            return 0

    # ------------------------------------------------------------------
    # 文本构建辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _build_character_text(ch: Dict[str, Any]) -> str:
        parts = [f"角色: {ch.get('name', '')}"]
        if ch.get("role"):
            parts.append(f"身份: {ch['role']}")
        if ch.get("personality"):
            parts.append(f"性格: {ch['personality']}")
        if ch.get("description"):
            parts.append(f"描述: {ch['description']}")
        if ch.get("background"):
            parts.append(f"背景: {ch['background']}")
        return "\n".join(parts)

    @staticmethod
    def _build_foreshadow_text(fs: Dict[str, Any]) -> str:
        parts = [f"伏笔: {fs.get('name', '')}"]
        if fs.get("description"):
            parts.append(f"内容: {fs['description']}")
        if fs.get("status"):
            parts.append(f"状态: {fs['status']}")
        if fs.get("hint"):
            parts.append(f"回收提示: {fs['hint']}")
        return "\n".join(parts)

    @staticmethod
    def _build_world_text(ws: Dict[str, Any]) -> str:
        parts = [f"设定: {ws.get('name', '')}"]
        if ws.get("category"):
            parts.append(f"分类: {ws['category']}")
        if ws.get("description"):
            parts.append(f"描述: {ws['description']}")
        if ws.get("rules"):
            parts.append(f"规则: {ws['rules']}")
        return "\n".join(parts)


# ------------------------------------------------------------------
# 单例工厂
# ------------------------------------------------------------------

_retriever_instance: Optional[ContextRetriever] = None


def get_retriever() -> ContextRetriever:
    """获取 ContextRetriever 单例"""
    global _retriever_instance
    if _retriever_instance is None:
        _retriever_instance = ContextRetriever()
    return _retriever_instance

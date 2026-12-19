"""Embedding service: ChromaDB + semantic search.

Uses BGE-base-zh-v1.5 (via sentence_transformers) when available,
falls back to ChromaDB's built-in ONNX model (all-MiniLM-L6-v2) for
desktop/PyInstaller builds where torch is not bundled.
"""

import logging
import os
import sys
from pathlib import Path
from typing import Any

import chromadb

from app.reader_v2.infra import config as _reader_config
from app.reader_v2.infra.config import EMBEDDING_MODEL

logger = logging.getLogger(__name__)

# Module-level singletons
_client: chromadb.ClientAPI | None = None
_embed_fn: Any = None


def _get_client() -> chromadb.ClientAPI:
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(path=str(_reader_config.get_chroma_dir()))
    return _client


def _model_in_hf_cache(model_name: str) -> bool:
    """本地（或 HF hub 缓存）是否已有该模型目录。纯文件系统探测，不 import 任何重依赖。"""
    try:
        local = Path(model_name)
        if local.is_dir():
            return (local / "config.json").exists() or (local / "modules.json").exists()
    except OSError:
        return False

    if "/" not in model_name and "\\" not in model_name:
        return False

    slug = "models--" + model_name.replace("/", "--")
    roots = []
    for env_key in ("HF_HOME", "TRANSFORMERS_CACHE", "HUGGINGFACE_HUB_CACHE"):
        raw = os.environ.get(env_key)
        if raw:
            base = Path(raw)
            roots.extend((base / "hub" / slug, base / slug))
    roots.append(Path.home() / ".cache" / "huggingface" / "hub" / slug)

    for root in roots:
        try:
            if root.is_dir() and any(root.glob("snapshots/*/config.json")):
                return True
        except OSError:
            continue
    return False


def _sentence_transformers_worth_loading() -> bool:
    """是否值得为 sentence_transformers 付出导入代价。

    该导入链（sentence_transformers → transformers/torch/scipy）本机实测 31.8s，
    而旧实现是在 try 里无条件尝试、异常再静默兜底到 ONNX：模型不在本地时
    等于为一个必然失败的分支白付半分钟，还会在启动窗口与主循环抢 GIL。
    现在只有「本地确有模型」或「显式允许联网下载（HF_HUB_OFFLINE=0）」才尝试，
    最终选中的 embedding 函数与旧实现完全一致。
    """
    offline = str(os.environ.get("HF_HUB_OFFLINE", "")).strip().lower()
    if offline in ("0", "false", "no", "off"):
        return True
    return _model_in_hf_cache(str(EMBEDDING_MODEL or ""))


def _get_embed_fn() -> Any:
    global _embed_fn
    if _embed_fn is not None:
        return _embed_fn

    # Force offline mode when available（旧实现也在尝试前设置，保持一致）
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

    # Try sentence_transformers (best quality for Chinese, needs torch)
    if _sentence_transformers_worth_loading():
        try:
            from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

            device = "mps" if sys.platform == "darwin" else "cpu"
            _embed_fn = SentenceTransformerEmbeddingFunction(
                model_name=EMBEDDING_MODEL,
                device=device,
            )
            logger.info("Embedding: sentence_transformers (%s, device=%s)", EMBEDDING_MODEL, device)
            return _embed_fn
        except Exception as exc:
            logger.debug("[embedding_service] Suppressed: %s", exc)
    else:
        logger.info("Embedding: 本地无 %s，跳过 sentence_transformers（省去重依赖导入）", EMBEDDING_MODEL)

    # Fallback: ChromaDB built-in ONNX model (no torch needed)
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

    _embed_fn = ONNXMiniLM_L6_V2()
    logger.info("Embedding: ONNX fallback (all-MiniLM-L6-v2)")
    return _embed_fn


def _chapters_collection(novel_id: str) -> chromadb.Collection:
    """Get or create the chapters collection for a novel."""
    return _get_client().get_or_create_collection(
        name=f"{novel_id}_chapters",
        embedding_function=_get_embed_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def _entities_collection(novel_id: str) -> chromadb.Collection:
    """Get or create the entities collection for a novel."""
    return _get_client().get_or_create_collection(
        name=f"{novel_id}_entities",
        embedding_function=_get_embed_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def index_chapter(
    novel_id: str,
    chapter_num: int,
    chapter_text: str,
    fact_summary: str | None = None,
) -> None:
    """Index a chapter's text and fact summary into ChromaDB.

    Called after ChapterFact extraction completes for a chapter.
    The chapter text is chunked if too long (ChromaDB has limits).
    """
    col = _chapters_collection(novel_id)

    # Build document: combine fact summary + chapter text excerpt
    # Keep under ~2000 chars for embedding quality
    doc_parts = []
    if fact_summary:
        doc_parts.append(fact_summary[:500])
    doc_parts.append(chapter_text[:1500])
    doc = "\n".join(doc_parts)

    doc_id = f"ch_{chapter_num}"

    # Upsert (handles re-analysis)
    col.upsert(
        ids=[doc_id],
        documents=[doc],
        metadatas=[{"chapter_num": chapter_num, "novel_id": novel_id}],
    )


def index_entities_from_fact(novel_id: str, chapter_num: int, fact_data: dict) -> None:
    """Index entity descriptions from a ChapterFact into ChromaDB.

    Only indexes new or updated entity descriptions.
    """
    col = _entities_collection(novel_id)
    ids: list[str] = []
    docs: list[str] = []
    metas: list[dict] = []

    # Characters
    for ch in fact_data.get("characters", []):
        name = ch.get("name", "")
        if not name:
            continue
        parts = [f"人物: {name}"]
        if ch.get("appearance"):
            parts.append(f"外貌: {ch['appearance']}")
        if ch.get("abilities_gained"):
            for ab in ch["abilities_gained"]:
                parts.append(f"能力: {ab.get('name', '')} - {ab.get('description', '')}")
        if ch.get("locations_in_chapter"):
            parts.append(f"出现地点: {', '.join(ch['locations_in_chapter'])}")
        doc = " | ".join(parts)
        ids.append(f"person_{name}")
        docs.append(doc)
        metas.append({"name": name, "type": "person", "first_chapter": chapter_num})

    # Locations
    for loc in fact_data.get("locations", []):
        name = loc.get("name", "")
        if not name:
            continue
        parts = [f"地点: {name}", f"类型: {loc.get('type', '')}"]
        if loc.get("parent"):
            parts.append(f"上级: {loc['parent']}")
        if loc.get("description"):
            parts.append(loc["description"])
        doc = " | ".join(parts)
        ids.append(f"location_{name}")
        docs.append(doc)
        metas.append({"name": name, "type": "location", "first_chapter": chapter_num})

    # Concepts
    for nc in fact_data.get("new_concepts", []):
        name = nc.get("name", "")
        if not name:
            continue
        doc = f"概念: {name} - {nc.get('category', '')} - {nc.get('definition', '')}"
        ids.append(f"concept_{name}")
        docs.append(doc)
        metas.append({"name": name, "type": "concept", "first_chapter": chapter_num})

    # Organizations
    for oe in fact_data.get("org_events", []):
        org_name = oe.get("org_name", "")
        if not org_name:
            continue
        parts = [f"组织: {org_name}", f"类型: {oe.get('org_type', '')}"]
        if oe.get("description"):
            parts.append(oe["description"])
        doc = " | ".join(parts)
        eid = f"org_{org_name}"
        if eid not in ids:
            ids.append(eid)
            docs.append(doc)
            metas.append({"name": org_name, "type": "org", "first_chapter": chapter_num})

    if ids:
        col.upsert(ids=ids, documents=docs, metadatas=metas)


def search_chapters(
    novel_id: str,
    query: str,
    n_results: int = 5,
) -> list[dict]:
    """Semantic search across chapter embeddings.

    Returns list of {chapter_num, distance, document} dicts.
    """
    col = _chapters_collection(novel_id)
    if col.count() == 0:
        return []

    results = col.query(
        query_texts=[query],
        n_results=min(n_results, col.count()),
    )

    matches: list[dict] = []
    if results and results["ids"] and results["ids"][0]:
        for i, doc_id in enumerate(results["ids"][0]):
            meta = results["metadatas"][0][i] if results["metadatas"] else {}
            matches.append({
                "chapter_num": meta.get("chapter_num", 0),
                "distance": results["distances"][0][i] if results["distances"] else 0,
                "document": results["documents"][0][i] if results["documents"] else "",
            })

    return matches


def search_entities(
    novel_id: str,
    query: str,
    n_results: int = 10,
    entity_type: str | None = None,
) -> list[dict]:
    """Semantic search across entity embeddings.

    Returns list of {name, type, first_chapter, distance, document} dicts.
    """
    col = _entities_collection(novel_id)
    if col.count() == 0:
        return []

    where_filter = {"type": entity_type} if entity_type else None
    results = col.query(
        query_texts=[query],
        n_results=min(n_results, col.count()),
        where=where_filter,
    )

    matches: list[dict] = []
    if results and results["ids"] and results["ids"][0]:
        for i, doc_id in enumerate(results["ids"][0]):
            meta = results["metadatas"][0][i] if results["metadatas"] else {}
            matches.append({
                "name": meta.get("name", ""),
                "type": meta.get("type", ""),
                "first_chapter": meta.get("first_chapter", 0),
                "distance": results["distances"][0][i] if results["distances"] else 0,
                "document": results["documents"][0][i] if results["documents"] else "",
            })

    return matches


def delete_chapter_embeddings(novel_id: str, chapter_nums: list[int]) -> None:
    """Delete chapter embeddings for the given chapter numbers.

    Doc ids follow the `ch_{n}` format used by index_chapter().
    Deleting non-existent ids is a no-op in ChromaDB.
    """
    col = _chapters_collection(novel_id)
    col.delete(ids=[f"ch_{n}" for n in chapter_nums])


def delete_novel_collections(novel_id: str) -> None:
    """Delete all ChromaDB collections for a novel."""
    client = _get_client()
    for suffix in ("_chapters", "_entities"):
        name = f"{novel_id}{suffix}"
        try:
            client.delete_collection(name)
        except Exception as exc:
            logger.debug("[embedding_service] Suppressed: %s", exc)


def build_fact_summary(fact_data: dict) -> str:
    """Build a text summary of a ChapterFact for embedding."""
    parts: list[str] = []

    for ch in fact_data.get("characters", []):
        parts.append(f"人物{ch.get('name', '')}出场")

    for evt in fact_data.get("events", []):
        summary = evt.get("summary", "")
        if summary:
            parts.append(summary)

    for rel in fact_data.get("relationships", []):
        parts.append(f"{rel.get('person_a', '')}与{rel.get('person_b', '')}的关系: {rel.get('relation_type', '')}")

    for nc in fact_data.get("new_concepts", []):
        parts.append(f"概念「{nc.get('name', '')}」: {nc.get('definition', '')[:50]}")

    return " | ".join(parts)


# ===== 灵感暂存箱（跨作品全局集合） =====

def _inspiration_collection() -> chromadb.Collection:
    """灵感暂存箱全局语义索引（跨作品，metadata 带 object_id/source_type 过滤）。"""
    return _get_client().get_or_create_collection(
        name="inspirations",
        embedding_function=_get_embed_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def index_inspiration(
    object_id: str,
    text: str,
    source_type: str = "manual",
) -> None:
    """索引一个灵感对象（标题+证据文本截断，供全局语义召回）。"""
    col = _inspiration_collection()
    # 标题 + 证据前 1500 字（与章节索引同尺度，保证嵌入质量）
    doc = text[:1500]
    col.upsert(
        ids=[object_id],
        documents=[doc],
        metadatas=[{"object_id": object_id, "source_type": source_type}],
    )


def remove_inspiration(object_id: str) -> None:
    """删除灵感对象时移除其语义索引（灵感箱整批：索引维护闭环）。"""
    try:
        _inspiration_collection().delete(ids=[object_id])
    except Exception as e:
        logger.warning("remove_inspiration 失败（忽略）: %s", e)


def search_inspirations(
    query: str,
    n_results: int = 10,
) -> list[dict]:
    """跨作品语义召回灵感对象。返回 {object_id, distance, document}。"""
    try:
        col = _inspiration_collection()
        if col.count() == 0:
            return []
        results = col.query(
            query_texts=[query],
            n_results=min(n_results, col.count()),
        )
        matches: list[dict] = []
        if results and results["ids"] and results["ids"][0]:
            for i, doc_id in enumerate(results["ids"][0]):
                meta = results["metadatas"][0][i] if results["metadatas"] else {}
                matches.append({
                    "object_id": doc_id,
                    "distance": results["distances"][0][i] if results["distances"] else 0,
                    "document": results["documents"][0][i] if results["documents"] else "",
                })
        return matches
    except Exception as e:
        # 语义检索失败必须静默降级（全文检索仍可用）
        logger.warning("search_inspirations 失败（降级为纯全文检索）: %s", e)
        return []

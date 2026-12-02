"""Vault Indexer：Parser → SQLite 增量索引（content_hash 去重）。

单向流中间层：读 Markdown（经 parser）→ 写 world_model.db 索引表。
不写任何 Markdown 文件（单向流铁律：SQLite 禁反向覆盖 Markdown）。

职责边界（SOLID 单一职责）：
- 本模块只做「索引写入」：解析 → 校验 → 落库
- 不做分支继承解析（M2 branch_resolver）
- 不做关系抽取（关系不进 Markdown，由迁移/Agent 经 relationships 表写入）

硬约束：
- 多表写操作原子事务，失败 ROLLBACK（硬约束 2）
- JSON 字段用 Pydantic Schema 强校验后落库（硬约束 3）
- content_hash 去重实现增量同步，避免重复解析
"""
import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import init_db
from .models import Entity, Event, Document
from .parser import parse_markdown_file

logger = logging.getLogger(__name__)

# 目录名 → 索引路由（entities/events/documents）
_DIR_ROUTE = {
    "character": "entities",  # 02_人物
    "location": "entities",  # 03_地点
    "faction": "entities",  # 05_势力
    "item": "entities",  # 07_物品
    "event": "events",  # 04_事件
    "chapter": "documents",  # 06_章节
    "outline": "documents",  # 08_大纲
    "draft": "documents",  # 09_草稿
    "setting": "documents",  # 10_设定
}


def _classify_dir(dir_name: str) -> str | None:
    """目录名 → 实体/文档类型。按数字前缀或中文关键词识别。

    返回 None 表示未知目录（调用方应跳过）。
    """
    lower = dir_name.lower()
    if lower.startswith("02") or "人物" in dir_name:
        return "character"
    if lower.startswith("03") or "地点" in dir_name:
        return "location"
    if lower.startswith("04") or "事件" in dir_name:
        return "event"
    if lower.startswith("05") or "势力" in dir_name:
        return "faction"
    if lower.startswith("06") or "章节" in dir_name:
        return "chapter"
    if lower.startswith("07") or "物品" in dir_name:
        return "item"
    if lower.startswith("08") or "大纲" in dir_name:
        return "outline"
    if lower.startswith("09") or "草稿" in dir_name:
        return "draft"
    if lower.startswith("10") or "设定" in dir_name:
        return "setting"
    return None


def _compute_content_hash(file_path: Path) -> str:
    """md5 of raw file bytes（含 frontmatter，任何改动都能感知）"""
    h = hashlib.md5()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class IndexResult:
    """索引结果汇总。"""

    entities_indexed: int = 0
    documents_indexed: int = 0
    events_indexed: int = 0
    skipped: int = 0
    errors: list = field(default_factory=list)


def _get_existing_hash(conn: sqlite3.Connection, file_path: str) -> str | None:
    """查 file_index 中已记录的 content_hash。None 表示首次索引。"""
    row = conn.execute(
        "SELECT content_hash FROM file_index WHERE file_path = ?", (file_path,)
    ).fetchone()
    return row[0] if row else None


def _upsert_file_index(
    conn: sqlite3.Connection,
    file_path: str,
    file_name: str,
    entity_id: str,
    content_hash: str,
) -> None:
    """upsert file_index（file_path 无 UNIQUE 约束，用 DELETE+INSERT 保证幂等）。"""
    conn.execute("DELETE FROM file_index WHERE file_path = ?", (file_path,))
    conn.execute(
        """INSERT INTO file_index
           (entity_id, file_path, file_name, content_hash, file_mtime, parsed_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (entity_id, file_path, file_name, content_hash, _now_iso(), _now_iso()),
    )


def _upsert_entity(conn: sqlite3.Connection, entity: Entity) -> None:
    """INSERT OR REPLACE entities_index（按 id 主键幂等）。"""
    conn.execute(
        """INSERT OR REPLACE INTO entities_index
           (id, entity_type, name, aliases, branch_id, origin_entity_id, file_path,
            importance, status, approval_status, proposed_by, source_chapters,
            confidence, content_hash, parsed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            entity.id,
            entity.entity_type,
            entity.name,
            json.dumps(entity.aliases, ensure_ascii=False),
            entity.branch_id,
            entity.origin_entity_id,
            entity.file_path,
            entity.importance,
            entity.status,
            entity.approval_status,
            entity.proposed_by,
            json.dumps(entity.source_chapters),
            entity.confidence,
            entity.content_hash,
            entity.parsed_at,
        ),
    )


def _upsert_event(conn: sqlite3.Connection, event: Event) -> None:
    """INSERT OR REPLACE events_index（按 id 主键幂等）。events_index 不存 file_path/hash，
    源文件追踪依赖 file_index。"""
    conn.execute(
        """INSERT OR REPLACE INTO events_index
           (id, name, event_type, branch_id, time_point, time_label, era, sort_order,
            parent_event_id, caused_by_event_id, impact, location_id, origin_entity_id,
            approval_status, proposed_by, source_chapters, confidence)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            event.id,
            event.name,
            event.event_type,
            event.branch_id,
            event.time_point,
            event.time_label,
            event.era,
            event.sort_order,
            event.parent_event_id,
            event.caused_by_event_id,
            event.impact,
            event.location_id,
            event.origin_entity_id,
            event.approval_status,
            event.proposed_by,
            json.dumps(event.source_chapters),
            event.confidence,
        ),
    )


def _upsert_document(conn: sqlite3.Connection, doc: Document) -> None:
    """INSERT OR REPLACE documents_index（按 id 主键幂等）。"""
    conn.execute(
        """INSERT OR REPLACE INTO documents_index
           (id, doc_type, title, file_path, branch_id, status, word_count, volume,
            chapter_number, content_hash, summary, parsed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            doc.id,
            doc.doc_type,
            doc.title,
            doc.file_path,
            doc.branch_id,
            doc.status,
            doc.word_count,
            doc.volume,
            doc.chapter_number,
            doc.content_hash,
            doc.summary,
            doc.parsed_at,
        ),
    )


def _index_one_file(
    conn: sqlite3.Connection, path: Path, route_type: str
) -> tuple[str, str | None]:
    """索引单个文件（不带事务管理，由调用方包裹事务）。

    返回 (status, category):
      status: 'indexed' | 'skipped' | 'error'
      category: 'entities' | 'events' | 'documents' | None
    """
    content_hash = _compute_content_hash(path)
    existing = _get_existing_hash(conn, str(path))
    if existing == content_hash:
        return "skipped", None  # 增量去重

    parsed = parse_markdown_file(path)
    if parsed is None:
        return "error", None

    fm = parsed.frontmatter
    route = _DIR_ROUTE.get(route_type)

    if route == "entities":
        entity_data = {
            "id": fm.get("id"),
            "entity_type": fm.get("entity_type", route_type),
            "name": fm.get("name"),
            "aliases": fm.get("aliases", []) or [],
            "importance": fm.get("importance"),
            "status": fm.get("status"),
            "content_hash": content_hash,
            "file_path": str(path),
            "parsed_at": _now_iso(),
        }
        try:
            entity = Entity(**entity_data)  # Pydantic 强校验（硬约束 3）
        except Exception as e:
            logger.warning(f"[indexer] Entity 校验失败 {path}: {e}")
            return "error", None
        _upsert_entity(conn, entity)
        _upsert_file_index(conn, str(path), path.name, entity.id, content_hash)
        return "indexed", "entities"

    if route == "events":
        event_data = {
            "id": fm.get("id"),
            "name": fm.get("name"),
            "event_type": fm.get("event_type"),
            "time_point": fm.get("time_point"),
            "time_label": fm.get("time_label"),
            "era": fm.get("era"),
            "impact": fm.get("impact"),
            "location_id": fm.get("location_id"),
        }
        try:
            event = Event(**event_data)  # Pydantic 强校验
        except Exception as e:
            logger.warning(f"[indexer] Event 校验失败 {path}: {e}")
            return "error", None
        _upsert_event(conn, event)
        _upsert_file_index(conn, str(path), path.name, event.id, content_hash)
        return "indexed", "events"

    if route == "documents":
        doc_data = {
            "id": fm.get("id"),
            "doc_type": fm.get("doc_type", route_type),
            "title": fm.get("title", fm.get("name", path.stem)),
            "file_path": str(path),
            "status": fm.get("status"),
            "word_count": fm.get("word_count"),
            "volume": fm.get("volume"),
            "chapter_number": fm.get("chapter_number"),
            "content_hash": content_hash,
            "parsed_at": _now_iso(),
        }
        try:
            doc = Document(**doc_data)  # Pydantic 强校验
        except Exception as e:
            logger.warning(f"[indexer] Document 校验失败 {path}: {e}")
            return "error", None
        _upsert_document(conn, doc)
        _upsert_file_index(conn, str(path), path.name, doc.id, content_hash)
        return "indexed", "documents"

    return "error", None


def index_vault(novel_id: str, vault_path: Path) -> IndexResult:
    """全量/增量索引整个 vault 目录。

    遍历 vault_path 下所有 .md，按父目录路由到 entities/events/documents。
    content_hash 去重：未变更的文件跳过。整个扫描包裹在单个原子事务中。
    """
    db_path = init_db.get_world_model_db_path(novel_id)
    result = IndexResult()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")
        for md_file in sorted(vault_path.rglob("*.md")):
            route_type = _classify_dir(md_file.parent.name)
            if route_type is None:
                continue  # 未知目录跳过
            status, category = _index_one_file(conn, md_file, route_type)
            if status == "indexed":
                if category == "entities":
                    result.entities_indexed += 1
                elif category == "events":
                    result.events_indexed += 1
                elif category == "documents":
                    result.documents_indexed += 1
            elif status == "skipped":
                result.skipped += 1
            elif status == "error":
                result.errors.append(str(md_file))
        conn.commit()
    except Exception as e:
        conn.rollback()  # 硬约束 2：失败 ROLLBACK
        logger.error(f"[indexer] index_vault 失败: {e}")
        raise
    finally:
        conn.close()
    return result


def index_file(novel_id: str, path: Path) -> bool:
    """索引单个文件（watcher 增量入口）。

    返回 True=已索引/更新，False=跳过（hash 未变）或失败/未知目录。
    单文件独立事务，失败 ROLLBACK。
    """
    route_type = _classify_dir(path.parent.name)
    if route_type is None:
        return False
    db_path = init_db.get_world_model_db_path(novel_id)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")
        status, _ = _index_one_file(conn, path, route_type)
        if status == "error":
            conn.rollback()
            return False
        conn.commit()
        return status == "indexed"
    except Exception as e:
        conn.rollback()
        logger.error(f"[indexer] index_file 失败 {path}: {e}")
        return False
    finally:
        conn.close()

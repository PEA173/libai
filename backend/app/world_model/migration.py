"""旧 app.db → per-novel vault Markdown + world_model.db 迁移。

单向流：旧库（只读）→ 生成 vault Markdown（Human SoT）+ 写 world_model.db 索引（Machine SoT）。
旧表只读，不修改。新 id 采用 deterministic 映射（{prefix}_{old_id:012d}）保证幂等可续跑。

硬约束：
- 多表写操作原子事务，失败 ROLLBACK（硬约束 2）
- JSON 字段 Pydantic 强校验后落库（硬约束 3）
- SQLite 禁反向覆盖 Markdown：迁移只生成 Markdown，不回写旧库
- legacy 'related' 关系 → classification_status='unclassified'（架构冻结决策）
"""
import hashlib
import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import frontmatter

from backend.app.world_model import init_db
from backend.app.world_model.models import Entity, Relationship, Document

logger = logging.getLogger(__name__)

# 旧 entity_type → (新 entity_type, id 前缀, vault 目录)
_ENTITY_TYPE_MAP = {
    "character": ("character", "char", "02_人物"),
    "location": ("location", "loc", "03_地点"),
    "faction": ("faction", "faction", "05_势力"),
    "artifact": ("item", "item", "07_物品"),
    "item": ("item", "item", "07_物品"),
    "concept": ("item", "item", "07_物品"),  # 新模型无 concept，降级为 item
    "creature": ("character", "char", "02_人物"),  # 降级为 character
}

# 旧 relation_type 中视为「未分类」的值 → classification_status='unclassified'
_LEGACY_RELATION_TYPES = {"related", "legacy_related", "", None}


@dataclass
class MigrationResult:
    """迁移结果汇总。"""

    novel_id: str = ""
    novel_name: str = ""
    db_path: str = ""
    vault_path: str = ""
    backup_path: str | None = None
    entities_migrated: int = 0
    relationships_migrated: int = 0
    chapters_migrated: int = 0
    events_migrated: int = 0
    positions_migrated: int = 0
    errors: list = field(default_factory=list)


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _deterministic_id(prefix: str, old_id: int) -> str:
    """旧 INTEGER id → 新 {prefix}_{old_id:012d}（deterministic，幂等可续跑）。"""
    return f"{prefix}_{int(old_id):012d}"


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _parse_json_field(raw, default):
    """安全解析旧库 JSON 字段（aliases/source_chapters/properties）。"""
    if raw is None:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _write_md(path: Path, body: str, fm: dict) -> str:
    """生成 Markdown 文件（frontmatter + body），返回完整文本（用于 content_hash）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    post = frontmatter.Post(body, **fm)
    text = frontmatter.dumps(post)
    path.write_text(text, encoding="utf-8")
    return text


def _upsert_legacy_id_map(
    conn: sqlite3.Connection, old_table: str, old_id: str, new_id: str, entity_type: str
) -> None:
    """upsert legacy_id_map（无 UNIQUE 约束，DELETE+INSERT 保证幂等）。"""
    conn.execute(
        "DELETE FROM legacy_id_map WHERE old_table=? AND old_id=?",
        (old_table, old_id),
    )
    conn.execute(
        """INSERT INTO legacy_id_map (old_table, old_id, new_id, entity_type, migrated_at)
           VALUES (?, ?, ?, ?, ?)""",
        (old_table, old_id, new_id, entity_type, _now_iso()),
    )


def _record_extraction_job(
    conn: sqlite3.Connection, novel_id: str, status: str, summary: str, error: str | None
) -> None:
    conn.execute(
        """INSERT INTO extraction_jobs (job_type, target, status, result_summary, error,
           created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        ("migrate", novel_id, status, summary, error, _now_iso(), _now_iso()),
    )


def _migrate_one_entity(
    conn: sqlite3.Connection, novel_vault: Path, row: sqlite3.Row
) -> str | None:
    """迁移单个 world_entities 行 → vault Markdown + entities_index + 返回 new_id。"""
    old_id = row["id"]
    old_type = row["entity_type"] or "character"
    mapping = _ENTITY_TYPE_MAP.get(old_type)
    if mapping is None:
        logger.warning(f"[migration] 未知 entity_type={old_type} (id={old_id})，跳过")
        return None
    new_type, prefix, dir_name = mapping
    new_id = _deterministic_id(prefix, old_id)

    name = row["name"] or f"entity_{old_id}"
    aliases = _parse_json_field(row["aliases"] if "aliases" in row.keys() else None, [])
    importance = row["importance"] if "importance" in row.keys() else None
    status = row["entity_status"] if "entity_status" in row.keys() else None
    summary = row["summary"] if "summary" in row.keys() else None
    description = row["description"] if "description" in row.keys() else None
    source_chapters = _parse_json_field(
        row["source_chapters"] if "source_chapters" in row.keys() else None, []
    )
    confidence = row["confidence"] if "confidence" in row.keys() else None

    # Pydantic 强校验（硬约束 3）
    entity = Entity(
        id=new_id,
        entity_type=new_type,
        name=name,
        aliases=aliases,
        importance=importance,
        status=status,
        source_chapters=source_chapters,
        confidence=confidence,
        branch_id="main",
    )

    # 生成 vault Markdown
    fm = {"id": new_id, "entity_type": new_type, "name": name}
    if aliases:
        fm["aliases"] = aliases
    if importance is not None:
        fm["importance"] = importance
    if status:
        fm["status"] = status
    body_parts = [f"# {name}\n"]
    if summary:
        body_parts.append(f"\n{summary}\n")
    if description:
        body_parts.append(f"\n## 详细\n\n{description}\n")
    body = "".join(body_parts)
    md_path = novel_vault / dir_name / f"{new_id}.md"
    text = _write_md(md_path, body, fm)
    content_hash = _md5(text)

    # 写 entities_index
    conn.execute(
        """INSERT OR REPLACE INTO entities_index
           (id, entity_type, name, aliases, branch_id, file_path, importance, status,
            approval_status, source_chapters, confidence, content_hash, parsed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            entity.id,
            entity.entity_type,
            entity.name,
            json.dumps(entity.aliases, ensure_ascii=False),
            entity.branch_id,
            str(md_path),
            entity.importance,
            entity.status,
            "approved",
            json.dumps(entity.source_chapters),
            entity.confidence,
            content_hash,
            _now_iso(),
        ),
    )
    return new_id


def _migrate_one_relationship(
    conn: sqlite3.Connection, row: sqlite3.Row, src_new: str, tgt_new: str
) -> str:
    """迁移单个 world_relationships 行 → relationships。"""
    old_id = row["id"]
    new_id = _deterministic_id("rel", old_id)
    rel_type = row["relation_type"] if "relation_type" in row.keys() else None
    is_legacy = rel_type in _LEGACY_RELATION_TYPES
    label = row["label"] if "label" in row.keys() else None
    weight = row["weight"] if "weight" in row.keys() else None
    confidence = row["confidence"] if "confidence" in row.keys() else None
    start_ch = row["valid_from_chapter"] if "valid_from_chapter" in row.keys() else None
    end_ch = row["valid_to_chapter"] if "valid_to_chapter" in row.keys() else None

    relation_type = None if is_legacy else rel_type
    classification = "unclassified" if is_legacy else "classified"

    # Pydantic 强校验
    rel = Relationship(
        id=new_id,
        source_id=src_new,
        target_id=tgt_new,
        relation_type=relation_type,
        classification_status=classification,
        strength=weight,
        start_chapter=start_ch,
        end_chapter=end_ch,
        confidence=confidence,
        branch_id="main",
        approval_status="approved",
        created_at=_now_iso(),
        updated_at=_now_iso(),
    )

    conn.execute(
        """INSERT OR REPLACE INTO relationships
           (id, source_id, target_id, relation_type, classification_status, strength,
            status, start_chapter, end_chapter, branch_id, confidence, approval_status,
            created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            rel.id,
            rel.source_id,
            rel.target_id,
            rel.relation_type,
            rel.classification_status,
            rel.strength,
            label,  # status 字段复用 label
            rel.start_chapter,
            rel.end_chapter,
            rel.branch_id,
            rel.confidence,
            rel.approval_status,
            rel.created_at,
            rel.updated_at,
        ),
    )
    return new_id


def _migrate_one_chapter(
    conn: sqlite3.Connection, novel_vault: Path, row: sqlite3.Row
) -> str | None:
    """迁移单个 chapters 行 → vault Markdown + documents_index。"""
    old_id = row["id"]
    chapter_number = row["chapter_number"] if "chapter_number" in row.keys() else None
    if chapter_number is None:
        logger.warning(f"[migration] 章节 {old_id} 无 chapter_number，跳过")
        return None
    new_id = f"chap_{int(chapter_number):03d}"
    title = row["title"] or f"第{chapter_number}章"
    content = row["content"] or ""
    word_count = row["word_count"] if "word_count" in row.keys() else None
    status = row["status"] if "status" in row.keys() else None

    # Pydantic 强校验
    doc = Document(
        id=new_id,
        doc_type="chapter",
        title=title,
        file_path="",  # 填充 below
        status=status,
        word_count=word_count,
        chapter_number=int(chapter_number),
        content_hash="",  # 填充 below
        parsed_at=_now_iso(),
    )

    # 生成 vault Markdown
    fm = {
        "id": new_id,
        "doc_type": "chapter",
        "chapter_number": int(chapter_number),
        "title": title,
    }
    if status:
        fm["status"] = status
    if word_count is not None:
        fm["word_count"] = word_count
    body = f"# {title}\n\n{content}\n"
    md_path = novel_vault / "06_章节" / f"{new_id}.md"
    text = _write_md(md_path, body, fm)
    content_hash = _md5(text)

    conn.execute(
        """INSERT OR REPLACE INTO documents_index
           (id, doc_type, title, file_path, branch_id, status, word_count,
            chapter_number, content_hash, parsed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            doc.id,
            doc.doc_type,
            doc.title,
            str(md_path),
            "main",
            doc.status,
            doc.word_count,
            doc.chapter_number,
            content_hash,
            doc.parsed_at,
        ),
    )
    return new_id


def migrate_novel(
    novel_id: str,
    novel_name: str,
    app_db_path: Path | None = None,
    vault_root: Path | None = None,
    backup: bool = True,
) -> MigrationResult:
    """迁移单本小说：旧 app.db → per-novel vault Markdown + world_model.db。

    幂等：deterministic id + INSERT OR REPLACE + DELETE-then-INSERT(legacy_id_map)。
    旧表只读。全程原子事务，失败 ROLLBACK + 记 extraction_jobs(failed)。
    """
    from backend.app.core.paths import DATA_DIR, VAULTS_DIR

    app_db_path = app_db_path or (DATA_DIR / "app.db")
    vault_root = vault_root or VAULTS_DIR
    novel_vault = vault_root / novel_id
    novel_vault.mkdir(parents=True, exist_ok=True)

    result = MigrationResult(
        novel_id=novel_id,
        novel_name=novel_name,
        vault_path=str(novel_vault),
    )

    # 1. 备份 app.db（安全网：迁移只读旧库，但仍备份防 bug）
    if backup and app_db_path.exists():
        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        backup_path = app_db_path.with_name(f"{app_db_path.name}.bak.{ts}")
        shutil.copy2(app_db_path, backup_path)
        result.backup_path = str(backup_path)

    if not app_db_path.exists():
        result.errors.append(f"旧库不存在: {app_db_path}")
        return result

    # 2. 初始化 world_model.db（幂等）
    db_path = init_db.get_world_model_db_path(novel_id)
    result.db_path = str(db_path)
    init_db.init_world_model_db(novel_id, novel_name)

    conn = sqlite3.connect(str(db_path))
    old_conn = sqlite3.connect(str(app_db_path))
    old_conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")

        # 3. 迁移实体（构建 old_id→new_id 映射）
        id_map: dict[int, str] = {}
        ent_rows = old_conn.execute(
            "SELECT * FROM world_entities WHERE novel_id=?", (novel_id,)
        ).fetchall()
        for row in ent_rows:
            new_id = _migrate_one_entity(conn, novel_vault, row)
            if new_id:
                id_map[row["id"]] = new_id
                _upsert_legacy_id_map(
                    conn, "world_entities", str(row["id"]), new_id, row["entity_type"]
                )
                result.entities_migrated += 1

        # 4. 迁移关系
        rel_rows = old_conn.execute(
            "SELECT * FROM world_relationships WHERE novel_id=?", (novel_id,)
        ).fetchall()
        for row in rel_rows:
            src_new = id_map.get(row["source_id"])
            tgt_new = id_map.get(row["target_id"])
            if not src_new or not tgt_new:
                result.errors.append(
                    f"rel {row['id']}: 端点缺失 (src={row['source_id']}, tgt={row['target_id']})"
                )
                continue
            new_rel_id = _migrate_one_relationship(conn, row, src_new, tgt_new)
            _upsert_legacy_id_map(
                conn, "world_relationships", str(row["id"]), new_rel_id, "relationship"
            )
            result.relationships_migrated += 1

        # 5. 迁移章节
        chap_rows = old_conn.execute(
            "SELECT * FROM chapters WHERE novel_id=?", (novel_id,)
        ).fetchall()
        for row in chap_rows:
            new_doc_id = _migrate_one_chapter(conn, novel_vault, row)
            if new_doc_id:
                _upsert_legacy_id_map(
                    conn, "chapters", str(row["id"]), new_doc_id, "chapter"
                )
                result.chapters_migrated += 1

        # 6. 记录迁移任务
        summary = (
            f"entities={result.entities_migrated}, "
            f"relationships={result.relationships_migrated}, "
            f"chapters={result.chapters_migrated}"
        )
        _record_extraction_job(conn, novel_id, "completed", summary, None)

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"[migration] 迁移失败 {novel_id}: {e}")
        try:
            conn2 = sqlite3.connect(str(db_path))
            conn2.execute(
                """INSERT INTO extraction_jobs (job_type, target, status, error,
                   created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)""",
                ("migrate", novel_id, "failed", str(e), _now_iso(), _now_iso()),
            )
            conn2.commit()
            conn2.close()
        except Exception as exc:
            logger.debug("[migration] Suppressed: %s", exc)
        result.errors.append(str(e))
        raise
    finally:
        conn.close()
        old_conn.close()

    return result

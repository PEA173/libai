"""per-novel world_model.db 初始化。

建 25 张表 + 写 world_meta + 种子 main 分支。所有写操作原子事务。

M2.1 起新增 entity_versions / entity_branches / entity_tags（CREATE TABLE IF NOT EXISTS，
向后兼容老 db；schema_version 同步升至 1.1）。

M2.6 新增 events / event_impacts（CREATE TABLE IF NOT EXISTS，schema_version 升至 1.2）。
新增 ALTER TABLE 迁移：entity_versions.trigger_event_id + entity_branches.fork_event_id。

M2.8 新增 world_snapshots（CREATE TABLE IF NOT EXISTS，schema_version 升至 1.3）。
新增 ALTER TABLE 迁移：events.event_sequence + 回填 + 索引。

M2.9 新增 relationship_versions（CREATE TABLE IF NOT EXISTS，schema_version 升至 1.4）。
新增关系版本表 + Backfill 现有 relationships → v1 版本 + 索引。
"""
import json
import logging
import sqlite3
import uuid
from pathlib import Path

from ..core.paths import get_world_model_db_path
from .schema import (
    M2_6_MIGRATION_SQL,
    M2_8_MIGRATION_SQL,
    M2_8_POST_BACKFILL_SQL,
    M2_9_POST_BACKFILL_SQL,
    SCHEMA_SQL,
    SEED_MAIN_BRANCH_SQL,
    SEED_WORLD_META_SQL,
)

logger = logging.getLogger(__name__)


def _run_m2_6_migration(conn: sqlite3.Connection) -> None:
    """M2.6 迁移：为已有表新增列。

    SQLite 不支持 ALTER TABLE ADD COLUMN IF NOT EXISTS，
    逐条执行并在 duplicate column 错误时静默跳过。
    """
    for statement in M2_6_MIGRATION_SQL.strip().split(";"):
        statement = statement.strip()
        if not statement:
            continue
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            if "duplicate column name" in str(e).lower():
                logger.debug(f"[init_db] 列已存在，跳过迁移: {statement[:60]}...")
            else:
                raise


def _run_m2_8_migration(conn: sqlite3.Connection) -> None:
    """M2.8 迁移：events 表新增 event_sequence 列 + 回填 + 索引。

    流程：
    1. ALTER TABLE events ADD COLUMN event_sequence INTEGER（幂等跳过）
    2. 回填：按 (novel_id, branch_id) 分组，按 story_position 排序分配自增序号
    3. 校验：event_sequence IS NULL 的行数必须为 0
    4. 建立索引：idx_events_branch_sequence
    """
    # 1. ALTER TABLE（幂等）
    for statement in M2_8_MIGRATION_SQL.strip().split(";"):
        statement = statement.strip()
        if not statement:
            continue
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            if "duplicate column name" in str(e).lower():
                logger.debug(f"[init_db] 列已存在，跳过迁移: {statement[:60]}...")
            else:
                raise

    # 2. 回填：只对 event_sequence IS NULL 的行
    null_count = conn.execute(
        "SELECT COUNT(*) FROM events WHERE event_sequence IS NULL"
    ).fetchone()[0]

    if null_count > 0:
        logger.info(f"[init_db] M2.8 回填 event_sequence: {null_count} 行待处理")

        # 按 (novel_id, branch_id) 分组
        branches = conn.execute(
            "SELECT DISTINCT novel_id, branch_id FROM events"
        ).fetchall()

        for novel_id, branch_id in branches:
            # 按 story_position 排序，NULL 排最后按 created_at
            rows = conn.execute(
                """SELECT id, story_position, created_at FROM events
                   WHERE novel_id = ? AND branch_id = ?
                   ORDER BY
                       CASE WHEN story_position IS NULL THEN 1 ELSE 0 END,
                       story_position ASC,
                       created_at ASC""",
                (novel_id, branch_id),
            ).fetchall()

            for seq, row in enumerate(rows, start=1):
                conn.execute(
                    "UPDATE events SET event_sequence = ? WHERE id = ?",
                    (seq, row["id"]),
                )

        conn.commit()

        # 3. 校验
        remaining = conn.execute(
            "SELECT COUNT(*) FROM events WHERE event_sequence IS NULL"
        ).fetchone()[0]
        if remaining > 0:
            logger.error(
                f"[init_db] M2.8 回填后仍有 {remaining} 行 event_sequence IS NULL！"
            )
            raise RuntimeError(
                f"event_sequence 回填不完整: {remaining} 行仍为 NULL"
            )

        logger.info(f"[init_db] M2.8 event_sequence 回填完成: {null_count} 行")
    else:
        logger.debug("[init_db] M2.8 event_sequence 无需回填")

    # 4. 建立索引
    for statement in M2_8_POST_BACKFILL_SQL.strip().split(";"):
        statement = statement.strip()
        if not statement:
            continue
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            logger.debug(f"[init_db] 索引创建跳过: {e}")


def _now_iso() -> str:
    """生成当前 ISO 时间戳。"""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _backfill_relationship_versions(conn: sqlite3.Connection) -> int:
    """为现有 relationships 回填 v1 版本到 relationship_versions 表。

    Backfill 规则：
    - 每个 relationship 生成一个 v1 版本
    - change_type = 'create'（表示初始版本）
    - parent_version_id = NULL（无父版本）
    - trigger_event_id = NULL（非事件触发）
    - 已存在版本的 relationship 跳过（幂等）
    """
    rows = conn.execute("SELECT * FROM relationships").fetchall()
    count = 0
    for row in rows:
        # Convert tuple to dict for column access
        # (conn.row_factory may not be set to sqlite3.Row)
        cols = ["id", "source_id", "target_id", "relation_type", "relation_group",
               "classification_status", "strength", "status", "start_chapter",
               "end_chapter", "branch_id", "origin_relation_id", "confidence",
               "proposed_by", "approval_status"]
        row_dict = {cols[i]: row[i] for i in range(min(len(cols), len(row)))}
        # 幂等检查
        existing = conn.execute(
            "SELECT 1 FROM relationship_versions "
            "WHERE relationship_id=? AND branch_id=? AND version=1",
            (row_dict["id"], row_dict["branch_id"])
        ).fetchone()
        if existing:
            continue
        # 创建 v1 版本
        conn.execute(
            """INSERT INTO relationship_versions
               (id, relationship_id, branch_id, version, parent_version_id,
                source_entity_id, target_entity_id, relation_type, relation_group,
                strength, status, start_chapter, end_chapter, change_type, created_at)
               VALUES (?, ?, ?, 1, NULL, ?, ?, ?, ?, ?, ?, ?, ?, 'create', ?)""",
            (f"rv_{uuid.uuid4().hex[:12]}", row_dict["id"], row_dict["branch_id"],
             row_dict["source_id"], row_dict["target_id"], row_dict["relation_type"],
             row_dict["relation_group"], row_dict["strength"], row_dict["status"],
             row_dict["start_chapter"], row_dict["end_chapter"], _now_iso())
        )
        count += 1
    return count


def _run_m2_9_migration(conn: sqlite3.Connection) -> None:
    """M2.9 迁移：relationship_versions 表 + Backfill + 索引。

    幂等设计：
    - CREATE TABLE IF NOT EXISTS（表已存在则跳过）
    - Backfill 前检查 version=1 是否已存在（已存在则跳过）
    - 索引 CREATE IF NOT EXISTS（已存在则跳过）
    """
    # 1. 表由 SCHEMA_SQL 自动创建（IF NOT EXISTS）

    # 2. Backfill（幂等）
    count = _backfill_relationship_versions(conn)
    if count > 0:
        logger.info(f"[init_db] M2.9 backfill {count} 个关系到 relationship_versions")

    # 3. 索引（IF NOT EXISTS）
    for statement in M2_9_POST_BACKFILL_SQL.strip().split(";"):
        statement = statement.strip()
        if not statement:
            continue
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            logger.debug(f"[init_db] 索引创建跳过: {e}")


def init_world_model_db(novel_id: str, novel_name: str) -> Path:
    """初始化 per-novel world_model.db。返回 db 路径。

    幂等：已存在的表不重建（CREATE TABLE IF NOT EXISTS），
    world_meta 用 INSERT OR REPLACE 更新，main 分支用 INSERT OR IGNORE。
    M2.6 迁移在建表后执行，向老 db 新增列。
    M2.8 迁移在建表后执行，新增 event_sequence 列 + 回填 + 索引。
    M2.9 迁移在建表后执行，新增 relationship_versions 表 + Backfill + 索引。
    """
    db_path = get_world_model_db_path(novel_id)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA_SQL)
        # M2.6 迁移：ALTER TABLE 新增列（幂等，duplicate column 静默跳过）
        _run_m2_6_migration(conn)
        # M2.8 迁移：event_sequence 列 + 回填 + 索引
        _run_m2_8_migration(conn)
        # M2.9 迁移：relationship_versions 表 + Backfill + 索引
        _run_m2_9_migration(conn)
        conn.execute(SEED_MAIN_BRANCH_SQL)
        conn.execute(
            SEED_WORLD_META_SQL,
            {"novel_id": novel_id, "novel_name": novel_name},
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return db_path


def ensure_world_model_db(novel_id: str, novel_name: str = "") -> Path:
    """确保 per-novel world_model.db 已完整初始化（幂等自愈）。返回 db 路径。

    断点2 残余缺陷修复：per-novel 库可能被任意 sqlite3.connect 空建
    （文件存在但无表），后续写入报 no such table。本函数快路径校验
    events 表是否存在，缺失时调 init_world_model_db 完整初始化。
    """
    db_path = get_world_model_db_path(novel_id)
    if db_path.exists():
        try:
            conn = sqlite3.connect(str(db_path))
            try:
                has_events = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'"
                ).fetchone() is not None
            finally:
                conn.close()
            if has_events:
                return db_path
        except sqlite3.Error as e:
            logger.warning(f"[init_db] 校验 {db_path.name} 失败，重建: {e}")
    return init_world_model_db(novel_id, novel_name or novel_id)

"""M2.9 Relationship World State — 关系版本 CRUD。

职责边界（SOLID 单一职责）：
- 本模块只做「关系版本数据的 CRUD + Pydantic 强校验」
- 不做分支解析（M2.2 branch_resolver / M2.9 relationship_resolver）
- 不做文件 watcher（M2.3 watchdog）
- 不做 AI context 注入（narrative_fact_compiler）
- 不写 Markdown（单向流铁律：SQLite 禁反向覆盖 Markdown）

设计原则：
- 与 versioning.py（entity_versions CRUD）平行结构
- snapshot 存结构化 JSON（source_entity_id/target_entity_id/relation_type/strength/status/start_chapter/end_chapter）
- 版本号自增：同 (relationship_id, branch_id) 下 max(version)+1，首版为 1
- parent_version_id 形成版本链，支撑 branch fork 与 merge

硬约束：
- 多表写操作原子事务，失败 ROLLBACK（硬约束 2）
- JSON 字段用 Pydantic Schema 强校验后落库（硬约束 3）
- 无 db 时返回 None/空列表，不抛异常（硬约束 6）
- 异常向调用方抛出有意义错误，不静默失败（硬约束 9）

导入约定（双上下文兼容，与 versioning.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from . import init_db
from .models import RelationshipSnapshot, RelationshipVersion

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _gen_id(prefix: str) -> str:
    """生成 {prefix}_{uuid12}（与项目 12 位 nanoid 约定一致）。"""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _get_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 连接。db 不存在返回 None（防御性，硬约束 6）。"""
    db_path = init_db.get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _row_to_version(row: sqlite3.Row) -> RelationshipVersion:
    """sqlite3.Row → RelationshipVersion。

    从独立列构造 RelationshipSnapshot（表存独立列，便于索引查询）。
    """
    snap = RelationshipSnapshot(
        source_entity_id=row["source_entity_id"],
        target_entity_id=row["target_entity_id"],
        relation_type=row["relation_type"],
        relation_group=row["relation_group"],
        strength=row["strength"],
        status=row["status"],
        start_chapter=row["start_chapter"],
        end_chapter=row["end_chapter"],
    )
    return RelationshipVersion(
        id=row["id"],
        relationship_id=row["relationship_id"],
        branch_id=row["branch_id"],
        version=row["version"],
        parent_version_id=row["parent_version_id"],
        snapshot=snap,
        change_type=row["change_type"],
        trigger_event_id=row["trigger_event_id"],
        created_at=row["created_at"],
    )


# ============================================================
# relationship_versions CRUD
# ============================================================


def create_relationship_version_with_conn(
    conn: sqlite3.Connection,
    relationship_id: str,
    snapshot: RelationshipSnapshot | dict[str, Any],
    *,
    branch_id: str = "main",
    parent_version_id: str | None = None,
    change_type: str | None = None,
    trigger_event_id: str | None = None,
    version_id: str | None = None,
) -> RelationshipVersion:
    """创建关系版本（共享事务版）。

    调用方负责 BEGIN/commit/rollback + conn 生命周期。

    - Pydantic 强校验 snapshot（硬约束 3：JSONB 读写必须用 Schema 校验）
    - version 自增：同 (relationship_id, branch_id) 下 max(version)+1，首版为 1
    - 不管理事务（无 BEGIN/commit/rollback），不关闭 conn
    - IntegrityError 包装为 ValueError

    要求 conn.row_factory = sqlite3.Row。
    """
    # 1. Pydantic 强校验 snapshot（硬约束 3）
    if isinstance(snapshot, dict):
        snap = RelationshipSnapshot(**snapshot)
    else:
        snap = snapshot

    # 2. 自增版本号：同 (relationship_id, branch_id) 下 max+1
    row = conn.execute(
        "SELECT MAX(version) AS max_v FROM relationship_versions "
        "WHERE relationship_id=? AND branch_id=?",
        (relationship_id, branch_id),
    ).fetchone()
    next_version = (row["max_v"] or 0) + 1

    vid = version_id or _gen_id("rv")
    # 3. Pydantic 强校验整条记录（硬约束 3）
    version = RelationshipVersion(
        id=vid,
        relationship_id=relationship_id,
        branch_id=branch_id,
        version=next_version,
        parent_version_id=parent_version_id,
        snapshot=snap,
        change_type=change_type,  # type: ignore[arg-type]
        trigger_event_id=trigger_event_id,
    )
    # 4. INSERT（IntegrityError 包装为 ValueError）
    try:
        conn.execute(
            """INSERT INTO relationship_versions
               (id, relationship_id, branch_id, version, parent_version_id,
                source_entity_id, target_entity_id, relation_type, relation_group,
                strength, status, start_chapter, end_chapter, change_type,
                trigger_event_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                version.id,
                version.relationship_id,
                version.branch_id,
                version.version,
                version.parent_version_id,
                snap.source_entity_id,
                snap.target_entity_id,
                snap.relation_type,
                snap.relation_group,
                snap.strength,
                snap.status,
                snap.start_chapter,
                snap.end_chapter,
                version.change_type,
                trigger_event_id,
                _now_iso(),
            ),
        )
    except sqlite3.IntegrityError as e:
        err_msg = str(e).upper()
        if "FOREIGN KEY" in err_msg:
            raise ValueError(f"外键约束失败：{e}") from e
        if "UNIQUE" in err_msg:
            raise ValueError(
                f"唯一约束失败 (relationship_id={relationship_id}, branch_id={branch_id})：{e}"
            ) from e
        raise ValueError(f"数据约束失败：{e}") from e

    # 5. 回读 created_at
    created = conn.execute(
        "SELECT created_at FROM relationship_versions WHERE id=?", (vid,)
    ).fetchone()
    version = version.model_copy(update={"created_at": created["created_at"]})
    logger.info(
        f"[relationship_versioning] 创建关系版本 rel={relationship_id} "
        f"branch={branch_id} v{next_version} (id={vid})"
    )
    return version


def create_relationship_version(
    novel_id: str,
    relationship_id: str,
    snapshot: RelationshipSnapshot | dict[str, Any],
    *,
    branch_id: str = "main",
    parent_version_id: str | None = None,
    change_type: str | None = None,
    trigger_event_id: str | None = None,
    version_id: str | None = None,
    event_bus: "EventBus | None" = None,
) -> RelationshipVersion:
    """创建关系版本（原子事务，独立事务版）。

    - snapshot 接受 RelationshipSnapshot 或 dict（内部强校验，硬约束 3）
    - version 自增：同 (relationship_id, branch_id) 下 max(version)+1，首版为 1
    - version_id 可选（测试用确定性 id），默认生成 rv_{uuid12}
    - UNIQUE(relationship_id, branch_id, version) 冲突时抛 ValueError

    事务边界：本函数自管事务（BEGIN/commit/rollback + conn 生命周期）。
    需共享事务请用 create_relationship_version_with_conn。

    commit 成功后，若 event_bus 提供，发布 RelationshipVersionCreatedEvent。

    返回创建后的 RelationshipVersion（含 created_at）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        raise RuntimeError(
            f"world_model.db 不存在 (novel_id={novel_id})，无法创建关系版本。"
            "请先调用 init_world_model_db 初始化。"
        )
    try:
        conn.execute("BEGIN")
        version = create_relationship_version_with_conn(
            conn,
            relationship_id=relationship_id,
            snapshot=snapshot,
            branch_id=branch_id,
            parent_version_id=parent_version_id,
            change_type=change_type,
            trigger_event_id=trigger_event_id,
            version_id=version_id,
        )
        conn.commit()
        # commit 成功后发布事件
        if event_bus is not None:
            from .watcher import RelationshipVersionCreatedEvent

            event_bus.publish(
                RelationshipVersionCreatedEvent(
                    novel_id=novel_id,
                    relationship_id=version.relationship_id,
                    version_id=version.id,
                    branch_id=version.branch_id,
                    version=version.version,
                    change_type=version.change_type,
                    source_entity_id=version.snapshot.source_entity_id,
                    target_entity_id=version.snapshot.target_entity_id,
                )
            )
        return version
    except Exception:
        conn.rollback()  # 硬约束 2：失败 ROLLBACK
        raise
    finally:
        conn.close()


def get_latest_relationship_version(
    novel_id: str,
    relationship_id: str,
    *,
    branch_id: str = "main",
) -> RelationshipVersion | None:
    """获取指定分支下关系的最新版本。无版本返回 None（防御性，硬约束 6）。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM relationship_versions "
            "WHERE relationship_id=? AND branch_id=? "
            "ORDER BY version DESC LIMIT 1",
            (relationship_id, branch_id),
        ).fetchone()
        return _row_to_version(row) if row else None
    except Exception as e:
        logger.error(f"[relationship_versioning] get_latest_relationship_version 失败: {e}")
        return None
    finally:
        conn.close()


def get_relationship_version_history(
    novel_id: str,
    relationship_id: str,
    *,
    branch_id: str = "main",
) -> list[RelationshipVersion]:
    """获取指定分支下关系的全部版本（按版本号升序）。无版本返回空列表。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM relationship_versions "
            "WHERE relationship_id=? AND branch_id=? "
            "ORDER BY version ASC",
            (relationship_id, branch_id),
        ).fetchall()
        return [_row_to_version(r) for r in rows]
    except Exception as e:
        logger.error(f"[relationship_versioning] get_relationship_version_history 失败: {e}")
        return []
    finally:
        conn.close()


def get_relationship_version(
    novel_id: str,
    version_id: str,
) -> RelationshipVersion | None:
    """按版本 id 精确查询。无结果返回 None。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM relationship_versions WHERE id=?", (version_id,)
        ).fetchone()
        return _row_to_version(row) if row else None
    except Exception as e:
        logger.error(f"[relationship_versioning] get_relationship_version 失败: {e}")
        return None
    finally:
        conn.close()


def get_relationship_version_chain(
    novel_id: str,
    version_id: str,
) -> list[RelationshipVersion]:
    """获取版本链：从指定版本向上回溯到根（按 version 升序返回）。

    用于分支解析时合并祖先版本的快照。
    返回列表长度 >= 1（至少包含自身）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        chain: list[RelationshipVersion] = []
        current_id = version_id
        visited: set[str] = set()
        while current_id is not None and current_id not in visited:
            visited.add(current_id)
            row = conn.execute(
                "SELECT * FROM relationship_versions WHERE id=?", (current_id,)
            ).fetchone()
            if row is None:
                break
            version = _row_to_version(row)
            chain.append(version)
            current_id = version.parent_version_id
        chain.reverse()  # 从根到叶子
        return chain
    except Exception as e:
        logger.error(f"[relationship_versioning] get_relationship_version_chain 失败: {e}")
        return []
    finally:
        conn.close()


__all__ = [
    "create_relationship_version",
    "create_relationship_version_with_conn",
    "get_latest_relationship_version",
    "get_relationship_version_history",
    "get_relationship_version",
    "get_relationship_version_chain",
]

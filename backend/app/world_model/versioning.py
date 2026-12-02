"""版本化世界模型 CRUD（M2.1）。

提供 entity_versions / entity_branches / entity_tags 三张表的原子读写。

职责边界（SOLID 单一职责）：
- 本模块只做「版本数据的 CRUD + Pydantic 强校验」
- 不做分支解析（M2.2 branch_resolver）
- 不做文件 watcher（M2.3 watchdog）
- 不做版本感知图谱查询（M2.4 version-aware graph API）
- 不写 Markdown（单向流铁律：SQLite 禁反向覆盖 Markdown）

设计原则：
- snapshot 存结构化 JSON（name/entity_type/attributes），不存 Markdown 全文。
  Markdown 是 Source，SQLite 是 Projection；版本系统需快速 diff。
- 版本号自增：同 (entity_id, branch_id) 下 max(version)+1，首版为 1。
  依赖 UNIQUE(entity_id, branch_id, version) 约束防重复（rollback safety）。
- parent_version_id 形成版本链，支撑 branch fork 与 merge（M2.2 实现 resolver）。

硬约束：
- 多表写操作原子事务，失败 ROLLBACK（硬约束 2）
- JSON 字段用 Pydantic Schema 强校验后落库（硬约束 3）
- 无 db 时返回 None/空列表，不抛异常（硬约束 6）
- 异常向调用方抛出有意义错误，不静默失败（硬约束 9）

导入约定（双上下文兼容，与 api.py 一致）：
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
from .models import EntityBranch, EntitySnapshot, EntityTag, EntityVersion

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


def _row_to_version(row: sqlite3.Row) -> EntityVersion:
    """sqlite3.Row → EntityVersion（snapshot 经 Pydantic 强校验，硬约束 3）。"""
    snapshot_raw = row["snapshot"]
    try:
        snapshot_dict = json.loads(snapshot_raw) if snapshot_raw else {}
    except (json.JSONDecodeError, TypeError) as e:
        # 防御性：脏数据不应让查询整体崩溃，但必须记录
        logger.error(
            f"[versioning] snapshot JSON 解析失败 version_id={row['id']}: {e}"
        )
        snapshot_dict = {"name": "", "entity_type": "character", "attributes": {}}
    return EntityVersion(
        id=row["id"],
        entity_id=row["entity_id"],
        branch_id=row["branch_id"],
        version=row["version"],
        parent_version_id=row["parent_version_id"],
        snapshot=EntitySnapshot(**snapshot_dict),
        change_type=row["change_type"],
        created_at=row["created_at"],
    )


def _row_to_branch(row: sqlite3.Row) -> EntityBranch:
    return EntityBranch(
        id=row["id"],
        entity_id=row["entity_id"],
        name=row["name"],
        parent_branch_id=row["parent_branch_id"],
        fork_version_id=row["fork_version_id"],
        created_at=row["created_at"],
    )


def _row_to_tag(row: sqlite3.Row) -> EntityTag:
    return EntityTag(
        id=row["id"],
        entity_id=row["entity_id"],
        tag=row["tag"],
        category=row["category"],
        created_by=row["created_by"],
        created_at=row["created_at"],
    )


# ============================================================
# entity_versions CRUD
# ============================================================


def create_version_with_conn(
    conn: sqlite3.Connection,
    entity_id: str,
    snapshot: EntitySnapshot | dict[str, Any],
    branch_id: str = "main",
    parent_version_id: str | None = None,
    change_type: str | None = None,
    version_id: str | None = None,
) -> EntityVersion:
    """创建版本（共享事务版，M2.3-T2）。

    调用方负责 BEGIN/commit/rollback + conn 生命周期（change_processor 用此入口
    与 indexer._index_one_file 共享同一事务，满足硬约束 2：同一 entity 的索引层
    写入 + 版本层创建原子提交）。

    - Pydantic 强校验 snapshot（硬约束 3：JSONB 读写必须用 Schema 校验）
    - version 自增：同 (entity_id, branch_id) 下 max(version)+1，首版为 1
    - 不管理事务（无 BEGIN/commit/rollback），不关闭 conn
    - IntegrityError 包装为 ValueError（与 create_version 行为一致）

    要求 conn.row_factory = sqlite3.Row（row["max_v"] / row["created_at"] 索引）。
    """
    # 1. Pydantic 强校验 snapshot（硬约束 3）
    if isinstance(snapshot, dict):
        snap = EntitySnapshot(**snapshot)
    else:
        snap = snapshot

    # 2. 自增版本号：同 (entity_id, branch_id) 下 max+1
    row = conn.execute(
        "SELECT MAX(version) AS max_v FROM entity_versions "
        "WHERE entity_id=? AND branch_id=?",
        (entity_id, branch_id),
    ).fetchone()
    next_version = (row["max_v"] or 0) + 1

    vid = version_id or _gen_id("ver")
    # 3. Pydantic 强校验整条记录（硬约束 3）
    version = EntityVersion(
        id=vid,
        entity_id=entity_id,
        branch_id=branch_id,
        version=next_version,
        parent_version_id=parent_version_id,
        snapshot=snap,
        change_type=change_type,  # type: ignore[arg-type]
    )
    # 4. INSERT（IntegrityError 包装为 ValueError，与原 create_version 行为一致）
    try:
        conn.execute(
            """INSERT INTO entity_versions
               (id, entity_id, branch_id, version, parent_version_id, snapshot,
                change_type, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                version.id,
                version.entity_id,
                version.branch_id,
                version.version,
                version.parent_version_id,
                json.dumps(snap.model_dump(), ensure_ascii=False),
                version.change_type,
                _now_iso(),
            ),
        )
    except sqlite3.IntegrityError as e:
        err_msg = str(e).upper()
        if "FOREIGN KEY" in err_msg:
            raise ValueError(f"外键约束失败：{e}") from e
        if "UNIQUE" in err_msg:
            raise ValueError(
                f"唯一约束失败 (entity_id={entity_id}, branch_id={branch_id})：{e}"
            ) from e
        raise ValueError(f"数据约束失败：{e}") from e

    # 5. 回读 created_at（SQLite DEFAULT CURRENT_TIMESTAMP 已生成）
    created = conn.execute(
        "SELECT created_at FROM entity_versions WHERE id=?", (vid,)
    ).fetchone()
    version = version.model_copy(update={"created_at": created["created_at"]})
    logger.info(
        f"[versioning] 创建版本 entity={entity_id} branch={branch_id} "
        f"v{next_version} (id={vid})"
    )
    return version


def create_version(
    novel_id: str,
    entity_id: str,
    snapshot: EntitySnapshot | dict[str, Any],
    branch_id: str = "main",
    parent_version_id: str | None = None,
    change_type: str | None = None,
    version_id: str | None = None,
    event_bus: "EventBus | None" = None,
) -> EntityVersion:
    """创建实体版本（原子事务，独立事务版）。

    - snapshot 接受 EntitySnapshot 或 dict（内部强校验为 EntitySnapshot，硬约束 3）
    - version 自增：同 (entity_id, branch_id) 下 max(version)+1，首版为 1
    - version_id 可选（测试用确定性 id），默认生成 ver_{uuid12}
    - UNIQUE(entity_id, branch_id, version) 冲突时抛 ValueError（rollback safety）

    事务边界：本函数自管事务（BEGIN/commit/rollback + conn 生命周期）。
    需共享事务（如 change_processor 编排索引层+版本层）请用 create_version_with_conn。

    M2.5-T5 事件发布：事务 commit 成功后，若 event_bus 提供，发布
    EntityVersionCreatedEvent（保证事件仅在数据持久化后发出，避免 rollback 不一致）。
    change_processor 路径自带 event_bus 发布（process_event 内），本参数供
    /reindex、手动 API、测试等独立事务路径使用。

    返回创建后的 EntityVersion（含 created_at）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        raise RuntimeError(
            f"world_model.db 不存在 (novel_id={novel_id})，无法创建版本。"
            "请先调用 init_world_model_db 初始化。"
        )
    try:
        conn.execute("BEGIN")
        version = create_version_with_conn(
            conn,
            entity_id=entity_id,
            snapshot=snapshot,
            branch_id=branch_id,
            parent_version_id=parent_version_id,
            change_type=change_type,
            version_id=version_id,
        )
        conn.commit()
        # M2.5-T5：commit 成功后发布事件（避免 publish 后 rollback 的不一致）
        if event_bus is not None:
            from .watcher import EntityVersionCreatedEvent

            event_bus.publish(
                EntityVersionCreatedEvent(
                    novel_id=novel_id,
                    entity_id=version.entity_id,
                    version_id=version.id,
                    branch_id=version.branch_id,
                    version=version.version,
                    change_type=version.change_type,
                )
            )
        return version
    except Exception:
        conn.rollback()  # 硬约束 2：失败 ROLLBACK
        raise
    finally:
        conn.close()


def get_latest_version(
    novel_id: str, entity_id: str, branch_id: str = "main"
) -> EntityVersion | None:
    """获取指定分支下实体的最新版本。无版本返回 None（防御性，硬约束 6）。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM entity_versions "
            "WHERE entity_id=? AND branch_id=? "
            "ORDER BY version DESC LIMIT 1",
            (entity_id, branch_id),
        ).fetchone()
        return _row_to_version(row) if row else None
    except Exception as e:
        logger.error(f"[versioning] get_latest_version 失败: {e}")
        return None
    finally:
        conn.close()


def get_version_history(
    novel_id: str, entity_id: str, branch_id: str = "main"
) -> list[EntityVersion]:
    """获取指定分支下实体的全部版本（按版本号升序）。无版本返回空列表。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM entity_versions "
            "WHERE entity_id=? AND branch_id=? "
            "ORDER BY version ASC",
            (entity_id, branch_id),
        ).fetchall()
        return [_row_to_version(r) for r in rows]
    except Exception as e:
        logger.error(f"[versioning] get_version_history 失败: {e}")
        return []
    finally:
        conn.close()


def get_version(
    novel_id: str, version_id: str
) -> EntityVersion | None:
    """按版本 id 精确查询。无结果返回 None。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM entity_versions WHERE id=?", (version_id,)
        ).fetchone()
        return _row_to_version(row) if row else None
    except Exception as e:
        logger.error(f"[versioning] get_version 失败: {e}")
        return None
    finally:
        conn.close()


# ============================================================
# entity_branches CRUD
# ============================================================


def create_entity_branch(
    novel_id: str,
    entity_id: str,
    name: str,
    parent_branch_id: str | None = None,
    fork_version_id: str | None = None,
    branch_id: str | None = None,
) -> EntityBranch:
    """创建实体级分支（原子事务）。

    - parent_branch_id：父分支 id（通常是 'main' 或另一 entity_branch.id）
    - fork_version_id：分叉点的版本 id（M2.2 branch_resolver 据此解析继承链）
    - branch_id 可选（测试用确定性 id），默认生成 ebr_{uuid12}

    返回创建后的 EntityBranch。
    """
    bid = branch_id or _gen_id("ebr")
    # Pydantic 强校验（硬约束 3）
    entity_branch = EntityBranch(
        id=bid,
        entity_id=entity_id,
        name=name,
        parent_branch_id=parent_branch_id,
        fork_version_id=fork_version_id,
    )

    conn = _get_conn(novel_id)
    if conn is None:
        raise RuntimeError(
            f"world_model.db 不存在 (novel_id={novel_id})，无法创建实体分支。"
        )
    try:
        conn.execute("BEGIN")
        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_version_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                entity_branch.id,
                entity_branch.entity_id,
                entity_branch.name,
                entity_branch.parent_branch_id,
                entity_branch.fork_version_id,
                _now_iso(),
            ),
        )
        conn.commit()
        created = conn.execute(
            "SELECT created_at FROM entity_branches WHERE id=?", (bid,)
        ).fetchone()
        entity_branch = entity_branch.model_copy(
            update={"created_at": created["created_at"]}
        )
        logger.info(
            f"[versioning] 创建实体分支 entity={entity_id} name={name} "
            f"(id={bid}, fork={fork_version_id})"
        )
        return entity_branch
    except sqlite3.IntegrityError as e:
        conn.rollback()  # 硬约束 2：失败 ROLLBACK
        err_msg = str(e).upper()
        if "FOREIGN KEY" in err_msg:
            raise ValueError(f"外键约束失败：{e}") from e
        if "UNIQUE" in err_msg:
            raise ValueError(f"唯一约束失败：{e}") from e
        raise ValueError(f"数据约束失败：{e}") from e
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_entity_branches(
    novel_id: str, entity_id: str
) -> list[EntityBranch]:
    """获取实体的全部分支（按创建时间升序）。无分支返回空列表。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM entity_branches WHERE entity_id=? ORDER BY created_at ASC",
            (entity_id,),
        ).fetchall()
        return [_row_to_branch(r) for r in rows]
    except Exception as e:
        logger.error(f"[versioning] get_entity_branches 失败: {e}")
        return []
    finally:
        conn.close()


def get_entity_branch(
    novel_id: str, branch_id: str
) -> EntityBranch | None:
    """按分支 id 精确查询。无结果返回 None。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM entity_branches WHERE id=?", (branch_id,)
        ).fetchone()
        return _row_to_branch(row) if row else None
    except Exception as e:
        logger.error(f"[versioning] get_entity_branch 失败: {e}")
        return None
    finally:
        conn.close()


# ============================================================
# entity_tags CRUD
# ============================================================


def add_tag(
    novel_id: str,
    entity_id: str,
    tag: str,
    category: str | None = None,
    created_by: str | None = None,
) -> EntityTag:
    """为实体添加标签（原子事务）。

    - category 区分标签类别（identity/faction/location/plot_flag 等）
    - created_by 区分用户手打标签与 Agent 推荐标签
    - 同 (entity_id, tag) 不去重（允许不同 created_by 打同标签，留待 approval 流程处理）

    返回创建后的 EntityTag（含自增 id）。
    """
    # Pydantic 强校验（硬约束 3）
    entity_tag = EntityTag(
        entity_id=entity_id,
        tag=tag,
        category=category,
        created_by=created_by,
    )

    conn = _get_conn(novel_id)
    if conn is None:
        raise RuntimeError(
            f"world_model.db 不存在 (novel_id={novel_id})，无法添加标签。"
        )
    try:
        conn.execute("BEGIN")
        cursor = conn.execute(
            """INSERT INTO entity_tags
               (entity_id, tag, category, created_by, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (
                entity_tag.entity_id,
                entity_tag.tag,
                entity_tag.category,
                entity_tag.created_by,
                _now_iso(),
            ),
        )
        conn.commit()
        tag_id = cursor.lastrowid
        created = conn.execute(
            "SELECT created_at FROM entity_tags WHERE id=?", (tag_id,)
        ).fetchone()
        entity_tag = entity_tag.model_copy(
            update={"id": tag_id, "created_at": created["created_at"]}
        )
        logger.info(
            f"[versioning] 添加标签 entity={entity_id} tag={tag} "
            f"category={category} (id={tag_id})"
        )
        return entity_tag
    except sqlite3.IntegrityError as e:
        conn.rollback()  # 硬约束 2：失败 ROLLBACK
        err_msg = str(e).upper()
        if "FOREIGN KEY" in err_msg:
            raise ValueError(f"外键约束失败：{e}") from e
        if "UNIQUE" in err_msg:
            raise ValueError(f"唯一约束失败：{e}") from e
        raise ValueError(f"数据约束失败：{e}") from e
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_tags(
    novel_id: str, entity_id: str
) -> list[EntityTag]:
    """获取实体的全部标签（按 category 升序、tag 升序）。无标签返回空列表。"""
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM entity_tags WHERE entity_id=? "
            "ORDER BY COALESCE(category, '') ASC, tag ASC",
            (entity_id,),
        ).fetchall()
        return [_row_to_tag(r) for r in rows]
    except Exception as e:
        logger.error(f"[versioning] get_tags 失败: {e}")
        return []
    finally:
        conn.close()


def get_entities_by_tag(
    novel_id: str, tag: str, category: str | None = None
) -> list[str]:
    """按标签反查实体 id 列表（跨实体搜索：所有「背叛者」「北方势力」「禁地」）。

    可选 category 过滤。无匹配返回空列表。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        if category is None:
            rows = conn.execute(
                "SELECT DISTINCT entity_id FROM entity_tags WHERE tag=? "
                "ORDER BY entity_id ASC",
                (tag,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT entity_id FROM entity_tags "
                "WHERE tag=? AND category=? ORDER BY entity_id ASC",
                (tag, category),
            ).fetchall()
        return [r["entity_id"] for r in rows]
    except Exception as e:
        logger.error(f"[versioning] get_entities_by_tag 失败: {e}")
        return []
    finally:
        conn.close()


__all__ = [
    "create_version",
    "create_version_with_conn",
    "get_latest_version",
    "get_version_history",
    "get_version",
    "create_entity_branch",
    "get_entity_branches",
    "get_entity_branch",
    "add_tag",
    "get_tags",
    "get_entities_by_tag",
]

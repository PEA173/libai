"""文件变化 → 实体版本自动生成的编排层（M2.3-T2）。

消费 watcher 发出的 WorldChangeEvent，编排 indexer（索引层）+ versioning（版本层），
完成「修改 Markdown → 世界模型自动产生新版本」的闭环。

职责边界（SOLID 单一职责）：
- 本模块只做「编排」：事件路由 → 解析 → 索引层写入 → snapshot 比对 → 版本层创建 → 事件发布
- 不直接解析 Markdown 语义（复用 parser.parse_markdown_file）
- 不直接写索引表底层 SQL（复用 indexer._upsert_entity/_upsert_event/_upsert_document/_upsert_file_index）
- 不直接写版本表底层 SQL（复用 versioning.create_version_with_conn）
- 不写 Markdown（单向流铁律：SQLite 禁反向覆盖 Markdown）

事务边界（硬约束 2）：
- 同一个 entity 的「索引层写入 + 版本层创建」在同一 SQLite 事务中原子提交
- 通过共享 conn 传给 indexer._upsert_* 和 versioning.create_version_with_conn 实现
- 失败 ROLLBACK，不留脏数据

4 种事件流程：
- created  : 写索引层 → 创建 v1（change_type='create'）
- modified : 写索引层（content_hash 更新）→ 比对 snapshot_hash → 不同则创建新版本（change_type='attribute_change'）
- deleted  : 反查 entity_id → 软删除 entities_index → 清理 file_index → 创建 delete 版本（attributes={'status':'deleted'}）
- moved    : 反查 entity_id → 更新 file_path → 重建 file_index → 不创建版本（content_hash 不变）

M2.5 预留：
- 版本创建成功后发布 EntityVersionCreatedEvent 到 EventBus
- AI Context Layer 订阅此事件触发 Graph update / cache invalidate / context rebuild

硬约束：
- 无 db 时返回 None（硬约束 6）
- 异常向调用方抛有意义错误（硬约束 9）
- JSONB 读写经 Pydantic 强校验（硬约束 3，由 EntitySnapshot/create_version_with_conn 保证）

导入约定（双上下文兼容，与 api.py/versioning.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import init_db, indexer, versioning
from .models import Entity, EntitySnapshot, EntityVersion
from .parser import parse_markdown_file
from .watcher import EventBus, EntityVersionCreatedEvent, WorldChangeEvent
from ..core.paths import get_vault_dir

logger = logging.getLogger(__name__)

# 版本化的 route_type（仅 entities 产生 entity_versions；events/documents 不版本化）
_VERSIONED_ROUTE_TYPES = frozenset({"character", "location", "faction", "item"})

# route_type → entity_id 前缀（无 frontmatter.id 时路径生成用）
_ID_PREFIX = {
    "character": "char",
    "location": "loc",
    "faction": "faction",
    "item": "item",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# 内部辅助函数
# ============================================================


def _classify_route_type(rel_path: str) -> str | None:
    """相对路径 → route_type。复用 indexer._classify_dir 保持一致。

    "02_人物/张三.md" → "character"
    "characters/张三.md" → "character"（支持中文目录名识别）
    "99_未知/x.md" → None
    """
    # watcher 已将路径分隔符统一为正斜杠，用 PurePosixPath 安全取父目录名
    parent_dir = PurePosixPath(rel_path).parent.name
    return indexer._classify_dir(parent_dir)


def _resolve_entity_id(fm: dict, abs_path: Path, route_type: str) -> str:
    """entity_id 解析（用户冻结点 3）。

    - frontmatter.id 优先（存在则直接用，禁止 change_processor 自动改变）
    - 无 id → 基于绝对路径生成确定性 id：f"{prefix}_{md5(posix_path)[:12]}"
    - prefix 取自 _ID_PREFIX[route_type]（默认 char）
    """
    fm_id = fm.get("id")
    if fm_id:
        return str(fm_id)
    prefix = _ID_PREFIX.get(route_type, "char")
    # as_posix() 统一正斜杠，保证跨平台确定性
    path_str = abs_path.as_posix()
    return f"{prefix}_{hashlib.md5(path_str.encode('utf-8')).hexdigest()[:12]}"


def _build_snapshot(fm: dict, route_type: str, abs_path: Path) -> EntitySnapshot:
    """frontmatter → EntitySnapshot（用户冻结点 2）。

    - name = fm.get("name", abs_path.stem)
    - entity_type = fm.get("entity_type", route_type)
    - attributes = frontmatter 除 id/name/entity_type 外全部字段
      （aliases/importance/status/source_chapters 等全进 attributes）

    Pydantic 强校验（EntitySnapshot extra='forbid'，硬约束 3）。
    非法 entity_type 抛 ValidationError（向上传播，硬约束 9）。
    """
    name = fm.get("name", abs_path.stem)
    entity_type = fm.get("entity_type", route_type)
    attributes = {
        k: v for k, v in fm.items() if k not in ("id", "name", "entity_type")
    }
    return EntitySnapshot(name=name, entity_type=entity_type, attributes=attributes)


def _compute_snapshot_hash(snapshot: EntitySnapshot) -> str:
    """snapshot_hash = md5(json.dumps({name, entity_type, attributes}, sort_keys=True))。

    忽略 body（用户冻结点 1）：只改 body 注释/排版不影响 snapshot_hash，
    从而不产生新版本（T4 规则：只改注释不生成版本）。
    """
    payload = {
        "name": snapshot.name,
        "entity_type": snapshot.entity_type,
        "attributes": snapshot.attributes,
    }
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.md5(serialized.encode("utf-8")).hexdigest()


def _get_latest_version_with_conn(
    conn: sqlite3.Connection, entity_id: str, branch_id: str = "main"
) -> tuple[str, str] | None:
    """查最新版本（共享 conn，只读）。

    返回 (version_id, snapshot_hash) 或 None（无版本）。
    snapshot 经 Pydantic 强校验读出（硬约束 3），脏数据返回 None。
    """
    row = conn.execute(
        "SELECT id, snapshot FROM entity_versions "
        "WHERE entity_id=? AND branch_id=? ORDER BY version DESC LIMIT 1",
        (entity_id, branch_id),
    ).fetchone()
    if row is None:
        return None
    try:
        snap_dict = json.loads(row["snapshot"]) if row["snapshot"] else {}
        snap = EntitySnapshot(**snap_dict)  # Pydantic 强校验
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        logger.error(
            f"[change_processor] snapshot 解析失败 version_id={row['id']}: {e}"
        )
        return None
    return row["id"], _compute_snapshot_hash(snap)


def _index_entity_layer(
    conn: sqlite3.Connection,
    fm: dict,
    abs_path: Path,
    route_type: str,
    entity_id: str,
) -> str:
    """写实体索引层（entities_index + file_index），返回 content_hash。

    change_processor 对 entities 路由自己写索引层（支持无 frontmatter.id 的路径生成场景，
    indexer._index_one_file 因 Entity.id pattern 校验无法处理无 id）。
    复用 indexer._upsert_entity / _upsert_file_index / _compute_content_hash。
    """
    content_hash = indexer._compute_content_hash(abs_path)
    entity = Entity(
        id=entity_id,
        entity_type=fm.get("entity_type", route_type),
        name=fm.get("name", abs_path.stem),
        aliases=fm.get("aliases", []) or [],
        branch_id="main",
        file_path=str(abs_path),
        importance=fm.get("importance"),
        status=fm.get("status"),
        content_hash=content_hash,
        parsed_at=_now_iso(),
    )
    indexer._upsert_entity(conn, entity)
    indexer._upsert_file_index(conn, str(abs_path), abs_path.name, entity_id, content_hash)
    return content_hash


# ============================================================
# 4 种事件处理
# ============================================================


def _process_created(
    conn: sqlite3.Connection,
    event: WorldChangeEvent,
    abs_path: Path,
    route_type: str,
) -> EntityVersion | None:
    """created 流程：写索引层 → 创建 v1（change_type='create'）。

    - entities 路由：自己写索引层（支持无 id）+ 创建版本
    - events/documents 路由：复用 indexer._index_one_file + 不创建版本
    """
    if route_type not in _VERSIONED_ROUTE_TYPES:
        # events/documents：复用 _index_one_file（要求 frontmatter 有合法 id）
        status, _ = indexer._index_one_file(conn, abs_path, route_type)
        if status == "error":
            raise ValueError(f"索引失败（可能 frontmatter 缺 id 或校验失败）: {abs_path}")
        return None

    # entities：自己写索引层 + 创建版本
    parsed = parse_markdown_file(abs_path)
    if parsed is None:
        logger.warning(f"[change_processor] 解析失败，跳过: {abs_path}")
        return None
    fm = parsed.frontmatter
    entity_id = _resolve_entity_id(fm, abs_path, route_type)
    _index_entity_layer(conn, fm, abs_path, route_type, entity_id)

    snapshot = _build_snapshot(fm, route_type, abs_path)
    return versioning.create_version_with_conn(
        conn, entity_id, snapshot, change_type="create"
    )


def _process_modified(
    conn: sqlite3.Connection,
    event: WorldChangeEvent,
    abs_path: Path,
    route_type: str,
) -> EntityVersion | None:
    """modified 流程：写索引层（content_hash 更新）→ 比对 snapshot_hash → 条件创建版本。

    - entities 路由：自己写索引层 + 比对 + 条件创建版本
    - events/documents 路由：复用 indexer._index_one_file + 不创建版本

    用户冻结点 4：即使 snapshot 无实质变化，索引层 content_hash 也更新。
    """
    if route_type not in _VERSIONED_ROUTE_TYPES:
        status, _ = indexer._index_one_file(conn, abs_path, route_type)
        if status == "error":
            raise ValueError(f"索引失败: {abs_path}")
        return None

    # entities：写索引层（content_hash 始终更新）
    parsed = parse_markdown_file(abs_path)
    if parsed is None:
        logger.warning(f"[change_processor] 解析失败，跳过: {abs_path}")
        return None
    fm = parsed.frontmatter
    entity_id = _resolve_entity_id(fm, abs_path, route_type)
    _index_entity_layer(conn, fm, abs_path, route_type, entity_id)

    # 比对 snapshot
    new_snapshot = _build_snapshot(fm, route_type, abs_path)
    new_hash = _compute_snapshot_hash(new_snapshot)
    latest = _get_latest_version_with_conn(conn, entity_id)

    if latest is None:
        # 首次见到 modified（异常但容错）→ 当 created 处理
        logger.info(
            f"[change_processor] modified 无历史版本，当 created 处理: {entity_id}"
        )
        return versioning.create_version_with_conn(
            conn, entity_id, new_snapshot, change_type="create"
        )

    parent_version_id, old_hash = latest
    if new_hash == old_hash:
        # 无实质变化（只改 body 注释/排版）→ 不创建版本（T4 规则）
        logger.debug(f"[change_processor] snapshot 无实质变化，跳过版本: {entity_id}")
        return None

    return versioning.create_version_with_conn(
        conn,
        entity_id,
        new_snapshot,
        parent_version_id=parent_version_id,
        change_type="attribute_change",
    )


def _process_deleted(
    conn: sqlite3.Connection,
    event: WorldChangeEvent,
    abs_path: Path,
    route_type: str,
) -> EntityVersion | None:
    """deleted 流程：软删除 + 清理 file_index + 创建 delete 版本。

    用户冻结点 2：文件删除 → index 标记 deleted → 创建 EntityVersion(change_type='delete')
    → 保留历史版本（不删 entity_versions，不物理删 entities_index）。

    entity_id 从 file_index 反查（文件已删，无法读 frontmatter）。
    """
    # 1. 反查 entity_id
    row = conn.execute(
        "SELECT entity_id FROM file_index WHERE file_path=?", (str(abs_path),)
    ).fetchone()
    if row is None:
        # 未索引过的文件被删，无需处理
        return None
    entity_id = row["entity_id"]

    # 2. 清理 file_index（所有 route_type 都清理）
    conn.execute("DELETE FROM file_index WHERE file_path=?", (str(abs_path),))

    if route_type not in _VERSIONED_ROUTE_TYPES:
        # events/documents 不创建 delete 版本（file_index 已清理）
        return None

    # 3. 查 entities_index 取 name/entity_type
    ent_row = conn.execute(
        "SELECT name, entity_type FROM entities_index WHERE id=?", (entity_id,)
    ).fetchone()
    if ent_row is None:
        logger.warning(
            f"[change_processor] deleted 找不到 entities_index 记录: {entity_id}"
        )
        return None

    # 4. 软删除 entities_index（保留行避免 FK 失败，status 标识已删）
    conn.execute(
        "UPDATE entities_index SET status='deleted' WHERE id=?", (entity_id,)
    )

    # 5. 创建 delete 版本
    delete_snapshot = EntitySnapshot(
        name=ent_row["name"],
        entity_type=ent_row["entity_type"],
        attributes={"status": "deleted"},
    )
    latest = _get_latest_version_with_conn(conn, entity_id)
    parent_version_id = latest[0] if latest else None
    return versioning.create_version_with_conn(
        conn,
        entity_id,
        delete_snapshot,
        parent_version_id=parent_version_id,
        change_type="delete",
    )


def _process_moved(
    conn: sqlite3.Connection,
    event: WorldChangeEvent,
    vault_path: Path,
    new_abs_path: Path,
    route_type: str,
) -> EntityVersion | None:
    """moved 流程：更新 file_path，不创建版本（content_hash 不变）。

    - 反查 old_path 的 entity_id + content_hash
    - 无记录 → 退化为 _process_created（new_path 当新文件处理）
    - 更新 entities_index.file_path + 重建 file_index
    """
    old_abs_path = vault_path / event.old_path if event.old_path else new_abs_path
    row = conn.execute(
        "SELECT entity_id, content_hash FROM file_index WHERE file_path=?",
        (str(old_abs_path),),
    ).fetchone()
    if row is None:
        # old_path 未索引过 → 退化为 created
        logger.info(
            f"[change_processor] moved old_path 未索引，退化为 created: {event.old_path}"
        )
        return _process_created(conn, event, new_abs_path, route_type)

    entity_id = row["entity_id"]
    content_hash = row["content_hash"]

    # 更新 entities_index.file_path
    conn.execute(
        "UPDATE entities_index SET file_path=? WHERE id=?",
        (str(new_abs_path), entity_id),
    )
    # 重建 file_index（删旧建新）
    conn.execute("DELETE FROM file_index WHERE file_path=?", (str(old_abs_path),))
    indexer._upsert_file_index(
        conn, str(new_abs_path), new_abs_path.name, entity_id, content_hash or ""
    )
    # moved 不创建版本（content_hash 不变，snapshot 不变）
    return None


def _dispatch_event(
    conn: sqlite3.Connection, event: WorldChangeEvent, vault_path: Path
) -> EntityVersion | None:
    """事件路由：按 event_type 分发到对应处理函数。"""
    route_type = _classify_route_type(event.path)
    if route_type is None:
        return None  # 未知目录跳过

    abs_path = vault_path / event.path
    if event.event_type == "created":
        return _process_created(conn, event, abs_path, route_type)
    if event.event_type == "modified":
        return _process_modified(conn, event, abs_path, route_type)
    if event.event_type == "deleted":
        return _process_deleted(conn, event, abs_path, route_type)
    if event.event_type == "moved":
        return _process_moved(conn, event, vault_path, abs_path, route_type)
    return None


# ============================================================
# 公共 API
# ============================================================


def process_event(
    event: WorldChangeEvent,
    event_bus: EventBus | None = None,
) -> EntityVersion | None:
    """处理单个文件变化事件 → 生成实体版本（可能）。

    返回：
    - 创建了新版本 → EntityVersion
    - 跳过（无实质变化 / moved / 无 db / 未知目录 / 非版本化 route_type）→ None

    异常：
    - Pydantic 校验失败 / 索引失败 / FK 失败 → 抛 ValueError（有意义错误，硬约束 9）
    - 事务失败 → ROLLBACK + 抛

    事务边界（硬约束 2）：单个 event 一个原子事务（索引层 + 版本层同进同出）。
    共享 conn 传给 indexer._upsert_* 和 versioning.create_version_with_conn。

    M2.5 预留：版本创建成功且事务 commit 后，publish EntityVersionCreatedEvent。
    publish 在 commit 后（避免 publish 后 rollback 的不一致）。
    """
    novel_id = event.novel_id
    db_path = init_db.get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None  # 硬约束 6：无 db 返回 None，不抛

    vault_path = get_vault_dir(novel_id)
    conn = sqlite3.connect(str(db_path))
    # 关键：row_factory = sqlite3.Row
    # - versioning.create_version_with_conn 用 row["max_v"] / row["created_at"] 索引，需要 Row
    # - indexer._get_existing_hash 用 row[0]，Row 兼容 tuple 索引
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("BEGIN")
        version = _dispatch_event(conn, event, vault_path)
        conn.commit()
        # 事务提交成功后才 publish（避免 publish 后 rollback 的不一致）
        if version is not None and event_bus is not None:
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
    except Exception as e:
        conn.rollback()  # 硬约束 2：失败 ROLLBACK
        logger.error(
            f"[change_processor] 处理事件失败 {event}: {e}", exc_info=True
        )
        raise  # 硬约束 9：向调用方抛有意义错误
    finally:
        conn.close()


def process_events(
    events: list[WorldChangeEvent],
    event_bus: EventBus | None = None,
) -> list[EntityVersion]:
    """批量处理事件（异常隔离，单事件失败不中断后续）。

    每个 event 独立事务（在 process_event 内）。一个失败 rollback 该事件，
    继续处理下一个。返回成功创建的版本列表（跳过/失败的不含）。

    设计依据：watcher 单次扫描可能产生多个 events（不同 entity），它们之间无事务依赖。
    与 EventBus handler 异常隔离哲学一致（硬约束 9）。
    """
    results: list[EntityVersion] = []
    for event in events:
        try:
            version = process_event(event, event_bus)
            if version is not None:
                results.append(version)
        except Exception as e:
            # 单事件失败用 warning（避免批量导入时日志污染）；系统级异常在 process_event 内用 error
            logger.warning(
                f"[change_processor] 批量处理中单事件失败（已隔离，继续后续）{event}: {e}",
            )
            continue
    return results


__all__ = [
    "process_event",
    "process_events",
]


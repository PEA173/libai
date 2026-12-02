"""世界快照仓储层（M2.8 World Materialization）。

仅负责 snapshot 持久化 / 查询 / 状态更新，不负责：
- 事件监听（WorldSnapshotInvalidator 负责）
- 快照失效规则（WorldSnapshotInvalidator 负责）
- 世界重建（WorldMaterializer 负责）
- projection 计算（WorldMaterializer 负责）

职责边界（SOLID 单一职责）：
- 本模块只做「world_snapshots 表的 CRUD + Pydantic 强校验」
- 不做投影计算（WorldMaterializer 负责）
- 不做快照失效触发（WorldSnapshotInvalidator 订阅 EventBus 负责）

设计原则：
- 快照是不可变的（is_valid 标记失效，不物理删除）
- projection_data 为 dict，入库 JSON 序列化，出库 Pydantic 强校验
- 无 db 时返回 None / 空列表，不抛异常

硬约束：
- JSON 字段用 Pydantic Schema 强校验后落库（硬约束 3）
- 无 db 时返回空值，不抛异常（硬约束 6）
- 异常向调用方抛出有意义错误，不静默失败（硬约束 9）

导入约定（双上下文兼容，与 event_repository.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from . import init_db
from .models import WorldSnapshot

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _gen_id(prefix: str) -> str:
    """生成 {prefix}_{uuid12}（与 event_repository._gen_id 一致）。"""
    import uuid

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


def _row_to_snapshot(row: sqlite3.Row) -> WorldSnapshot:
    """sqlite3.Row → WorldSnapshot（Pydantic 强校验，硬约束 3）。"""
    projection_data = {}
    if row["projection_data"]:
        try:
            projection_data = json.loads(row["projection_data"])
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[world_snapshot_repository] Suppressed: %s", exc)

    return WorldSnapshot(
        id=row["id"],
        novel_id=row["novel_id"],
        branch_id=row["branch_id"],
        chapter=row["chapter"],
        event_cursor=row["event_cursor"],
        projection_data=projection_data,
        content_hash=row["content_hash"],
        parent_snapshot_id=row["parent_snapshot_id"],
        fork_event_cursor=row["fork_event_cursor"],
        is_valid=bool(row["is_valid"]),
        created_at=row["created_at"],
    )


# ============================================================
# Snapshot CRUD
# ============================================================


def create_snapshot(snapshot: WorldSnapshot) -> WorldSnapshot | None:
    """创建世界快照。

    参数：
    - snapshot: WorldSnapshot（Pydantic 强校验）

    返回：
    - WorldSnapshot: 成功创建的快照（含 generated id + created_at）
    - None: db 不存在

    硬约束 3：projection_data 通过 Pydantic dict 校验后 JSON 序列化落库。
    """
    conn = _get_conn(snapshot.novel_id)
    if conn is None:
        logger.warning(
            f"[wsn_repo] db 不存在 novel_id={snapshot.novel_id}"
        )
        return None

    snapshot_id = snapshot.id if snapshot.id else _gen_id("wsn")
    now = _now_iso()

    try:
        conn.execute(
            """INSERT INTO world_snapshots
               (id, novel_id, branch_id, chapter, event_cursor,
                projection_data, content_hash, parent_snapshot_id,
                fork_event_cursor, is_valid, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snapshot_id,
                snapshot.novel_id,
                snapshot.branch_id,
                snapshot.chapter,
                snapshot.event_cursor,
                json.dumps(snapshot.projection_data, ensure_ascii=False),
                snapshot.content_hash,
                snapshot.parent_snapshot_id,
                snapshot.fork_event_cursor,
                1 if snapshot.is_valid else 0,
                now,
            ),
        )
        conn.commit()

        result = WorldSnapshot(
            id=snapshot_id,
            novel_id=snapshot.novel_id,
            branch_id=snapshot.branch_id,
            chapter=snapshot.chapter,
            event_cursor=snapshot.event_cursor,
            projection_data=snapshot.projection_data,
            content_hash=snapshot.content_hash,
            parent_snapshot_id=snapshot.parent_snapshot_id,
            fork_event_cursor=snapshot.fork_event_cursor,
            is_valid=snapshot.is_valid,
            created_at=now,
        )

        logger.info(
            f"[wsn_repo] 创建快照 {snapshot_id} "
            f"novel={snapshot.novel_id} branch={snapshot.branch_id} "
            f"chapter={snapshot.chapter} cursor={snapshot.event_cursor}"
        )
        return result

    except Exception:
        conn.rollback()
        logger.error(
            f"[wsn_repo] 创建快照失败 novel={snapshot.novel_id}",
            exc_info=True,
        )
        raise
    finally:
        conn.close()


def get_latest_valid_snapshot(
    novel_id: str,
    branch_id: str,
    chapter: int,
    requested_cursor: int,
) -> WorldSnapshot | None:
    """查询最近可用快照（基线语义）。

    命中规则（M2.8 v1.2 Step 2 — 基线语义修正）：
    - is_valid = 1
    - event_cursor <= requested_cursor（快照必须是不超过请求 cursor 的基线）

    返回 event_cursor 最大的快照（DESC LIMIT 1）。

    设计原因：
    - Materializer 从 snapshot baseline 出发做增量重放
    - snapshot 是起点（cursor=100），不是终点（cursor=200）
    - 因此需要 <= requested_cursor 找最近基线

    参数：
    - novel_id: 小说 id
    - branch_id: 分支 id
    - chapter: 章节编号
    - requested_cursor: 请求的 event_sequence

    返回：
    - WorldSnapshot: 命中（event_cursor <= requested_cursor 的最大值）
    - None: 未命中或 db 不存在
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return None

    try:
        row = conn.execute(
            """SELECT * FROM world_snapshots
               WHERE novel_id = ?
                 AND branch_id = ?
                 AND chapter = ?
                 AND is_valid = 1
                 AND event_cursor <= ?
               ORDER BY event_cursor DESC
               LIMIT 1""",
            (novel_id, branch_id, chapter, requested_cursor),
        ).fetchone()

        if row is None:
            logger.debug(
                f"[wsn_repo] 未命中快照 novel={novel_id} "
                f"branch={branch_id} chapter={chapter} req_cursor={requested_cursor}"
            )
            return None

        return _row_to_snapshot(row)

    finally:
        conn.close()


def clone_snapshot(
    parent_snapshot: WorldSnapshot,
    novel_id: str,
    child_branch_id: str,
) -> WorldSnapshot | None:
    """将父快照复制为子分支基线（M2.8 v1.2 Step 3）。

    复制字段：projection_data, content_hash, chapter
    更新字段：id（新生成）, branch_id, parent_snapshot_id, is_valid
    event_cursor 设为 0：子分支 event_sequence 从 1 开始，需从 seq=1 重放全部子事件。

    使用场景：子分支首次 materialize 时继承父分支的 fork 点世界状态。

    参数：
    - parent_snapshot: 父分支在 fork 点的有效快照
    - novel_id: 小说 id
    - child_branch_id: 子分支 id

    返回：
    - WorldSnapshot: 克隆后的子分支快照
    - None: db 不存在或写入失败
    """
    import copy

    new_id = _gen_id("wsn")
    cloned = WorldSnapshot(
        id=new_id,
        novel_id=novel_id,
        branch_id=child_branch_id,
        chapter=parent_snapshot.chapter,
        event_cursor=0,  # 子分支 event_sequence 从 1 开始，cursor=0 确保重放全部子事件
        projection_data=copy.deepcopy(parent_snapshot.projection_data),
        content_hash=parent_snapshot.content_hash,
        parent_snapshot_id=parent_snapshot.id,
        is_valid=True,
    )

    result = create_snapshot(cloned)
    if result is None:
        logger.warning(
            f"[wsn_repo] clone_snapshot 失败 novel={novel_id} "
            f"parent={parent_snapshot.id} child_branch={child_branch_id}"
        )
        return None

    logger.info(
        f"[wsn_repo] clone_snapshot {parent_snapshot.id} → {new_id} "
        f"novel={novel_id} child_branch={child_branch_id} "
        f"cursor=0 (parent_cursor={parent_snapshot.event_cursor})"
    )
    return result


def invalidate_snapshots(
    novel_id: str,
    branch_id: str,
    from_cursor: int,
) -> int:
    """标记快照失效。

    规则：event_cursor >= from_cursor 的快照标记为 is_valid=0。

    使用场景：新事件创建后，所有游标 >= 新事件 sequence 的快照失效。

    参数：
    - novel_id: 小说 id
    - branch_id: 分支 id
    - from_cursor: 失效起始 event_sequence

    返回：
    - int: 失效的快照数量
    - 0: db 不存在或无快照需失效
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return 0

    try:
        cursor = conn.execute(
            """UPDATE world_snapshots
               SET is_valid = 0
               WHERE novel_id = ?
                 AND branch_id = ?
                 AND is_valid = 1
                 AND event_cursor >= ?""",
            (novel_id, branch_id, from_cursor),
        )
        conn.commit()
        affected = cursor.rowcount

        if affected > 0:
            logger.info(
                f"[wsn_repo] 失效 {affected} 个快照 "
                f"novel={novel_id} branch={branch_id} from_cursor={from_cursor}"
            )

        return affected

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_parent_snapshot(
    branch_id: str,
    fork_event_cursor: int,
    novel_id: str,
    parent_branch_id: str = "main",
) -> WorldSnapshot | None:
    """查询分支继承的父快照。

    用于 what_if 分支创建时继承主分支的世界状态。

    规则：
    - 在主分支（parent_branch_id）中查找
    - event_cursor <= fork_event_cursor（分叉点之前的最新快照）
    - is_valid = 1

    参数：
    - branch_id: 子分支 id（日志用）
    - fork_event_cursor: 分叉点的 event_sequence
    - novel_id: 小说 id
    - parent_branch_id: 父分支 id，默认 "main"

    返回：
    - WorldSnapshot: 父快照
    - None: 未找到或 db 不存在
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return None

    try:
        row = conn.execute(
            """SELECT * FROM world_snapshots
               WHERE novel_id = ?
                 AND branch_id = ?
                 AND is_valid = 1
                 AND event_cursor <= ?
               ORDER BY event_cursor DESC
               LIMIT 1""",
            (novel_id, parent_branch_id, fork_event_cursor),
        ).fetchone()

        if row is None:
            logger.debug(
                f"[wsn_repo] 未找到父快照 novel={novel_id} "
                f"parent_branch={parent_branch_id} fork_cursor={fork_event_cursor}"
            )
            return None

        logger.info(
            f"[wsn_repo] 找到父快照 {row['id']} "
            f"parent_branch={parent_branch_id} cursor={row['event_cursor']} "
            f"fork_cursor={fork_event_cursor}"
        )
        return _row_to_snapshot(row)

    finally:
        conn.close()
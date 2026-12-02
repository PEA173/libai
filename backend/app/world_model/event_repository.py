"""事件仓储层（M2.6 Event Timeline Model）。

提供 events / event_impacts 两张表的原子 CRUD。

职责边界（SOLID 单一职责）：
- 本模块只做「事件数据的 CRUD + Pydantic 强校验」
- 不做投影计算（ImpactResolver 负责）
- 不做时间线构建（TimelineBuilder 负责）
- 不做缓存失效（通过 EventBus 发布 EventCreatedEvent，订阅者负责）

设计原则：
- Event 不可变：创建后不可修改，不可 DELETE。修正通过新事件 + supersedes_event_id。
- 原子事务：create_event 同时写 events + event_impacts，失败 ROLLBACK。
- Tombstone 模式：status 枚举（active/superseded/deleted），supersede 通过新事件。

硬约束：
- 多表写操作原子事务，失败 ROLLBACK（硬约束 2）
- JSON 字段用 Pydantic Schema 强校验后落库（硬约束 3）
- 无 db 时返回空列表，不抛异常（硬约束 6）
- 异常向调用方抛出有意义错误，不静默失败（硬约束 9）

导入约定（双上下文兼容，与 versioning.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from . import init_db
from .models import EventCreate, EventImpact, EventImpactCreate, StoryPosition, TimelineEvent

logger = logging.getLogger(__name__)


# ============================================================
# M2.7 EventRange（事件范围过滤器）
# ============================================================


@dataclass(frozen=True)
class EventRange:
    """事件范围过滤器（M2.7 — 替代硬编码 WHERE chapter <= N）。

    不嵌入 chapter 语义，由 StoryPositionComparator 比较。
    未来可扩展：year_range, timeline_id, flashback_depth, parallel_world_id。

    start_position=None → 最早事件
    end_position=None → 最晚事件
    """

    start_position: Optional[StoryPosition] = None
    end_position: Optional[StoryPosition] = None
    branch_id: str = "main"
    status: str = "active"


# ============================================================
# StoryPositionComparator（纯函数，无 IO）
# ============================================================


class StoryPositionComparator:
    """故事位置比较器（M2.7 — 纯函数，无 IO）。

    排序规则：chapter_id → scene_id → sequence。
    不嵌入 repository SQL，避免硬编码 chapter 语义。
    未来扩展（year, timeline_id, flashback_depth）不修改此比较器签名。
    """

    @staticmethod
    def compare(a: StoryPosition, b: StoryPosition) -> int:
        """返回 -1 / 0 / 1（同 cmp 语义）。

        a < b → -1
        a == b → 0
        a > b → 1
        """
        for field in ("chapter_id", "scene_id", "sequence"):
            va = getattr(a, field, 0)
            vb = getattr(b, field, 0)
            if va < vb:
                return -1
            if va > vb:
                return 1
        return 0

    @staticmethod
    def less_than(a: StoryPosition, b: StoryPosition) -> bool:
        """a < b"""
        return StoryPositionComparator.compare(a, b) < 0

    @staticmethod
    def less_or_equal(a: StoryPosition, b: StoryPosition) -> bool:
        """a <= b"""
        return StoryPositionComparator.compare(a, b) <= 0

    @staticmethod
    def greater_than(a: StoryPosition, b: StoryPosition) -> bool:
        """a > b"""
        return StoryPositionComparator.compare(a, b) > 0

    @staticmethod
    def greater_or_equal(a: StoryPosition, b: StoryPosition) -> bool:
        """a >= b"""
        return StoryPositionComparator.compare(a, b) >= 0

    @staticmethod
    def equal(a: StoryPosition, b: StoryPosition) -> bool:
        """a == b"""
        return StoryPositionComparator.compare(a, b) == 0


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _gen_id(prefix: str) -> str:
    """生成 {prefix}_{uuid12}（与 versioning._gen_id 一致）。"""
    import uuid

    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _get_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 连接。db 缺失或无 events 表返回 None（防御性，硬约束 6）。"""
    db_path = init_db.get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    try:
        has_events = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'"
        ).fetchone() is not None
    except sqlite3.Error:
        has_events = False
    if not has_events:
        conn.close()
        logger.warning(f"[event_repository] {db_path} 无 events 表（空库），返回 None")
        return None
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _row_to_event(row: sqlite3.Row) -> TimelineEvent:
    """sqlite3.Row → TimelineEvent（Pydantic 强校验，硬约束 3）。"""
    story_position = None
    if row["story_position"]:
        try:
            story_position = json.loads(row["story_position"])
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[EventRepo] Suppressed: %s", exc)

    metadata = {}
    if row["metadata"]:
        try:
            metadata = json.loads(row["metadata"])
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[EventRepo] Suppressed: %s", exc)

    return TimelineEvent(
        id=row["id"],
        novel_id=row["novel_id"],
        branch_id=row["branch_id"],
        event_type=row["event_type"],
        occurred_at=row["occurred_at"],
        story_position=story_position,
        description=row["description"],
        parent_event_id=row["parent_event_id"],
        supersedes_event_id=row["supersedes_event_id"],
        status=row["status"],
        metadata=metadata,
        created_at=row["created_at"],
        event_sequence=row["event_sequence"] if "event_sequence" in row.keys() else None,
    )


def _row_to_impact(row: sqlite3.Row) -> EventImpact:
    """sqlite3.Row → EventImpact（Pydantic 强校验，硬约束 3）。"""
    before_state = None
    if row["before_state"]:
        try:
            before_state = json.loads(row["before_state"])
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[EventRepo] Suppressed: %s", exc)

    after_state = None
    if row["after_state"]:
        try:
            after_state = json.loads(row["after_state"])
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[EventRepo] Suppressed: %s", exc)

    return EventImpact(
        id=row["id"],
        event_id=row["event_id"],
        target_type=row["target_type"],
        target_id=row["target_id"],
        impact_type=row["impact_type"],
        before_state=before_state,
        after_state=after_state,
        description=row["description"] or "",
        created_at=row["created_at"],
    )


# ============================================================
# Event CRUD
# ============================================================


def create_event(
    novel_id: str,
    event: EventCreate,
    event_bus=None,
) -> TimelineEvent | None:
    """创建事件（原子事务：events + event_impacts 同时写入）。

    参数：
    - novel_id: 小说 id
    - event: EventCreate（Pydantic 强校验）
    - event_bus: 可选 EventBus 实例，commit 后发布 EventCreatedEvent

    返回：
    - TimelineEvent: 成功创建的事件（含 impacts）
    - None: db 不存在

    硬约束 2：events + event_impacts 在一个事务中写入，失败 ROLLBACK。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        logger.warning(f"[event_repo] db 不存在 novel_id={novel_id}")
        return None

    event_id = _gen_id("evt")
    now = _now_iso()

    try:
        # BEGIN IMMEDIATE：获取写锁，防止并发 MAX+1 冲突
        conn.execute("BEGIN IMMEDIATE")

        # 计算 event_sequence（分支内单调递增）
        row = conn.execute(
            """SELECT COALESCE(MAX(event_sequence), 0) + 1 AS next_seq
               FROM events WHERE novel_id = ? AND branch_id = ?""",
            (novel_id, event.branch_id),
        ).fetchone()
        next_sequence = row["next_seq"]

        # 1. 写入 events
        conn.execute(
            """INSERT INTO events (id, novel_id, branch_id, event_type,
               occurred_at, story_position, description, parent_event_id,
               status, metadata, event_sequence, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)""",
            (
                event_id,
                novel_id,
                event.branch_id,
                event.event_type,
                event.occurred_at,
                json.dumps(event.story_position) if event.story_position else None,
                event.description,
                event.parent_event_id,
                json.dumps({}),
                next_sequence,
                now,
            ),
        )

        # 2. 写入 event_impacts
        impacts: list[EventImpact] = []
        for imp in event.impacts:
            impact_id = _gen_id("eim")
            conn.execute(
                """INSERT INTO event_impacts (id, event_id, target_type,
                   target_id, impact_type, before_state, after_state,
                   description, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    impact_id,
                    event_id,
                    imp.target_type,
                    imp.target_id,
                    imp.impact_type,
                    json.dumps(imp.before_state) if imp.before_state else None,
                    json.dumps(imp.after_state) if imp.after_state else None,
                    imp.description,
                    now,
                ),
            )
            impacts.append(
                EventImpact(
                    id=impact_id,
                    event_id=event_id,
                    target_type=imp.target_type,
                    target_id=imp.target_id,
                    impact_type=imp.impact_type,
                    before_state=imp.before_state,
                    after_state=imp.after_state,
                    description=imp.description,
                    created_at=now,
                )
            )

        conn.commit()

        result = TimelineEvent(
            id=event_id,
            novel_id=novel_id,
            branch_id=event.branch_id,
            event_type=event.event_type,
            occurred_at=event.occurred_at,
            story_position=event.story_position,
            description=event.description,
            parent_event_id=event.parent_event_id,
            supersedes_event_id=None,
            status="active",
            metadata={},
            created_at=now,
            event_sequence=next_sequence,
        )

        # 发布事件（commit 成功后）
        if event_bus is not None:
            try:
                from .watcher import EventCreatedEvent

                event_bus.publish(
                    EventCreatedEvent(
                        novel_id=novel_id,
                        event_id=event_id,
                        branch_id=event.branch_id,
                        event_type=event.event_type,
                        event_sequence=next_sequence,
                    )
                )
            except Exception as e:
                logger.error(
                    f"[event_repo] 发布 EventCreatedEvent 失败: {e}",
                    exc_info=True,
                )

        logger.info(
            f"[event_repo] 创建事件 {event_id} type={event.event_type} "
            f"novel={novel_id} impacts={len(impacts)}"
        )
        return result

    except Exception:
        conn.rollback()
        logger.error(
            f"[event_repo] 创建事件失败 novel={novel_id} type={event.event_type}",
            exc_info=True,
        )
        raise
    finally:
        conn.close()


def get_event(novel_id: str, event_id: str) -> TimelineEvent | None:
    """获取单个事件（含 impacts）。

    返回 None 如果 db 不存在或事件不存在。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return None

    try:
        row = conn.execute(
            "SELECT * FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_event(row)
    finally:
        conn.close()


def get_events(
    novel_id: str,
    *,
    branch_id: str = "main",
    status: Optional[str] = "active",
    limit: int = 100,
    offset: int = 0,
) -> list[TimelineEvent]:
    """获取事件列表（按 story_position 排序）。

    参数：
    - novel_id: 小说 id
    - branch_id: 分支 id
    - status: 事件状态过滤（None = 全部）
    - limit/offset: 分页

    返回空列表如果 db 不存在。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        if status is not None:
            rows = conn.execute(
                """SELECT * FROM events
                   WHERE novel_id = ? AND branch_id = ? AND status = ?
                   ORDER BY story_position ASC, created_at ASC
                   LIMIT ? OFFSET ?""",
                (novel_id, branch_id, status, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM events
                   WHERE novel_id = ? AND branch_id = ?
                   ORDER BY story_position ASC, created_at ASC
                   LIMIT ? OFFSET ?""",
                (novel_id, branch_id, limit, offset),
            ).fetchall()
        return [_row_to_event(r) for r in rows]
    finally:
        conn.close()


def get_events_at_chapter(
    novel_id: str,
    *,
    branch_id: str = "main",
    chapter: int,
    limit: int = 100,
) -> list[TimelineEvent]:
    """获取指定章节的事件（story_position 按 chapter_id 过滤）。

    用于 TimelineBuilder 按章节构建时间线。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        # 用 LIKE 匹配 story_position JSON 中的 chapter_id
        rows = conn.execute(
            """SELECT * FROM events
               WHERE novel_id = ? AND branch_id = ? AND status = 'active'
                 AND story_position LIKE ?
               ORDER BY story_position ASC
               LIMIT ?""",
            (novel_id, branch_id, f'%"chapter_id": {chapter}%', limit),
        ).fetchall()
        return [_row_to_event(r) for r in rows]
    finally:
        conn.close()


def get_event_impacts(novel_id: str, event_id: str) -> list[EventImpact]:
    """获取事件的所有影响。

    返回空列表如果 db 不存在或事件无影响。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        rows = conn.execute(
            "SELECT * FROM event_impacts WHERE event_id = ? ORDER BY created_at ASC",
            (event_id,),
        ).fetchall()
        return [_row_to_impact(r) for r in rows]
    finally:
        conn.close()


def get_events_with_impacts(
    novel_id: str,
    *,
    branch_id: str = "main",
    status: Optional[str] = "active",
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    """获取事件列表（含 impacts 子列表）。

    一次性查询 events + event_impacts，避免 N+1 查询问题。
    返回 dict 列表（含 'impacts' 键），供 TimelineBuilder 直接消费。

    返回空列表如果 db 不存在。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        if status is not None:
            event_rows = conn.execute(
                """SELECT * FROM events
                   WHERE novel_id = ? AND branch_id = ? AND status = ?
                   ORDER BY story_position ASC, created_at ASC
                   LIMIT ? OFFSET ?""",
                (novel_id, branch_id, status, limit, offset),
            ).fetchall()
        else:
            event_rows = conn.execute(
                """SELECT * FROM events
                   WHERE novel_id = ? AND branch_id = ?
                   ORDER BY story_position ASC, created_at ASC
                   LIMIT ? OFFSET ?""",
                (novel_id, branch_id, limit, offset),
            ).fetchall()

        if not event_rows:
            return []

        # 批量查询所有 impacts
        event_ids = [r["id"] for r in event_rows]
        placeholders = ",".join("?" for _ in event_ids)
        impact_rows = conn.execute(
            f"SELECT * FROM event_impacts WHERE event_id IN ({placeholders}) ORDER BY created_at ASC",
            event_ids,
        ).fetchall()

        # 按 event_id 分组
        impacts_by_event: dict[str, list[dict]] = {}
        for ir in impact_rows:
            impacts_by_event.setdefault(ir["event_id"], []).append(dict(ir))

        # 组装结果
        result: list[dict] = []
        for er in event_rows:
            event_dict = dict(er)
            event_dict["impacts"] = impacts_by_event.get(er["id"], [])
            result.append(event_dict)

        return result
    finally:
        conn.close()


def get_branch_events(
    novel_id: str,
    branch_id: str = "main",
    *,
    include_ancestor_events: bool = True,
    limit: int = 200,
) -> list[dict]:
    """获取分支的事件序列（含祖先事件继承）。

    若 include_ancestor_events=True（默认）：
    返回 main 分支在 fork 点之前的事件 + 当前分支的事件。
    这样 what_if 分支的上下文仍然包含祖先历史。

    若 include_ancestor_events=False：
    仅返回当前分支的事件（用于隔离模拟）。

    返回 dict 列表（含 impacts），供 TimelineBuilder 消费。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    if branch_id == "main" or not include_ancestor_events:
        # 主分支或不需要祖先事件：直接查询当前分支
        return get_events_with_impacts(
            novel_id, branch_id=branch_id, status="active", limit=limit
        )

    try:
        # 1. 查询当前分支的事件
        branch_events = get_events_with_impacts(
            novel_id, branch_id=branch_id, status="active", limit=limit
        )

        # 2. 找到当前分支最早事件的 parent_event_id（fork 点）
        if not branch_events:
            return []

        fork_event_id = None
        for evt in branch_events:
            if evt.get("parent_event_id"):
                fork_event_id = evt["parent_event_id"]
                break

        if fork_event_id is None:
            # 没有 fork 点，可能是独立分支
            return branch_events

        # 3. 递归查询 main 分支上的祖先链
        ancestor_events: list[dict] = []
        current_id = fork_event_id
        while current_id and len(ancestor_events) < limit:
            ancestor_row = conn.execute(
                "SELECT * FROM events WHERE id = ? AND status = 'active'",
                (current_id,),
            ).fetchone()
            if ancestor_row is None:
                break
            ancestor_dict = dict(ancestor_row)
            # 查询该祖先事件的 impacts
            impact_rows = conn.execute(
                "SELECT * FROM event_impacts WHERE event_id = ? ORDER BY created_at ASC",
                (current_id,),
            ).fetchall()
            ancestor_dict["impacts"] = [dict(ir) for ir in impact_rows]
            ancestor_events.append(ancestor_dict)
            current_id = ancestor_dict.get("parent_event_id")

        # 4. 合并：祖先事件（时间顺序） + 分支事件
        ancestor_events.reverse()  # 从最早到最新
        return ancestor_events + branch_events

    finally:
        conn.close()


def supersede_event(
    novel_id: str,
    old_event_id: str,
    new_event: EventCreate,
    event_bus=None,
) -> TimelineEvent | None:
    """用新事件修正旧事件（Tombstone 模式）。

    1. 将旧事件 status 设为 'superseded'
    2. 创建新事件，supersedes_event_id 指向旧事件
    3. 原子事务

    旧事件不可删除，仅标记为被取代。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return None

    new_event_id = _gen_id("evt")
    now = _now_iso()

    try:
        conn.execute("BEGIN IMMEDIATE")

        # 计算 event_sequence（分支内单调递增）
        row = conn.execute(
            """SELECT COALESCE(MAX(event_sequence), 0) + 1 AS next_seq
               FROM events WHERE novel_id = ? AND branch_id = ?""",
            (novel_id, new_event.branch_id),
        ).fetchone()
        next_sequence = row["next_seq"]

        # 1. 标记旧事件为 superseded
        conn.execute(
            "UPDATE events SET status = 'superseded' WHERE id = ? AND status = 'active'",
            (old_event_id,),
        )

        # 2. 创建新事件
        conn.execute(
            """INSERT INTO events (id, novel_id, branch_id, event_type,
               occurred_at, story_position, description, parent_event_id,
               supersedes_event_id, status, metadata, event_sequence, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)""",
            (
                new_event_id,
                novel_id,
                new_event.branch_id,
                new_event.event_type,
                new_event.occurred_at,
                json.dumps(new_event.story_position) if new_event.story_position else None,
                new_event.description,
                new_event.parent_event_id,
                old_event_id,
                json.dumps({}),
                next_sequence,
                now,
            ),
        )

        # 3. 写入新 impacts
        for imp in new_event.impacts:
            impact_id = _gen_id("eim")
            conn.execute(
                """INSERT INTO event_impacts (id, event_id, target_type,
                   target_id, impact_type, before_state, after_state,
                   description, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    impact_id,
                    new_event_id,
                    imp.target_type,
                    imp.target_id,
                    imp.impact_type,
                    json.dumps(imp.before_state) if imp.before_state else None,
                    json.dumps(imp.after_state) if imp.after_state else None,
                    imp.description,
                    now,
                ),
            )

        conn.commit()

        result = TimelineEvent(
            id=new_event_id,
            novel_id=novel_id,
            branch_id=new_event.branch_id,
            event_type=new_event.event_type,
            occurred_at=new_event.occurred_at,
            story_position=new_event.story_position,
            description=new_event.description,
            parent_event_id=new_event.parent_event_id,
            supersedes_event_id=old_event_id,
            status="active",
            metadata={},
            created_at=now,
            event_sequence=next_sequence,
        )

        if event_bus is not None:
            try:
                from .watcher import EventCreatedEvent

                event_bus.publish(
                    EventCreatedEvent(
                        novel_id=novel_id,
                        event_id=new_event_id,
                        branch_id=new_event.branch_id,
                        event_type=new_event.event_type,
                        event_sequence=next_sequence,
                    )
                )
            except Exception as e:
                logger.error(
                    f"[event_repo] 发布 EventCreatedEvent 失败: {e}",
                    exc_info=True,
                )

        logger.info(
            f"[event_repo] 修正事件 {old_event_id} → {new_event_id}"
        )
        return result

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def tombstone_event(novel_id: str, event_id: str) -> bool:
    """逻辑删除事件（status = 'deleted'）。

    不可物理 DELETE。Tombstone 保留历史，不破坏因果链。
    返回 True 如果成功，False 如果事件不存在。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return False

    try:
        conn.execute("BEGIN")
        cursor = conn.execute(
            "UPDATE events SET status = 'deleted' WHERE id = ? AND status = 'active'",
            (event_id,),
        )
        conn.commit()
        affected = cursor.rowcount
        if affected:
            logger.info(f"[event_repo] 逻辑删除事件 {event_id}")
        return affected > 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_event_chain(
    novel_id: str,
    event_id: str,
    *,
    direction: str = "forward",
    max_depth: int = 20,
) -> list[TimelineEvent]:
    """获取事件链（parent_event_id 链）。

    参数：
    - direction: 'forward'（从当前事件向前追溯）或 'backward'（从当前事件向后追溯）
    - max_depth: 最大追溯深度（防无限循环）

    用于构建因果链。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        chain: list[TimelineEvent] = []
        current_id = event_id
        depth = 0

        while current_id and depth < max_depth:
            row = conn.execute(
                "SELECT * FROM events WHERE id = ? AND status = 'active'",
                (current_id,),
            ).fetchone()
            if row is None:
                break

            event = _row_to_event(row)
            chain.append(event)

            if direction == "forward":
                current_id = event.parent_event_id
            else:
                # 向后追溯：找 parent_event_id 指向当前事件的事件
                child_row = conn.execute(
                    "SELECT id FROM events WHERE parent_event_id = ? AND status = 'active' LIMIT 1",
                    (current_id,),
                ).fetchone()
                current_id = child_row["id"] if child_row else None

            depth += 1

        return chain
    finally:
        conn.close()


# ============================================================
# M2.7 EventRange 查询
# ============================================================


def get_events_in_range(
    novel_id: str,
    event_range: EventRange,
    limit: int = 500,
) -> list[dict]:
    """按 EventRange 获取事件（含 impacts）。

    按 story_position 排序。start_position 不传 = 最早，end_position 不传 = 最晚。
    内部用 StoryPositionComparator 比较，不硬编码 chapter 语义。

    返回空列表如果 db 不存在。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        # 1. 查询所有匹配分支和状态的事件
        event_rows = conn.execute(
            """SELECT * FROM events
               WHERE novel_id = ? AND branch_id = ? AND status = ?
               ORDER BY story_position ASC, created_at ASC
               LIMIT ?""",
            (novel_id, event_range.branch_id, event_range.status, limit),
        ).fetchall()

        if not event_rows:
            return []

        # 2. Python 端按 story_position 范围过滤（使用 Comparator，不硬编码 SQL）
        filtered: list[sqlite3.Row] = []
        for er in event_rows:
            sp_raw = er["story_position"]
            if sp_raw:
                try:
                    sp_dict = json.loads(sp_raw)
                    sp = StoryPosition(**sp_dict)
                except (json.JSONDecodeError, TypeError, ValueError):
                    # 解析失败 → 视为无 story_position，保留
                    filtered.append(er)
                    continue

                # 检查 start_position 约束
                if event_range.start_position is not None:
                    if StoryPositionComparator.less_than(sp, event_range.start_position):
                        continue

                # 检查 end_position 约束
                # 语义：end_position 仅指定 chapter_id（scene_id=0, sequence=0）时，
                # 视为"包含该章节所有事件"，即只比较 chapter_id。
                if event_range.end_position is not None:
                    ep = event_range.end_position
                    if ep.scene_id == 0 and ep.sequence == 0:
                        # 仅 chapter 级过滤：sp.chapter_id > ep.chapter_id → 排除
                        if sp.chapter_id > ep.chapter_id:
                            continue
                    else:
                        if StoryPositionComparator.greater_than(sp, ep):
                            continue

                filtered.append(er)
            else:
                # 无 story_position → 无条件保留（兼容旧数据）
                filtered.append(er)

        if not filtered:
            return []

        # 3. 批量查询所有 impacts
        event_ids = [r["id"] for r in filtered]
        placeholders = ",".join("?" for _ in event_ids)
        impact_rows = conn.execute(
            f"SELECT * FROM event_impacts WHERE event_id IN ({placeholders}) ORDER BY created_at ASC",
            event_ids,
        ).fetchall()

        # 4. 按 event_id 分组
        impacts_by_event: dict[str, list[dict]] = {}
        for ir in impact_rows:
            impacts_by_event.setdefault(ir["event_id"], []).append(dict(ir))

        # 5. 组装结果
        result: list[dict] = []
        for er in filtered:
            event_dict = dict(er)
            event_dict["impacts"] = impacts_by_event.get(er["id"], [])
            result.append(event_dict)

        return result
    finally:
        conn.close()


def get_events_by_sequence(
    novel_id: str,
    branch_id: str,
    from_sequence: int,
    to_sequence: int,
) -> list[TimelineEvent]:
    """按 event_sequence 范围查询事件（M2.8 增量 Materialization 专用）。

    与 get_events_in_range() 区别：
    - get_events_in_range: 基于 story_position 过滤（叙事排序）
    - get_events_by_sequence: 基于 event_sequence 过滤（Materialization cursor）

    参数：
    - from_sequence: 起始 event_sequence（含）
    - to_sequence: 结束 event_sequence（含）

    返回空列表如果 db 不存在或无匹配事件。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        rows = conn.execute(
            """SELECT * FROM events
               WHERE novel_id = ? AND branch_id = ? AND status = 'active'
                 AND event_sequence >= ? AND event_sequence <= ?
               ORDER BY event_sequence ASC""",
            (novel_id, branch_id, from_sequence, to_sequence),
        ).fetchall()
        return [_row_to_event(r) for r in rows]
    finally:
        conn.close()


def get_events_by_sequence_with_impacts(
    novel_id: str,
    branch_id: str,
    from_sequence: int,
    to_sequence: int,
) -> list[dict]:
    """按 event_sequence 范围查询事件（含 impacts，M2.8 增量 Materialization 专用）。

    与 get_events_by_sequence() 区别：
    - get_events_by_sequence: 返回 TimelineEvent 对象（无 impacts）
    - get_events_by_sequence_with_impacts: 返回 dict 列表（含 'impacts' 键），供 ImpactResolver 直接消费

    一次性查询 events + event_impacts，避免 N+1 查询。
    返回空列表如果 db 不存在或无匹配事件。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []

    try:
        event_rows = conn.execute(
            """SELECT * FROM events
               WHERE novel_id = ? AND branch_id = ? AND status = 'active'
                 AND event_sequence >= ? AND event_sequence <= ?
               ORDER BY event_sequence ASC""",
            (novel_id, branch_id, from_sequence, to_sequence),
        ).fetchall()

        if not event_rows:
            return []

        # 批量查询所有 impacts
        event_ids = [r["id"] for r in event_rows]
        placeholders = ",".join("?" for _ in event_ids)
        impact_rows = conn.execute(
            f"SELECT * FROM event_impacts WHERE event_id IN ({placeholders}) ORDER BY created_at ASC",
            event_ids,
        ).fetchall()

        # 按 event_id 分组
        impacts_by_event: dict[str, list[dict]] = {}
        for ir in impact_rows:
            impacts_by_event.setdefault(ir["event_id"], []).append(dict(ir))

        # 组装结果
        result: list[dict] = []
        for er in event_rows:
            event_dict = dict(er)
            event_dict["impacts"] = impacts_by_event.get(er["id"], [])
            result.append(event_dict)

        return result
    finally:
        conn.close()


__all__ = [
    "create_event",
    "get_event",
    "get_events",
    "get_events_at_chapter",
    "get_event_impacts",
    "get_events_with_impacts",
    "get_branch_events",
    "get_events_in_range",
    "get_events_by_sequence",
    "get_events_by_sequence_with_impacts",
    "supersede_event",
    "tombstone_event",
    "get_event_chain",
    "EventRange",
    "StoryPositionComparator",
]
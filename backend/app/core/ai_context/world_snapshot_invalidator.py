"""世界快照失效器（M2.8 Phase 4 + M2.8 v1.2 Step 1 + M2.9 Step 4 — EventBus 订阅者）。

职责：
- 订阅 EventBus 的 EventCreatedEvent → cursor-based 失效
- 订阅 EventBus 的 EntityVersionCreatedEvent → baseline 全量失效（M2.8 v1.2 Step 1 新增）
- 订阅 EventBus 的 RelationshipVersionCreatedEvent → baseline 全量失效（M2.9 Step 4 新增）

不负责：
- 快照失效规则（WorldSnapshotRepository.invalidate_snapshots 负责）
- 快照数据持久化（WorldSnapshotRepository 负责）
- 事件监听启动（WorldSnapshotInvalidator 负责）
- 判断 mutation 类型/影响范围（统一失效，不区分 change_type）

数据流：

Path A — Event 驱动（cursor-based）:
```
EventBus.publish(EventCreatedEvent)
        |
        v
WorldSnapshotInvalidator.on_event_created()
        |
        v
invalidate_snapshots(from_cursor=event.event_sequence)
```

Path B — Entity Version 驱动（baseline 全量失效，M2.8 v1.2 Step 1）:
```
EventBus.publish(EntityVersionCreatedEvent)
        |
        v
WorldSnapshotInvalidator.on_entity_version_created()
        |
        v
invalidate_snapshots(from_cursor=0)  # 全量失效
```

Path C — Relationship Version 驱动（baseline 全量失效，M2.9 Step 4）:
```
EventBus.publish(RelationshipVersionCreatedEvent)
        |
        v
WorldSnapshotInvalidator.on_relationship_version_created()
        |
        v
invalidate_snapshots(from_cursor=0)  # 全量失效
```

Entity / Relationship Version 全量失效原因：
- WorldProjection = HistoricalStateResolver(entity_versions) + ImpactResolver(events) + RelationshipStateResolver(relationship_versions)
- entity_versions / relationship_versions 变更 = baseline 变更
- 所有 cursor 的 snapshot 都可能过期，无法精确定位
- 因此统一 from_cursor=0

职责边界（SOLID 单一职责）：
- 本模块只做「EventBus 订阅 → 快照失效」
- 不写 SQL（通过 WorldSnapshotRepository）
- 不判断 mutation 类型/影响范围
- 不启动 EventBus（main.py 负责）

设计原则：
- 订阅幂等：多次调用 subscribe() 只注册一次
- handler 异常不中断 EventBus 分发（EventBus 已 try-catch）
- 无 db 时 invalidate_snapshots 返回 0，不崩溃

导入约定（双上下文兼容）：
- 测试：python -m pytest → 包名 backend.app.core.ai_context
- 运行：uvicorn app.main:app → 包名 app.core.ai_context
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class WorldSnapshotInvalidator:
    """世界快照失效器（M2.8 Phase 4 + M2.8 v1.2 Step 1 + M2.9 Step 4）。

    订阅 EventBus 的三种事件类型，在事件发生时自动失效相关快照：

    Path A — EventCreatedEvent（cursor-based）:
        新事件创建 → 失效 cursor >= event.event_sequence 的快照

    Path B — EntityVersionCreatedEvent（baseline 全量失效，M2.8 v1.2 Step 1）:
        实体版本变更 → 失效该 branch 全部快照（from_cursor=0）

    Path C — RelationshipVersionCreatedEvent（baseline 全量失效，M2.9 Step 4）:
        关系版本变更 → 失效该 branch 全部快照（from_cursor=0）

    职责边界：
    - 本模块只做「EventBus 订阅 → 快照失效」
    - 不写 SQL（通过 WorldSnapshotRepository）
    - 不判断 mutation 类型/影响范围
    """

    def __init__(self) -> None:
        self._subscribed = False

    def subscribe(self, event_bus=None) -> None:
        """订阅 EventBus 的 EventCreatedEvent + EntityVersionCreatedEvent + RelationshipVersionCreatedEvent。

        幂等：多次调用只订阅一次。

        参数：
        - event_bus: EventBus 实例（默认 None 时使用 get_event_bus() 单例）
        """
        if self._subscribed:
            return

        if event_bus is None:
            try:
                from app.world_model.watcher import get_event_bus

                event_bus = get_event_bus()
            except Exception as e:
                logger.error(
                    f"[snapshot_invalidator] 获取 EventBus 单例失败: {e}",
                    exc_info=True,
                )
                return

        try:
            from app.world_model.watcher import (
                EventCreatedEvent,
                EntityVersionCreatedEvent,
                RelationshipVersionCreatedEvent,
            )

            event_bus.subscribe(EventCreatedEvent, self.on_event_created)
            event_bus.subscribe(EntityVersionCreatedEvent, self.on_entity_version_created)
            event_bus.subscribe(RelationshipVersionCreatedEvent, self.on_relationship_version_created)
            self._subscribed = True
            logger.info(
                "[snapshot_invalidator] 已订阅 EventCreatedEvent + EntityVersionCreatedEvent + RelationshipVersionCreatedEvent"
            )
        except Exception as e:
            logger.error(
                f"[snapshot_invalidator] 订阅 EventBus 失败: {e}",
                exc_info=True,
            )

    def on_event_created(self, event) -> None:
        """处理 EventCreatedEvent：失效相关快照。

        参数：
        - event: EventCreatedEvent（含 novel_id, branch_id, event_sequence）

        逻辑：invalidate_snapshots(from_cursor=event.event_sequence)
        所有游标 >= 新事件 sequence 的快照标记为失效。
        """
        try:
            from app.world_model.world_snapshot_repository import (
                invalidate_snapshots,
            )

            count = invalidate_snapshots(
                novel_id=event.novel_id,
                branch_id=event.branch_id,
                from_cursor=event.event_sequence,
            )

            if count > 0:
                logger.info(
                    f"[snapshot_invalidator] 失效 {count} 个快照 "
                    f"novel={event.novel_id} branch={event.branch_id} "
                    f"from_cursor={event.event_sequence} "
                    f"event_id={event.event_id}"
                )
            else:
                logger.debug(
                    f"[snapshot_invalidator] 无快照需失效 "
                    f"novel={event.novel_id} branch={event.branch_id} "
                    f"cursor={event.event_sequence}"
                )
        except Exception as e:
            logger.error(
                f"[snapshot_invalidator] 处理 EventCreatedEvent 失败: {e}",
                exc_info=True,
            )

    def on_entity_version_created(self, event) -> None:
        """处理 EntityVersionCreatedEvent：失效该 branch 全部快照（M2.8 v1.2 Step 1）。

        参数：
        - event: EntityVersionCreatedEvent（含 novel_id, branch_id, entity_id, version_id, change_type）

        逻辑：invalidate_snapshots(from_cursor=0)
        实体版本变更 = baseline 变更，无法按 cursor 精确定位，
        因此失效该 branch 全部快照，下次 materialize 时全量重建。

        不判断 change_type（create/attribute_change/delete 统一失效）。
        """
        try:
            from app.world_model.world_snapshot_repository import (
                invalidate_snapshots,
            )

            count = invalidate_snapshots(
                novel_id=event.novel_id,
                branch_id=event.branch_id,
                from_cursor=0,
            )

            if count > 0:
                logger.info(
                    f"[snapshot_invalidator] 实体版本变更，失效 {count} 个快照 "
                    f"novel={event.novel_id} branch={event.branch_id} "
                    f"entity_id={event.entity_id} version={event.version} "
                    f"change_type={event.change_type}"
                )
            else:
                logger.debug(
                    f"[snapshot_invalidator] 无快照需失效 "
                    f"novel={event.novel_id} branch={event.branch_id} "
                    f"entity_id={event.entity_id}"
                )
        except Exception as e:
            logger.error(
                f"[snapshot_invalidator] 处理 EntityVersionCreatedEvent 失败: {e}",
                exc_info=True,
            )

    def on_relationship_version_created(self, event) -> None:
        """处理 RelationshipVersionCreatedEvent：失效该 branch 全部快照（M2.9 Step 4）。

        参数：
        - event: RelationshipVersionCreatedEvent（含 novel_id, branch_id, relationship_id, version_id, change_type, source_entity_id, target_entity_id）

        逻辑：invalidate_snapshots(from_cursor=0)
        关系版本变更 = baseline 变更，无法按 cursor 精确定位，
        因此失效该 branch 全部快照，下次 materialize 时全量重建。

        不判断 change_type（create/modify/event_triggered 统一失效）。
        """
        try:
            from app.world_model.world_snapshot_repository import (
                invalidate_snapshots,
            )

            count = invalidate_snapshots(
                novel_id=event.novel_id,
                branch_id=event.branch_id,
                from_cursor=0,
            )

            if count > 0:
                logger.info(
                    f"[snapshot_invalidator] 关系版本变更，失效 {count} 个快照 "
                    f"novel={event.novel_id} branch={event.branch_id} "
                    f"relationship_id={event.relationship_id} version={event.version} "
                    f"change_type={event.change_type} "
                    f"source={event.source_entity_id} target={event.target_entity_id}"
                )
            else:
                logger.debug(
                    f"[snapshot_invalidator] 无快照需失效 "
                    f"novel={event.novel_id} branch={event.branch_id} "
                    f"relationship_id={event.relationship_id}"
                )
        except Exception as e:
            logger.error(
                f"[snapshot_invalidator] 处理 RelationshipVersionCreatedEvent 失败: {e}",
                exc_info=True,
            )


# 全局单例（无状态，可安全复用）
_world_snapshot_invalidator_singleton: Optional[WorldSnapshotInvalidator] = None


def get_world_snapshot_invalidator() -> WorldSnapshotInvalidator:
    """获取 WorldSnapshotInvalidator 单例。"""
    global _world_snapshot_invalidator_singleton
    if _world_snapshot_invalidator_singleton is None:
        _world_snapshot_invalidator_singleton = WorldSnapshotInvalidator()
    return _world_snapshot_invalidator_singleton


__all__ = [
    "WorldSnapshotInvalidator",
    "get_world_snapshot_invalidator",
]
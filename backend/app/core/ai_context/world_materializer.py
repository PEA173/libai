"""世界物化器（M2.8 World Materialization — 编排层）。

职责：
- 编排 WorldSnapshotRepository + WorldReconstructor
- snapshot hit → 增量重放；miss → 分支继承 → 全量重建
- 产出物化 WorldProjection 并保存快照

不负责：
- 事件监听（WorldSnapshotInvalidator 负责）
- 快照失效规则（WorldSnapshotInvalidator 负责）
- 直接写 SQL（通过 WorldSnapshotRepository）

数据流（M2.8 v1.2 Step 3）：
```
request(chapter, cursor)
        |
        v
  get_latest_valid_snapshot()
        |
        +---- HIT
        |       |
        |       v
        |   load projection_data → WorldProjection
        |       |
        |       v
        |   get_events_by_sequence(cursor+1, requested_cursor)
        |       |
        |       v
        |   WorldReconstructor.reconstruct_from_projection()
        |       |
        |       v
        |   WorldProjection @ requested_cursor
        |
        +---- MISS
                |
                v
        _get_branch_baseline_snapshot()
                |
                +---- parent snapshot found
                |       |
                |       v
                |   clone_snapshot() → child baseline
                |       |
                |       v
                |   incremental replay (child delta)
                |
                +---- none
                        |
                        v
                WorldReconstructor.reconstruct(chapter)
                        |
                        v
                WorldProjection @ latest
                        |
                        v
                create_snapshot()
```

导入约定（双上下文兼容）：
- 测试：python -m pytest → 包名 backend.app.core.ai_context
- 运行：uvicorn app.main:app → 包名 app.core.ai_context
"""
import hashlib
import json
import logging
from dataclasses import asdict
from typing import Optional

from app.core.ai_context.impact_resolver import WorldProjection
from app.core.ai_context.world_reconstructor import (
    get_world_reconstructor,
)
from app.world_model.branch_resolver import (
    get_branch_chain,
    get_fork_cursor,
)
from app.world_model.event_repository import get_events_by_sequence_with_impacts
from app.world_model.models import WorldSnapshot
from app.world_model.world_snapshot_repository import (
    clone_snapshot,
    create_snapshot,
    get_latest_valid_snapshot,
    get_parent_snapshot,
)

logger = logging.getLogger(__name__)

# ============================================================
# 缓存阈值策略（M2.8 v1.2 Step 2）
# ============================================================

SNAPSHOT_EVENT_THRESHOLD = 50
"""增量重放时创建新快照的 event 数量阈值。

- delta < threshold: 只重放，不保存快照（回放成本低）
- delta >= threshold: 重放 + 保存新快照（积累足够多变更）
- delta == 0: 直接返回 baseline，不保存

event_sequence 单调递增、event 不物理删除，因此 cursor distance == delta event count。
"""


# ============================================================
# 序列化工具
# ============================================================


def _projection_to_dict(projection: WorldProjection) -> dict:
    """WorldProjection → dict（用于存储到 projection_data）。"""
    return {
        "entity_snapshots": projection.entity_snapshots,
        "relationship_state": projection.relationship_state,
        "event_count": projection.event_count,
        "last_event_id": projection.last_event_id,
        "projection_time": projection.projection_time,
    }


def _dict_to_projection(data: dict) -> WorldProjection:
    """dict → WorldProjection（从 projection_data 反序列化）。"""
    return WorldProjection(
        entity_snapshots=data.get("entity_snapshots", {}),
        relationship_state=data.get("relationship_state", []),
        event_count=data.get("event_count", 0),
        last_event_id=data.get("last_event_id"),
        projection_time=data.get("projection_time"),
    )


def _compute_hash(projection_data: dict) -> str:
    """计算 projection_data 的确定性哈希（MD5）。
    
    使用 sort_keys=True 保证相同内容相同哈希。
    """
    raw = json.dumps(projection_data, sort_keys=True, ensure_ascii=False)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


# ============================================================
# WorldMaterializer
# ============================================================


class WorldMaterializer:
    """世界物化器（M2.8 v1.2 Step 3）。

    编排 snapshot 命中/未命中两种路径，产出物化 WorldProjection。
    增量路径按阈值策略决定是否保存快照。
    未命中时尝试分支继承（沿 branch chain 向上搜索），避免全量重建。

    阈值策略（M2.8 v1.2 Step 2）：
    - delta < SNAPSHOT_EVENT_THRESHOLD: 只重放，不保存快照
    - delta >= SNAPSHOT_EVENT_THRESHOLD: 重放 + 保存快照
    - delta == 0: 直接返回 baseline，不保存
    - full rebuild: 始终保存快照

    分支继承策略（M2.8 v1.2 Step 3）：
    - 子分支首次 materialize 时，沿 get_branch_chain() 向上搜索祖先快照
    - 找到第一个满足 is_valid=1 且 event_cursor <= fork_cursor 的祖先快照
    - clone 到子分支作为 baseline，再增量重放子分支事件
    - 所有祖先均无有效快照时 fallback 到全量重建

    职责边界：
    - 本模块只做编排（snapshot 查询 → 增量/全量 → 条件保存快照）
    - 不监听事件（WorldSnapshotInvalidator 负责）
    - 不直接写 SQL（通过 WorldSnapshotRepository）
    - 不查询 fork 元数据（通过 branch_resolver.get_fork_cursor）
    """

    def __init__(self) -> None:
        self._reconstructor = get_world_reconstructor()

    def materialize(
        self,
        novel_id: str,
        branch_id: str = "main",
        chapter: int = 1,
        requested_cursor: int = 0,
    ) -> WorldProjection:
        """物化世界状态 @ requested_cursor。

        参数：
        - novel_id: 小说 id
        - branch_id: 分支 id
        - chapter: 目标章节
        - requested_cursor: 请求的 event_sequence

        返回：
        - WorldProjection: 物化后的世界投影
        """
        # 1. 尝试快照命中
        snapshot = get_latest_valid_snapshot(
            novel_id, branch_id, chapter, requested_cursor
        )

        if snapshot is not None:
            logger.info(
                f"[materializer] 快照命中 novel={novel_id} "
                f"branch={branch_id} chapter={chapter} "
                f"snapshot_cursor={snapshot.event_cursor} req_cursor={requested_cursor}"
            )
            return self._materialize_incremental(
                snapshot, novel_id, branch_id, chapter, requested_cursor
            )

        # 1.5 快照未命中 → 尝试父分支继承（M2.8 v1.2 Step 3）
        snapshot = self._get_branch_baseline_snapshot(
            novel_id, branch_id, chapter, requested_cursor
        )
        if snapshot is not None:
            logger.info(
                f"[materializer] 继承父分支快照 novel={novel_id} "
                f"branch={branch_id} chapter={chapter} "
                f"snapshot_cursor={snapshot.event_cursor} req_cursor={requested_cursor}"
            )
            return self._materialize_incremental(
                snapshot, novel_id, branch_id, chapter, requested_cursor
            )

        # 2. 快照未命中 → 全量重建
        logger.info(
            f"[materializer] 快照未命中 novel={novel_id} "
            f"branch={branch_id} chapter={chapter} req_cursor={requested_cursor}"
        )
        return self._materialize_full(
            novel_id, branch_id, chapter, requested_cursor
        )

    def _materialize_incremental(
        self,
        snapshot: WorldSnapshot,
        novel_id: str,
        branch_id: str,
        chapter: int,
        requested_cursor: int,
    ) -> WorldProjection:
        """增量路径：从快照投影 + delta 事件重建。

        1. 反序列化 snapshot.projection_data → WorldProjection
        2. 查询 (snapshot.cursor + 1) 到 requested_cursor 之间的新事件
        3. 增量重放
        4. 按阈值策略决定是否保存新快照（M2.8 v1.2 Step 2）
        """
        # 1. 加载已有投影
        baseline = _dict_to_projection(snapshot.projection_data)

        # 2. 查询增量事件（含 impacts）
        if requested_cursor > snapshot.event_cursor:
            delta_dicts = get_events_by_sequence_with_impacts(
                novel_id,
                branch_id,
                from_sequence=snapshot.event_cursor + 1,
                to_sequence=requested_cursor,
            )
        else:
            delta_dicts = []

        # 3. 增量重放
        if delta_dicts:
            projection = self._reconstructor.reconstruct_from_projection(
                baseline, delta_dicts
            )
        else:
            projection = baseline

        # 4. 按阈值策略决定是否保存快照（M2.8 v1.2 Step 2）
        if self._should_create_snapshot(snapshot, requested_cursor):
            self._save_snapshot(
                projection,
                novel_id,
                branch_id,
                chapter,
                event_cursor=requested_cursor,
                parent_snapshot_id=snapshot.id,
            )
        else:
            logger.debug(
                f"[materializer] 跳过快照保存 novel={novel_id} "
                f"branch={branch_id} delta={requested_cursor - snapshot.event_cursor} "
                f"< threshold={SNAPSHOT_EVENT_THRESHOLD}"
            )

        return projection

    def _should_create_snapshot(
        self,
        snapshot: WorldSnapshot,
        requested_cursor: int,
    ) -> bool:
        """判断是否应创建新快照（M2.8 v1.2 Step 2）。

        参数：
        - snapshot: 当前命中的基线快照
        - requested_cursor: 请求的 event_sequence

        返回：
        - True: delta >= SNAPSHOT_EVENT_THRESHOLD，应保存
        - False: delta < threshold，跳过保存

        注意：delta == 0 时返回 False（直接返回 baseline，无需保存）。
        """
        delta = requested_cursor - snapshot.event_cursor
        return delta >= SNAPSHOT_EVENT_THRESHOLD

    # ============================================================
    # M2.8 v1.2 Step 3：分支继承方法
    # ============================================================

    def _get_branch_baseline_snapshot(
        self,
        novel_id: str,
        branch_id: str,
        chapter: int,
        requested_cursor: int,
    ) -> WorldSnapshot | None:
        """沿 branch chain 向上搜索可继承的祖先快照（M2.8 v1.2 Step 3）。

        逻辑：
        1. get_branch_chain(novel_id, branch_id) 获取继承链 [child, parent, ..., root]
        2. 跳过 child 自身（已在上一步 snapshot miss），从 parent 开始遍历
        3. 对每个祖先分支，获取 fork_cursor 并查询 <= fork_cursor 的有效快照
        4. 找到第一个有效快照后 clone 到子分支

        参数：
        - novel_id: 小说 id
        - branch_id: 子分支 id
        - chapter: 目标章节
        - requested_cursor: 请求的 event_sequence

        返回：
        - WorldSnapshot: 克隆后的子分支快照
        - None: 所有祖先均无有效快照
        """
        try:
            chain = get_branch_chain(novel_id, branch_id)
        except Exception:
            logger.warning(
                f"[materializer] get_branch_chain 失败 "
                f"novel={novel_id} branch={branch_id}", exc_info=True
            )
            return None

        if len(chain) <= 1:
            # chain = [branch_id] 自身，无祖先
            logger.debug(
                f"[materializer] 无祖先分支 novel={novel_id} branch={branch_id}"
            )
            return None

        # chain[0] = child 自身，chain[1:] = 祖先（从近到远）
        for i, ancestor_branch_id in enumerate(chain[1:], start=1):
            # 获取 fork cursor：chain[i-1] 从 ancestor 分叉时的 fork 点
            # event_sequence 是 per-branch 的，必须用分叉子分支的 fork_cursor
            child_of_ancestor = chain[i - 1]
            logger.debug(
                f"[materializer] 尝试祖先分支 novel={novel_id} "
                f"branch={branch_id} ancestor={ancestor_branch_id} "
                f"child_of_ancestor={child_of_ancestor}"
            )

            fork_cursor = get_fork_cursor(novel_id, child_of_ancestor)
            if fork_cursor is None:
                logger.debug(
                    f"[materializer] 无 fork cursor novel={novel_id} "
                    f"branch={child_of_ancestor}"
                )
                continue

            # 查询祖先快照（event_cursor <= fork_cursor 的最新有效快照）
            parent_snapshot = get_parent_snapshot(
                branch_id=branch_id,
                fork_event_cursor=fork_cursor,
                novel_id=novel_id,
                parent_branch_id=ancestor_branch_id,
            )
            if parent_snapshot is None:
                logger.debug(
                    f"[materializer] 祖先无有效快照 novel={novel_id} "
                    f"branch={branch_id} ancestor={ancestor_branch_id} "
                    f"fork_cursor={fork_cursor}"
                )
                continue

            # 找到有效快照 → clone 到子分支
            cloned = clone_snapshot(parent_snapshot, novel_id, branch_id)
            if cloned is None:
                logger.warning(
                    f"[materializer] 克隆祖先快照失败 novel={novel_id} "
                    f"branch={branch_id} ancestor={ancestor_branch_id} "
                    f"parent_snapshot={parent_snapshot.id}"
                )
                continue

            logger.info(
                f"[materializer] 分支继承成功 novel={novel_id} "
                f"branch={branch_id} ancestor={ancestor_branch_id} "
                f"parent_snapshot={parent_snapshot.id} cursor={cloned.event_cursor}"
            )
            return cloned

        # 所有祖先均无有效快照
        logger.info(
            f"[materializer] 所有祖先均无有效快照 novel={novel_id} "
            f"branch={branch_id}"
        )
        return None

    def _materialize_full(
        self,
        novel_id: str,
        branch_id: str,
        chapter: int,
        requested_cursor: int,
    ) -> WorldProjection:
        """全量路径：WorldReconstructor 从零重建。

        1. WorldReconstructor.reconstruct(chapter)
        2. 保存快照
        """
        projection = self._reconstructor.reconstruct(
            novel_id,
            branch_id=branch_id,
            chapter=chapter,
        )

        # 防御性：空投影（db 不存在）不保存快照
        if not projection.entity_snapshots and projection.event_count == 0:
            return projection

        # 保存快照
        self._save_snapshot(
            projection,
            novel_id,
            branch_id,
            chapter,
            event_cursor=requested_cursor,
            parent_snapshot_id=None,
        )

        return projection

    def _save_snapshot(
        self,
        projection: WorldProjection,
        novel_id: str,
        branch_id: str,
        chapter: int,
        event_cursor: int,
        parent_snapshot_id: Optional[str] = None,
    ) -> Optional[WorldSnapshot]:
        """序列化投影并保存快照。"""
        import uuid

        projection_data = _projection_to_dict(projection)
        content_hash = _compute_hash(projection_data)

        snapshot = WorldSnapshot(
            id=f"wsn_{uuid.uuid4().hex[:12]}",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=chapter,
            event_cursor=event_cursor,
            projection_data=projection_data,
            content_hash=content_hash,
            parent_snapshot_id=parent_snapshot_id,
            is_valid=True,
        )

        result = create_snapshot(snapshot)
        if result is None:
            logger.warning(
                f"[materializer] 快照保存失败 novel={novel_id} "
                f"cursor={event_cursor}"
            )
        return result


# 全局单例（无状态，可安全复用）
_world_materializer_singleton: Optional[WorldMaterializer] = None


def get_world_materializer() -> WorldMaterializer:
    """获取 WorldMaterializer 单例。"""
    global _world_materializer_singleton
    if _world_materializer_singleton is None:
        _world_materializer_singleton = WorldMaterializer()
    return _world_materializer_singleton


__all__ = [
    "WorldMaterializer",
    "get_world_materializer",
    "SNAPSHOT_EVENT_THRESHOLD",
    "_projection_to_dict",
    "_dict_to_projection",
    "_compute_hash",
]
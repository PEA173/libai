"""世界重建器（M2.7 Historical World Reconstruction Layer）。

职责：
- 给定 novel_id + branch_id + StoryPosition，确定性恢复 WorldProjection
- 纯计算编排层：不写数据库、不调 LLM、不发布事件
- 消费 M2.2 的 resolve_entity_version() + M2.6 的 ImpactResolver.replay()

数据流：
```
StoryPosition
      │
      ▼
HistoricalStateResolver
      │
      ├── EntityVersionSelector → resolve_entity_version()
      └── RelationshipResolver
      │
      ▼
WorldProjection baseline
      │
      + EventRange events
      │
      ▼
ImpactResolver.replay()
      │
      ▼
WorldProjection @ target position
```

职责边界（SOLID 单一职责）：
- EntityVersionSelector：找历史版本节点（不合并）
- StoryPositionComparator：纯函数比较（event_repository.py，不查 DB）
- HistoricalStateResolver：组装 baseline（不合并版本链）
- WorldReconstructor：编排层（不写 DB、不调 LLM）
- reconstruct_from_projection()：增量回放（M2.8，供 WorldMaterializer 调用）

导入约定（双上下文兼容）：
- 测试：python -m pytest → 包名 backend.app.world_model / backend.app.core.ai_context
- 运行：uvicorn app.main:app → 包名 app.world_model / app.core.ai_context
"""
import json
import logging
import sqlite3
from typing import Optional

from app.core.ai_context.impact_resolver import (
    ImpactResolver,
    WorldProjection,
    get_impact_resolver,
)
from app.world_model.branch_resolver import resolve_entity_version
from app.world_model.event_repository import (
    EventRange,
    StoryPositionComparator,
    get_events_in_range,
)
from app.world_model.init_db import get_world_model_db_path
from app.world_model.models import EntitySnapshot, StoryPosition
from app.world_model.relationship_resolver import RelationshipStateResolver

logger = logging.getLogger(__name__)


def _get_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 连接。db 不存在返回 None（防御性，硬约束 6）。"""
    db_path = get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ============================================================
# EntityVersionSelector（M2.7 — 找历史版本节点）
# ============================================================


class EntityVersionSelector:
    """实体版本选择器（M2.7 — 纯查询，无写入）。

    职责：给定 chapter=N，找到实体在 N 之前的最新版本节点。
    不合并版本链——合并交给 resolve_entity_version()（M2.2）。

    算法：
    1. 查询 entity_versions WHERE entity_id=? AND branch_id=?
    2. 过滤：
       a. trigger_event_id IS NULL → 无条件纳入（事件前基线版本）
       b. trigger_event_id 非空 → 查 events.story_position，仅保留 < chapter 的
    3. 返回最大 version 号（按 version 数字，不是按 story_position）

    chapter=None → 返回最新版本（不做 chapter 过滤）
    返回 None → 无符合条件的版本
    """

    def select(
        self,
        novel_id: str,
        entity_id: str,
        *,
        branch_id: str = "main",
        chapter: Optional[int] = None,
    ) -> Optional[int]:
        """选择目标版本号。

        返回 int 版本号（如 1, 2, 3...），交由 resolve_entity_version(version=N) 消费。
        chapter=None 时不做章节过滤，返回最新版本。
        """
        conn = _get_conn(novel_id)
        if conn is None:
            return None

        try:
            # 1. 查询 entity_versions
            versions = conn.execute(
                """SELECT version, trigger_event_id FROM entity_versions
                   WHERE entity_id = ? AND branch_id = ?
                   ORDER BY version DESC""",
                (entity_id, branch_id),
            ).fetchall()

            if not versions:
                return None

            if chapter is None:
                # 不做章节过滤，返回最新版本
                return versions[0]["version"]

            # 2. 按章节过滤
            target_chapter_sp = StoryPosition(chapter_id=chapter)

            for v in versions:
                trigger_event_id = v["trigger_event_id"]
                if trigger_event_id is None:
                    # 无 trigger_event_id → 事件前基线版本，无条件纳入
                    return v["version"]

                # 查询 trigger_event_id 对应的 event 的 story_position
                event_row = conn.execute(
                    "SELECT story_position FROM events WHERE id = ?",
                    (trigger_event_id,),
                ).fetchone()

                if event_row is None:
                    # 事件不存在 → 保守纳入
                    return v["version"]

                sp_raw = event_row["story_position"]
                if sp_raw is None:
                    # 无 story_position → 保守纳入
                    return v["version"]

                try:
                    sp_dict = json.loads(sp_raw)
                    event_sp = StoryPosition(**sp_dict)
                except (json.JSONDecodeError, TypeError, ValueError):
                    # 解析失败 → 保守纳入
                    return v["version"]

                # 仅保留 chapter_id < target_chapter 的版本
                if StoryPositionComparator.less_than(event_sp, target_chapter_sp):
                    return v["version"]
                # 否则继续向下找更早的版本

            # 没有符合条件的历史版本 → 返回最旧版本（基线）
            return versions[-1]["version"] if versions else None

        except Exception as e:
            logger.error(
                f"[world_reconstructor] EntityVersionSelector.select 失败 "
                f"entity={entity_id} chapter={chapter}: {e}",
                exc_info=True,
            )
            return None
        finally:
            conn.close()


# ============================================================
# HistoricalStateResolver（M2.7 — 组装 baseline）
# ============================================================


class HistoricalStateResolver:
    """历史状态解析器（M2.7 — 纯计算，无 DB 写入）。

    职责：
    - 遍历所有实体，调用 EntityVersionSelector + resolve_entity_version()
    - 组装 WorldProjection baseline
    - 不合并版本链（交给 M2.2）
    """

    def __init__(self) -> None:
        self._version_selector = EntityVersionSelector()
        self._rel_state_resolver = RelationshipStateResolver()

    def resolve(
        self,
        novel_id: str,
        *,
        branch_id: str = "main",
        chapter: Optional[int] = None,
    ) -> WorldProjection:
        """解析历史实体状态 + 关系状态 → WorldProjection baseline。

        算法：
        1. 遍历 entities_index 中所有实体
        2. 对每个实体调用 EntityVersionSelector.select(entity_id, chapter)
        3. 得到 target_version 后，调用 resolve_entity_version(entity_id, branch_id, version=target_version)
        4. 关系过滤：start_chapter <= N < end_chapter（或 end_chapter IS NULL）
        5. 产出 WorldProjection(entity_snapshots, relationship_state)

        chapter=None → 取最新状态（所有事件前的最新版本）
        """
        conn = _get_conn(novel_id)
        if conn is None:
            logger.warning(f"[world_reconstructor] db 不存在 novel_id={novel_id}")
            return WorldProjection()

        try:
            # 1. 遍历 entities_index 中所有实体
            entity_rows = conn.execute(
                "SELECT id FROM entities_index WHERE branch_id IN ('main', ?)",
                (branch_id,),
            ).fetchall()

            entity_snapshots: dict = {}
            for er in entity_rows:
                entity_id = er["id"]
                try:
                    # 2. 选择目标版本
                    target_version = self._version_selector.select(
                        novel_id,
                        entity_id,
                        branch_id=branch_id,
                        chapter=chapter,
                    )

                    # 3. 调用 resolve_entity_version 合并版本链
                    resolved = resolve_entity_version(
                        novel_id,
                        entity_id,
                        branch_id=branch_id,
                        version=target_version,
                    )

                    if resolved is not None:
                        attrs = resolved.attributes or {}
                        # 跳过已删除实体
                        if attrs.get("status") == "deleted":
                            continue
                        entity_snapshots[entity_id] = {
                            "name": resolved.name,
                            "entity_type": resolved.entity_type,
                            "attributes": attrs,
                        }
                    else:
                        # 降级：entities_index 当前状态
                        index_row = conn.execute(
                            "SELECT name, entity_type, importance, status FROM entities_index WHERE id = ?",
                            (entity_id,),
                        ).fetchone()
                        if index_row and index_row["status"] != "deleted":
                            entity_snapshots[entity_id] = {
                                "name": index_row["name"],
                                "entity_type": index_row["entity_type"],
                                "attributes": {
                                    "importance": index_row["importance"],
                                    "status": index_row["status"],
                                },
                            }
                except Exception as e:
                    logger.error(
                        f"[world_reconstructor] 实体解析失败 entity={entity_id}: {e}",
                        exc_info=True,
                    )
                    continue

            # 4. 关系状态（版本化解析，M2.9）
            relationship_state = self._rel_state_resolver.resolve(
                novel_id,
                branch_id=branch_id,
                chapter=chapter,
            )

            return WorldProjection(
                entity_snapshots=entity_snapshots,
                relationship_state=relationship_state,
                event_count=0,
                last_event_id=None,
                projection_time=(
                    f"chapter_{chapter}" if chapter is not None else "latest"
                ),
            )

        except Exception as e:
            logger.error(
                f"[world_reconstructor] HistoricalStateResolver.resolve 失败: {e}",
                exc_info=True,
            )
            return WorldProjection()
        finally:
            conn.close()


# ============================================================
# WorldReconstructor（M2.7 — 编排层）
# ============================================================


class WorldReconstructor:
    """世界重建器（M2.7 — 编排层）。

    职责：
    - 编排 HistoricalStateResolver + EventRange + ImpactResolver
    - 不写数据库、不调 LLM、纯函数
    - 产出 WorldProjection @ Chapter N

    参数：
    - novel_id: 小说 id
    - branch_id: 分支 id（默认 'main'）
    - chapter: 目标章节（None = 最新状态）
    """

    def __init__(self) -> None:
        self._state_resolver = HistoricalStateResolver()
        self._impact_resolver = get_impact_resolver()

    def reconstruct(
        self,
        novel_id: str,
        *,
        branch_id: str = "main",
        chapter: Optional[int] = None,
    ) -> WorldProjection:
        """重建指定章节的世界状态。

        流程：
        1. HistoricalStateResolver.resolve(chapter=N) → baseline
        2. EventRange(end_position=StoryPosition(chapter_id=chapter)) → events
        3. ImpactResolver.replay(stop_at_chapter=chapter) → projection

        chapter=None → 重建到最新状态（全事件回放）
        chapter=0 → 返回 baseline（无事件回放）
        """
        # 1. 构建 baseline
        baseline = self._state_resolver.resolve(
            novel_id,
            branch_id=branch_id,
            chapter=chapter,
        )

        if chapter is None or chapter == 0:
            # 最新状态或空世界：不需要事件回放（baseline 已是最新）
            if chapter == 0:
                return baseline

        # 2. 获取事件范围
        if chapter is not None:
            event_range = EventRange(
                end_position=StoryPosition(chapter_id=chapter),
                branch_id=branch_id,
            )
            events = get_events_in_range(novel_id, event_range)
        else:
            # 无章节限制 → 获取所有事件
            event_range = EventRange(branch_id=branch_id)
            events = get_events_in_range(novel_id, event_range)

        if not events:
            return baseline

        # 3. ImpactResolver 回放
        return self._impact_resolver.replay(
            events,
            baseline,
            stop_at_chapter=chapter,
        )

    def reconstruct_from_projection(
        self,
        projection: WorldProjection,
        events: list[dict],
    ) -> WorldProjection:
        """从已有投影增量重放事件（M2.8 增量 Materialization）。

        与 reconstruct() 区别：
        - reconstruct(): 从零构建 baseline + 全量事件回放
        - reconstruct_from_projection(): 从已有 WorldProjection + delta 事件增量回放

        用途：WorldMaterializer 在 snapshot hit 时，从快照的 projection_data
        反序列化为 WorldProjection，再对本轮新事件（cursor+1 到 requested_cursor）
        调用此方法，避免全量重建。

        参数：
        - projection: 已有投影（从 snapshot.projection_data 反序列化）
        - events: 增量事件列表（已按 event_sequence 排序）

        返回：
        - WorldProjection: 增量回放后的投影
        """
        if not events:
            return projection
        return self._impact_resolver.apply(events, projection)


# 全局单例（无状态，可安全复用）
_world_reconstructor_singleton: Optional[WorldReconstructor] = None


def get_world_reconstructor() -> WorldReconstructor:
    """获取 WorldReconstructor 单例。"""
    global _world_reconstructor_singleton
    if _world_reconstructor_singleton is None:
        _world_reconstructor_singleton = WorldReconstructor()
    return _world_reconstructor_singleton


__all__ = [
    "EntityVersionSelector",
    "HistoricalStateResolver",
    "WorldReconstructor",
    "get_world_reconstructor",
]
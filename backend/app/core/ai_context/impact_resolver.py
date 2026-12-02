"""影响解析器（M2.6 Event Timeline Model — 纯函数规则引擎）。

职责：将事件序列 + 基础投影 → 累计世界投影。

核心约束（用户冻结）：
- 纯函数：相同输入 → 相同输出（无 version_writer 时）
- 不调 LLM
- 可审计：每个 impact 的 before/after 可追溯

M2.9 扩展：
- version_writer 回调可选，提供时 relationship_change 创建 Relationship Version
- 不写数据库（由 version_writer 回调负责）
- 向后兼容：无 version_writer 时行为与 M2.8 完全一致

设计原则：
- M2.6 阶段为确定性规则引擎，M3 可扩展为 LLM-assisted resolver
- 投影结果仅供读取，不落库（M3 可扩展为缓存落库）
- 按 story_position 排序事件，逐事件应用 impacts

导入约定：
- 本模块为纯函数（无 version_writer 时），无 IO 依赖，可安全用于测试和 what-if 模拟
"""
import json
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass(frozen=True)
class WorldProjection:
    """世界投影：给定事件序列下的累积状态。

    纯数据容器，不可变（frozen=True），可哈希。
    """

    entity_snapshots: dict = field(default_factory=dict)
    # entity_id → 当前属性快照（dict）

    relationship_state: list = field(default_factory=list)
    # 当前关系列表（list[dict]）

    event_count: int = 0
    last_event_id: Optional[str] = None
    projection_time: Optional[str] = None
    # 投影截止 story_position（如 "chapter_12_scene_3"）


def _sort_events_by_story_position(events: list[dict]) -> list[dict]:
    """按 story_position 排序事件列表。

    排序规则：
    1. story_position 非空的排在前面
    2. 按 chapter_id → scene_id → sequence 排序
    3. story_position 为空的按 created_at 排序

    story_position 可能是 JSON 字符串（从 sqlite3.Row 直接 dict() 转换而来），
    需要先反序列化再排序。
    """

    def _parse_sp(sp) -> dict | None:
        """解析 story_position（dict 或 JSON 字符串）→ dict 或 None。"""
        if sp is None:
            return None
        if isinstance(sp, dict):
            return sp
        if isinstance(sp, str):
            try:
                return json.loads(sp)
            except (json.JSONDecodeError, TypeError):
                return None
        return None

    def _sort_key(event: dict) -> tuple:
        sp = _parse_sp(event.get("story_position"))
        if sp:
            return (
                0,  # 有 story_position 的排前面
                sp.get("chapter_id", 0),
                sp.get("scene_id", 0),
                sp.get("sequence", 0),
                event.get("created_at", ""),
            )
        return (
            1,  # 无 story_position 的排后面
            0, 0, 0,
            event.get("created_at", ""),
        )

    return sorted(events, key=_sort_key)


class ImpactResolver:
    """事件影响解析器（M2.6 确定性规则引擎）。

    核心约束（用户冻结）：
    - 纯函数：相同输入 → 相同输出
    - 不写数据库
    - 不调 LLM
    - 可审计：每个 impact 的 before/after 可追溯
    """

    def apply(
        self,
        events: list[dict],
        base_projection: WorldProjection,
        *,
        version_writer: Optional[Callable] = None,
    ) -> WorldProjection:
        """按时间顺序重放事件，累计影响，产出投影。

        参数：
        - events: 事件 dict 列表（含 'impacts' 键），按 story_position 排序
        - base_projection: 初始世界投影（entity_versions v1 + relationships）
        - version_writer: 可选回调，M2.9 Relationship World State Integration

        返回：
        - WorldProjection: 应用所有事件后的投影结果

        算法：
        1. 从 base_projection 复制初始状态
        2. 按 story_position 排序事件（status != 'deleted'）
        3. 逐事件遍历 event_impacts：
           a. target_type='entity' + impact_type='attribute_change'
              → 更新 entity_snapshots[target_id] 的属性
           b. target_type='entity' + impact_type='status_change'
              → 更新实体状态
           c. target_type='relationship' + impact_type='relationship_change'
              → 创建 Relationship Version（M2.9，当 version_writer 提供时）
              → 同时更新 projection.relationship_state（向后兼容）
        4. 产出 WorldProjection

        version_writer 签名（M2.9）：
            (relationship_id: str, snapshot: dict, *, branch_id: str, trigger_event_id: str | None) -> Any
        """
        # 1. 深拷贝基础投影（避免副作用）
        projection = WorldProjection(
            entity_snapshots=deepcopy(base_projection.entity_snapshots),
            relationship_state=deepcopy(base_projection.relationship_state),
            event_count=base_projection.event_count,
            last_event_id=base_projection.last_event_id,
            projection_time=base_projection.projection_time,
        )

        # 2. 过滤已删除事件 + 排序
        active_events = [
            e for e in events if e.get("status") != "deleted"
        ]
        sorted_events = _sort_events_by_story_position(active_events)

        if not sorted_events:
            return projection

        # 3. 逐事件应用 impacts
        for event in sorted_events:
            impacts = event.get("impacts", [])
            if not impacts:
                continue

            for impact in impacts:
                self._apply_impact(
                    projection,
                    impact,
                    version_writer=version_writer,
                    event_id=event.get("id"),
                    branch_id=event.get("branch_id", "main"),
                )

            projection = WorldProjection(
                entity_snapshots=projection.entity_snapshots,
                relationship_state=projection.relationship_state,
                event_count=projection.event_count + 1,
                last_event_id=event.get("id"),
                projection_time=projection.projection_time,
            )

        return projection

    def _apply_impact(
        self,
        projection: WorldProjection,
        impact: dict,
        *,
        version_writer: Optional[Callable] = None,
        event_id: Optional[str] = None,
        branch_id: str = "main",
    ) -> None:
        """应用单个 impact 到投影（内部方法，修改 projection 副本）。

        注意：此方法修改传入的 projection 的可变字段（entity_snapshots / relationship_state）。
        由于 apply() 已做了深拷贝，此修改是安全的。

        M2.9 扩展：
        - version_writer 提供时，relationship_change 创建 Relationship Version
        - 同时更新 projection.relationship_state（向后兼容 M2.8）
        """
        target_type = impact.get("target_type")
        target_id = impact.get("target_id")
        impact_type = impact.get("impact_type")
        after_state = impact.get("after_state")

        # 防御性：after_state 可能为 JSON 字符串（从 sqlite3.Row 直接 dict() 转换而来）
        if isinstance(after_state, str):
            try:
                after_state = json.loads(after_state)
            except (json.JSONDecodeError, TypeError):
                after_state = None

        if target_type == "entity":
            if impact_type == "attribute_change" and after_state:
                # 合并属性到实体快照
                if target_id not in projection.entity_snapshots:
                    projection.entity_snapshots[target_id] = {}
                snapshot = projection.entity_snapshots[target_id]
                if "attributes" in snapshot and isinstance(snapshot.get("attributes"), dict):
                    # M2.7 嵌套结构：entity_snapshots[entity_id]["attributes"] = {...}
                    snapshot["attributes"].update(after_state)
                else:
                    # M2.6 扁平结构：entity_snapshots[entity_id] = {attr: val, ...}
                    snapshot.update(after_state)
            elif impact_type == "status_change":
                # 更新实体状态
                if target_id not in projection.entity_snapshots:
                    projection.entity_snapshots[target_id] = {}
                if after_state:
                    projection.entity_snapshots[target_id]["status"] = after_state.get(
                        "status", "active"
                    )

        elif target_type == "relationship":
            if impact_type == "relationship_change" and after_state:
                # M2.9：创建 Relationship Version（当 version_writer 提供时）
                if version_writer is not None:
                    try:
                        version_writer(
                            target_id,
                            after_state,
                            branch_id=branch_id,
                            trigger_event_id=event_id,
                        )
                    except Exception as e:
                        # 不中断 impact 管道，版本创建失败仅记录
                        import logging
                        logging.getLogger(__name__).warning(
                            f"[impact_resolver] version_writer 调用失败 "
                            f"relationship={target_id}: {e}"
                        )

                # 向后兼容 M2.8：同时更新 projection.relationship_state
                found = False
                for i, rel in enumerate(projection.relationship_state):
                    if rel.get("id") == target_id or rel.get("relationship_id") == target_id:
                        projection.relationship_state[i] = {
                            **rel,
                            **after_state,
                            "last_event_id": event_id,
                        }
                        found = True
                        break
                if not found:
                    # 新关系
                    projection.relationship_state.append({
                        "id": target_id,
                        "relationship_id": target_id,
                        **after_state,
                        "last_event_id": event_id,
                    })

    def replay(
        self,
        events: list[dict],
        base_projection: WorldProjection,
        *,
        stop_at_event_id: Optional[str] = None,
        stop_at_chapter: Optional[int] = None,
    ) -> WorldProjection:
        """回放到指定事件或章节的世界状态。

        参数：
        - events: 事件列表
        - base_projection: 基础投影
        - stop_at_event_id: 停止在指定事件之后（含该事件）
        - stop_at_chapter: 停止在指定章节之后

        返回：
        - WorldProjection: 回放后的投影

        用于 M3 Simulation 和 what-if 场景。
        """
        if stop_at_event_id:
            # 截断到指定事件
            truncated = []
            for e in events:
                truncated.append(e)
                if e.get("id") == stop_at_event_id:
                    break
            return self.apply(truncated, base_projection)

        if stop_at_chapter is not None:
            # 截断到指定章节
            # story_position 可能是 JSON 字符串，需要先反序列化
            truncated = []
            for e in events:
                sp = e.get("story_position")
                if isinstance(sp, str):
                    try:
                        sp = json.loads(sp)
                    except (json.JSONDecodeError, TypeError):
                        sp = None
                if isinstance(sp, dict) and sp.get("chapter_id", 0) > stop_at_chapter:
                    break
                truncated.append(e)
            return self.apply(truncated, base_projection)

        return self.apply(events, base_projection)


# 全局单例（纯函数类，无状态，可安全复用）
_impact_resolver_singleton: Optional[ImpactResolver] = None


def get_impact_resolver() -> ImpactResolver:
    """获取 ImpactResolver 单例（纯函数，无状态，可安全复用）。"""
    global _impact_resolver_singleton
    if _impact_resolver_singleton is None:
        _impact_resolver_singleton = ImpactResolver()
    return _impact_resolver_singleton


__all__ = [
    "WorldProjection",
    "ImpactResolver",
    "get_impact_resolver",
]
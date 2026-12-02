"""时间线构建器（M2.6 Event Timeline Model — 独立模块）。

职责：从 events + event_impacts 构建时间线上下文。

设计原则（用户冻结）：
- 不塞进 ContextBuilder。ContextBuilder 保持 M2.5 职责（世界快照）。
- TimelineBuilder 作为独立模块，产出 TimelineContext，由 ContextBundle 组合。
- 返回 TimelineContext 含 current_events / previous_events / causal_chain / unresolved_events。

数据流：
```
novel_id / branch_id / chapter / focus_entity_id
    → event_repository.get_events_with_impacts / get_branch_events
    → ImpactResolver.apply (投影验证)
    → build_causal_chain (因果链)
    → TimelineContext
```

导入约定：
- 双上下文兼容：from backend.app... 或 from app...
"""
import logging
from dataclasses import dataclass, field
from typing import Optional

# 双上下文兼容导入（与 versioning.py / watcher.py 一致）
try:
    from backend.app.world_model.event_repository import (
        get_branch_events,
        get_events_with_impacts,
    )
except ImportError:
    from app.world_model.event_repository import (
        get_branch_events,
        get_events_with_impacts,
    )

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TimelineContext:
    """时间线上下文（M2.6）。

    字段：
    - current_events: 当前故事位置的事件（如本章事件）
    - previous_events: 历史事件（本章之前的所有事件）
    - causal_chain: 因果链：事件 → 影响 → 下一个事件
    - unresolved_events: 未解决事件（影响尚未完全显现）
    - total_events: 事件总数
    """

    current_events: list[dict] = field(default_factory=list)
    previous_events: list[dict] = field(default_factory=list)
    causal_chain: list[dict] = field(default_factory=list)
    unresolved_events: list[dict] = field(default_factory=list)
    total_events: int = 0


def _events_before_chapter(
    events: list[dict], chapter: int
) -> list[dict]:
    """过滤出指定章节之前的事件（不含当前章节）。"""
    result: list[dict] = []
    for evt in events:
        sp = evt.get("story_position")
        if isinstance(sp, dict):
            if sp.get("chapter_id", 0) < chapter:
                result.append(evt)
        else:
            # 无 story_position 的事件视为历史事件
            result.append(evt)
    return result


def _events_at_chapter(
    events: list[dict], chapter: int
) -> list[dict]:
    """过滤出指定章节的事件。"""
    result: list[dict] = []
    for evt in events:
        sp = evt.get("story_position")
        if isinstance(sp, dict) and sp.get("chapter_id") == chapter:
            result.append(evt)
    return result


def _events_after_chapter(
    events: list[dict], chapter: int
) -> list[dict]:
    """过滤出指定章节之后的事件。"""
    result: list[dict] = []
    for evt in events:
        sp = evt.get("story_position")
        if isinstance(sp, dict) and sp.get("chapter_id", 0) > chapter:
            result.append(evt)
    return result


def _build_causal_chain(events: list[dict]) -> list[dict]:
    """从事件列表构建因果链。

    因果链格式：每个节点包含 event_id、event_type、description、next_event_id。
    通过 parent_event_id 链连接事件。
    """
    if not events:
        return []

    # 建立 event_id → event 的索引
    event_index: dict[str, dict] = {e["id"]: e for e in events}

    chain: list[dict] = []
    for evt in events:
        node = {
            "event_id": evt.get("id"),
            "event_type": evt.get("event_type", "?"),
            "description": evt.get("description", ""),
            "occurred_at": evt.get("occurred_at"),
            "next_event_id": None,
            "impacts_summary": [],
        }

        # 收集 impacts 摘要
        for imp in evt.get("impacts", []):
            if imp.get("description"):
                node["impacts_summary"].append(imp["description"])

        # 找下一个事件（parent_event_id 指向当前事件的事件）
        for other in events:
            if other.get("parent_event_id") == evt.get("id"):
                node["next_event_id"] = other.get("id")
                break

        chain.append(node)

    return chain


def _find_unresolved_events(
    events: list[dict],
    chapter: int,
    focus_entity_id: Optional[str] = None,
) -> list[dict]:
    """查找未解决事件（影响尚未完全显现的事件）。

    未解决事件定义：
    - 事件在当前章节或之前发生
    - 事件的 impacts 涉及指定的 focus_entity
    - 事件没有后续事件（parent_event_id 链中断）

    如果 focus_entity_id 为 None，返回所有未解决事件。
    """
    if not events:
        return []

    # 建立 event_id → 被引用为 parent 的集合
    referenced_as_parent: set[str] = set()
    for evt in events:
        parent_id = evt.get("parent_event_id")
        if parent_id:
            referenced_as_parent.add(parent_id)

    unresolved: list[dict] = []
    for evt in events:
        sp = evt.get("story_position")
        if not isinstance(sp, dict):
            continue
        if sp.get("chapter_id", 0) > chapter:
            continue

        # 事件没有被其他事件引用为 parent → 未解决
        if evt.get("id") not in referenced_as_parent:
            # 如果指定了 focus_entity，检查 impacts 是否涉及
            if focus_entity_id:
                impacts = evt.get("impacts", [])
                if not any(
                    imp.get("target_id") == focus_entity_id for imp in impacts
                ):
                    continue
            unresolved.append(evt)

    return unresolved


class TimelineBuilder:
    """时间线构建器（M2.6 独立模块）。

    职责：
    - 从 events + event_impacts 构建时间线上下文
    - 不直接修改 ContextBuilder
    - 输出 TimelineContext

    参数：
    - novel_id: 小说 id
    - branch_id: 分支 id（默认 'main'）
    - chapter: 目标章节（可选，用于按章节过滤）
    - focus_entity_id: 焦点实体 id（可选，用于过滤相关事件）
    - event_limit: 最大事件数（默认 20）
    """

    async def build_timeline(
        self,
        novel_id: str,
        *,
        branch_id: str = "main",
        chapter: Optional[int] = None,
        focus_entity_id: Optional[str] = None,
        event_limit: int = 20,
    ) -> TimelineContext:
        """构建时间线上下文。

        数据流：
        novel_id / branch_id / chapter
            → query_events (事件序列)
            → query_event_impacts (影响)
            → ImpactResolver.apply (投影验证)
            → build_causal_chain (因果链)
            → TimelineContext

        返回 TimelineContext（含 current_events / previous_events / causal_chain / unresolved_events）。
        """
        # 1. 获取分支事件（含 impacts）
        events = get_branch_events(
            novel_id,
            branch_id=branch_id,
            include_ancestor_events=True,
            limit=event_limit,
        )

        if not events:
            return TimelineContext(total_events=0)

        total_events = len(events)

        if chapter is not None:
            # 2a. 按章节过滤
            current_events = _events_at_chapter(events, chapter)
            previous_events = _events_before_chapter(events, chapter)
            unresolved_events = _find_unresolved_events(
                events, chapter, focus_entity_id
            )
        else:
            # 2b. 无章节过滤：最近的事件为 current，其余为 previous
            if len(events) <= 3:
                current_events = events
                previous_events = []
            else:
                current_events = events[-3:]
                previous_events = events[:-3]
            unresolved_events = []

        # 3. 构建因果链
        causal_chain = _build_causal_chain(events)

        return TimelineContext(
            current_events=current_events,
            previous_events=previous_events,
            causal_chain=causal_chain,
            unresolved_events=unresolved_events,
            total_events=total_events,
        )


# 全局单例（无状态，可安全复用）
_timeline_builder_singleton: Optional[TimelineBuilder] = None


def get_timeline_builder() -> TimelineBuilder:
    """获取 TimelineBuilder 单例。"""
    global _timeline_builder_singleton
    if _timeline_builder_singleton is None:
        _timeline_builder_singleton = TimelineBuilder()
    return _timeline_builder_singleton


__all__ = [
    "TimelineContext",
    "TimelineBuilder",
    "get_timeline_builder",
]
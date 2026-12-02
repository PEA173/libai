"""NarrativeFactCompiler — GraphProjection → 叙事事实文本（M2.5-T1）。

核心约束（M2.5 冻结决策）：
- 纯函数：无 IO、无 DB、无副作用。输入 GraphProjection，输出 str。
- 禁止直接读取 legacy app.db（本模块纯函数，天然满足）。
- 复用 M2.4 GraphProjection 数据结构（GraphNode/GraphLink/GraphMeta）。
- 稳定排序输出：相同输入→相同文本，保证 context_hash 稳定（用户 T1 约束）。
- 不直接暴露 nodes/links 给 LLM，编译为叙事事实（用户决策 3）。

三级粒度（用户 Q1）：
- world  : 全局世界状态摘要（Layer 2 默认用此级）
- entity : 单角色快照 + 直系关系（focus_entity_id 必填）
- scene  : 当前章节相关实体 + 章节有效关系（chapter 必填）

编译规则：
- 实体段：`{name}（{entity_type_label}）：{summary}`，按 importance 降序 + id 升序
- 关系段：`{source_name}与{target_name}存在{relation_label}关系。首次出现于第{N}章。强度{label}。`
- deleted 状态实体不编译（继承 M2.4 过滤契约）
- 章节范围：scene 粒度按 start/end_chapter 过滤关系

Pydantic 强校验（硬约束 3）：输入 GraphProjection 已是 Pydantic 模型，本模块对其字段
做防御性读取（硬约束 6），非法字段降级为默认值而非抛异常。
"""
from typing import Literal, Optional

from backend.app.world_model.models import GraphProjection

# ============================================================
# 常量：类型/关系标签映射（稳定，不依赖外部状态）
# ============================================================

ENTITY_TYPE_LABELS: dict[str, str] = {
    "character": "角色",
    "location": "地点",
    "event": "事件",
    "faction": "势力",
    "item": "物品",
}

# 关系类型→中文标签。relation_type 是自由字符串，未命中时回退到原值。
# 覆盖常见关系；未覆盖的以原文透传（保证信息不丢失，hash 稳定）。
RELATION_TYPE_LABELS: dict[str, str] = {
    "friend": "友好",
    "rival": "敌对",
    "enemy": "敌对",
    "ally": "同盟",
    "related": "关联",
    "family": "亲属",
    "lover": "恋人",
    "mentor": "师徒",
    "subordinate": "从属",
    "visits": "到访",
    "belongs_to": "归属",
    "located_in": "位于",
}

Granularity = Literal["entity", "scene", "world"]


# ============================================================
# 内部工具
# ============================================================


def _entity_type_label(entity_type: str) -> str:
    """实体类型→中文标签，未知类型回退原值。"""
    return ENTITY_TYPE_LABELS.get(entity_type, entity_type)


def _relation_label(relation_type: str) -> str:
    """关系类型→中文标签，未知类型回退原值（保证信息不丢失）。"""
    return RELATION_TYPE_LABELS.get(relation_type, relation_type or "关联")


def _strength_label(strength: float) -> str:
    """强度→标签。strength 为 0-10 scale（graph_builder 透传 relationships.strength）。

    阈值：>=7 较高 / >=4 中等 / else 较低。
    """
    if strength >= 7:
        return "较高"
    if strength >= 4:
        return "中等"
    return "较低"


def _node_summary(node) -> str:
    """从 node.attributes 防御性提取 summary（硬约束 6）。"""
    attrs = node.attributes if isinstance(node.attributes, dict) else {}
    summary = attrs.get("summary")
    return summary if isinstance(summary, str) and summary else ""


def _is_deleted(node) -> bool:
    """判断节点是否为 deleted 状态（继承 M2.4 过滤契约）。

    status 来源优先级：node.status（GraphNode 顶层）→ attributes.status。
    """
    status = node.status
    if status is None and isinstance(node.attributes, dict):
        status = node.attributes.get("status")
    return status == "deleted"


def _sort_nodes(nodes):
    """稳定排序：importance 降序 + id 升序（保证 context_hash 稳定）。"""
    return sorted(nodes, key=lambda n: (-_safe_importance(n), n.id))


def _sort_links(links):
    """稳定排序：source + target + relation_type 升序（保证 context_hash 稳定）。"""
    return sorted(links, key=lambda l: (l.source, l.target, l.relation_type))


def _safe_importance(node) -> int:
    """防御性读取 importance（硬约束 6）。"""
    imp = node.importance
    return imp if isinstance(imp, int) else 3


def _build_name_map(projection: GraphProjection) -> dict[str, str]:
    """构建 id→name 映射（关系编译需要把 source/target id 解析为名字）。"""
    return {n.id: n.name for n in projection.nodes}


def _format_entity_line(node) -> str:
    """格式化单实体行：`{name}（{type_label}）：{summary}`。"""
    summary = _node_summary(node)
    if summary:
        return f"{node.name}（{_entity_type_label(node.entity_type)}）：{summary}"
    return f"{node.name}（{_entity_type_label(node.entity_type)}）"


def _format_relation_line(link, name_map: dict[str, str]) -> str:
    """格式化单关系行。

    `{source_name}与{target_name}存在{relation_label}关系。首次出现于第{N}章。强度{label}。`
    缺省章节时省略「首次出现于」子句（防御性，硬约束 6）。
    """
    source_name = name_map.get(link.source, link.source)
    target_name = name_map.get(link.target, link.target)
    label = _relation_label(link.relation_type)
    parts = [f"{source_name}与{target_name}存在{label}关系"]
    if link.start_chapter is not None:
        parts.append(f"首次出现于第{link.start_chapter}章")
    parts.append(f"强度{_strength_label(link.strength)}")
    return "。".join(parts) + "。"


def _filter_links_by_chapter(links, chapter: int):
    """章节过滤：(start IS NULL OR start<=chapter) AND (end IS NULL OR end>=chapter)。"""
    return [
        l for l in links
        if (l.start_chapter is None or l.start_chapter <= chapter)
        and (l.end_chapter is None or l.end_chapter >= chapter)
    ]


def _filter_deleted_relationships(links, deleted_ids: set[str]):
    """剔除端点为已删实体的孤儿边（继承 M2.4 端点过滤契约）。"""
    return [
        l for l in links
        if l.source not in deleted_ids and l.target not in deleted_ids
    ]


# ============================================================
# 三级粒度编译
# ============================================================


def _compile_world(projection: GraphProjection) -> str:
    """world 粒度：全局世界状态摘要。Layer 2 默认用此级。"""
    live_nodes = [n for n in projection.nodes if not _is_deleted(n)]
    deleted_ids = {n.id for n in projection.nodes if _is_deleted(n)}
    live_links = _filter_deleted_relationships(projection.links, deleted_ids)

    name_map = _build_name_map(projection)
    lines: list[str] = []

    if live_nodes:
        lines.append("## 实体")
        for n in _sort_nodes(live_nodes):
            lines.append(_format_entity_line(n))

    if live_links:
        lines.append("## 关系")
        for l in _sort_links(live_links):
            lines.append(_format_relation_line(l, name_map))

    return "\n".join(lines)


def _compile_entity(projection: GraphProjection, focus_entity_id: str) -> str:
    """entity 粒度：单角色快照 + 直系关系。focus_entity_id 必填。"""
    name_map = _build_name_map(projection)
    focus = next((n for n in projection.nodes if n.id == focus_entity_id), None)
    if focus is None:
        return ""  # 防御性：焦点实体不存在返回空（硬约束 6）

    lines: list[str] = []
    # 焦点实体详情
    lines.append("## 焦点实体")
    lines.append(_format_entity_line(focus))

    # 直系关系（source 或 target 为焦点；剔除 deleted 焦点）
    if not _is_deleted(focus):
        direct_links = [
            l for l in projection.links
            if l.source == focus_entity_id or l.target == focus_entity_id
        ]
        if direct_links:
            lines.append("## 直系关系")
            for l in _sort_links(direct_links):
                lines.append(_format_relation_line(l, name_map))

    return "\n".join(lines)


def _compile_scene(projection: GraphProjection, chapter: int) -> str:
    """scene 粒度：当前章节相关实体 + 章节有效关系。chapter 必填。"""
    active_links = _filter_links_by_chapter(projection.links, chapter)
    # 章节相关实体 = 有效关系的端点（去重，剔除 deleted）
    deleted_ids = {n.id for n in projection.nodes if _is_deleted(n)}
    active_links = _filter_deleted_relationships(active_links, deleted_ids)

    relevant_ids: set[str] = set()
    for l in active_links:
        relevant_ids.add(l.source)
        relevant_ids.add(l.target)
    relevant_nodes = [
        n for n in projection.nodes
        if n.id in relevant_ids and not _is_deleted(n)
    ]

    name_map = _build_name_map(projection)
    lines: list[str] = []

    if relevant_nodes:
        lines.append(f"## 第{chapter}章相关实体")
        for n in _sort_nodes(relevant_nodes):
            lines.append(_format_entity_line(n))

    if active_links:
        lines.append(f"## 第{chapter}章有效关系")
        for l in _sort_links(active_links):
            lines.append(_format_relation_line(l, name_map))

    return "\n".join(lines)


# ============================================================
# 公共 API
# ============================================================


def compile_narrative_facts(
    projection: GraphProjection,
    granularity: Granularity = "world",
    focus_entity_id: Optional[str] = None,
    chapter: Optional[int] = None,
) -> str:
    """GraphProjection → 叙事事实文本。

    参数：
    - projection: M2.4 GraphProjection（nodes/links/meta，Pydantic 强校验）
    - granularity: 编译粒度
        * world  : 全局摘要（Layer 2 默认）
        * entity : 单角色（需 focus_entity_id）
        * scene  : 章节切片（需 chapter）
    - focus_entity_id: entity 粒度的焦点实体 id
    - chapter: scene 粒度的章节号

    返回：稳定排序的叙事事实文本（相同输入→相同输出，保证 context_hash 稳定）。
    空图谱返回空串（硬约束 6，不抛异常）。

    纯函数：无 IO、无 DB、无副作用。
    """
    if projection is None:
        return ""

    if granularity == "entity":
        if not focus_entity_id:
            return ""  # 防御性：entity 粒度缺焦点返回空
        return _compile_entity(projection, focus_entity_id)

    if granularity == "scene":
        if chapter is None:
            return ""  # 防御性：scene 粒度缺章节返回空
        return _compile_scene(projection, chapter)

    return _compile_world(projection)


__all__ = ["compile_narrative_facts", "Granularity"]

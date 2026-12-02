"""Graph Projection Layer（M2.4-T3）。

职责边界（SOLID 单一职责）：
- 本模块只做「图谱投影」：实体存在性查询 + 版本解析调用 + 关系过滤/合并 + 删除过滤
- 不直接做版本链合并（复用 branch_resolver.resolve_entity_version）
- 不直接读 Markdown / 不写任何表（纯只读）
- 不做 HTTP 响应组装（返回 GraphProjection 给 api.py）

视图判定（互斥，优先级 version > at_chapter > branch ≠ main > current）：
- current : branch=main, version=None, at_chapter=None（默认，等价旧行为）
- chapter : at_chapter=N（关系按 start/end_chapter 过滤，history_precision=chapter）
- branch  : branch≠main（关系合并 relationship_overrides，history_precision=exact）
- version : version=N（实体精确版本，关系用当前 main，history_precision=mixed）

混合历史模型（用户决策 1）：
- 实体：版本级历史（EntityVersion + resolve_entity_version）
- 关系：章节有效期历史（start_chapter/end_chapter 过滤）
- 不引入 relationship_versions（延后到 Relationship Evolution 阶段）

分支机制（用户决策 2）：
- 实体：entity_versions + resolve_entity_version（M2.2 就绪）
- 关系：relationships.branch_id + relationship_overrides（M1 就绪）

架构风险点（world_branch vs entity_branch id 空间）：
- entity_versions.branch_id 存 entity_branches.id（ebr_xxx）或 'main'
- relationships.branch_id 存 world_branches.id（main/sim_xxx）
- 非 main 分支视图下 resolve_entity_version 查不到版本 → 降级 main latest
- M2.4 只做"读取"，branch 视图实体降级 main，M3 AI Simulation 填充分支版本后自动生效

导入约定（双上下文兼容，与 branch_resolver.py / versioning.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import json
import logging
from typing import Any

from .branch_resolver import resolve_entity_version
from .models import (
    GraphLink,
    GraphMeta,
    GraphNode,
    GraphProjection,
    Relationship,
    RelationshipPatch,
)
from .versioning import _get_conn

logger = logging.getLogger(__name__)


# ============================================================
# 视图判定（纯函数，无 IO）
# ============================================================


def _determine_view(
    branch_id: str, version: int | None, at_chapter: int | None
) -> tuple[str, str]:
    """判定视图模式与 history_precision。

    优先级（互斥）：version > at_chapter > branch ≠ main > current。
    返回 (view, history_precision)。
    """
    if version is not None:
        return ("version", "mixed")
    if at_chapter is not None:
        return ("chapter", "chapter")
    if branch_id != "main":
        return ("branch", "exact")
    return ("current", "exact")


# ============================================================
# 节点构建（实体版本解析 + 删除过滤）
# ============================================================


def _build_nodes(
    conn: Any,
    novel_id: str,
    branch_id: str,
    version: int | None,
    at_chapter: int | None,
) -> list[GraphNode]:
    """构建图谱节点（版本感知 + 删除过滤）。

    流程：
    1. 候选实体：entities_index WHERE branch_id IN ('main', target) 并集
    2. 逐实体 resolve_entity_version；None 时降级 main；仍 None 跳过
    3. 删除过滤：resolved.attributes.status == 'deleted' 跳过（版本感知）
    4. 字段组装 + Pydantic 强校验
    """
    rows = conn.execute(
        "SELECT id, name, entity_type, importance, status FROM entities_index "
        "WHERE branch_id IN ('main', ?)",
        (branch_id,),
    ).fetchall()

    nodes: list[GraphNode] = []
    for r in rows:
        entity_id = r["id"]
        try:
            resolved = resolve_entity_version(
                novel_id, entity_id, branch_id=branch_id, version=version
            )
            # 降级策略（架构风险点务实方案）：
            # 1. version=N 无该版本 → 取 latest（version=None），符合"第 N 版时的世界"语义
            # 2. 非 main 分支无版本 → 降级 main latest（world_branch vs entity_branch id 空间）
            if resolved is None and version is not None:
                resolved = resolve_entity_version(
                    novel_id, entity_id, branch_id=branch_id, version=None
                )
            if resolved is None and branch_id != "main":
                resolved = resolve_entity_version(
                    novel_id, entity_id, branch_id="main", version=None
                )

            if resolved is not None:
                # 有版本链：版本感知删除过滤 + resolved 字段
                attrs = resolved.attributes or {}
                if attrs.get("status") == "deleted":
                    continue
                importance = attrs.get("importance")
                if importance is None:
                    importance = r["importance"] if r["importance"] is not None else 3
                status = attrs.get("status") or r["status"]
                node = GraphNode(
                    id=entity_id,
                    name=resolved.name,
                    entity_type=resolved.entity_type,
                    importance=int(importance),
                    status=status,
                    attributes=attrs,
                )
            else:
                # 无版本链（M1 数据兼容）：降级 entities_index 当前状态
                if r["status"] == "deleted":
                    continue
                importance = r["importance"] if r["importance"] is not None else 3
                node = GraphNode(
                    id=entity_id,
                    name=r["name"],
                    entity_type=r["entity_type"],
                    importance=int(importance),
                    status=r["status"],
                    attributes={},
                )
            nodes.append(node)
        except Exception as e:
            # 单实体异常隔离（防御性）：跳过该实体，其他继续
            logger.error(
                "[graph_builder] 节点解析失败 entity=%s: %s", entity_id, e,
                exc_info=True,
            )
            continue
    return nodes


# ============================================================
# 关系构建（分支合并 + 章节过滤 + 端点过滤）
# ============================================================


def _build_links(
    conn: Any,
    branch_id: str,
    version: int | None,
    at_chapter: int | None,
    node_id_set: set[str],
) -> list[GraphLink]:
    """构建图谱边（分支合并 + 章节过滤 + 删除过滤 + 端点过滤）。

    流程：
    1. base: relationships WHERE branch_id='main'
    2. branch 视图：合并 relationship_overrides（delete/modify/add）+ 追加分支专属
    3. chapter 视图：start/end_chapter 过滤
    4. 删除关系过滤：status='deleted' 剔除
    5. 端点过滤：source/target ∈ node_id_set（防孤儿边）
    6. Pydantic 强校验 GraphLink
    """
    view, _ = _determine_view(branch_id, version, at_chapter)

    # Step 1: base = main 关系
    base_rows = conn.execute(
        "SELECT * FROM relationships WHERE branch_id='main'"
    ).fetchall()
    rels: dict[str, dict] = {r["id"]: dict(r) for r in base_rows}

    # Step 2: branch 视图合并 relationship_overrides
    if view == "branch":
        overrides = conn.execute(
            "SELECT relationship_id, operation, override_value, new_relation_data "
            "FROM relationship_overrides WHERE branch_id=?",
            (branch_id,),
        ).fetchall()
        for ov in overrides:
            try:
                op = ov["operation"]
                rel_id = ov["relationship_id"]
                if op == "delete":
                    rels.pop(rel_id, None)
                elif op == "modify":
                    raw = ov["override_value"]
                    patch = RelationshipPatch(**json.loads(raw))
                    target = rels.get(rel_id)
                    if target is not None:
                        for k, v in patch.model_dump(exclude_none=True).items():
                            target[k] = v
                elif op == "add":
                    raw = ov["new_relation_data"]
                    new_rel = Relationship(**json.loads(raw))
                    rels[new_rel.id] = new_rel.model_dump()
            except Exception as e:
                # 单 override 异常隔离：跳过该 override，其他继续
                logger.error(
                    "[graph_builder] relationship_overrides 应用失败 op=%s rel=%s: %s",
                    ov["operation"], ov["relationship_id"], e, exc_info=True,
                )
                continue

        # 追加分支专属关系
        branch_rows = conn.execute(
            "SELECT * FROM relationships WHERE branch_id=?", (branch_id,)
        ).fetchall()
        for r in branch_rows:
            rels[r["id"]] = dict(r)

    # Step 3: chapter 视图章节过滤
    if view == "chapter" and at_chapter is not None:
        rels = {
            rid: r for rid, r in rels.items()
            if (r.get("start_chapter") is None or r["start_chapter"] <= at_chapter)
            and (r.get("end_chapter") is None or r["end_chapter"] >= at_chapter)
        }

    # Step 4 + 5: 删除过滤 + 端点过滤 + 组装
    links: list[GraphLink] = []
    for r in rels.values():
        if r.get("status") == "deleted":
            continue
        source = r.get("source_id")
        target = r.get("target_id")
        if source not in node_id_set or target not in node_id_set:
            continue
        try:
            link = GraphLink(
                source=source,
                target=target,
                relation_type=r.get("relation_type") or "related",
                strength=float(r.get("strength") or 1.0),
                start_chapter=r.get("start_chapter"),
                end_chapter=r.get("end_chapter"),
            )
            links.append(link)
        except Exception as e:
            logger.error(
                "[graph_builder] GraphLink 校验失败 source=%s target=%s: %s",
                source, target, e, exc_info=True,
            )
            continue
    return links


# ============================================================
# 公共 API
# ============================================================


def build_graph(
    novel_id: str,
    branch_id: str = "main",
    version: int | None = None,
    at_chapter: int | None = None,
) -> GraphProjection:
    """构建版本感知图谱投影。

    参数：
    - branch_id: 分支 id（默认 'main'）
    - version: 实体版本号（精确版本视图，history_precision=mixed）
    - at_chapter: 章节编号（历史章节视图，history_precision=chapter）

    返回 GraphProjection（Pydantic 模型，硬约束 3）。

    无 db 返回空图谱 + meta（硬约束 6）。
    整体异常抛 RuntimeError（硬约束 9，让 api.py 转错误响应）。
    """
    view, history_precision = _determine_view(branch_id, version, at_chapter)
    meta = GraphMeta(
        view=view,
        branch_id=branch_id,
        version=version,
        at_chapter=at_chapter,
        history_precision=history_precision,
        relationship_versioning=False,
    )

    conn = _get_conn(novel_id)
    if conn is None:
        # 硬约束 6：无 db 返回空图谱（含 meta）
        return GraphProjection(nodes=[], links=[], meta=meta)
    try:
        nodes = _build_nodes(conn, novel_id, branch_id, version, at_chapter)
        node_id_set = {n.id for n in nodes}
        links = _build_links(conn, branch_id, version, at_chapter, node_id_set)
        return GraphProjection(nodes=nodes, links=links, meta=meta)
    except Exception as e:
        logger.error(
            "[graph_builder] build_graph 失败 novel=%s: %s", novel_id, e, exc_info=True
        )
        # 硬约束 9：抛有意义错误，不静默返回
        raise RuntimeError(f"图谱构建失败: {e}") from e
    finally:
        conn.close()


__all__ = ["build_graph"]

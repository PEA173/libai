"""ContextBuilder — M2.5-T3 集成层。

核心约束（M2.5 冻结决策 1 + 用户 T3 约束）：
- 输入：novel_id(str) / version / branch_id / context options
- 输出：Layer 2 可消费的 ContextBundle（settings_text + precision_metadata + projection + timeline）
- 不负责缓存（T4 ContextHashFreezer 负责）
- 不负责失效（T4 EventBus subscriber 负责）
- 不修改 PromptLayerAssembler 外部接口（T4 只换 _build_settings_text 内部数据源）
- 不引入新的 Context 存储格式（不落盘、不持久化）

M2.6 扩展（用户冻结）：
- ContextBundle 新增 timeline 字段（TimelineContext）
- TimelineBuilder 作为独立模块，不塞入 ContextBuilder
- 向后兼容：timeline 为可选字段，M2.5 消费者不受影响

集成三件套（SOLID：本模块只做编排，不做事实计算）：
1. branch_context_resolver : 显式分支解析 + precision metadata 声明
2. graph_builder (M2.4)   : GraphProjection 投影（版本感知）
3. narrative_fact_compiler : GraphProjection → 叙事事实文本（稳定排序）
4. timeline_builder (M2.6) : 时间线上下文（事件历史 + 因果链）

数据流：
```
novel_id/version/branch_id/options
        │
        ├──────────────────────────────────┐
        ▼                                  ▼
resolveWorldBranchContext         timeline_builder.build_timeline
        │                                  │
        ▼                                  ▼
build_precision_metadata          TimelineContext
        │
        ▼
graph_builder.build_graph ──► GraphProjection
        │
        ▼
narrative_fact_compiler  ───► 叙事事实文本（str）
        │
        ▼
ContextBundle(settings_text, precision_metadata, projection, timeline)
```

视图判定（与 graph_builder._determine_view 对齐，单一真源）：
- version 视图：version is not None
- chapter 视图：version is None and chapter is not None
- branch 视图：version is None and chapter is None and branch_id != "main"
- current 视图：其余

防御性（硬约束 6）：
- novel_id 为空 / None → 返回空 ContextBundle（不抛异常）
- build_graph 抛 RuntimeError → 降级为空 projection + warning，不中断 Layer 2
- 空图谱 → settings_text 仅含 preamble，narrative 段为空串
- timeline_builder 异常 → 降级为空 TimelineContext，不中断整体流程

稳定性（用户 T1/T3 约束）：
- preamble + narrative_facts 均为稳定排序输出
- 相同输入 → 相同 settings_text → 相同 context_hash（T4 hash 算法不变即可继承）

novel_id 类型统一（M2.5 用户 T4 约束）：
- 本模块全部使用 str novel_id，禁止 int → str 转换
- T4 升级 ContextHashFreezer 时统一接口为 str
"""
import logging
from dataclasses import dataclass
from typing import Literal, Optional

from backend.app.core.ai_context.branch_context_resolver import (
    BranchResolution,
    View,
    build_precision_metadata,
    resolveWorldBranchContext,
)
from backend.app.core.ai_context.narrative_fact_compiler import (
    Granularity,
    compile_narrative_facts,
)
from backend.app.core.ai_context.precision_metadata import PrecisionMetadata
from backend.app.core.ai_context.timeline_builder import (
    TimelineContext,
    get_timeline_builder,
)
from backend.app.world_model.graph_builder import build_graph
from backend.app.world_model.models import (
    GraphMeta,
    GraphProjection,
)

logger = logging.getLogger(__name__)


# ============================================================
# 视图判定（与 graph_builder._determine_view 对齐，避免双真源）
# ============================================================


def _determine_view(
    branch_id: str,
    version: Optional[int],
    chapter: Optional[int],
) -> View:
    """视图判定（纯函数，无 IO）。

    优先级：version > chapter > branch≠main > current。
    与 graph_builder._determine_view 完全对齐，保证本模块的 precision_metadata
    声明与 build_graph 返回的 GraphMeta 视图一致。

    不直接复用 graph_builder._determine_view 的原因是：graph_builder 返回
    (view, history_precision) 元组用于 GraphMeta；本模块需要 View 字面量
    用于 build_precision_metadata。两侧语义对齐即可。
    """
    if version is not None:
        return "version"
    if chapter is not None:
        return "chapter"
    if branch_id != "main":
        return "branch"
    return "current"


def _view_to_history_precision(view: View) -> str:
    """view → history_precision 映射（与 graph_builder._determine_view 对齐）。

    - version → mixed（实体版本精确 + 关系当前 main）
    - chapter → chapter（关系按章节过滤）
    - branch / current → exact
    """
    if view == "version":
        return "mixed"
    if view == "chapter":
        return "chapter"
    return "exact"


def _empty_projection(
    view: View,
    branch_id: str,
    version: Optional[int],
    chapter: Optional[int],
) -> GraphProjection:
    """构造空 GraphProjection（含 meta），用于防御性降级路径。

    与 graph_builder 无 db 路径返回值形状一致（nodes=[], links=[], meta=GraphMeta）。
    history_precision 由 view 推导，保证与 build_graph 正常路径语义对齐。
    """
    return GraphProjection(
        nodes=[],
        links=[],
        meta=GraphMeta(
            view=view,
            branch_id=branch_id,
            version=version,
            at_chapter=chapter,
            history_precision=_view_to_history_precision(view),
            relationship_versioning=False,
        ),
    )


# ============================================================
# ContextBundle 输出模型
# ============================================================


@dataclass(frozen=True)
class ContextBundle:
    """ContextBuilder 输出包（Layer 2 可消费）。

    字段：
    - settings_text: Layer 2 settings_text 文本（preamble + narrative facts）
        直接进入 ContextHashFreezer 的 hash 计算输入。
    - precision_metadata: 精度声明（同时是 preamble 的来源，便于上游独立检查）
    - projection: 原始 GraphProjection（供调试/审计/未来 Simulation 复用，
        Layer 2 不直接消费 projection；保持引用不增加 hash 风险，因为 hash
        只依赖 settings_text）
    - timeline: 时间线上下文（M2.6 新增，可选）。
        包含 current_events / previous_events / causal_chain / unresolved_events。
        None 表示当前无事件数据或 timeline_builder 降级。

    frozen=True：可哈希，便于测试断言与缓存键构造。
    """

    settings_text: str
    precision_metadata: PrecisionMetadata
    projection: GraphProjection
    timeline: Optional[TimelineContext] = None


# ============================================================
# 公共 API
# ============================================================


def build_context(
    novel_id: str,
    *,
    branch_id: str = "main",
    version: Optional[int] = None,
    chapter: Optional[int] = None,
    granularity: Granularity = "world",
    focus_entity_id: Optional[str] = None,
) -> ContextBundle:
    """构建 Layer 2 可消费的 ContextBundle（同步，无缓存，无 IO 副作用）。

    参数：
    - novel_id: 小说 id（str，per-novel world_model.db 归属标识）
    - branch_id: 分支 id（默认 'main'）
    - version: 实体版本号（精确版本视图；非 None 时优先级最高）
    - chapter: 章节号（chapter 视图；scene 粒度同时用于关系过滤）
    - granularity: 叙事事实编译粒度（world/entity/scene），默认 'world'
    - focus_entity_id: entity 粒度的焦点实体 id（granularity='entity' 时必填）

    返回 ContextBundle（含 settings_text / precision_metadata / projection）。

    防御性（硬约束 6）：
    - novel_id 为空 → 返回空 ContextBundle（preamble 仍含 'exact' 默认声明）
    - build_graph 异常 → 降级空 projection，settings_text 仍可生成（preamble + 空叙事）
    - 不抛异常给 Layer 2，保证 prompt 组装不中断

    稳定性：
    - 相同输入 → 相同 settings_text（preamble 稳定 + narrative_facts 稳定）
    - T4 ContextHashFreezer 沿用 SHA-256 即可继承稳定性
    """
    # 防御性：novel_id 为空返回空 bundle（硬约束 6）
    if not novel_id:
        logger.warning("[context_builder] novel_id 为空，返回空 ContextBundle")
        empty_view = _determine_view(branch_id, version, chapter)
        empty_projection = _empty_projection(
            empty_view, branch_id, version, chapter
        )
        empty_resolution = BranchResolution(
            resolved_branch_id="main",
            resolution="exact",
            original_branch_id=branch_id,
        )
        empty_pm = build_precision_metadata(empty_view, empty_resolution, version)
        return ContextBundle(
            settings_text=empty_pm.to_preamble(),
            precision_metadata=empty_pm,
            projection=empty_projection,
            timeline=None,
        )

    # 1. 分支解析（显式 fallback，不静默）
    branch_resolution = resolveWorldBranchContext(novel_id, branch_id)

    # 2. 视图判定 + precision metadata
    view = _determine_view(branch_id, version, chapter)
    precision_metadata = build_precision_metadata(
        view, branch_resolution, version
    )

    # 3. GraphProjection（M2.4，版本感知）
    #    build_graph 异常时降级为空 projection（硬约束 6 + 9：不中断 Layer 2）
    try:
        projection = build_graph(
            novel_id,
            branch_id=branch_id,
            version=version,
            at_chapter=chapter,
        )
    except RuntimeError as e:
        logger.warning(
            "[context_builder] build_graph 失败，降级空 projection: %s", e
        )
        projection = _empty_projection(view, branch_id, version, chapter)
    except Exception as e:  # 兜底：未知异常也降级（硬约束 6）
        logger.error(
            "[context_builder] build_graph 未知异常，降级空 projection: %s",
            e,
            exc_info=True,
        )
        projection = _empty_projection(view, branch_id, version, chapter)

    # 4. 叙事事实编译（纯函数，稳定排序）
    narrative_text = compile_narrative_facts(
        projection,
        granularity=granularity,
        focus_entity_id=focus_entity_id,
        chapter=chapter,
    )

    # 5. 组装 settings_text：preamble + narrative facts
    #    preamble 在前（精度声明优先；LLM 需先理解上下文边界再读事实）
    #    narrative_text 为空时仅保留 preamble（避免多余空行影响 hash 稳定）
    preamble = precision_metadata.to_preamble()
    if narrative_text:
        settings_text = f"{preamble}\n\n{narrative_text}"
    else:
        settings_text = preamble

    # 6. M2.6 时间线上下文（独立模块，异常降级不中断整体流程）
    timeline: Optional[TimelineContext] = None
    try:
        timeline_builder = get_timeline_builder()
        # timeline_builder.build_timeline 是 async，需要 await
        # 但 build_context 是同步函数。为保持向后兼容，使用 asyncio 适配。
        import asyncio

        try:
            loop = asyncio.get_running_loop()
            # 已在事件循环中，不能直接 await，使用 create_task
            # 由于这是同步函数，降级为 None
            logger.debug(
                "[context_builder] build_context 在异步上下文中调用，"
                "timeline 降级为 None（请使用 build_context_async）"
            )
        except RuntimeError:
            # 无事件循环，可以使用 asyncio.run
            timeline = asyncio.run(
                timeline_builder.build_timeline(
                    novel_id,
                    branch_id=branch_id,
                    chapter=chapter,
                    focus_entity_id=focus_entity_id,
                )
            )
    except Exception as e:
        logger.warning(
            "[context_builder] timeline_builder 异常，降级为空 timeline: %s", e
        )

    return ContextBundle(
        settings_text=settings_text,
        precision_metadata=precision_metadata,
        projection=projection,
        timeline=timeline,
    )


__all__ = [
    "ContextBundle",
    "build_context",
]

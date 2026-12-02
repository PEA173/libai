"""branch_context_resolver — 显式分支解析（M2.5-T2）。

核心约束（用户 Q2 + M2.4 冻结 2）：
- 禁止静默 fallback。分支解析必须显式返回 resolution 状态。
- main → main : exact
- sim_xxx → main: fallback（实体降级 main latest，关系仍合并 sim_xxx overrides）
- 当前实现为降级声明，不做真实 World Branch → Entity Branch 映射（M3 处理）

version=N 语义（M2.5 冻结决策 5）：
- Entity Snapshot(version=N) + Current Relationship Projection
- 由 build_precision_metadata 据视图参数产出 PrecisionMetadata

设计原则（SOLID）：
- resolveWorldBranchContext 只管分支解析语义，不查 DB（纯声明）
- build_precision_metadata 组合 view + resolution + version → PrecisionMetadata
- 实际数据获取由 graph_builder（M2.4）处理，本模块只声明精度边界
"""
from dataclasses import dataclass
from typing import Literal, Optional

from backend.app.core.ai_context.precision_metadata import (
    LIMITATION_ENTITY_BRANCH_FALLBACK,
    LIMITATION_RELATIONSHIP_HISTORY_PARTIAL,
    PrecisionMetadata,
)

View = Literal["current", "chapter", "branch", "version"]
Resolution = Literal["exact", "fallback"]


@dataclass(frozen=True)
class BranchResolution:
    """分支解析结果（显式声明，不静默）。

    - resolved_branch_id: 实际使用的 entity branch id（main 或降级后的 main）
    - resolution: exact（main→main）/ fallback（sim_xxx→main 实体降级）
    - original_branch_id: 调用方传入的 branch_id（保留原值供诊断/声明）
    """

    resolved_branch_id: str
    resolution: Resolution
    original_branch_id: str


def resolveWorldBranchContext(
    novel_id: str,
    branch_id: str = "main",
) -> BranchResolution:
    """解析世界分支上下文（显式 fallback，不静默）。

    M2.4 冻结 2 的降级方案（不改 schema，不做真实映射）：
    - branch_id='main' → {resolved:'main', resolution:'exact'}
    - branch_id='sim_xxx' → {resolved:'main', resolution:'fallback'}
      （实体降级 main latest；关系仍由 graph_builder 合并 sim_xxx overrides）

    novel_id 当前不参与判定（per-novel db 均遵循同一降级策略），保留参数为
    M3 真实映射层预留接口签名。

    返回 BranchResolution（frozen dataclass，可哈希，便于缓存/测试）。
    """
    if branch_id == "main":
        return BranchResolution(
            resolved_branch_id="main",
            resolution="exact",
            original_branch_id=branch_id,
        )
    # 非 main 分支：实体降级 main（M2.4 冻结 2）
    return BranchResolution(
        resolved_branch_id="main",
        resolution="fallback",
        original_branch_id=branch_id,
    )


def build_precision_metadata(
    view: View,
    branch_resolution: BranchResolution,
    version: Optional[int] = None,
) -> PrecisionMetadata:
    """组合视图参数 + 分支解析 → PrecisionMetadata。

    history_precision 映射（对齐 M2.4 GraphMeta 语义）：
    | view     | branch_resolution | version | history_precision | limitations                       |
    |----------|-------------------|---------|-------------------|-----------------------------------|
    | current  | exact             | None    | exact             | []                                |
    | chapter  | *                 | None    | chapter           | []                                |
    | branch   | exact             | None    | exact             | []                                |
    | branch   | fallback          | None    | exact             | [entity_branch_fallback]          |
    | version  | exact             | N       | mixed             | [relationship_history_partial]    |
    | version  | fallback          | N       | mixed             | [relationship_history_partial,    |
    |          |                   |         |                   |  entity_branch_fallback]          |

    version 优先级最高（M2.4：version > at_chapter > branch ≠ main > current）。
    """
    limitations: list[str] = []

    # 分支 fallback 影响（实体降级，无论 view）
    if branch_resolution.resolution == "fallback":
        limitations.append(LIMITATION_ENTITY_BRANCH_FALLBACK)

    # version 视图：关系无版本，仅当前 main 投影
    if view == "version" and version is not None:
        limitations.append(LIMITATION_RELATIONSHIP_HISTORY_PARTIAL)
        return PrecisionMetadata(
            history_precision="mixed",
            relationship_versioning=False,
            limitations=limitations,
        )

    # chapter 视图：关系按章节过滤
    if view == "chapter":
        return PrecisionMetadata(
            history_precision="chapter",
            relationship_versioning=False,
            limitations=limitations,
        )

    # current / branch 视图：实体与关系均精确（branch fallback 仅影响实体侧）
    return PrecisionMetadata(
        history_precision="exact",
        relationship_versioning=False,
        limitations=limitations,
    )


__all__ = [
    "BranchResolution",
    "Resolution",
    "View",
    "resolveWorldBranchContext",
    "build_precision_metadata",
]

"""M2.15 Simulation Service.

Service layer that wraps M2.12 SimulationEngine.
V23: 分支与提交结果持久化到 SQLite（simulation_store），修复「刷新即丢」；
commit 支持 world_branch_id 挂靠时间线世界分支。内存 dict 仅作热缓存，写库优先。
"""
import uuid
import json
import logging
import sqlite3
from typing import Any

logger = logging.getLogger("app")

from app.world_model.m2_12.simulation_engine import SimulationEngine
from app.world_model.m2_12.models import (
    Intervention as M212Intervention,
    InterventionType,
    SimulationRequest as M212SimulationRequest,
    SimulationOptions,
)
from app.world_model.m2_15.schemas import (
    SimulationPreviewRequest,
    SimulationCommitRequest,
    SimulationResponse,
    DiffResponse,
    MetricsResponse,
    BranchItem,
    BranchListResponse,
)

# In-memory cache for preview results (simulation_id -> result)
# Preview results are ephemeral and not persisted
_preview_store: dict[str, SimulationResponse] = {}

# In-memory cache for committed simulation results (热缓存，刷新后从 DB 还原)
_commit_store: dict[str, dict[str, Any]] = {}


def _convert_intervention(inter: Any) -> M212Intervention:
    """Convert M2.15 InterventionSchema to M2.12 Intervention."""
    target_type = InterventionType.ENTITY
    if inter.type == "relationship_override":
        target_type = InterventionType.RELATIONSHIP
    elif inter.type == "event_injection":
        target_type = InterventionType.EVENT

    payload = {"field": inter.field, "old_value": inter.old_value, "new_value": inter.new_value}

    return M212Intervention(
        target_type=target_type,
        target_id=inter.entity_id,
        operation=inter.type,
        payload=payload,
    )


def _engine() -> SimulationEngine:
    """Create a SimulationEngine instance."""
    return SimulationEngine()


def preview(novel_id: str, request: SimulationPreviewRequest) -> SimulationResponse:
    """Run preview simulation (no persistence).

    Args:
        novel_id: Novel ID
        request: Preview request with interventions

    Returns:
        SimulationResponse (ephemeral, not persisted)
    """
    engine = _engine()

    # Convert M2.15 schema to M2.12 SimulationRequest
    m212_request = M212SimulationRequest(
        source_branch_id=request.source_branch_id,
        source_chapter=request.options.get("source_chapter", 0),
        interventions=[_convert_intervention(i) for i in request.interventions],
        analyzers=[],
        options=SimulationOptions(
            max_depth=request.options.get("max_depth", 10),
        ),
    )

    result = engine.preview(m212_request)

    response = SimulationResponse(
        simulation_id=result.simulation_id,
        diff=DiffResponse(
            entity_changes=[
                {
                    "entity_id": c.entity_id,
                    "field": c.field,
                    "old_value": c.before,
                    "new_value": c.after,
                }
                for c in result.state_diff.entity_changes
            ],
            relationship_changes=[
                {
                    "relationship_id": c.relationship_id,
                    "field": c.field,
                    "old_value": c.before,
                    "new_value": c.after,
                }
                for c in result.state_diff.relationship_changes
            ],
        ),
        causal_chain=[],  # Simplified for MVP
        metrics=MetricsResponse(
            changed_entities=result.metrics.entities_affected,
            changed_relationships=0,
        ),
    )

    # Store preview result in memory (ephemeral)
    _preview_store[result.simulation_id] = response

    return response


async def commit(novel_id: str, request: SimulationCommitRequest) -> dict[str, Any]:
    """Run persistent simulation, create new branch.

    Args:
        novel_id: Novel ID
        request: Commit request with interventions

    Returns:
        Dict with branch_id, simulation_id, result
    """
    from app.world_model.m2_15 import simulation_store

    engine = _engine()

    # Convert M2.15 schema to M2.12 SimulationRequest
    m212_request = M212SimulationRequest(
        source_branch_id=request.source_branch_id,
        source_chapter=request.options.get("source_chapter", 0),
        interventions=[_convert_intervention(i) for i in request.interventions],
        analyzers=[],
        options=SimulationOptions(
            max_depth=request.options.get("max_depth", 10),
        ),
    )

    result, branch_id = engine.commit(m212_request)

    response = SimulationResponse(
        simulation_id=result.simulation_id,
        diff=DiffResponse(
            entity_changes=[
                {
                    "entity_id": c.entity_id,
                    "field": c.field,
                    "old_value": c.before,
                    "new_value": c.after,
                }
                for c in result.state_diff.entity_changes
            ],
            relationship_changes=[
                {
                    "relationship_id": c.relationship_id,
                    "field": c.field,
                    "old_value": c.before,
                    "new_value": c.after,
                }
                for c in result.state_diff.relationship_changes
            ],
        ),
        causal_chain=[],
        metrics=MetricsResponse(
            changed_entities=result.metrics.entities_affected,
            changed_relationships=0,
        ),
    )

    branch_name = request.name or f"模拟分支 {branch_id}"
    world_branch_id = request.world_branch_id

    # 持久化分支 + 提交快照（刷新不丢）；world_branch_id 非空时同时挂靠世界线
    try:
        await simulation_store.create_branch(
            novel_id=novel_id,
            branch_id=branch_id,
            name=branch_name,
            parent=request.source_branch_id,
            world_branch_id=world_branch_id,
        )
        await simulation_store.create_commit(
            novel_id=novel_id,
            simulation_id=result.simulation_id,
            branch_id=branch_id,
            name=branch_name,
            world_branch_id=world_branch_id,
            response=response.model_dump(),
        )
    except Exception as e:  # 持久化失败不阻断提交，仅告警（保留内存缓存）
        logger.warning(f"[M2.15] 模拟持久化失败（回退内存）: {e}")

    # 热缓存
    _commit_store[result.simulation_id] = {
        "simulation_id": result.simulation_id,
        "branch_id": branch_id,
        "name": branch_name,
        "world_branch_id": world_branch_id,
        "response": response,
    }

    return {
        "branch_id": branch_id,
        "simulation_id": result.simulation_id,
        "result": response,
    }


async def get_simulation_result(simulation_id: str) -> SimulationResponse | None:
    """Get simulation result by ID.

    Args:
        simulation_id: Simulation ID

    Returns:
        SimulationResponse or None if not found
    """
    # 热缓存优先
    if simulation_id in _commit_store:
        return _commit_store[simulation_id]["response"]

    # DB 持久化还原（刷新页面后）
    try:
        from app.world_model.m2_15 import simulation_store

        rec = await simulation_store.get_commit(simulation_id)
        if rec and rec.get("response"):
            response = rec["response"]
            # 兼容 dict 快照 → pydantic 模型
            if isinstance(response, dict):
                return SimulationResponse(**response)
            return response
    except Exception as e:
        logger.debug(f"[M2.15] DB 还原模拟结果失败: {e}")

    # Check preview store
    return _preview_store.get(simulation_id)


async def list_branches(novel_id: str) -> BranchListResponse:
    """List all branches for a novel.

    Args:
        novel_id: Novel ID

    Returns:
        BranchListResponse
    """
    try:
        from app.world_model.m2_15 import simulation_store

        rows = await simulation_store.list_branches(novel_id)
        return BranchListResponse(
            branches=[
                BranchItem(
                    id=b["id"],
                    parent=b.get("parent"),
                    name=b.get("name"),
                    world_branch_id=b.get("world_branch_id"),
                )
                for b in rows
            ]
        )
    except Exception as e:
        logger.warning(f"[M2.15] 分支列表读取失败，回退主线: {e}")
        return BranchListResponse(branches=[BranchItem(id="main", parent=None, name="主线")])

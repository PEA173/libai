"""M2.15 Simulation API schemas.

Request/Response DTOs for Simulation API.
Uses source_branch_id to stay consistent with M2.12 SimulationRequest.
"""
from pydantic import BaseModel, Field
from typing import Any


class InterventionSchema(BaseModel):
    """Intervention operation."""
    type: str = Field(..., description="Intervention type: entity_override, relationship_override, etc.")
    entity_id: str = Field(..., description="Target entity ID")
    field: str = Field(..., description="Field to modify")
    old_value: Any = Field(None, description="Current value")
    new_value: Any = Field(None, description="New value")


class SimulationPreviewRequest(BaseModel):
    """Preview simulation request."""
    source_branch_id: str = Field("main", description="Source branch ID")
    interventions: list[InterventionSchema] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)


class SimulationCommitRequest(BaseModel):
    """Commit simulation request."""
    source_branch_id: str = Field("main", description="Source branch ID")
    name: str = Field(..., description="Simulation name (e.g. '张三死亡假设')")
    interventions: list[InterventionSchema] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)
    # world_branch_id: 挂靠的时间线世界分支（timeline_branches.id），
    # 把本次模拟同时登记为一条世界线分支（V23 世界线联动）
    world_branch_id: str | None = Field(None, description="Linked timeline branch ID")


class DiffResponse(BaseModel):
    """State diff response."""
    entity_changes: list[dict[str, Any]] = Field(default_factory=list)
    relationship_changes: list[dict[str, Any]] = Field(default_factory=list)


class MetricsResponse(BaseModel):
    """Simulation metrics."""
    changed_entities: int = 0
    changed_relationships: int = 0


class SimulationResponse(BaseModel):
    """Simulation result response."""
    simulation_id: str
    diff: DiffResponse
    causal_chain: list[dict[str, Any]] = Field(default_factory=list)
    metrics: MetricsResponse


class CommitResponse(BaseModel):
    """Commit response."""
    branch_id: str
    simulation_id: str
    result: SimulationResponse


class BranchItem(BaseModel):
    """Branch list item."""
    id: str
    parent: str | None
    # name: 分支名称（V23 持久化后展示用，如「主线」「张三死亡假设」）
    name: str | None = None
    # world_branch_id: 挂靠的时间线世界分支（timeline_branches.id）
    world_branch_id: str | None = None


class BranchListResponse(BaseModel):
    """Branch list response."""
    branches: list[BranchItem]
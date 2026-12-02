# backend/app/world_model/m2_12/models.py
"""M2.12 Simulation Layer data models."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


# ============================================================================
# Enums
# ============================================================================


class InterventionType(Enum):
    """干预目标类型"""
    ENTITY = "entity"
    EVENT = "event"
    RELATIONSHIP = "relationship"


class SimulationSessionStatus(Enum):
    """模拟会话状态"""
    ACTIVE = "active"
    PROMOTED = "promoted"
    DISCARDED = "discarded"


# ============================================================================
# Core Dataclasses
# ============================================================================


@dataclass
class SimulationSession:
    """模拟会话"""
    session_id: str
    source_branch_id: str
    source_chapter: int
    created_at: datetime = field(default_factory=datetime.now)
    status: SimulationSessionStatus = SimulationSessionStatus.ACTIVE


@dataclass
class Intervention:
    """干预操作"""
    target_type: InterventionType
    target_id: str
    operation: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class SimulationOptions:
    """模拟选项"""
    max_depth: int = 10
    enable_cache: bool = True
    lazy_evaluation: bool = False


@dataclass
class SimulationRequest:
    """模拟请求"""
    source_branch_id: str
    source_chapter: int
    interventions: list[Intervention]
    analyzers: list[str]
    options: SimulationOptions = field(default_factory=SimulationOptions)


@dataclass
class EntityOverride:
    """实体覆盖（快照级别）"""
    entity_id: str
    snapshot: dict[str, Any]
    source: str = "intervention"


@dataclass
class SimulationState:
    """模拟状态（含增量层）"""
    base_snapshot: dict[str, dict[str, Any]]
    entity_overrides: dict[str, EntityOverride]
    relationship_overrides: dict[str, Any] = field(default_factory=dict)
    dirty_events: list[str] = field(default_factory=list)

    def get_entity_state(self, entity_id: str) -> dict[str, Any] | None:
        """获取实体状态：优先返回覆盖，否则回退到基础快照"""
        if entity_id in self.entity_overrides:
            return self.entity_overrides[entity_id].snapshot
        return self.base_snapshot.get(entity_id)


@dataclass
class EntityChange:
    """实体变更"""
    entity_id: str
    field: str
    before: Any
    after: Any


@dataclass
class RelationshipChange:
    """关系变更"""
    relationship_id: str
    field: str
    before: Any
    after: Any


@dataclass
class StateDiff:
    """状态差异"""
    entity_changes: list[EntityChange] = field(default_factory=list)
    relationship_changes: list[RelationshipChange] = field(default_factory=list)


@dataclass
class CausalImpact:
    """因果影响"""
    affected_events: list[str] = field(default_factory=list)
    added_events: list[str] = field(default_factory=list)
    removed_events: list[str] = field(default_factory=list)


@dataclass
class NarrativeImpact:
    """叙事影响"""
    character_arcs: dict[str, Any] = field(default_factory=dict)
    theme_changes: dict[str, Any] = field(default_factory=dict)
    summary: str = ""


@dataclass
class InterventionSummary:
    """干预摘要"""
    total: int = 0
    entity: int = 0
    event: int = 0
    relationship: int = 0
    applied_at: datetime = field(default_factory=datetime.now)


@dataclass
class SimulationMetrics:
    """模拟指标"""
    duration_ms: int = 0
    entities_affected: int = 0
    events_affected: int = 0
    dirty_events_count: int = 0


@dataclass
class AnalyzerOutput:
    """分析器输出（含版本控制）"""
    analyzer_id: str
    analyzer_version: str
    output: dict[str, Any]


@dataclass
class SimulationResult:
    """模拟结果"""
    simulation_id: str
    source_branch_id: str
    intervention_summary: InterventionSummary
    state_diff: StateDiff
    causal_impact: CausalImpact
    narrative_impact: NarrativeImpact
    metrics: SimulationMetrics
    analyzer_outputs: list[AnalyzerOutput]
    warnings: list[str] = field(default_factory=list)

# backend/app/world_model/m2_11/models.py
"""M2.11 shared data models."""
from dataclasses import dataclass, field
from enum import Enum


class NarrativeTask(Enum):
    SUMMARIZE_CHAIN = "summarize_chain"
    ANALYZE_MOTIVATION = "analyze_motivation"
    EXPLAIN_CAUSALITY = "explain_causality"


@dataclass
class NarrativeOptions:
    enable_llm: bool = False
    max_depth: int = 10
    focus_entity_ids: list[str] = field(default_factory=list)
    task: str = "summarize_chain"
    include_context: bool = False
    model: str | None = None


@dataclass
class EventContext:
    event_id: str
    event_type: str
    description: str
    story_position: int
    entity_ids: list[str]
    depth: int


@dataclass
class EntityState:
    entity_id: str
    entity_type: str
    name: str
    version: int
    state_snapshot: dict  # immutable projection from entity_versions.snapshot


@dataclass
class TimelineContext:
    current_chapter: int
    event_sequence: list[str]


@dataclass
class NarrativeContext:
    event_chain: list[EventContext]
    entities: list[EntityState]
    timeline: TimelineContext
    branch_id: str
    root_event_id: str
    metadata: dict = field(default_factory=dict)


@dataclass
class EventImportance:
    event_id: str
    score: float
    reasons: list[str]
    factors: dict[str, float | int]


@dataclass
class Motivation:
    description: str
    evidence: list[str]
    confidence: float


@dataclass
class MotivationAnalysis:
    entity_id: str
    motivations: list[Motivation]
    confidence: float = 0.0


@dataclass
class CausalityExplanation:
    cause_event_id: str
    effect_event_id: str
    strength: float
    explanation: str


@dataclass
class LLMUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost: float | None = None


@dataclass
class LLMOutput:
    task: str
    output: str
    model: str
    duration_ms: int
    usage: LLMUsage | None = None
    confidence: float | None = None
    success: bool = True
    metadata: dict = field(default_factory=dict)


@dataclass
class NarrativeResult:
    summary: str
    key_events: list[EventImportance]
    motivations: list[MotivationAnalysis]
    causality_explanations: list[CausalityExplanation] = field(default_factory=list)
    llm_output: LLMOutput | None = None
    context: NarrativeContext | None = None
    warnings: list[str] = field(default_factory=list)

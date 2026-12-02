# backend/app/world_model/m2_16/schemas.py
"""M2.16 Narrative API schemas.

Request/Response DTOs for Narrative API.
Uses Pydantic for strict validation.
"""
from pydantic import BaseModel, Field
from enum import Enum
from typing import Any


class SuggestionType(str, Enum):
    """Suggestion type enumeration."""
    EVENT_CREATION = "event_creation"
    RELATIONSHIP_CHANGE = "relationship_change"
    ENTITY_FATE = "entity_fate"
    PLOT_BRANCH = "plot_branch"
    CHARACTER_DECISION = "character_decision"
    CONFLICT_ESCALATION = "conflict_escalation"


class NarrativeRequest(BaseModel):
    """Narrative API request - unified request format."""
    simulation_id: str
    source_branch_id: str
    narrative_mode: str = "explain"       # explain | suggest | analyze
    perspective: str | None = None        # first_person | third_person | omniscient
    focus_entity_ids: list[str] = []       # target_entities
    tone: str | None = None               # dark | light | epic | realistic
    style: str | None = None               # neutral | dramatic | concise
    language: str = "zh"
    max_suggestions: int = 3


class NarrativeExplainRequest(BaseModel):
    """Explain request."""
    simulation_id: str
    source_branch_id: str
    style: str = "neutral"
    perspective: str | None = None
    focus_entity_ids: list[str] = []
    tone: str | None = None
    language: str = "zh"


class NarrativeSuggestRequest(BaseModel):
    """Suggest request."""
    simulation_id: str
    source_branch_id: str
    max_suggestions: int = 3
    perspective: str | None = None
    focus_entity_ids: list[str] = []
    tone: str | None = None


class NarrativeContextRequest(BaseModel):
    """Context request."""
    branch_id: str
    chapter_id: str | None = None
    focus_entity_ids: list[str] = []
    perspective: str | None = None


class AcceptSuggestionRequest(BaseModel):
    """Accept suggestion request."""
    suggestion_id: str
    simulation_id: str
    target_branch_id: str
    user_comment: str | None = None


class SuggestionItem(BaseModel):
    """A single suggestion."""
    id: str
    type: SuggestionType
    title: str
    description: str
    confidence: float = 0.0
    related_entity_ids: list[str] = []
    potential_chain: list[str] = []
    perspective: str | None = None
    tone: str | None = None


class NarrativeExplainResponse(BaseModel):
    """Explanation response."""
    simulation_id: str
    explanation: str
    style: str = "neutral"
    perspective: str | None = None
    confidence: float = 0.0
    referenced_entities: list[str] = []
    referenced_events: list[str] = []
    warnings: list[str] = []
    created_at: str = ""


class NarrativeSuggestResponse(BaseModel):
    """Suggestions response."""
    simulation_id: str
    suggestions: list[SuggestionItem] = []
    perspective_used: str | None = None


class NarrativeContextResponse(BaseModel):
    """Context response."""
    branch_id: str
    context: "NarrativeContextDTO"


class NarrativeContextDTO(BaseModel):
    """Narrative context data."""
    branch_id: str = ""                   # Branch ID
    perspective: str = "third_person"
    pace: str = "normal"
    focus_entity_ids: list[str] = []
    recent_event_ids: list[str] = []
    style_tags: list[str] = []
    user_settings: dict = {}
    available_perspectives: list[str] = []
    available_tones: list[str] = []


class AcceptSuggestionResponse(BaseModel):
    """Accept suggestion response."""
    intervention: dict = {}
    simulation_preview: dict = {}
    new_simulation_id: str = ""


class SuggestionDetailResponse(BaseModel):
    """Suggestion detail response."""
    suggestion: SuggestionItem
    status: str = "pending"
    created_at: str = ""
    target_branch_id: str | None = None


class EntityDTO(BaseModel):
    """Entity data transfer."""
    entity_id: str
    name: str
    entity_type: str
    state: dict = {}


class RelationshipDTO(BaseModel):
    """Relationship data transfer."""
    source_id: str
    target_id: str
    relation_type: str
    properties: dict = {}


class WorldSnapshotDTO(BaseModel):
    """World snapshot - read-only projection."""
    branch_id: str
    entity_count: int = 0
    relationship_count: int = 0
    event_count: int = 0
    entities: list[EntityDTO] = []
    relationships: list[RelationshipDTO] = []


class NarrativeInputPackage(BaseModel):
    """AI input package."""
    simulation_result: dict = {}
    world_snapshot: WorldSnapshotDTO | None = None
    narrative_context: "NarrativeContextDTO | None" = None

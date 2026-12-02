from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from enum import Enum

class IntentType(str, Enum):
    RANKING = "ranking"
    SEARCH = "search"
    FILTER = "filter"
    RECOMMEND = "recommend"
    UNKNOWN = "unknown"

@dataclass
class CorrectionCandidate:
    raw: str
    corrected: str
    from_token: str
    to_token: str
    confidence: float
    reason: str  # 领域词 + 拼音一致 / 字形 / 上下文

@dataclass
class IntentCandidate:
    type: IntentType
    platform: Optional[str] = None
    category: Optional[str] = None
    ranking_source: Optional[str] = None  # official / ai
    limit: Optional[int] = None
    raw_query: str = ""
    canonical_query: str = ""
    confidence: float = 0.0
    entities: Dict[str, Any] = field(default_factory=dict)

@dataclass
class InputUnderstandingResult:
    raw_text: str
    normalized_text: str
    correction_candidates: List[CorrectionCandidate] = field(default_factory=list)
    selected_correction: Optional[CorrectionCandidate] = None
    detected_entities: Dict[str, Any] = field(default_factory=dict)
    intent_candidates: List[IntentCandidate] = field(default_factory=list)
    selected_intent: Optional[IntentCandidate] = None
    confidence: float = 0.0
    ambiguity: bool = False
    reason: str = ""
    needs_clarification: bool = False
    clarification_question: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "correction": {
                "from": self.selected_correction.from_token if self.selected_correction else None,
                "to": self.selected_correction.to_token if self.selected_correction else None,
                "confidence": self.selected_correction.confidence if self.selected_correction else None,
                "reason": self.selected_correction.reason if self.selected_correction else None,
            } if self.selected_correction else None,
            "intent": {
                "type": self.selected_intent.type.value if self.selected_intent else None,
                "platform": self.selected_intent.platform if self.selected_intent else None,
                "source": self.selected_intent.ranking_source if self.selected_intent else None,
                "limit": self.selected_intent.limit if self.selected_intent else None,
            } if self.selected_intent else None,
            "confidence": self.confidence,
            "ambiguity": self.ambiguity,
            "reason": self.reason,
            "needs_clarification": self.needs_clarification,
        }

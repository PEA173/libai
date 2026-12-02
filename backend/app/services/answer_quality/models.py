"""
Answer Quality Models - 答案质量门禁数据结构
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Optional, Any, Set


class Severity(str, Enum):
    BLOCKER = "BLOCKER"
    MAJOR = "MAJOR"
    MINOR = "MINOR"
    INFO = "INFO"


class RiskTier(str, Enum):
    R0 = "R0"    # 闲聊/普通解释
    R1 = "R1"    # 稳定知识
    R2 = "R2"    # 检索事实（书籍、产品、人物）
    R3 = "R3"    # 当前事实（价格、排名、新闻）
    R4 = "R4"    # 严格验证（多源验证、指定来源、精确数字）


class GateDecision(str, Enum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    FAIL = "FAIL"


class SourcePolicy(str, Enum):
    ANY = "ANY"
    OFFICIAL_ONLY = "OFFICIAL_ONLY"
    OFFICIAL_PREFERRED = "OFFICIAL_PREFERRED"
    MULTI_SOURCE = "MULTI_SOURCE"
    N_INDEPENDENT_DOMAINS = "N_INDEPENDENT_DOMAINS"
    USER_PROVIDED_URL = "USER_PROVIDED_URL"


class TaskType(str, Enum):
    CHAT = "chat"
    BOOK_RECOMMEND = "book_recommend"
    COMPARISON = "comparison"
    SEARCH = "search"
    CODE = "code"
    EXPLANATION = "explanation"
    CREATIVE = "creative"
    UNKNOWN = "unknown"


@dataclass
class Constraint:
    field: str
    operator: str  # eq, gt, gte, lt, lte, contains, not_contains, in, not_in
    value: Any
    source_text_span: str = ""
    is_exclusion: bool = False


@dataclass
class AnswerContract:
    intent: str = ""
    task_type: str = "chat"
    domain: str = ""
    facets: List[str] = field(default_factory=list)
    include_constraints: List[Constraint] = field(default_factory=list)
    exclude_constraints: List[Constraint] = field(default_factory=list)
    count: Optional[int] = None
    range: Optional[str] = None
    date: Optional[str] = None
    platform: Optional[str] = None
    source_policy: str = "ANY"
    freshness_requirement: bool = False
    required_fields: List[str] = field(default_factory=list)
    comparison_dimensions: List[str] = field(default_factory=list)
    required_subtasks: List[str] = field(default_factory=list)
    required_format: str = ""
    must_conclude: bool = False
    research_required: bool = False
    evidence_required: bool = False
    risk_tier: str = "R1"

    def all_constraints(self) -> List[Constraint]:
        return self.include_constraints + self.exclude_constraints

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent": self.intent,
            "task_type": self.task_type,
            "domain": self.domain,
            "facets": self.facets,
            "include_constraints": [
                {"field": c.field, "operator": c.operator, "value": c.value,
                 "source_span": c.source_text_span, "is_exclusion": c.is_exclusion}
                for c in self.include_constraints
            ],
            "exclude_constraints": [
                {"field": c.field, "operator": c.operator, "value": c.value,
                 "source_span": c.source_text_span, "is_exclusion": c.is_exclusion}
                for c in self.exclude_constraints
            ],
            "count": self.count,
            "platform": self.platform,
            "source_policy": self.source_policy,
            "freshness_requirement": self.freshness_requirement,
            "required_fields": self.required_fields,
        }


@dataclass
class Claim:
    id: str
    text: str
    risk_tier: str = "R1"
    category: str = "fact"  # fact, opinion, instruction, entity
    entity: Optional[str] = None
    numeric_value: Optional[float] = None
    date_value: Optional[str] = None
    source_span: Optional[str] = None


@dataclass
class EvidenceItem:
    claim_id: str
    source_url: str
    source_type: str  # official, authoritative, professional, community, web
    supporting_text: str
    confidence: float
    entailment: str = "SUPPORTED"  # SUPPORTED, NOT_SUPPORTED, INSUFFICIENT, CONFLICTS


@dataclass
class ValidationResult:
    validator_name: str
    severity: str
    message: str
    claim_id: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RepairRecord:
    round_number: int
    defect_type: str
    original_answer: str
    repaired_answer: str
    new_defects: List[Dict[str, Any]] = field(default_factory=list)
    success: bool = False


@dataclass
class QualityReport:
    decision: str = "PASS"
    verdicts: List[ValidationResult] = field(default_factory=list)
    claims: List[Claim] = field(default_factory=list)
    evidence_map: Dict[str, List[EvidenceItem]] = field(default_factory=dict)
    repair_history: List[RepairRecord] = field(default_factory=list)
    repair_count: int = 0
    contract: Optional[AnswerContract] = None
    risk_tier: str = "R1"
    is_research_heavy: bool = False
    generation_id: str = ""
    answer_hash: str = ""
    claim_set_hash: str = ""

    def has_blocker(self) -> bool:
        return any(v.severity == Severity.BLOCKER.value for v in self.verdicts)

    def has_major(self) -> bool:
        return any(v.severity == Severity.MAJOR.value for v in self.verdicts)

    def blocked_verdicts(self) -> List[ValidationResult]:
        return [v for v in self.verdicts if v.severity in (Severity.BLOCKER.value, Severity.MAJOR.value)]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decision": self.decision,
            "verdicts": [
                {
                    "validator": v.validator_name,
                    "severity": v.severity,
                    "message": v.message,
                    "claim_id": v.claim_id,
                    "details": v.details,
                } for v in self.verdicts
            ],
            "claims": [{"id": c.id, "text": c.text, "risk_tier": c.risk_tier,
                         "category": c.category, "entity": c.entity} for c in self.claims],
            "evidence_map": {
                cid: [{"source_url": e.source_url, "source_type": e.source_type,
                        "supporting_text": e.supporting_text[:200],
                        "confidence": e.confidence, "entailment": e.entailment}
                       for e in items]
                for cid, items in self.evidence_map.items()
            },
            "repair_count": self.repair_count,
            "risk_tier": self.risk_tier,
            "is_research_heavy": self.is_research_heavy,
        }


@dataclass
class DefectFingerprint:
    answer_hash: str
    claim_set_hash: str
    evidence_set_hash: str
    defect_type: str

    def to_tuple(self) -> tuple:
        return (self.answer_hash, self.claim_set_hash, self.evidence_set_hash, self.defect_type)

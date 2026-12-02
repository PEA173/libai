"""
Research Orchestration Models - 通用研究任务数据结构
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Optional, Any

class TaskType(str, Enum):
    S0_SIMPLE_FACT = "S0"  # 不启动 Research Loop
    S1_SIMPLE_WEB = "S1"   # 单次 Web Search 即可
    S2_FILTERED_RETRIEVAL = "S2"  # 需筛选
    S3_VERIFIED_RESEARCH = "S3"  # 需多源验证
    S4_DEEP_RESEARCH = "S4"  # 深度研究

@dataclass
class ResearchTask:
    task_type: TaskType
    complexity_score: int
    research_required: bool
    objective: str
    signals: List[str] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    sources_required: int = 1
    max_queries: int = 1
    reason: str = ""

@dataclass
class ResearchPlan:
    task_type: TaskType
    objective: str
    queries: List[str]
    constraints: List[str]
    sources_required: int
    max_queries: int
    need_evidence: bool = False
    # V3：研究计划图（每步含目标/用途/查询），动态可改；queries 保持兼容
    steps: List[Dict[str, Any]] = field(default_factory=list)

@dataclass
class Candidate:
    title: str
    author: str = ""
    url: str = ""
    snippet: str = ""
    source: str = ""
    raw_text: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def key(self) -> str:
        # 去重键：URL 或标题
        if self.url:
            return self.url.lower().strip()
        return self.title.lower().strip()

class FilterResult(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"

@dataclass
class FilterVerdict:
    result: FilterResult
    reason: str
    evidence: str = ""

@dataclass
class Evidence:
    claim: str
    source_url: str
    source_type: str  # 官方/权威/专业/社区
    supporting_text: str
    confidence: float
    evidence_type: str = "FACT"  # FACT / INFERENCE / OPINION

@dataclass
class ResearchEvidencePack:
    objective: str
    queries: List[str]
    candidates: List[Candidate]
    verified: List[Dict[str, Any]]  # 每项含 candidate + verdict + evidence (+ evidence_graph)
    unverified: List[Dict[str, Any]]
    sources: List[Dict[str, str]]
    conflicts: List[str]
    summary: str
    # GPT-like 自主研究扩展（可选，向后兼容）
    intent: Optional[Dict[str, Any]] = None
    evidence_graphs: List[Dict[str, Any]] = field(default_factory=list)
    claim_evidence_map: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    gaps_resolved: List[str] = field(default_factory=list)
    research_rounds: int = 1
    pages_read: int = 0
    # V3：停止语义 DONE / TIMEOUT / ERROR（绝不 BLOCK；预算耗尽仍基于最佳证据回答）
    status: str = "DONE"
    strategy: str = "multi_round"
    conflict_resolutions: List[Dict[str, Any]] = field(default_factory=list)
    unknowns: List[str] = field(default_factory=list)

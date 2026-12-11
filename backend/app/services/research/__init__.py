"""
Research Orchestration Package
"""
from .models import TaskType, ResearchTask, ResearchPlan, Candidate, Evidence
from .task_detector import detect_task
from .url_intent import is_url_intent, should_force_web_read
from .query_planner import build_plan
from .orchestrator import ResearchOrchestrator
from .candidate_filter import filter_candidates, evaluate_candidate
from .evidence import build_evidence, dedup_sources, canonical_domain
from .intent import parse_intent, ResearchIntent
from .gaps import detect_gaps, generate_next_query, Gap
from .evidence_graph import build_work_graph, build_claim_evidence_map, find_unsupported_claims
from .synthesis import build_answer_context, filter_supported_for_gate, build_gate_evidence_map
from .controller import ResearchController, run_research, select_strategy, resolve_conflicts
from .context import ResearchContext, resolve as resolve_context, assert_no_writeback

__all__ = [
    "TaskType", "ResearchTask", "ResearchPlan", "Candidate", "Evidence",
    "detect_task", "is_url_intent", "should_force_web_read",
    "build_plan", "ResearchOrchestrator",
    "filter_candidates", "evaluate_candidate",
    "build_evidence", "dedup_sources", "canonical_domain",
    "parse_intent", "ResearchIntent",
    "detect_gaps", "generate_next_query", "Gap",
    "build_work_graph", "build_claim_evidence_map", "find_unsupported_claims",
    "build_answer_context", "filter_supported_for_gate", "build_gate_evidence_map",
    "ResearchController", "run_research", "select_strategy", "resolve_conflicts",
    "ResearchContext", "resolve_context", "assert_no_writeback",
]

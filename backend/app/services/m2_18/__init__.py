# backend/app/services/m2_18/__init__.py
"""M2.18 LLM Intelligence Layer - 领域层"""
from .models.intelligence_context import (
    IntelligenceContext,
    WorldSnapshot,
    NarrativeContext,
    EnhancementResult,
    AnalysisFocus,
    AnalysisDepth,
)
from .models.intelligence_result import (
    IntelligenceResult,
    StructuredIntelligence,
    EvaluationScores,
    ValidationStatus,
)

__all__ = [
    # Context (Input Contract)
    "IntelligenceContext",
    "WorldSnapshot",
    "NarrativeContext",
    "EnhancementResult",
    "AnalysisFocus",
    "AnalysisDepth",
    # Result (Output Contract)
    "IntelligenceResult",
    "StructuredIntelligence",
    "EvaluationScores",
    "ValidationStatus",
]

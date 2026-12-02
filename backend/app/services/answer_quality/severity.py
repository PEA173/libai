"""
Severity Engine - 严重度引擎
BLOCKER > MAJOR > MINOR > INFO
高层级可否决低层级
"""
from __future__ import annotations
from typing import List, Dict, Any
from .models import ValidationResult, Severity, GateDecision


def compute_severity_summary(verdicts: List[ValidationResult]) -> Dict[str, int]:
    """统计各级严重度数量"""
    counts = {"BLOCKER": 0, "MAJOR": 0, "MINOR": 0, "INFO": 0}
    for v in verdicts:
        if v.severity in counts:
            counts[v.severity] += 1
    return counts


def classify_decision(verdicts: List[ValidationResult], is_research_heavy: bool = False) -> str:
    """
    固定规则：
    - BLOCKER > 0 → FAIL
    - MAJOR > 0 且 research 任务 → FAIL
    - 只有 MINOR/INFO → PASS（记录）
    - Critical Validator unavailable → FAIL-CLOSED
    """
    counts = compute_severity_summary(verdicts)

    if counts["BLOCKER"] > 0:
        return GateDecision.FAIL.value

    if counts["MAJOR"] > 0:
        if is_research_heavy:
            return GateDecision.FAIL.value
        # 非研究类任务：MAJOR 也视为 FAIL
        return GateDecision.FAIL.value

    # 只有 MINOR
    if counts["MINOR"] > 0 and counts["BLOCKER"] == 0 and counts["MAJOR"] == 0:
        return GateDecision.PARTIAL.value

    return GateDecision.PASS.value


def is_critical_validator_failing(verdicts: List[ValidationResult]) -> bool:
    """检查关键验证器是否失败"""
    critical_validators = {"constraints", "relevance", "evidence", "claim_coverage"}
    for v in verdicts:
        if v.validator_name in critical_validators and v.severity in (Severity.BLOCKER.value, Severity.MAJOR.value):
            return True
    return False

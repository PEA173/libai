"""
Final Gate - 最终门禁
决策输入：Contract + Claims + Evidence + Source Policy + Freshness + Domain Facets + Validation Results + Repair History
"""
from __future__ import annotations
import hashlib
import logging
from typing import List, Dict, Any, Optional

from .models import (
    AnswerContract, Claim, ValidationResult, QualityReport,
    EvidenceItem, GateDecision, Severity,
)
from .severity import compute_severity_summary, classify_decision, is_critical_validator_failing

logger = logging.getLogger(__name__)


async def evaluate(
    contract: AnswerContract,
    answer: str,
    claims: List[Claim],
    evidence_map: Dict[str, List[EvidenceItem]],
    verdicts: List[ValidationResult],
    repair_history: Optional[List[Any]] = None,
    is_research_heavy: bool = False,
    generation_id: str = "",
) -> QualityReport:
    """
    最终门禁评估（最终验收，非搜索终点）。
    统一状态语义（修复 0 blocking + 2 major 却显示已阻止的矛盾）：
    - BLOCKER > 0 → FAIL（BLOCK：阻断提交，block_reason 明确标注 BLOCK）
    - BLOCKER == 0 且 MAJOR > 0 → FAIL（FAIL：主要问题未通过，明确标注 FAIL 非 BLOCK）
    - 仅 MINOR → PARTIAL
    - 无问题 → PASS
    UI 必须按 blocker_count/major_count + decision 区分 BLOCK vs FAIL，不得混用“已阻止”。
    """
    if repair_history is None:
        repair_history = []

    counts = compute_severity_summary(verdicts)

    # 关键检查项
    critical_failed = is_critical_validator_failing(verdicts)

    # 决策逻辑
    if counts["BLOCKER"] > 0 or critical_failed:
        decision = GateDecision.FAIL.value
    elif counts["MAJOR"] > 0:
        decision = GateDecision.FAIL.value
    elif counts["MINOR"] > 0:
        decision = GateDecision.PARTIAL.value
    else:
        decision = GateDecision.PASS.value

    report = QualityReport(
        decision=decision,
        verdicts=verdicts,
        claims=claims,
        evidence_map=evidence_map,
        repair_history=repair_history,
        contract=contract,
        risk_tier=contract.risk_tier if hasattr(contract, 'risk_tier') and contract.risk_tier else "R1",
        is_research_heavy=is_research_heavy,
        generation_id=generation_id,
    )
    report.answer_hash = hashlib.sha256(answer.encode("utf-8")).hexdigest()[:16]
    report.claim_set_hash = hashlib.sha256(
        "|".join(c.text for c in claims).encode("utf-8")
    ).hexdigest()[:16]

    return report

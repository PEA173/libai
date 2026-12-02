"""
Repair Controller - 修复控制器
MAX_REPAIR_ROUNDS = 2
检测振荡：相同答案 + 相同缺陷 + 相同修复
"""
from __future__ import annotations
import hashlib
from typing import List, Dict, Any, Optional, Callable, Awaitable
from dataclasses import dataclass, field

from .models import (
    AnswerContract, Claim, ValidationResult, Severity,
    RepairRecord, DefectFingerprint, GateDecision, EvidenceItem,
)
from .severity import compute_severity_summary


# 修复类型映射
REPAIR_STRATEGIES = {
    "MISSING_EVIDENCE": "targeted_research",
    "CONSTRAINT_FAILURE": "constrained_regeneration",
    "FACT_CONFLICT": "evidence_reconciliation",
    "SOURCE_FAILURE": "source_replacement",
    "COMPLETENESS_FAILURE": "completeness_regeneration",
    "SEMANTIC_FAILURE": "semantic_regeneration",
    "FORMAT_FAILURE": "format_regeneration",
}

MAX_REPAIR_ROUNDS = 2


@dataclass
class RepairState:
    current_answer: str
    current_verdicts: List[ValidationResult]
    round_number: int = 0
    defect_fingerprints: List[DefectFingerprint] = field(default_factory=list)
    repair_history: List[RepairRecord] = field(default_factory=list)


async def detect_defect_type(verdicts: List[ValidationResult]) -> Optional[str]:
    """从失败 verdict 中检测主要缺陷类型"""
    _SEVERITY_ORDER = {"BLOCKER": 0, "MAJOR": 1, "MINOR": 2, "INFO": 3}
    for v in sorted(verdicts, key=lambda x: _SEVERITY_ORDER.get(x.severity, 99)):
        validator = v.validator_name
        if validator == "evidence":
            return "MISSING_EVIDENCE"
        elif validator == "constraints":
            return "CONSTRAINT_FAILURE"
        elif validator == "consistency":
            return "FACT_CONFLICT"
        elif validator == "source_policy":
            return "SOURCE_FAILURE"
        elif validator == "completeness":
            return "COMPLETENESS_FAILURE"
        elif validator == "relevance":
            return "SEMANTIC_FAILURE"
        elif validator == "format":
            return "FORMAT_FAILURE"
    return None


def compute_defect_fingerprint(
    answer: str, claims: List[Claim], evidence_map: Dict[str, List[EvidenceItem]],
    defect_type: str
) -> DefectFingerprint:
    """生成缺陷指纹用于振荡检测"""
    answer_hash = hashlib.sha256(answer.encode("utf-8")).hexdigest()[:16]
    claim_texts = sorted(c.text for c in claims)
    claim_hash = hashlib.sha256("|".join(claim_texts).encode("utf-8")).hexdigest()[:16]
    evidence_keys = sorted(f"{cid}:{e.source_url}" for cid, items in evidence_map.items() for e in items)
    evidence_hash = hashlib.sha256("|".join(evidence_keys).encode("utf-8")).hexdigest()[:16]
    return DefectFingerprint(answer_hash, claim_hash, evidence_hash, defect_type)


def has_oscillated(state: RepairState, new_fingerprint: DefectFingerprint) -> bool:
    """检测是否出现振荡（A→B→A 循环）"""
    for fp in state.defect_fingerprints:
        if fp.to_tuple() == new_fingerprint.to_tuple():
            return True
    return False


async def repair_answer(
    original_answer: str,
    contract: AnswerContract,
    defect_type: str,
    repair_fn: Optional[Callable[[str, AnswerContract, str], Awaitable[str]]] = None,
) -> str:
    """
    执行修复。使用外部提供的 repair_fn，或返回带标记的修复版本。
    修复函数签名：async def (answer, contract, defect_type) -> str
    """
    if repair_fn:
        try:
            return await repair_fn(original_answer, contract, defect_type)
        except Exception as e:
            return f"[Repair Error] {e}\n{original_answer}"
    # 默认：返回带标注的原始答案
    return f"[QualityGate Note: {defect_type} detected, repair attempted]\n{original_answer}"


async def run_repair_cycle(
    answer: str,
    contract: AnswerContract,
    claims: List[Claim],
    evidence_map: Dict[str, List[EvidenceItem]],
    verdicts: List[ValidationResult],
    repair_fn: Optional[Callable] = None,
    state: Optional[RepairState] = None,
) -> tuple:
    """
    执行一轮修复循环。
    返回: (new_answer, new_verdicts, new_claims, new_evidence_map, state, defect_type)
    """
    if state is None:
        state = RepairState(current_answer=answer, current_verdicts=verdicts)

    state.round_number += 1
    if state.round_number > MAX_REPAIR_ROUNDS:
        return answer, verdicts, claims, evidence_map, state, None

    # 检测缺陷类型
    defect_type = await detect_defect_type(verdicts)
    if not defect_type:
        return answer, verdicts, claims, evidence_map, state, None

    # 生成指纹检测振荡
    fp = compute_defect_fingerprint(answer, claims, evidence_map, defect_type)
    if has_oscillated(state, fp):
        return answer, verdicts, claims, evidence_map, state, None

    state.defect_fingerprints.append(fp)

    # 执行修复
    repaired = await repair_answer(answer, contract, defect_type, repair_fn)
    if repaired == answer:
        # 修复未产生变化
        return answer, verdicts, claims, evidence_map, state, None

    # 记录修复历史
    state.repair_history.append(RepairRecord(
        round_number=state.round_number,
        defect_type=defect_type,
        original_answer=answer[:200],
        repaired_answer=repaired[:200],
        success=True,
    ))

    return repaired, verdicts, claims, evidence_map, state, defect_type

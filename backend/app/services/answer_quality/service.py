"""
Answer Quality Service - 主编排入口
将 Contract -> Claim Extraction -> Validators -> Severity Gate -> Repair -> Final Gate 串联
"""
from __future__ import annotations
import hashlib
import logging
import re
from dataclasses import dataclass
from typing import List, Dict, Any, Optional, Callable, Awaitable

from .models import (
    AnswerContract, Claim, ValidationResult, EvidenceItem,
    QualityReport, RepairRecord, Severity,
)
from .contract_builder import extract_contract, self_check_contract, detect_risk_tier
from .claim_extractor import extract_claims, compute_claim_set_hash, compute_answer_hash
from .validators.generic import (
    check_relevance, check_completeness, check_constraints,
    check_claim_coverage, check_evidence_entailment, check_source_policy,
    check_freshness, check_consistency, check_answerability, check_format,
)
from .domain.registry import validate_domain
from .severity import classify_decision, is_critical_validator_failing
from .final_gate import evaluate as final_gate_evaluate
from .repair_controller import run_repair_cycle, MAX_REPAIR_ROUNDS

logger = logging.getLogger(__name__)

# 低风险任务清单（跳过完整质量门禁）
LIGHTWEIGHT_TASKS = {
    "chat", "creative", "explanation", "code",
}


def is_low_risk(contract: AnswerContract) -> bool:
    # 只有低风险等级（R0/R1）的任务才走轻量门禁
    # 即使是chat类型，如果risk_tier是R2+也要走完整门禁
    if contract.risk_tier and contract.risk_tier in ("R0", "R1"):
        return True
    return False


async def validate_answer(
    user_message: str,
    answer: str,
    evidence_map: Optional[Dict[str, List[EvidenceItem]]] = None,
    generation_id: str = "",
    repair_fn: Optional[Callable[[str, AnswerContract, str], Awaitable[str]]] = None,
) -> QualityReport:
    """主入口：完整质量门禁流程。"""
    if evidence_map is None:
        evidence_map = {}

    # Step 1: 构建 Contract
    contract = extract_contract(user_message)
    contract.risk_tier = detect_risk_tier(contract)

    # 低风险任务走轻量门禁（包含基本正确性检查）
    if is_low_risk(contract):
        return create_lightweight_gate(contract, answer)

    # Step 2: Contract Self-Check
    contract_issues = self_check_contract(contract, user_message)
    for issue in contract_issues:
        logger.warning("[AnswerQuality] Contract self-check issue: %s", issue)

    # Step 3: Claim Extraction
    claims = extract_claims(answer, contract.risk_tier)

    # Step 4: 运行所有通用验证器
    verdicts: List[ValidationResult] = []
    validator_checks = [
        ("relevance", lambda: check_relevance(contract, answer, claims)),
        ("completeness", lambda: check_completeness(contract, answer, claims)),
        ("constraints", lambda: check_constraints(contract, answer, claims)),
        ("claim_coverage", lambda: check_claim_coverage(contract, answer, claims)),
        ("evidence", lambda: check_evidence_entailment(claims, evidence_map)),
        ("source_policy", lambda: check_source_policy(contract, answer, claims, evidence_map)),
        ("freshness", lambda: check_freshness(contract, answer, claims)),
        ("consistency", lambda: check_consistency(contract, answer, claims)),
        ("answerability", lambda: check_answerability(contract, answer, claims)),
        ("format", lambda: check_format(contract, answer, claims)),
    ]
    for name, fn in validator_checks:
        try:
            verdicts.append(fn())
        except Exception as e:
            logger.warning("[AnswerQuality] %s validator error: %s", name, e)
            from .models import Severity
            verdicts.append(ValidationResult(name, Severity.BLOCKER.value,
                                             f"验证器异常: {e}", details={"error": str(e)}))

    # Step 5: 领域/任务 Facet 验证器
    domain_verdicts = validate_domain(contract, answer, claims, evidence_map)
    verdicts.extend(domain_verdicts)

    # Step 6: 初步门禁
    is_research_heavy = contract.research_required
    initial_decision = classify_decision(verdicts, is_research_heavy)

    # Step 7: Repair 循环（仅当初始决策为 FAIL 时）
    repair_history = []
    current_answer = answer
    current_verdicts = verdicts
    current_claims = claims
    repair_count = 0

    if initial_decision != "PASS":
        for round_i in range(MAX_REPAIR_ROUNDS):
            repair_count += 1
            new_answer, new_verdicts, new_claims, new_evmap, state, defect_type = (
                await run_repair_cycle(
                    current_answer, contract, current_claims, evidence_map,
                    current_verdicts, repair_fn=repair_fn
                )
            )
            if new_answer == current_answer or defect_type is None:
                break
            current_answer = new_answer
            current_verdicts = new_verdicts
            current_claims = new_claims
            repair_history.append(RepairRecord(
                round_number=repair_count,
                defect_type=defect_type or "unknown",
                original_answer=current_answer[:200],
                repaired_answer=new_answer[:200],
                success=True,
            ))
            verdicts = await _rerun_validators(contract, current_answer, new_claims, evidence_map)

    # Step 8: Final Gate
    report = await final_gate_evaluate(
        contract=contract,
        answer=current_answer,
        claims=current_claims,
        evidence_map=evidence_map,
        verdicts=verdicts,
        repair_history=repair_history,
        is_research_heavy=is_research_heavy,
        generation_id=generation_id,
    )
    report.repair_count = repair_count
    return report


async def _rerun_validators(    contract: AnswerContract, answer: str, claims: List[Claim],
    evidence_map: Dict[str, List[EvidenceItem]]
) -> List[ValidationResult]:
    """修复后重新运行验证器"""
    verdicts = []
    try:
        verdicts.append(check_relevance(contract, answer, claims))
        verdicts.append(check_completeness(contract, answer, claims))
        verdicts.append(check_constraints(contract, answer, claims))
        verdicts.append(check_claim_coverage(contract, answer, claims))
        verdicts.append(check_evidence_entailment(claims, evidence_map))
        verdicts.append(check_source_policy(contract, answer, claims, evidence_map))
        verdicts.append(check_freshness(contract, answer, claims))
        verdicts.append(check_consistency(contract, answer, claims))
        verdicts.append(check_answerability(contract, answer, claims))
        verdicts.append(check_format(contract, answer, claims))
        verdicts.extend(validate_domain(contract, answer, claims, evidence_map))
    except Exception as e:
        logger.warning("[AnswerQuality] rerun validators error: %s", e)
    return verdicts


def create_lightweight_gate(contract: AnswerContract, answer: str) -> QualityReport:
    """低风险任务轻量门禁：不跑完整Research，但必须做最低成本Correctness Gate。
    FAST ≠ NO VALIDATION；LOW RISK ≠ ALLOW WRONG ANSWER。
    检查：显式约束 + 明显事实冲突 + 内部一致性。
    """
    claims = extract_claims(answer, contract.risk_tier or "R0")

    # 1. 显式约束检查（用户明确写出的条件必须满足）
    constraint_verdicts = []
    for excl in contract.exclude_constraints:
        val = str(excl.value)
        if excl.operator == "not_contains" and val in answer:
            constraint_verdicts.append(ValidationResult(
                "constraint", Severity.BLOCKER.value,
                f"排除条件 '{val}' 出现在答案中", details={"excluded": val}
            ))
    for inc in contract.include_constraints:
        val = str(inc.value)
        if inc.operator == "eq" and val not in answer:
            constraint_verdicts.append(ValidationResult(
                "constraint", Severity.MAJOR.value,
                f"要求 '{val}' 但答案未体现", details={"required": val}
            ))

    # 2. 明显事实冲突（硬编码的基础事实库，毫秒级检查）
    factual_blockers = _check_obvious_factual_conflicts(answer, claims)

    # 3. 合并所有verdicts
    correctness_verdicts = [
        check_relevance(contract, answer, claims),
        check_consistency(contract, answer, claims),
        *constraint_verdicts,
        *factual_blockers,
    ]

    # 4. 决策
    blockers = [v for v in correctness_verdicts
                if v.severity in (Severity.BLOCKER.value, Severity.MAJOR.value)]
    decision = "FAIL" if blockers else "PASS"

    report = QualityReport(
        decision=decision,
        verdicts=correctness_verdicts,
        claims=claims,
        risk_tier=contract.risk_tier or "R0",
    )
    report.answer_hash = compute_answer_hash(answer)
    report.claim_set_hash = compute_claim_set_hash(claims)
    return report


def _check_obvious_factual_conflicts(answer: str, claims: List[Claim]) -> List[ValidationResult]:
    """检查答案中的明显事实冲突（硬编码基础事实库，毫秒级）。
    覆盖：通用常识、技术领域基本事实、时间线冲突。
    """
    results = []
    lower = answer.lower()

    # 常见事实冲突规则：(正则模式, 错误陈述)
    # 模式设计原则：匹配"否定词+主题"的近距离组合，避免positive_kw误判
    FACT_CONFLICTS = [
        # 技术领域 - 否定句式
        (r'python[^\u3001\u3002]{0,20}(没有|不存在|不具备|否认)[^\u3001\u3002]{0,10}(装饰器|语法糖)', 'Python装饰器是语言特性'),
        (r'python[^\u3001\u3002]{0,20}(没有|不存在)[^\u3001\u3002]{0,10}(语法糖)', 'Python有装饰器等语法糖'),
        (r'java[^\u3001\u3002]{0,20}(不是|非)[^\u3001\u3002]{0,10}语言', 'Java是编程语言'),
        (r'html[^\u3001\u3002]{0,20}(不是|非)[^\u3001\u3002]{0,10}标记', 'HTML是标记语言'),
        (r'css[^\u3001\u3002]{0,20}(不能|无法)[^\u3001\u3002]{0,10}样式', 'CSS用于样式'),
        # 历史事实
        (r'赤壁之战.*1999', '赤壁之战公元208年'),
        (r'二战.*1999', '二战1939-1945'),
        (r'宋朝[^\u3001\u3002\n]{0,10}(早于|先于)[^\u3001\u3002\n]{0,10}唐朝', '唐朝(618-907)先于宋朝'),
        # 科学事实
        (r'地球.*(flat|平)[^\u3001\u3002]*球', '地球是近似球体'),
        (r'水.*(不是|非).*h2o|h2o.*(不是|非).*水', '水是H2O'),
        # 产品/品牌
        (r'ios.*(是|等于).*安卓|安卓.*(是|等于).*ios', 'iOS和Android是不同系统'),
        (r'macbook[^\u3001\u3002\n]{0,12}(运行|搭载|预装|是)[^\u3001\u3002\n]{0,8}windows', 'MacBook运行macOS'),
    ]

    for item in FACT_CONFLICTS:
        if len(item) == 3:
            pattern, positive_kw, error_msg = item
            if re.search(pattern, lower):
                if positive_kw not in lower:
                    results.append(ValidationResult(
                        "factual_conflict", Severity.MAJOR.value,
                        f"明显事实冲突: {error_msg}", details={"pattern": pattern}
                    ))
        else:
            pattern, error_msg = item
            if re.search(pattern, lower):
                results.append(ValidationResult(
                    "factual_conflict", Severity.MAJOR.value,
                    f"明显事实冲突: {error_msg}", details={"pattern": pattern}
                ))

    return results


@dataclass
class CommitInstruction:
    """Quality Gate → 前端的提交指令（commit 边界的唯一权威依据）。

    - allow_commit=False 时，前端不得将原始回答写入聊天历史，
      必须以占位提示替代（错误原文不得 Commit）。
    - commit_action=commit_with_disclaimer 时，前端提交原文 + disclaimer 后缀。
    - block_reason/disclaimer 仅由 validator 描述构成，不含原始答案文本。
    """
    allow_commit: bool
    commit_action: str  # "commit" | "commit_with_disclaimer" | "block"
    disclaimer: str = ""
    block_reason: str = ""
    blocker_count: int = 0
    major_count: int = 0
    minor_count: int = 0


def build_commit_instruction(decision: str, verdicts: List[ValidationResult]) -> CommitInstruction:
    """由门禁决策 + verdicts 构造提交指令（纯函数，可单测）。"""
    blockers = [v for v in verdicts if v.severity == Severity.BLOCKER.value]
    majors = [v for v in verdicts if v.severity == Severity.MAJOR.value]
    minors = [v for v in verdicts if v.severity == Severity.MINOR.value]
    if decision == "FAIL":
        first = (blockers + majors)[:2]
        reason_bits = "; ".join(f"[{v.validator_name}] {v.message}" for v in first)
        # 统一状态语义：BLOCKER>0→BLOCK，BLOCKER=0+MAJOR>0→FAIL，不得混用“已阻止”掩盖 0 阻断
        if len(blockers) > 0:
            reason = (
                f"检测到 {len(blockers)} 个阻断项、{len(majors)} 个主要问题（BLOCK）"
                + (f"：{reason_bits}" if reason_bits else "")
                + "，已阻止提交，请重新生成。"
            )
        else:
            reason = (
                f"检测到 0 个阻断项、{len(majors)} 个主要问题（FAIL，非 BLOCK）"
                + (f"：{reason_bits}" if reason_bits else "")
                + "，未通过质量门禁，已阻止提交，请重新生成。"
            )
        return CommitInstruction(
            allow_commit=False, commit_action="block", block_reason=reason,
            blocker_count=len(blockers), major_count=len(majors), minor_count=len(minors),
        )
    if decision == "PARTIAL" and minors:
        minor_bits = "; ".join(f"[{v.validator_name}] {v.message}" for v in minors[:3])
        disclaimer = (
            f"\n\n[质量门禁备注] 检测到 {len(minors)} 个次要问题"
            + (f"：{minor_bits}" if minor_bits else "")
            + "，以上内容已部分确认。"
        )
        return CommitInstruction(
            allow_commit=True, commit_action="commit_with_disclaimer", disclaimer=disclaimer,
            blocker_count=0, major_count=0, minor_count=len(minors),
        )
    return CommitInstruction(
        allow_commit=True, commit_action="commit",
        blocker_count=len(blockers), major_count=len(majors), minor_count=len(minors),
    )


def plan_gate_trace_events(decision: str, answer_hash: str = "") -> List[Dict[str, Any]]:
    """由门禁决策构造 trace 发射计划（纯函数，可单测）。

    审计语义（Answer Integrity V1 冻结）：
    - 只有真正写入最终消息/历史时才允许 ANSWER_COMMITTED；
    - FAIL → FINAL_GATE_COMPLETED(status=BLOCKED) + ANSWER_BLOCKED，
      禁止 ANSWER_COMMITTED；
    - PARTIAL 附声明提交，仍记 ANSWER_COMMITTED；
    - 未知决策按 PASS 路径降级（与门禁异常降级一致）。
    每项：{"event_type", "summary", "metadata", "complete_status"}。
    """
    if decision == "FAIL":
        return [
            {"event_type": "FINAL_GATE_COMPLETED", "summary": "最终门禁阻断",
             "metadata": {"decision": "FAIL"}, "complete_status": "BLOCKED"},
            {"event_type": "ANSWER_BLOCKED", "summary": "答案已阻断",
             "metadata": {"decision": "FAIL", "answer_hash": answer_hash},
             "complete_status": "BLOCKED"},
        ]
    return [
        {"event_type": "FINAL_GATE_COMPLETED", "summary": "最终门禁通过",
         "metadata": {"decision": decision}, "complete_status": "COMPLETED"},
        {"event_type": "ANSWER_COMMITTED", "summary": "答案已提交",
         "metadata": {"decision": decision, "answer_hash": answer_hash},
         "complete_status": "COMPLETED"},
    ]

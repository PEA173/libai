"""
Answer Quality Enforcement - 提交裁决层（P0-8）

观察模式（observe）只体检、不改写、不阻断。P0-8 要把 DSH 流式路径升级为
enforce：在 done 之前决定「这段回答能不能写进聊天历史」。

为什么不直接把 validate_answer 的 decision 当裁决：
- 这台门禁的通用验证器里，`evidence` / `completeness` 在没有任何证据映射时
  会把所有 R2+ 声明判成 MAJOR（例如用户消息里出现「小说」二字，contract 就是
  book/R2，任何正常回答都会缺 title/author/platform 字段）。直接 FAIL→阻断，
  会把绝大多数正常对话拦掉，比不接门禁更糟。
- 所以裁决只认「能与本轮证据直接对上」的失败：阻断级、事实/来源矛盾、
  零工具调用却声称已读已写或给出链接、点名的文件路径不存在。
  其余问题降级为 issues（界面标注）或 commit_with_disclaimer（附声明提交），
  不阻断对话。这条分级规则是纯函数，逐条可单测。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .models import QualityReport, Severity, ValidationResult
from .service import build_commit_instruction

#: 只有这些 MAJOR 属于「提交阻断」（BLOCKER 一律阻断，不在此表）
SEVERE_MAJOR_VALIDATORS = frozenset({"consistency", "factual_conflict", "source_policy"})

_SEVERITY_ORDER = {"BLOCKER": 0, "MAJOR": 1, "MINOR": 2, "INFO": 3}


@dataclass
class EnforcementResult:
    """提交裁决（前端 commit 边界的依据）。"""

    decision: str  # PASS | PARTIAL | FAIL
    allow_commit: bool
    commit_action: str  # commit | commit_with_disclaimer | block
    disclaimer: str = ""
    block_reason: str = ""
    blocker_count: int = 0
    major_count: int = 0
    minor_count: int = 0
    severe: bool = False
    issues: List[Dict[str, str]] = field(default_factory=list)
    gate_decision: str = "PASS"


def _synthetic(validator: str, severity: str, message: str, **details: Any) -> ValidationResult:
    return ValidationResult(validator, severity, message, details=details or None)


def collect_severe(
    report: QualityReport,
    *,
    unverified_claims: bool = False,
    citation_missing: Optional[Sequence[str]] = None,
) -> List[ValidationResult]:
    """收集真正阻断提交的失败项（含本轮证据层的两条合成判定）。"""
    severe: List[ValidationResult] = []
    for v in list(getattr(report, "verdicts", []) or []):
        if v.severity == Severity.BLOCKER.value:
            severe.append(v)
        elif v.severity == Severity.MAJOR.value and v.validator_name in SEVERE_MAJOR_VALIDATORS:
            severe.append(v)
    if unverified_claims:
        severe.append(
            _synthetic(
                "unverified_claims",
                Severity.BLOCKER.value,
                "本轮未调用任何工具，回答却给出链接或声称已读取/写入",
                kind="unverified_claims",
            )
        )
    return severe


def has_severe(
    report: QualityReport,
    *,
    unverified_claims: bool = False,
    citation_missing: Optional[Sequence[str]] = None,
) -> bool:
    return bool(
        collect_severe(
            report,
            unverified_claims=unverified_claims,
            citation_missing=citation_missing,
        )
    )


def _issue_rows(verdicts: Sequence[ValidationResult]) -> List[Dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    rows: List[Dict[str, str]] = []
    for v in sorted(verdicts, key=lambda x: _SEVERITY_ORDER.get(x.severity, 99)):
        # INFO 是「检查通过」的信号，不是问题；放进 issues 会让每条正常回答都挂一个"质检"徽标
        if v.severity == Severity.INFO.value:
            continue
        key = (v.validator_name, v.severity, v.message)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "validator": v.validator_name,
                "severity": v.severity,
                "message": str(v.message or "")[:200],
            }
        )
        if len(rows) >= 8:
            break
    return rows


def build_enforcement_result(
    report: QualityReport,
    *,
    unverified_claims: bool = False,
    citation_missing: Optional[Sequence[str]] = None,
    citation_unreachable: Optional[Sequence[str]] = None,
    tool_calls: int = 0,
) -> EnforcementResult:
    """由门禁报告 + 本轮证据构造提交裁决（纯函数，可单测）。"""
    verdicts = list(getattr(report, "verdicts", []) or [])
    contract = getattr(report, "contract", None)
    research_required = bool(getattr(contract, "research_required", False))
    gate_decision = str(getattr(report, "decision", "") or "PASS").upper()
    if gate_decision not in ("PASS", "PARTIAL", "FAIL"):
        gate_decision = "PASS"

    severe = collect_severe(
        report,
        unverified_claims=unverified_claims,
        citation_missing=citation_missing,
    )
    # 去重合并（severe 中来自 report.verdicts 的项不再重复计入 blocker/major 计数）
    combined = list(verdicts)
    seen_ids = {id(v) for v in combined}
    for v in severe:
        if id(v) not in seen_ids:
            combined.append(v)
            seen_ids.add(id(v))
    blocker_count = sum(1 for v in combined if v.severity == Severity.BLOCKER.value)
    major_count = sum(1 for v in combined if v.severity == Severity.MAJOR.value)
    minor_count = sum(1 for v in combined if v.severity == Severity.MINOR.value)

    if severe:
        instruction = build_commit_instruction("FAIL", severe)
        return EnforcementResult(
            decision="FAIL",
            allow_commit=False,
            commit_action="block",
            block_reason=instruction.block_reason,
            blocker_count=blocker_count,
            major_count=major_count,
            minor_count=minor_count,
            severe=True,
            issues=_issue_rows(combined),
            gate_decision=gate_decision,
        )

    minors = [v for v in verdicts if v.severity == Severity.MINOR.value]
    base = build_commit_instruction("PARTIAL" if minors else "PASS", minors)
    notes: List[str] = []
    if base.disclaimer:
        notes.append(base.disclaimer)
    missing = [str(x) for x in (citation_missing or []) if str(x).strip()]
    if missing:
        shown = "、".join(missing[:3])
        notes.append(
            f"\n\n[质量门禁备注] 回答点名的文件路径在工作区未能找到：{shown}，"
            "引用前请自行核对。"
        )
    unreachable = [str(x) for x in (citation_unreachable or []) if str(x).strip()]
    if unreachable:
        notes.append(
            f"\n\n[质量门禁备注] 回答里有 {len(unreachable)} 条链接本轮没能核对上（网络不可达），"
            "引用前请自行确认。"
        )
    if tool_calls <= 0 and research_required:
        notes.append(
            "\n\n[质量门禁备注] 本轮没有调用任何工具，回答中的事实性内容未经核查，请结合设定库核对。"
        )

    disclaimer = "".join(notes)
    return EnforcementResult(
        decision="PARTIAL" if disclaimer else "PASS",
        allow_commit=True,
        commit_action="commit_with_disclaimer" if disclaimer else "commit",
        disclaimer=disclaimer,
        blocker_count=blocker_count,
        major_count=major_count,
        minor_count=minor_count,
        severe=False,
        issues=_issue_rows(combined),
        gate_decision=gate_decision,
    )


def merge_guard_result(result: EnforcementResult, guard: Optional[Dict[str, Any]]) -> EnforcementResult:
    """把 ProseForge 守卫结论并进裁决：守卫失败只标注，不阻断。"""
    if not guard or not guard.get("available"):
        return result
    status = str(guard.get("status") or "").lower()
    if result.allow_commit is False or status != "fail":
        return result
    findings = guard.get("findings") or []
    count = int(guard.get("guards_run") or 0)
    bits = ""
    for item in findings[:2]:
        if isinstance(item, dict):
            msg = item.get("message") or item.get("issue") or item.get("description") or ""
            if msg:
                bits += f"；{str(msg)[:80]}"
    note = (
        f"\n\n[质量门禁备注] 本轮文本未通过 ProseForge 事实层守卫"
        f"（{count} 项检查{bits}），可能包含与设定库不符的陈述，请核对后再采用。"
    )
    return EnforcementResult(
        decision="PARTIAL",
        allow_commit=True,
        commit_action="commit_with_disclaimer",
        disclaimer=(result.disclaimer or "") + note,
        block_reason=result.block_reason,
        blocker_count=result.blocker_count,
        major_count=result.major_count,
        minor_count=result.minor_count,
        severe=False,
        issues=result.issues,
        gate_decision=result.gate_decision,
    )

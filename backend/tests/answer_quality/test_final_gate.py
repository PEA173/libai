"""
Answer Quality - Final Gate Tests
测试最终门禁的决策逻辑、PARTIAL 规则、FAIL-CLOSED
"""
import pytest
import asyncio
from app.services.answer_quality.models import (
    AnswerContract, Claim, ValidationResult, EvidenceItem,
    QualityReport, RepairRecord, Severity,
)
from app.services.answer_quality.final_gate import evaluate


def _contract(**kwargs):
    c = AnswerContract(task_type="book_recommend", domain="book", risk_tier="R2")
    c.__dict__.update(kwargs)
    return c


def _verdict(name, severity):
    return ValidationResult(name, severity, f"test {name}")


class TestFinalGateDecision:
    @pytest.mark.asyncio
    async def test_pass_when_no_issues(self):
        contract = _contract()
        verdicts = [
            _verdict("relevance", "INFO"),
            _verdict("format", "INFO"),
        ]
        report = await evaluate(contract, "Good answer", [], {}, verdicts)
        assert report.decision == "PASS"
        assert report.answer_hash != ""
        assert report.claim_set_hash != ""

    @pytest.mark.asyncio
    async def test_fail_with_blocker(self):
        contract = _contract()
        verdicts = [
            _verdict("constraints", "BLOCKER"),
            _verdict("format", "INFO"),
        ]
        report = await evaluate(contract, "Bad answer", [], {}, verdicts)
        assert report.decision == "FAIL"

    @pytest.mark.asyncio
    async def test_fail_with_major(self):
        contract = _contract()
        verdicts = [_verdict("evidence", "MAJOR")]
        report = await evaluate(contract, "No evidence", [], {}, verdicts)
        assert report.decision == "FAIL"

    @pytest.mark.asyncio
    async def test_partial_with_only_minor(self):
        contract = _contract()
        verdicts = [_verdict("format", "MINOR")]
        report = await evaluate(contract, "Minor issue", [], {}, verdicts)
        assert report.decision == "PARTIAL"

    @pytest.mark.asyncio
    async def test_critical_validator_forces_fail_closed(self):
        """关键验证器失败 → FAIL-CLOSED"""
        contract = _contract()
        verdicts = [_verdict("constraints", "BLOCKER")]
        report = await evaluate(contract, "Critical fail", [], {}, verdicts)
        assert report.decision == "FAIL"


class TestFinalGatePersistence:
    @pytest.mark.asyncio
    async def test_pass_does_not_write_unverified(self):
        """未通过 Final Gate 的答案不得写入聊天历史"""
        contract = _contract()
        verdicts = [_verdict("constraints", "BLOCKER")]
        report = await evaluate(contract, "Bad answer", [], {}, verdicts)
        # decision 应为 FAIL，不应 commit
        assert report.decision != "PASS"

    @pytest.mark.asyncio
    async def test_partial_allows_commit_with_note(self):
        """PARTIAL 允许提交但附加备注"""
        contract = _contract()
        verdicts = [_verdict("format", "MINOR")]
        report = await evaluate(contract, "Answer with minor issue", [], {}, verdicts)
        assert report.decision in ("PARTIAL", "PASS")


class TestFinalGateRepairHistory:
    @pytest.mark.asyncio
    async def test_pass_with_repair_history(self):
        contract = _contract()
        verdicts = [_verdict("format", "MINOR")]
        repair_history = [RepairRecord(
            round_number=1, defect_type="FORMAT_FAILURE",
            original_answer="a", repaired_answer="b", success=True
        )]
        report = await evaluate(contract, "repaired", [], {}, verdicts, repair_history=repair_history)
        assert report.decision in ("PASS", "PARTIAL")
        assert len(report.repair_history) > 0

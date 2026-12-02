"""
Answer Quality - Severity Engine Tests
测试严重度统计和决策分类
"""
import pytest
from app.services.answer_quality.models import ValidationResult, Severity
from app.services.answer_quality.severity import (
    compute_severity_summary, classify_decision, is_critical_validator_failing,
)


class TestSeveritySummary:
    def test_empty_list(self):
        summary = compute_severity_summary([])
        assert summary == {"BLOCKER": 0, "MAJOR": 0, "MINOR": 0, "INFO": 0}

    def test_mixed_severities(self):
        verdicts = [
            ValidationResult("v1", Severity.BLOCKER.value, "b"),
            ValidationResult("v2", Severity.MAJOR.value, "m"),
            ValidationResult("v3", Severity.MINOR.value, "min"),
            ValidationResult("v4", Severity.INFO.value, "i"),
        ]
        summary = compute_severity_summary(verdicts)
        assert summary["BLOCKER"] == 1
        assert summary["MAJOR"] == 1
        assert summary["MINOR"] == 1
        assert summary["INFO"] == 1


class TestClassifyDecision:
    def test_all_info_pass(self):
        verdicts = [ValidationResult("v", Severity.INFO.value, "info")]
        assert classify_decision(verdicts) == "PASS"

    def test_blocker_fails(self):
        verdicts = [ValidationResult("v", Severity.BLOCKER.value, "blocker")]
        assert classify_decision(verdicts) == "FAIL"

    def test_major_fails_research(self):
        verdicts = [ValidationResult("v", Severity.MAJOR.value, "major")]
        assert classify_decision(verdicts, is_research_heavy=True) == "FAIL"

    def test_minor_only_partial(self):
        verdicts = [
            ValidationResult("v1", Severity.MINOR.value, "minor"),
            ValidationResult("v2", Severity.INFO.value, "info"),
        ]
        assert classify_decision(verdicts) == "PARTIAL"

    def test_mixed_blocker_and_info_fails(self):
        verdicts = [
            ValidationResult("v1", Severity.BLOCKER.value, "blocker"),
            ValidationResult("v2", Severity.INFO.value, "info"),
        ]
        assert classify_decision(verdicts) == "FAIL"


class TestCriticalValidatorFailing:
    def test_no_critical_failure(self):
        verdicts = [
            ValidationResult("format", Severity.MINOR.value, "minor"),
            ValidationResult("freshness", Severity.INFO.value, "info"),
        ]
        assert is_critical_validator_failing(verdicts) is False

    def test_critical_validator_fails(self):
        verdicts = [
            ValidationResult("constraints", Severity.BLOCKER.value, "blocker"),
        ]
        assert is_critical_validator_failing(verdicts) is True

    def test_critical_validator_major_fails(self):
        verdicts = [
            ValidationResult("evidence", Severity.MAJOR.value, "major"),
        ]
        assert is_critical_validator_failing(verdicts) is True

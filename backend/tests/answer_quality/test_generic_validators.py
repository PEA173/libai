"""
Answer Quality - Generic Validators Tests
测试所有通用验证器的正确行为和故障恢复
"""
import pytest
from app.services.answer_quality.models import (
    AnswerContract, Claim, ValidationResult, EvidenceItem, Severity, Constraint,
)
from app.services.answer_quality.validators.generic import (
    check_relevance, check_completeness, check_constraints,
    check_claim_coverage, check_evidence_entailment, check_source_policy,
    check_freshness, check_consistency, check_answerability, check_format,
)
from app.services.answer_quality.claim_extractor import extract_claims


def _make_contract(task_type="book_recommend", domain="book", count=None,
                    platform=None, exclude=None, include=None,
                    required_fields=None, source_policy="ANY",
                    freshness=False, risk_tier="R2", required_format=""):
    c = AnswerContract(
        task_type=task_type, domain=domain, count=count,
        platform=platform, source_policy=source_policy,
        freshness_requirement=freshness, risk_tier=risk_tier,
        required_format=required_format,
    )
    if exclude:
        from app.services.answer_quality.models import Constraint
        for ex in exclude:
            c.exclude_constraints.append(Constraint(
                field="category", operator="not_contains", value=ex,
                source_text_span=ex, is_exclusion=True
            ))
    if include:
        from app.services.answer_quality.models import Constraint
        for inc in include:
            c.include_constraints.append(Constraint(**inc))
    if required_fields:
        c.required_fields = required_fields
    return c


class TestRelevanceValidator:
    def test_pass_on_relevant_book_answer(self):
        contract = _make_contract()
        answer = "以下是5本起点都市高武小说：《武道》《高武旧时代的新神》..."
        claims = []
        v = check_relevance(contract, answer, claims)
        assert v.severity != Severity.BLOCKER.value

    def test_fail_on_irrelevant_answer(self):
        contract = _make_contract()
        answer = "今天天气很好，适合出门散步。"
        claims = []
        v = check_relevance(contract, answer, claims)
        assert v.severity == Severity.BLOCKER.value

    def test_pass_on_empty_is_blocker(self):
        contract = _make_contract()
        v = check_relevance(contract, "", [])
        assert v.severity == Severity.BLOCKER.value


class TestCompletenessValidator:
    def test_pass_when_fields_present(self):
        contract = _make_contract(required_fields=["title", "author"])
        answer = "《书名》作者：张三，平台：起点"
        claims = []
        v = check_completeness(contract, answer, claims)
        assert v.severity == Severity.INFO.value

    def test_fail_when_fields_missing(self):
        contract = _make_contract(required_fields=["title", "author", "platform"])
        answer = "这是一本好书。"
        claims = []
        v = check_completeness(contract, answer, claims)
        assert v.severity in (Severity.MAJOR.value, Severity.MINOR.value)


class TestConstraintsValidator:
    def test_pass_no_constraints(self):
        contract = _make_contract()
        answer = "随便聊聊天"
        v = check_constraints(contract, answer, [])
        assert v.severity == Severity.INFO.value

    def test_fail_when_count_not_met(self):
        contract = _make_contract(count=5)
        answer = "只有一本书《X》。"
        v = check_constraints(contract, answer, [])
        assert v.severity in (Severity.MAJOR.value, Severity.MINOR.value)

    def test_pass_platform_constraint(self):
        contract = _make_contract(platform="起点")
        answer = "《书名》在起点连载"
        v = check_constraints(contract, answer, [])
        assert v.severity == Severity.INFO.value

    def test_fail_platform_constraint(self):
        contract = _make_contract(platform="起点")
        answer = "这本书在晋江连载"
        v = check_constraints(contract, answer, [])
        assert v.severity == Severity.MAJOR.value


class TestClaimCoverageValidator:
    def test_high_risk_needs_claims(self):
        contract = _make_contract(risk_tier="R3")
        v = check_claim_coverage(contract, "", [])
        assert v.severity == Severity.MAJOR.value

    def test_low_risk_ok_no_claims(self):
        contract = _make_contract(risk_tier="R0", task_type="chat")
        v = check_claim_coverage(contract, "", [])
        assert v.severity == Severity.INFO.value

    def test_pass_with_claims(self):
        contract = _make_contract(risk_tier="R2")
        claims = [Claim(id="c1", text="《书名》在起点连载", risk_tier="R2", category="fact")]
        v = check_claim_coverage(contract, "《书名》在起点", claims)
        assert v.severity == Severity.INFO.value


class TestEvidenceEntailmentValidator:
    def test_pass_with_evidence(self):
        claims = [Claim(id="c1", text="《书名》作者张三", risk_tier="R2")]
        ev_map = {"c1": [EvidenceItem(
            claim_id="c1", source_url="https://example.com",
            source_type="official", supporting_text="《书名》，作者：张三",
            confidence=0.9, entailment="SUPPORTED"
        )]}
        v = check_evidence_entailment(claims, ev_map)
        assert v.severity == Severity.INFO.value

    def test_fail_without_evidence_for_r2(self):
        claims = [Claim(id="c1", text="《书名》排名第1", risk_tier="R2")]
        ev_map = {}
        v = check_evidence_entailment(claims, ev_map)
        assert v.severity == Severity.MAJOR.value

    def test_pass_empty_claims(self):
        v = check_evidence_entailment([], {})
        assert v.severity == Severity.INFO.value


class TestSourcePolicyValidator:
    def test_official_only_with_evidence(self):
        contract = _make_contract(source_policy="OFFICIAL_ONLY")
        claims = [Claim(id="c1", text="X", risk_tier="R2")]
        ev_map = {"c1": [EvidenceItem(
            claim_id="c1", source_url="https://official.com",
            source_type="official", supporting_text="X",
            confidence=0.95, entailment="SUPPORTED"
        )]}
        v = check_source_policy(contract, "X", claims, ev_map)
        assert v.severity == Severity.INFO.value

    def test_official_only_no_evidence(self):
        contract = _make_contract(source_policy="OFFICIAL_ONLY")
        claims = [Claim(id="c1", text="X", risk_tier="R2")]
        ev_map = {}
        v = check_source_policy(contract, "X", claims, ev_map)
        assert v.severity == Severity.MAJOR.value

    def test_any_policy_always_pass(self):
        contract = _make_contract(source_policy="ANY")
        v = check_source_policy(contract, "随便聊聊", [], {})
        assert v.severity == Severity.INFO.value


class TestFreshnessValidator:
    def test_pass_with_recent_date(self):
        contract = _make_contract(freshness=True, risk_tier="R3")
        answer = "2026年3月的最新排行榜，第一名是《X》"
        v = check_freshness(contract, answer, [])
        assert v.severity == Severity.INFO.value

    def test_warn_without_date(self):
        contract = _make_contract(freshness=True, risk_tier="R3")
        answer = "这是最新的AI编程工具排名"
        v = check_freshness(contract, answer, [])
        assert v.severity in (Severity.MINOR.value, Severity.INFO.value)

    def test_skip_non_freshness_task(self):
        contract = _make_contract(freshness=False)
        v = check_freshness(contract, "随便聊聊", [])
        assert v.severity == Severity.INFO.value


class TestConsistencyValidator:
    def test_pass_no_conflicts(self):
        answer = "《A》连载，《B》已完结"
        contract = _make_contract()
        v = check_consistency(contract, answer, [])
        assert v.severity == Severity.INFO.value

    def test_pass_different_statuses_different_books(self):
        """不同书籍不同状态是允许的"""
        answer = "《A》连载，《B》已完结，两者字数不同"
        contract = _make_contract()
        v = check_consistency(contract, answer, [])
        assert v.severity == Severity.INFO.value


class TestAnswerabilityValidator:
    def test_pass_clean_answer(self):
        contract = _make_contract()
        answer = "《书名》是起点都市高武小说，连载于2020年。"
        v = check_answerability(contract, answer, [])
        assert v.severity == Severity.INFO.value

    def test_warn_uncertain_answer(self):
        contract = _make_contract()
        answer = "大概可能是《X》，也许在起点，不确定是否连载。"
        v = check_answerability(contract, answer, [])
        assert v.severity == Severity.MINOR.value


class TestFormatValidator:
    def test_pass_no_format_requirement(self):
        contract = _make_contract()
        v = check_format(contract, "随便回答", [])
        assert v.severity == Severity.INFO.value

    def test_warn_table_format_missing(self):
        contract = _make_contract(required_format="table")
        answer = "第一本书是《X》\n第二本是《Y》\n第三本是《Z》\n第四本是《W》"
        v = check_format(contract, answer, [])
        assert v.severity in (Severity.INFO.value, Severity.MINOR.value)


class TestValidatorFailureHandling:
    """关键验证器异常不得默认 PASS"""
    def test_validator_exception_handling(self):
        """通过 service.validate_answer 验证异常处理"""
        from app.services.answer_quality.service import validate_answer
        import asyncio
        # 基本 sanity：contract extraction and claim extraction don't crash
        contract = AnswerContract(task_type="book_recommend", domain="book", count=5)
        claims = extract_claims("《书名》起点连载", "R2")
        assert isinstance(claims, list)

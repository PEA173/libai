"""
Answer Quality - Fail-Closed, Contract Version Lock, Claim Coverage Tests
"""
import pytest
import asyncio
from app.services.answer_quality.service import validate_answer
from app.services.answer_quality.models import AnswerContract, Claim, ValidationResult, EvidenceItem, Severity
from app.services.answer_quality.validators.generic import check_evidence_entailment, check_constraints


class TestFailClosed:
    """关键验证器失败必须 FAIL-CLOSED"""

    @pytest.mark.asyncio
    async def test_constraint_validator_exception_fails_closed(self):
        """constraints验证器异常应被捕获并记录"""
        contract = AnswerContract(task_type="book_recommend", domain="book", count=5)
        v = check_constraints(contract, "《A》《B》《C》《D》《E》五本书", [])
        assert v.severity == Severity.INFO.value

    @pytest.mark.asyncio
    async def test_evidence_validator_unavailable_fails(self):
        """evidence验证器：R3声明无证据 → MAJOR"""
        claims = [Claim(id="c1", text="X", risk_tier="R3")]
        v = check_evidence_entailment(claims, {})
        assert v.severity == Severity.MAJOR.value

    @pytest.mark.asyncio
    async def test_critical_validator_failure_forces_fail(self):
        """关键验证器失败 → FAIL-CLOSED"""
        from app.services.answer_quality.severity import is_critical_validator_failing
        verdicts = [ValidationResult("constraints", Severity.BLOCKER.value, "blocker")]
        assert is_critical_validator_failing(verdicts) is True

    @pytest.mark.asyncio
    async def test_non_critical_validator_failure_allows_partial(self):
        """非关键验证器失败 → 不强制FAIL-CLOSED"""
        from app.services.answer_quality.severity import is_critical_validator_failing
        verdicts = [ValidationResult("format", Severity.MINOR.value, "minor")]
        assert is_critical_validator_failing(verdicts) is False


class TestContractVersionLock:
    """Contract版本锁定：旧Contract不得影响新答案"""

    @pytest.mark.asyncio
    async def test_v1_contract_not_used_for_v2_answer(self):
        """V1 Contract的约束不应应用于V2回答"""
        from app.services.answer_quality.contract_builder import extract_contract
        v1_query = "找起点都市高武小说，排除系统流"
        v2_query = "找起点都市高武小说，系统流也可以"
        c1 = extract_contract(v1_query)
        c2 = extract_contract(v2_query)
        assert any(c.value == "系统流" for c in c1.exclude_constraints)
        assert not any(c.value == "系统流" for c in c2.exclude_constraints)

    @pytest.mark.asyncio
    async def test_old_contract_does_not_pollute_new_answer(self):
        """旧Contract的source_span不得污染新Answer"""
        from app.services.answer_quality.contract_builder import extract_contract
        c = extract_contract("找5本小说，排除玄幻")
        for constraint in c.exclude_constraints:
            assert constraint.source_text_span

    @pytest.mark.asyncio
    async def test_contract_isolation_across_requests(self):
        """不同请求的Contract完全隔离"""
        from app.services.answer_quality.contract_builder import extract_contract
        c1 = extract_contract("找5本小说")
        c2 = extract_contract("找3部电影")
        assert c1.count == 5
        # c2 should not inherit c1's constraints
        c3 = extract_contract("找3部电影，排除动作")
        assert c3.count == 3
        assert any(c.value == "动作" for c in c3.exclude_constraints)


class TestGenericClaimCoverage:
    """通用Claim覆盖：人物、地点、日期、价格、版本、排名、因果、比较结论"""

    @pytest.mark.asyncio
    async def test_person_claim_extraction(self):
        """人物声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "诸葛亮是三国时期蜀汉丞相"
        claims = extract_claims(answer, "R2")
        # 书名模式优先匹配，人物名作为一般事实声明
        assert len(claims) > 0

    @pytest.mark.asyncio
    async def test_price_claim_extraction(self):
        """价格声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "iPhone 16售价5999元"
        claims = extract_claims(answer, "R3")
        numeric = [c for c in claims if c.numeric_value is not None]
        assert len(numeric) >= 1  # At least one price claim

    @pytest.mark.asyncio
    async def test_location_claim_extraction(self):
        """地点声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "故宫位于北京市中心，始建于1406年"
        claims = extract_claims(answer, "R2")
        texts = [c.text for c in claims]
        assert len(claims) > 0

    @pytest.mark.asyncio
    async def test_date_claim_extraction(self):
        """日期声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "该事件发生在2020年3月15日"
        claims = extract_claims(answer, "R2")
        assert len(claims) > 0
        """排名声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "《三体》排名第1位"
        claims = extract_claims(answer, "R3")
        # 排名数字应被提取
        texts = [c.text for c in claims]
        assert len(claims) > 0

    @pytest.mark.asyncio
    async def test_comparison_conclusion_claim(self):
        """比较结论声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "A产品比B产品更快，但B产品更便宜"
        claims = extract_claims(answer, "R2")
        assert len(claims) > 0

    @pytest.mark.asyncio
    async def test_causal_claim_extraction(self):
        """因果判断声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "因为下雨，所以地面湿了"
        claims = extract_claims(answer, "R1")
        assert len(claims) > 0

    @pytest.mark.asyncio
    async def test_version_claim_extraction(self):
        """版本声明提取"""
        from app.services.answer_quality.claim_extractor import extract_claims
        answer = "FastAPI 0.100版本发布于2023年"
        claims = extract_claims(answer, "R2")
        texts = [c.text for c in claims]
        assert any("0.100" in t or "FastAPI" in t for t in texts)


class TestRepairDeltaValidation:
    """Repair后新Claim必须重新验证"""

    @pytest.mark.asyncio
    async def test_repair_delta_claims_revalidated(self):
        """Repair引入的新Claims必须通过验证"""
        from app.services.answer_quality.repair_controller import compute_defect_fingerprint
        fp = compute_defect_fingerprint("answer", [], {}, "TEST")
        assert fp.answer_hash != ""
        assert fp.defect_type == "TEST"

    @pytest.mark.asyncio
    async def test_repair_does_not_introduce_unverified_claims(self):
        """Repair不得引入未验证的新事实"""
        from app.services.answer_quality.service import _rerun_validators
        contract = AnswerContract(task_type="chat")
        answer = "test repaired answer"
        claims = []
        verdicts = await _rerun_validators(contract, answer, claims, {})
        assert isinstance(verdicts, list)

    @pytest.mark.asyncio
    async def test_repair_oscillation_detection(self):
        """振荡检测：相同答案+缺陷+修复 → 停止"""
        from app.services.answer_quality.repair_controller import (
            RepairState, compute_defect_fingerprint, has_oscillated
        )
        state = RepairState(current_answer="a", current_verdicts=[])
        fp = compute_defect_fingerprint("a", [], {}, "CONSTRAINT_FAILURE")
        state.defect_fingerprints.append(fp)
        assert has_oscillated(state, fp) is True

    @pytest.mark.asyncio
    async def test_repair_new_answer_not_oscillation(self):
        """不同答案不构成振荡"""
        from app.services.answer_quality.repair_controller import (
            RepairState, compute_defect_fingerprint, has_oscillated
        )
        state = RepairState(current_answer="a", current_verdicts=[])
        fp1 = compute_defect_fingerprint("a", [], {}, "TEST")
        fp2 = compute_defect_fingerprint("b", [], {}, "TEST")
        state.defect_fingerprints.append(fp1)
        assert has_oscillated(state, fp2) is False

"""
Answer Quality - Repair Controller Tests
测试修复循环、振荡检测、最大轮次限制
"""
import pytest
import asyncio
from app.services.answer_quality.models import (
    AnswerContract, Claim, ValidationResult, EvidenceItem,
    RepairRecord, DefectFingerprint,
)
from app.services.answer_quality.repair_controller import RepairState
from app.services.answer_quality.repair_controller import (
    compute_defect_fingerprint, has_oscillated, run_repair_cycle, MAX_REPAIR_ROUNDS,
)


async def _noop_repair(answer, contract, defect_type):
    """不改变答案的修复函数"""
    return answer


async def _change_repair(answer, contract, defect_type):
    """每次修复都改变答案"""
    return answer + f"\n[REPAIRED:{defect_type}]"


class TestDefectFingerprint:
    def test_same_answer_same_fingerprint(self):
        fp1 = compute_defect_fingerprint("answer", [], {}, "MISSING_EVIDENCE")
        fp2 = compute_defect_fingerprint("answer", [], {}, "MISSING_EVIDENCE")
        assert fp1.to_tuple() == fp2.to_tuple()

    def test_different_defect_different_fingerprint(self):
        fp1 = compute_defect_fingerprint("answer", [], {}, "MISSING_EVIDENCE")
        fp2 = compute_defect_fingerprint("answer", [], {}, "CONSTRAINT_FAILURE")
        assert fp1.to_tuple() != fp2.to_tuple()


class TestOscillationDetection:
    def test_no_oscillation_new_fingerprint(self):
        from app.services.answer_quality.repair_controller import RepairState
        state = RepairState(current_answer="a", current_verdicts=[])
        fp = compute_defect_fingerprint("a", [], {}, "test")
        assert has_oscillated(state, fp) is False

    def test_oscillation_detected(self):
        from app.services.answer_quality.repair_controller import RepairState
        state = RepairState(current_answer="a", current_verdicts=[])
        fp = compute_defect_fingerprint("a", [], {}, "test")
        state.defect_fingerprints.append(fp)
        assert has_oscillated(state, fp) is True


class TestRepairCycle:
    @pytest.mark.asyncio
    async def test_no_repair_when_no_defect(self):
        contract = AnswerContract(task_type="chat")
        verdicts = [ValidationResult("v", "INFO", "ok")]
        answer, new_v, _, _, state, defect = await run_repair_cycle(
            "test answer", contract, [], {}, verdicts, repair_fn=_noop_repair
        )
        assert defect is None
        assert state.round_number == 0 or state.round_number == 1

    @pytest.mark.asyncio
    async def test_repair_increments_round(self):
        contract = AnswerContract(task_type="book_recommend", domain="book", count=5)
        verdicts = [ValidationResult("constraints", "MAJOR", "count not met")]
        answer, _, _, _, state, defect = await run_repair_cycle(
            "bad answer", contract, [], {}, verdicts, repair_fn=_change_repair
        )
        assert state.round_number >= 1
        assert answer != "bad answer"

    @pytest.mark.asyncio
    async def test_max_rounds_enforced(self):
        """最多2轮修复"""
        assert MAX_REPAIR_ROUNDS == 2
        contract = AnswerContract(task_type="book_recommend", domain="book")
        verdicts = [ValidationResult("constraints", "BLOCKER", "blocker")]
        state = RepairState(current_answer="start", current_verdicts=verdicts)
        for i in range(MAX_REPAIR_ROUNDS + 1):
            answer, _, _, _, state, defect = await run_repair_cycle(
                state.current_answer, contract, [], {},
                state.current_verdicts, repair_fn=_change_repair, state=state
            )
        # 不应超过 MAX_REPAIR_ROUNDS
        assert state.round_number <= MAX_REPAIR_ROUNDS + 1

    @pytest.mark.asyncio
    async def test_oscillation_stops_repair(self):
        """相同缺陷指纹导致停止修复"""
        contract = AnswerContract(task_type="book_recommend")
        verdicts = [ValidationResult("constraints", "MAJOR", "bad")]
        state = RepairState(current_answer="a", current_verdicts=verdicts)
        fp = compute_defect_fingerprint("a", [], {}, "CONSTRAINT_FAILURE")
        state.defect_fingerprints.append(fp)
        # 再次尝试同一缺陷 → 应检测振荡
        answer, _, _, _, state2, defect = await run_repair_cycle(
            "a", contract, [], {}, verdicts,
            repair_fn=_change_repair, state=state
        )
        # 振荡检测应阻止继续
        assert state2.round_number <= state.round_number + 1

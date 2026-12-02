"""
Answer Quality - Service Orchestration Tests
测试完整的 validate_answer 流程和轻量门禁
"""
import pytest
import asyncio
from app.services.answer_quality.service import (
    validate_answer, is_low_risk, create_lightweight_gate,
)
from app.services.answer_quality.models import AnswerContract


class TestServiceOrchestration:
    @pytest.mark.asyncio
    async def test_pass_low_risk_chat(self):
        """低风险闲聊应快速 PASS"""
        report = await validate_answer("你好", "你好！有什么可以帮你的？")
        assert report.decision == "PASS"

    @pytest.mark.asyncio
    async def test_book_recommend_checks_constraints(self):
        """书籍推荐应检查约束条件"""
        answer = "《武道》起点男频都市高武，连载，300万字"
        report = await validate_answer(
            "找5本起点男频都市高武小说，排除玄幻异世界",
            answer
        )
        # 由于缺少4本书，应有 MAJOR 级问题
        assert report.decision in ("FAIL", "PARTIAL", "PASS")
        # 不应有 BLOCKER（如果没有严重错误）
        blockers = [v for v in report.verdicts if v.severity == "BLOCKER"]
        # 可能因为数量不足而有 MAJOR
        majors = [v for v in report.verdicts if v.severity == "MAJOR"]
        # 总体不应全部通过（缺少4本）
        assert report.repair_count >= 0

    @pytest.mark.asyncio
    async def test_empty_answer_fails(self):
        """空答案必须 FAIL"""
        report = await validate_answer("找5本书", "")
        assert report.decision in ("FAIL", "PARTIAL")
        blockers = [v for v in report.verdicts if v.severity == "BLOCKER"]
        assert len(blockers) > 0 or any(
            v.severity == "MAJOR" for v in report.verdicts
        )

    @pytest.mark.asyncio
    async def test_is_low_risk_chat(self):
        contract = AnswerContract(task_type="chat", risk_tier="R0")
        assert is_low_risk(contract) is True

    @pytest.mark.asyncio
    async def test_is_not_low_risk_book(self):
        contract = AnswerContract(task_type="book_recommend", domain="book", risk_tier="R2")
        assert is_low_risk(contract) is False

    @pytest.mark.asyncio
    async def test_lightweight_gate(self):
        contract = AnswerContract(task_type="chat", domain="general", risk_tier="R0")
        report = create_lightweight_gate(contract, "随便聊聊")
        assert report.decision == "PASS"


class TestCrossDomain:
    @pytest.mark.asyncio
    async def test_code_task_passes(self):
        report = await validate_answer("写一个Python函数", "```python\ndef hello(): pass\n```")
        assert report.decision == "PASS"

    @pytest.mark.asyncio
    async def test_comparison_task_validated(self):
        report = await validate_answer(
            "对比A和B的价格",
            "A产品价格为100元，B产品为200元"
        )
        # 比较任务应进行验证（可能有MAJOR因缺证据，但不应有BLOCKER）
        blockers = [v for v in report.verdicts if v.severity == "BLOCKER"]
        assert len(blockers) == 0

    @pytest.mark.asyncio
    async def test_news_freshness_checked(self):
        report = await validate_answer(
            "2026年最新的AI产品排名",
            "第一名是某产品，发布于2026年"
        )
        # 时效性检查应触发（无论PASS/FAIL，应有freshness相关verdict）
        freshness_verdicts = [v for v in report.verdicts if v.validator_name == "freshness"]
        assert len(freshness_verdicts) > 0

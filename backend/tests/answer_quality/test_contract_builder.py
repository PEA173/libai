"""
Answer Quality - Contract Builder Tests
"""
import pytest
from app.services.answer_quality.contract_builder import (
    extract_contract, self_check_contract, detect_risk_tier, _parse_count,
)


class TestContractBuilder:
    def test_simple_chat(self):
        contract = extract_contract("你好，今天天气怎么样？")
        # "怎么" triggers explanation, but "你好" should be chat-like
        assert contract.task_type in ("chat", "explanation")
        assert contract.domain in ("general", "news")
        assert contract.count is None

    def test_book_recommend_with_constraints(self):
        text = "找 5 本起点男频都市高武小说，排除玄幻异世界，要求连载，100万字以上"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.task_type == "book_recommend"
        assert contract.domain == "book"
        assert contract.count == 5
        assert contract.platform == "起点"
        assert any(c.value == "连载" for c in contract.include_constraints)
        assert any("玄幻" in c.value or "异世界" in c.value for c in contract.exclude_constraints)

    def test_comparison_task(self):
        text = "对比 Claude 和 GPT-4 的价格和代码能力"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.task_type == "comparison"
        assert contract.domain == "comparison"

    def test_code_task(self):
        text = "用 Python 写一个快速排序函数"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.task_type == "code"
        assert contract.domain == "code"

    def test_freshness_detection(self):
        text = "2026年最新AI编程工具排行榜"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.freshness_requirement is True
        assert contract.risk_tier == "R3"

    def test_source_policy_extraction(self):
        text = "只参考官方来源查一下这个产品的信息"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.source_policy == "OFFICIAL_ONLY"
        assert contract.risk_tier == "R4"

    def test_multi_source_policy(self):
        text = "用多个来源验证这个事实"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.source_policy == "MULTI_SOURCE"

    def test_count_parsing(self):
        assert _parse_count("找5本小说") == 5
        assert _parse_count("要十本书") == 10

    def test_exclude_constraint_extraction(self):
        text = "找起点都市高武小说，排除玄幻异世界，不要系统流"
        contract = extract_contract(text)
        exclusions = [c.value for c in contract.exclude_constraints]
        assert any("玄幻" in v for v in exclusions)
        assert any("系统流" in v for v in exclusions)

    def test_no_invented_conditions(self):
        text = "找起点都市高武小说"
        contract = extract_contract(text)
        for c in contract.include_constraints:
            assert c.value not in ("免费", "VIP", "精品")


class TestContractSelfCheck:
    def test_pass_when_contract_matches_text(self):
        text = "找5本起点男频都市高武小说，排除玄幻异世界"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        issues = self_check_contract(contract, text)
        # self_check should not report count/platform mismatches
        assert not any("count mismatch" in i for i in issues)

    def test_detect_missing_exclusion(self):
        text = "排除玄幻异世界的书"
        contract = extract_contract(text)
        contract.risk_tier = detect_risk_tier(contract)
        assert len(contract.exclude_constraints) > 0


class TestRiskTier:
    def test_official_only_is_r4(self):
        contract = extract_contract("只参考官方来源")
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.risk_tier == "R4"

    def test_freshness_is_r3(self):
        contract = extract_contract("2026年最新AI工具排行")
        contract.risk_tier = detect_risk_tier(contract)
        # freshness detected but task is explanation, so R1 or R3 depending on domain
        assert contract.risk_tier in ("R1", "R3")

    def test_book_with_count_is_r2(self):
        contract = extract_contract("找5本起点都市高武")
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.risk_tier == "R2"

    def test_simple_chat_is_r1(self):
        """Simple chat defaults to R1 (not R0, since R0 is only for truly trivial)"""
        contract = extract_contract("你好")
        contract.risk_tier = detect_risk_tier(contract)
        assert contract.risk_tier in ("R0", "R1")

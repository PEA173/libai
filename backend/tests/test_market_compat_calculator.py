# backend/tests/test_market_compat_calculator.py
"""P2-4: MarketCompatCalculator 单元测试"""
import pytest
import json
from unittest.mock import AsyncMock, patch, MagicMock
from app.core.market_compat_calculator import (
    MarketCompatResult,
    MarketCompatCalculator,
    calculate_jaccard,
)


class TestCalculateJaccard:
    """Jaccard 指数纯函数测试"""

    def test_identical_sets(self):
        """完全相同的集合 → 1.0"""
        result = calculate_jaccard({"玄幻", "修仙", "热血"}, {"玄幻", "修仙", "热血"})
        assert result == 1.0

    def test_disjoint_sets(self):
        """完全不相交的集合 → 0.0"""
        result = calculate_jaccard({"玄幻", "修仙"}, {"都市", "言情"})
        assert result == 0.0

    def test_partial_overlap(self):
        """部分重叠 → 交集/并集"""
        result = calculate_jaccard({"玄幻", "修仙", "热血"}, {"玄幻", "都市", "言情"})
        # 交集 = {"玄幻"} = 1, 并集 = {"玄幻","修仙","热血","都市","言情"} = 5
        assert result == pytest.approx(1 / 5)

    def test_empty_sets(self):
        """空集 → 0.0（避免除零）"""
        result = calculate_jaccard(set(), set())
        assert result == 0.0

    def test_one_empty_set(self):
        result = calculate_jaccard({"玄幻"}, set())
        assert result == 0.0


class TestMarketCompatResult:
    """Pydantic 模型校验测试"""

    def test_valid_result(self):
        result = MarketCompatResult(
            score=0.35,
            outline_keywords=["玄幻", "修仙"],
            market_keywords=["玄幻", "都市"],
            missing_tags=["都市"],
            is_safe=True,
        )
        assert result.score == 0.35
        assert result.is_safe is True

    def test_score_clamped(self):
        """score 超出 [0.0, 1.0] 时 clamp"""
        result = MarketCompatResult(
            score=1.5,
            outline_keywords=[],
            market_keywords=[],
            missing_tags=[],
            is_safe=False,
        )
        assert result.score == 1.0


class TestMarketCompatCalculatorCalculate:
    """calculate() 集成测试（mock DB 和 OutlineManager）"""

    @pytest.mark.asyncio
    async def test_calculate_returns_safe_when_high_overlap(self):
        """高重叠度 → is_safe=True"""
        calc = MarketCompatCalculator()
        with patch.object(
            calc, "_get_outline_keywords", new_callable=AsyncMock, return_value={"玄幻", "热血", "修仙", "升级"}
        ), patch.object(
            calc, "_get_market_keywords", new_callable=AsyncMock, return_value={"玄幻", "修仙", "升级", "热血"}
        ):
            result = await calc.calculate(novel_id=1)
            assert result.score == 1.0
            assert result.is_safe is True

    @pytest.mark.asyncio
    async def test_calculate_returns_unsafe_when_low_overlap(self):
        """低重叠度 → is_safe=False, missing_tags 非空"""
        calc = MarketCompatCalculator()
        with patch.object(
            calc, "_get_outline_keywords", new_callable=AsyncMock, return_value={"玄幻", "修仙", "热血"}
        ), patch.object(
            calc, "_get_market_keywords", new_callable=AsyncMock, return_value={"都市", "言情", "甜宠"}
        ):
            result = await calc.calculate(novel_id=1)
            assert result.score < 0.3
            assert result.is_safe is False
            assert len(result.missing_tags) > 0

    @pytest.mark.asyncio
    async def test_calculate_with_empty_outline(self):
        """大纲为空时返回默认值"""
        calc = MarketCompatCalculator()
        with patch.object(
            calc, "_get_outline_keywords", new_callable=AsyncMock, return_value=set()
        ), patch.object(
            calc, "_get_market_keywords", new_callable=AsyncMock, return_value={"玄幻", "修仙"}
        ):
            result = await calc.calculate(novel_id=1)
            assert result.score == 0.0
            assert result.is_safe is False

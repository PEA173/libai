# backend/tests/services/m2_18/test_analyzer_base.py
"""
M2.18 T6 - Analyzer Plugin 基础接口测试

验证 IntelligenceAnalyzer Protocol 是 runtime_checkable，
并且自定义 Analyzer 能够正确实现该 Protocol。
"""
import pytest
from typing import Protocol, runtime_checkable

from app.services.m2_18.analyzers.base import IntelligenceAnalyzer


class TestIntelligenceAnalyzerProtocol:
    """IntelligenceAnalyzer Protocol 基础验证"""

    def test_protocol_is_runtime_checkable(self):
        """验证 Protocol 是 runtime_checkable"""
        # 验证 Protocol 类具有 runtime_checkable 特性
        assert hasattr(IntelligenceAnalyzer, "__instancecheck__")
        # 验证 Protocol 具有 __subclasshook__（runtime_checkable 的核心）
        assert hasattr(IntelligenceAnalyzer, "__subclasshook__")
        # 验证 Protocol 类可以执行 isinstance 检查
        class MockAnalyzer:
            analyzer_type = "mock"
            async def analyze(self, context, use_llm=True):
                return None
            async def analyze_deterministic(self, context):
                return None
        assert isinstance(MockAnalyzer(), IntelligenceAnalyzer)

    def test_protocol_has_required_attributes(self):
        """验证 Protocol 定义了必需的属性和方法"""
        # 收集 Protocol 的所有属性和方法
        protocol_attrs = set(dir(IntelligenceAnalyzer))
        # 检查 analyze 方法（Protocol 方法在 dir 中可见）
        assert "analyze" in protocol_attrs
        # 检查 analyze_deterministic 方法
        assert "analyze_deterministic" in protocol_attrs
        # 检查 analyzer_type 属性（在 __annotations__ 中定义）
        protocol_annotations = getattr(IntelligenceAnalyzer, "__annotations__", {})
        assert "analyzer_type" in protocol_annotations
        assert protocol_annotations["analyzer_type"] is str

    def test_analyzer_must_implement_analyze(self):
        """验证正确实现 Protocol 的类能够通过 isinstance 检查"""

        class ValidAnalyzer:
            analyzer_type = "test"

            async def analyze(self, context, use_llm=True):
                return None

            async def analyze_deterministic(self, context):
                return None

        assert isinstance(ValidAnalyzer(), IntelligenceAnalyzer)

    def test_analyzer_without_analyze_fails_check(self):
        """验证缺少 analyze 方法的类无法通过 isinstance 检查"""

        class InvalidAnalyzer:
            analyzer_type = "test"

            async def analyze_deterministic(self, context):
                return None

        assert not isinstance(InvalidAnalyzer(), IntelligenceAnalyzer)

    def test_analyzer_without_analyzer_type_fails_check(self):
        """验证缺少 analyzer_type 属性的类无法通过 isinstance 检查"""

        class InvalidAnalyzer:
            async def analyze(self, context, use_llm=True):
                return None

            async def analyze_deterministic(self, context):
                return None

        assert not isinstance(InvalidAnalyzer(), IntelligenceAnalyzer)

    def test_analyzer_without_analyze_deterministic_fails_check(self):
        """验证缺少 analyze_deterministic 方法的类无法通过 isinstance 检查"""

        class InvalidAnalyzer:
            analyzer_type = "test"

            async def analyze(self, context, use_llm=True):
                return None

        assert not isinstance(InvalidAnalyzer(), IntelligenceAnalyzer)

    def test_protocol_accepts_custom_analyzer_with_correct_signature(self):
        """验证 Protocol 接受具有正确签名的自定义 Analyzer"""
        from app.services.m2_18.models import IntelligenceContext, IntelligenceResult

        class CustomEmotionAnalyzer:
            analyzer_type = "emotion"

            async def analyze(
                self,
                context: IntelligenceContext,
                use_llm: bool = True
            ) -> IntelligenceResult:
                return IntelligenceResult(
                    raw_analysis="test",
                    structured_output=...,
                    model_version="test-v1",
                    prompt_version="emotion/v1",
                    confidence_score=0.9,
                    evaluation_scores=...,
                    validation_status=...,
                    request_id="test-001",
                    processing_time_ms=100,
                )

            async def analyze_deterministic(self, context: IntelligenceContext) -> IntelligenceResult:
                return IntelligenceResult(
                    raw_analysis="deterministic",
                    structured_output=...,
                    model_version="test-v1",
                    prompt_version="emotion/v1",
                    confidence_score=0.8,
                    evaluation_scores=...,
                    validation_status=...,
                    request_id="test-002",
                    processing_time_ms=50,
                )

        analyzer = CustomEmotionAnalyzer()
        assert isinstance(analyzer, IntelligenceAnalyzer)
        assert analyzer.analyzer_type == "emotion"

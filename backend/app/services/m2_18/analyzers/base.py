# backend/app/services/m2_18/analyzers/base.py
"""
M2.18 T6 - Analyzer Plugin 基础接口

IntelligenceAnalyzer Protocol 定义了分析器的标准契约，
支持 LLM + Deterministic 双模式分析。
"""
from typing import Protocol, runtime_checkable

from app.services.m2_18.models.intelligence_context import IntelligenceContext
from app.services.m2_18.models.intelligence_result import IntelligenceResult


@runtime_checkable
class IntelligenceAnalyzer(Protocol):
    """
    Analyzer Plugin 接口 (D3.1)

    每个分析器必须实现：
    1. 接受 IntelligenceContext
    2. 返回 IntelligenceResult
    3. 支持 LLM + Deterministic 双模式

    Attributes:
        analyzer_type: 分析器类型标识 ("emotion" | "motivation" | "conflict" | "summary")
    """

    analyzer_type: str  # "emotion" | "motivation" | "conflict" | "summary"

    async def analyze(
        self,
        context: IntelligenceContext,
        use_llm: bool = True
    ) -> IntelligenceResult:
        """
        执行分析

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)
            use_llm: 是否使用 LLM (False 则使用确定性 Fallback)

        Returns:
            IntelligenceResult: 分析结果
        """
        ...

    async def analyze_deterministic(
        self,
        context: IntelligenceContext
    ) -> IntelligenceResult:
        """
        确定性分析（Fallback 路径）

        当 LLM 不可用或 use_llm=False 时调用，
        返回基于规则的确定性分析结果。

        Args:
            context: 输入上下文 (M2.18 IntelligenceContext)

        Returns:
            IntelligenceResult: 确定性分析结果
        """
        ...

# backend/app/services/m2_18/analyzers/__init__.py
"""M2.18 Analyzer Plugins"""
from .base import IntelligenceAnalyzer
from .emotion import EmotionLLMAnalyzer

__all__ = ["IntelligenceAnalyzer", "EmotionLLMAnalyzer"]

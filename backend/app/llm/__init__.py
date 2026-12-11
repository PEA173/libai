# backend/app/llm/__init__.py
"""M2.18 LLM Intelligence Layer - 共享 AI 基础设施"""

from .adapter import AdapterFactory
from .adapter.base import LLMAdapter

__all__ = ["AdapterFactory", "LLMAdapter"]

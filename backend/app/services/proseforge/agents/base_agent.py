"""Base class for all review agents."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional
from app.core.prompt_registry import get_prompt



class BaseReviewAgent(ABC):
    """Abstract base for review agents. Each agent reviews content and returns findings."""

    name: str = "base"
    description: str = ""
    # 子类覆盖：代码内置 default System Prompt。
    # 运行时经 self.system_prompt 取值 —— config/prompts/review_{name}.md
    # 存在时以文件为准（Prompt Registry 版本化发布即生效）。
    SYSTEM_PROMPT: str = ""

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}

    @property
    def system_prompt(self) -> str:
        """运行时 System Prompt：优先 config/prompts/review_{name}.md，否则用类内置 default。"""
        return get_prompt(f"review_{self.name}", self.SYSTEM_PROMPT)

    @abstractmethod
    async def review(self, content: str, chapter_no: int, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Review chapter content and return structured findings.
        
        Returns:
            {
                "agent": str,
                "chapter": int,
                "score": int (0-100),
                "status": "PASS" | "WARNING" | "FAIL",
                "findings": [{"level": str, "message": str, "evidence": str, "suggestion": str, "source": str}],
                "error": str | None,
            }
        """
        ...

    def _make_finding(self, level: str, message: str, evidence: str = "", suggestion: str = "") -> dict:
        return {
            "level": level,
            "message": message,
            "evidence": evidence,
            "suggestion": suggestion,
            "source": self.name,
        }
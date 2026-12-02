# backend/app/core/logic_debt_evaluator.py
"""
P3: 逻辑债务评估器 (Logic Debt Evaluator)

从"质量打分器"升级为"逻辑债务评估器"，返回结构化评估报告。
三个评估维度:
  1. 因果断裂代价 (Causal Break Cost) — 该修改导致哪些伏笔作废
  2. OOC 指数 (Character Consistency Deviation) — 与角色核心性格偏离度
  3. 修补策略 (Patch Strategy) — 如何用最小修改量弥补逻辑漏洞
"""
import json
import logging
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.core.llm_helper import call_llm
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


class LogicDebtInput(BaseModel):
    """逻辑债务评估输入"""
    creative_change: str = Field(..., description="沙箱中讨论的创意修改描述")
    novel_id: int = Field(..., description="小说ID")
    context_summary: str = Field("", description="当前小说上下文摘要")
    character_name: Optional[str] = Field(None, description="涉及的角色名（如有）")


class CausalBreakAssessment(BaseModel):
    """因果断裂代价评估"""
    affected_foreshadows: List[str] = Field(default_factory=list, description="受影响的伏笔列表")
    severity: float = Field(0.0, description="断裂严重度 0.0-1.0")
    description: str = Field("", description="断裂原因描述")

    @field_validator("severity")
    @classmethod
    def clamp_severity(cls, v: float) -> float:
        return max(0.0, min(1.0, v))


class OOCAssessment(BaseModel):
    """OOC 指数评估"""
    deviation_score: float = Field(0.0, description="偏离度 0.0-1.0")
    reason: str = Field("", description="偏离原因分析")

    @field_validator("deviation_score")
    @classmethod
    def clamp_deviation(cls, v: float) -> float:
        return max(0.0, min(1.0, v))


class PatchStrategy(BaseModel):
    """修补策略"""
    suggestion: str = Field("", description="具体修补建议")
    estimated_cost_after_patch: float = Field(
        0.0, description="修补后预估代价 0.0-1.0"
    )

    @field_validator("estimated_cost_after_patch")
    @classmethod
    def clamp_cost(cls, v: float) -> float:
        return max(0.0, min(1.0, v))


class LogicDebtReport(BaseModel):
    """逻辑债务评估报告"""
    causal_break: CausalBreakAssessment
    ooc: OOCAssessment
    patch: PatchStrategy
    overall_debt: float = Field(0.0, description="综合逻辑债务 0.0-1.0")
    assessment_status: Literal["success", "fallback"] = Field(
        "success", description="评估状态: success=LLM正常返回, fallback=降级兜底"
    )

    @field_validator("overall_debt")
    @classmethod
    def clamp_overall(cls, v: float) -> float:
        return max(0.0, min(1.0, v))


class LogicDebtEvaluator:
    """逻辑债务评估器"""

    EVALUATION_PROMPT = get_prompt("evaluation", """你是一个小说逻辑债务评估器。请评估以下创意修改的逻辑代价。

## 创意修改
{creative_change}

## 角色名（如有）
{character_name}

## 当前小说上下文
{context_summary}

请从三个维度评估:

1. **因果断裂代价**: 该修改会导致前文哪些伏笔（Foreshadow）作废？列出受影响的伏笔，并给出断裂严重度（0.0-1.0）。
2. **OOC 指数**: 该修改与角色核心性格的偏离度有多大（0.0-1.0）？给出偏离原因。
3. **修补策略**: 如何用最小修改量弥补逻辑漏洞？给出具体修补建议，以及修补后的预估代价（0.0-1.0）。

请以 JSON 格式返回（不要有多余文字）:
```json
{{
  "causal_break": {{
    "affected_foreshadows": ["伏笔1", "伏笔2"],
    "severity": 0.0,
    "description": "断裂原因"
  }},
  "ooc": {{
    "deviation_score": 0.0,
    "reason": "偏离原因"
  }},
  "patch": {{
    "suggestion": "具体修补建议",
    "estimated_cost_after_patch": 0.0
  }},
  "overall_debt": 0.0
}}
```""")

    async def evaluate(self, input: LogicDebtInput) -> LogicDebtReport:
        """执行逻辑债务评估"""
        prompt = self.EVALUATION_PROMPT.format(
            creative_change=input.creative_change,
            character_name=input.character_name or "（未指定）",
            context_summary=input.context_summary or "（无上下文）",
        )
        try:
            response = await call_llm(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=2000,
                skip_auto_injection=True,
            )
            return self._parse_response(response)
        except Exception as e:
            logger.warning(f"[LogicDebt] LLM 评估失败: {e}")
            return LogicDebtReport(
                causal_break=CausalBreakAssessment(
                    affected_foreshadows=[],
                    severity=0.0,
                    description="评估失败",
                ),
                ooc=OOCAssessment(
                    deviation_score=0.0,
                    reason="评估失败",
                ),
                patch=PatchStrategy(
                    suggestion=f"评估失败: {e}。建议手动评估此创意的逻辑代价。",
                    estimated_cost_after_patch=0.0,
                ),
                overall_debt=0.0,
                assessment_status="fallback",
            )

    def _parse_response(self, response: str) -> LogicDebtReport:
        """解析 LLM 响应为 LogicDebtReport"""
        if not response:
            raise ValueError("空响应")

        cleaned = response.strip()
        # 清理 markdown 代码块（兼容缩进过的 ``` 围栏）
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        data = json.loads(cleaned)
        return LogicDebtReport(
            causal_break=CausalBreakAssessment(
                affected_foreshadows=data.get("causal_break", {}).get(
                    "affected_foreshadows", []
                ),
                severity=data.get("causal_break", {}).get("severity", 0.0),
                description=data.get("causal_break", {}).get("description", ""),
            ),
            ooc=OOCAssessment(
                deviation_score=data.get("ooc", {}).get("deviation_score", 0.0),
                reason=data.get("ooc", {}).get("reason", ""),
            ),
            patch=PatchStrategy(
                suggestion=data.get("patch", {}).get("suggestion", ""),
                estimated_cost_after_patch=data.get("patch", {}).get(
                    "estimated_cost_after_patch", 0.0
                ),
            ),
            overall_debt=data.get("overall_debt", 0.0),
        )


# ============================================================
# Agent 工具函数 — 注册到 AgentToolRegistry
# ============================================================

async def evaluate_logic_debt(arguments: dict) -> dict:
    """评估创意修改的逻辑债务"""
    try:
        evaluator = LogicDebtEvaluator()
        inp = LogicDebtInput(
            creative_change=arguments.get("creative_change", ""),
            novel_id=arguments.get("novel_id", 0),
            context_summary=arguments.get("context_summary", ""),
            character_name=arguments.get("character_name"),
        )
        report = await evaluator.evaluate(inp)
        return {"success": True, "data": report.model_dump()}
    except Exception as e:
        logger.warning(f"[LogicDebt] evaluate_logic_debt 执行失败: {e}")
        return {"success": False, "error": str(e)}

# backend/app/m2_19/llm_generator.py
"""
M2.19 LLM Candidate Generator

LLM 在确定性约束空间内生成候选情节。
遵循 SOLID 原则：单一职责，LLM 适配器通过依赖注入传入。
"""
import json
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.constraint_space import ConstraintSpace
from app.m2_19.adapters.intelligence_adapter import PlotEngineContext


class LLMCandidateGenerator:
    """
    LLM 候选情节生成器

    在确定性约束空间内，利用 LLM 生成候选情节建议。
    约束空间定义了 LLM 必须遵守的边界，确保生成结果符合叙事逻辑。
    """

    def __init__(self, llm_adapter):
        """
        初始化生成器

        Args:
            llm_adapter: LLM 适配器，必须实现 async generate(prompt: str) -> str 方法
        """
        self.llm = llm_adapter

    async def generate(
        self,
        space: ConstraintSpace,
        context: PlotEngineContext,
        num_candidates: int = 5,
    ) -> list[PlotCandidate]:
        """
        在约束空间内生成候选情节

        Args:
            space: 约束空间，定义 LLM 必须遵守的规则
            context: 情节引擎上下文，包含情感、动机、冲突、叙事信息
            num_candidates: 需要生成的候选情节数量

        Returns:
            list[PlotCandidate]: 生成的候选情节列表
        """
        prompt = self._build_prompt(space, context, num_candidates)
        response = await self.llm.generate(prompt)

        return self._parse_candidates(response, context)

    def _build_prompt(
        self, space: ConstraintSpace, context: PlotEngineContext, n: int
    ) -> str:
        """
        构建发送给 LLM 的提示词

        将约束空间和上下文信息编码为结构化提示词，
        确保 LLM 在确定性边界内生成内容。

        Args:
            space: 约束空间
            context: 情节引擎上下文
            n: 需要生成的候选数量

        Returns:
            str: 格式化后的提示词
        """
        rules_desc = "\n".join(
            [
                f"- {r.type} (probability: {r.probability:.1f})"
                for r in space.rules
            ]
        )

        if not rules_desc:
            rules_desc = "- No specific rules (free generation within narrative bounds)"

        return f"""Based on the following narrative state and constraints, generate {n} distinct plot directions.

Narrative Context:
- Current phase: {context.narrative.current_phase}
- Dominant emotion: {context.emotion.dominant_emotion} (anger: {context.emotion.anger:.1f}, trust: {context.emotion.trust:.1f})
- Character motivation: {context.motivation.inferred_motivation}
- Conflict phase: {context.conflict.current_phase}

Hard Constraints (MUST operate within):
{rules_desc}

Output JSON format:
{{"candidates": [{{"id": "...", "title": "...", "description": "..."}}, ...]}}"""

    def _parse_candidates(
        self, response: str, context: PlotEngineContext
    ) -> list[PlotCandidate]:
        """
        解析 LLM 响应为候选情节列表

        防御性编程：处理无效 JSON 和缺失字段的情况。

        Args:
            response: LLM 返回的原始字符串
            context: 情节引擎上下文，用于填充 source_intelligence_id

        Returns:
            list[PlotCandidate]: 解析后的候选情节列表，解析失败返回空列表
        """
        try:
            data = json.loads(response)
            candidates = []
            for item in data.get("candidates", []):
                candidates.append(
                    PlotCandidate(
                        id=item.get("id", f"cand_{len(candidates)}"),
                        title=item.get("title", "Untitled"),
                        description=item.get("description", ""),
                        source_intelligence_id=context.request_id,
                        character_impacts=[],
                        expected_conflict_growth=0.5,
                    )
                )
            return candidates
        except (json.JSONDecodeError, KeyError, TypeError):
            return []

# backend/app/m2_19/engine.py
"""
M2.19 Plot Engine — 主编排器

协调完整的情节生成流水线：约束计算 -> 候选生成 -> 验证 -> 评分排序。
遵循 SOLID 原则：单一职责，每个子系统独立封装，通过依赖注入组合。
"""
from app.m2_19.adapters.intelligence_adapter import PlotEngineContext
from app.m2_19.rule_engine import PlotConstraintEngine
from app.m2_19.llm_generator import LLMCandidateGenerator
from app.m2_19.validator import CandidateValidator
from app.m2_19.evaluation import MultiFactorEvaluation
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.constraint_space import ConstraintSpace


class PlotEngineResult:
    """
    PlotEngine 生成结果

    属性:
        candidates: 经过验证和评分的候选情节列表
        constraint_space: 计算得到的约束空间
    """

    def __init__(self, candidates: list[PlotCandidate], constraint_space: ConstraintSpace):
        self.candidates = candidates
        self.constraint_space = constraint_space


class PlotEngine:
    """
    M2.19 情节引擎主编排器

    协调四个子系统的流水线执行：
    1. PlotConstraintEngine: 根据上下文计算确定性约束空间
    2. LLMCandidateGenerator: 在约束空间内利用 LLM 生成候选情节
    3. CandidateValidator: 过滤违反硬约束的候选
    4. MultiFactorEvaluation: 多因素评分并排序

    通过依赖注入接收 LLM 适配器，遵循依赖倒置原则。
    """

    def __init__(self, llm_adapter):
        """
        初始化 PlotEngine

        Args:
            llm_adapter: LLM 适配器，必须实现 async generate(prompt: str) -> str 方法
        """
        self.llm_adapter = llm_adapter
        self.constraint_engine = PlotConstraintEngine()
        self.candidate_generator = LLMCandidateGenerator(llm_adapter)
        self.validator = CandidateValidator()
        self.evaluator = MultiFactorEvaluation()

    async def generate(self, context: PlotEngineContext) -> PlotEngineResult:
        """
        执行完整的情节生成流水线

        步骤:
            1. 计算约束空间
            2. 在约束内生成候选
            3. 验证候选（过滤违反硬约束的）
            4. 评分并排序

        Args:
            context: 标准化的 Plot Engine 上下文

        Returns:
            PlotEngineResult: 包含评分候选列表和约束空间的结果对象
        """
        # Step 1: 计算约束空间
        space = self.constraint_engine.compute_space(context)

        # Step 2: 在约束空间内生成候选情节
        candidates = await self.candidate_generator.generate(space, context)

        # Step 3: 验证候选（过滤违反硬约束的）
        valid_candidates = self.validator.validate(candidates, space)

        # Step 4: 多因素评分并排序
        scored = self.evaluator.evaluate(valid_candidates, context)

        return PlotEngineResult(candidates=scored, constraint_space=space)

# backend/app/m2_19/validator.py
"""
M2.19 CandidateValidator — 候选情节验证器

过滤违反硬约束的候选情节，确保生成的世界观一致性。
"""
from app.m2_19.models.plot_candidate import PlotCandidate
from app.m2_19.models.constraint_space import ConstraintSpace


class CandidateValidator:
    """过滤违反硬约束的候选情节。

    硬约束包括：
    - 禁止世界突变关键词（如超自然能力突然出现）
    - 禁止现实改变关键词
    """

    HARD_MUTATION_KEYWORDS: list[str] = [
        "gains superpower",
        "suddenly",
        "magic appears",
        "world changes",
        "reality shifts",
    ]

    def validate(
        self,
        candidates: list[PlotCandidate],
        space: ConstraintSpace,
    ) -> list[PlotCandidate]:
        """验证候选情节列表，返回符合硬约束的子集。

        Args:
            candidates: 待验证的候选情节列表
            space: 约束空间（规则集合）

        Returns:
            通过硬约束验证的候选情节列表
        """
        if not candidates:
            return []

        valid: list[PlotCandidate] = []
        for candidate in candidates:
            if self._passes_hard_constraints(candidate, space):
                valid.append(candidate)
        return valid

    def _passes_hard_constraints(
        self,
        candidate: PlotCandidate,
        space: ConstraintSpace,
    ) -> bool:
        """检查候选情节是否通过硬约束验证。

        Args:
            candidate: 单个候选情节
            space: 约束空间

        Returns:
            True 如果通过所有硬约束，False 否则
        """
        # 检查世界突变关键词（违反世界观一致性）
        desc_lower = candidate.description.lower()
        for keyword in self.HARD_MUTATION_KEYWORDS:
            if keyword in desc_lower:
                return False

        # 无约束规则时，所有候选都有效
        if not space.rules:
            return True

        return True

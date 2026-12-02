# backend/app/m2_19/rule_engine.py
"""
M2.19 Rule Constraint Engine — 规则约束引擎

确定性规则引擎：根据 PlotEngineContext 计算约束空间（ConstraintSpace）。
相同输入始终产生相同输出，无随机性，无外部调用。
"""
from app.m2_19.models.constraint_space import ConstraintSpace, PlotRule
from app.m2_19.adapters.intelligence_adapter import PlotEngineContext


class PlotConstraintEngine:
    """
    确定性规则引擎，定义情节生成可能性空间。

    通过分析情感、动机、冲突和叙事上下文的数值特征，
    生成一组约束规则供后续候选生成使用。
    """

    def compute_space(self, context: PlotEngineContext) -> ConstraintSpace:
        """
        根据上下文计算约束空间。

        Args:
            context: 标准化的 Plot Engine 上下文

        Returns:
            ConstraintSpace: 约束规则集合
        """
        rules: list[PlotRule] = []
        character_id = context.motivation.character_id
        characters = [character_id] if character_id else []

        # 规则1: 高愤怒值 → 冲突升级可行
        if context.emotion.anger >= 0.6:
            rules.append(PlotRule(
                type="conflict_escalation",
                probability=context.emotion.anger,
                characters=characters,
                metadata={"source": "emotion.anger", "direction": "escalate"}
            ))

        # 规则2: 低信任值 → 背叛/对抗可行
        if context.emotion.trust <= 0.3:
            rules.append(PlotRule(
                type="betrayal",
                probability=0.7,
                characters=characters,
                metadata={"source": "emotion.trust"}
            ))
            rules.append(PlotRule(
                type="confrontation",
                probability=0.6,
                characters=characters,
                metadata={"source": "emotion.trust"}
            ))

        # 规则3: 高恐惧值 → 防御/隐藏行为可行
        if context.emotion.fear >= 0.6:
            rules.append(PlotRule(
                type="defensive_action",
                probability=context.emotion.fear,
                characters=characters,
                metadata={"source": "emotion.fear"}
            ))

        # 规则4: 动机冲突 → 内心挣扎可行
        if context.motivation.motivation_conflict:
            rules.append(PlotRule(
                type="internal_struggle",
                probability=0.8,
                characters=characters,
                metadata={"source": "motivation.conflict"}
            ))

        # 规则5: 高冲突升级概率 → 高潮构建可行
        if context.conflict.next_phase_probability >= 0.7:
            rules.append(PlotRule(
                type="climax_building",
                probability=context.conflict.next_phase_probability,
                characters=characters,
                metadata={"source": "conflict.next_phase_probability"}
            ))

        # 规则6: 主题对齐 — 每个主题生成一条发展规则
        for theme in context.narrative.themes:
            rules.append(PlotRule(
                type="thematic_development",
                probability=0.5,
                characters=[],
                metadata={"source": "narrative.themes", "theme": theme}
            ))

        return ConstraintSpace(
            rules=rules,
            character_ids=characters
        )

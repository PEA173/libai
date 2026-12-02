# backend/app/m2_19/adapters/intelligence_adapter.py
"""
M2.19 Intelligence Adapter

将 M2.18 IntelligenceResult 转换为 M2.19 PlotEngineContext，
为 Plot Engine 提供标准化的上下文输入。
"""
from pydantic import BaseModel, Field


class EmotionContext(BaseModel):
    """情感上下文 — 从 M2.18 情感深度分析提取"""
    model_config = {"extra": "forbid"}

    anger: float = 0.0
    trust: float = 0.0
    fear: float = 0.0
    dominant_emotion: str = ""
    trajectory_direction: str = ""


class MotivationContext(BaseModel):
    """动机上下文 — 从 M2.18 动机深度分析提取"""
    model_config = {"extra": "forbid"}

    character_id: str = ""
    inferred_motivation: str = ""
    hidden_desire: str = ""
    motivation_conflict: bool = False


class ConflictContext(BaseModel):
    """冲突上下文 — 从 M2.18 冲突升级路径提取"""
    model_config = {"extra": "forbid"}

    current_phase: str = ""
    next_phase_probability: float = 0.0
    trigger_conditions: list[str] = Field(default_factory=list)
    escalation_paths: list[dict] = Field(default_factory=list)


class NarrativeContext(BaseModel):
    """叙事上下文 — 从 M2.18 叙事智能摘要提取"""
    model_config = {"extra": "forbid"}

    summary: str = ""
    themes: list[str] = Field(default_factory=list)
    character_arcs: dict = Field(default_factory=dict)
    current_phase: str = ""


class PlotEngineContext(BaseModel):
    """
    M2.19 Plot Engine 上下文

    标准化后的上下文对象，供 Plot Engine 各维度评分与候选生成使用。
    """
    model_config = {"extra": "forbid"}

    request_id: str = ""
    emotion: EmotionContext = Field(default_factory=EmotionContext)
    motivation: MotivationContext = Field(default_factory=MotivationContext)
    conflict: ConflictContext = Field(default_factory=ConflictContext)
    narrative: NarrativeContext = Field(default_factory=NarrativeContext)


class IntelligenceAdapter:
    """
    M2.18 -> M2.19 智能适配器

    将 M2.18 IntelligenceResult 转换为 M2.19 PlotEngineContext，
    完成数据契约的桥接与字段映射。
    """

    def extract_context(self, result) -> PlotEngineContext:
        """
        从 IntelligenceResult 提取并转换为 PlotEngineContext。

        Args:
            result: M2.18 IntelligenceResult 实例

        Returns:
            PlotEngineContext: 标准化后的 Plot Engine 上下文
        """
        structured = result.structured_output

        emotion = self._extract_emotion(structured.emotion_deep_analysis)
        motivation = self._extract_motivation(structured.motivation_deep_analysis)
        conflict = self._extract_conflict(structured.conflict_escalation_paths)
        narrative = self._extract_narrative(structured.narrative_intelligent_summary)

        return PlotEngineContext(
            request_id=result.request_id,
            emotion=emotion,
            motivation=motivation,
            conflict=conflict,
            narrative=narrative,
        )

    def _extract_emotion(self, analysis: dict | None) -> EmotionContext:
        """
        从情感深度分析字典提取情感上下文。

        解析 surface_emotions 列表，提取 anger、trust、fear 强度，
        并确定主导情感与轨迹方向。
        防御性编程：analysis 为 None 时返回默认 EmotionContext。
        """
        if analysis is None:
            return EmotionContext()

        anger = 0.0
        trust = 0.0
        fear = 0.0
        dominant = ""

        for item in analysis.get("surface_emotions", []):
            emotion_type = item.get("emotion", "")
            intensity = item.get("intensity", 0.0)
            if emotion_type == "anger":
                anger = intensity
            elif emotion_type == "trust":
                trust = intensity
            elif emotion_type == "fear":
                fear = intensity

        # 确定主导情感（取强度最高者）
        emotions = [("anger", anger), ("trust", trust), ("fear", fear)]
        dominant = max(emotions, key=lambda x: x[1])[0] if any(e[1] > 0 for e in emotions) else ""

        trajectory = analysis.get("trajectory", {})

        return EmotionContext(
            anger=anger,
            trust=trust,
            fear=fear,
            dominant_emotion=dominant,
            trajectory_direction=trajectory.get("direction", ""),
        )

    def _extract_motivation(self, analysis: dict | None) -> MotivationContext:
        """
        从动机深度分析字典提取动机上下文。

        解析 inferred_motivations、hidden_desires、motivation_conflicts，
        提取推断动机、隐藏欲望与冲突标志。
        防御性编程：analysis 为 None 时返回默认 MotivationContext。
        """
        if analysis is None:
            return MotivationContext()

        inferred = analysis.get("inferred_motivations", [{}])
        hidden = analysis.get("hidden_desires", [{}])
        conflicts = analysis.get("motivation_conflicts", [])

        return MotivationContext(
            character_id=inferred[0].get("character_id", "") if inferred else "",
            inferred_motivation=inferred[0].get("motivation", "") if inferred else "",
            hidden_desire=hidden[0].get("desire", "") if hidden else "",
            motivation_conflict=len(conflicts) > 0,
        )

    def _extract_conflict(self, analysis: list | None) -> ConflictContext:
        """
        从冲突升级路径列表提取冲突上下文。

        解析第一条路径的 current_stage、next_stages、escalation_potential，
        并提取最高概率下一阶段的触发条件。
        防御性编程：analysis 为 None 时返回默认 ConflictContext。
        """
        if analysis is None or not analysis:
            return ConflictContext()

        first_path = analysis[0]
        next_stages = first_path.get("next_stages", [])

        # 获取最高概率下一阶段的触发条件
        max_prob = 0.0
        trigger_conditions = []
        for stage in next_stages:
            prob = stage.get("probability", 0.0)
            if prob > max_prob:
                max_prob = prob
                trigger_conditions = stage.get("trigger_conditions", [])

        return ConflictContext(
            current_phase=first_path.get("current_stage", ""),
            next_phase_probability=first_path.get("escalation_potential", 0.0),
            trigger_conditions=trigger_conditions,
            escalation_paths=analysis,
        )

    def _extract_narrative(self, analysis: dict | None) -> NarrativeContext:
        """
        从叙事智能摘要字典提取叙事上下文。

        解析 summary_text、key_themes、narrative_arc_analysis、character_insights，
        构建角色发展轨迹字典。
        防御性编程：analysis 为 None 时返回默认 NarrativeContext。
        """
        if analysis is None:
            return NarrativeContext()

        arc_analysis = analysis.get("narrative_arc_analysis", {})
        character_insights = analysis.get("character_insights", [])

        # 构建角色发展轨迹字典
        character_arcs = {}
        for insight in character_insights:
            char_id = insight.get("character_id", "")
            if char_id:
                character_arcs[char_id] = insight.get("development_trajectory", "")

        return NarrativeContext(
            summary=analysis.get("summary_text", ""),
            themes=analysis.get("key_themes", []),
            character_arcs=character_arcs,
            current_phase=arc_analysis.get("current_phase", ""),
        )

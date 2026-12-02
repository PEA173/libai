# backend/app/world_model/m2_11/narrative_analyzer.py
"""M2.11 NarrativeAnalyzer — light-rule narrative scoring."""
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.world_model.m2_11.models import (
        NarrativeContext, NarrativeResult,
        EventImportance, MotivationAnalysis, CausalityExplanation,
    )


class NarrativeAnalyzer:
    """Light-rule narrative analysis.

    Allowed:
    - importance_score (0-1)
    - tension_score
    - character_focus
    - causal_density
    - turning_point_score

    Forbidden:
    - character_would_do_X (LLM responsibility)
    - hidden_intent (LLM responsibility)
    - future_prediction (exceeds current world state)
    - author_intention (exceeds M2.11 boundary)
    """

    IMPORTANCE_FACTOR_KEYS = {"impact_scope", "dependency_count", "centrality", "causal_depth"}

    def analyze(
        self,
        context: "NarrativeContext",
        task: str,
        options: dict | None = None,
    ) -> "NarrativeResult":
        """Analyze narrative context and return results."""
        from app.world_model.m2_11.models import NarrativeResult

        key_events = self._score_events(context)
        motivations = []
        causality_explanations = []

        if task == "analyze_motivation":
            motivations = self._identify_motivations(context)
        elif task == "explain_causality":
            causality_explanations = self._explain_causal_chains(context)

        summary = self._build_summary(context, key_events)

        return NarrativeResult(
            summary=summary,
            key_events=key_events,
            motivations=motivations,
            causality_explanations=causality_explanations,
        )

    def _score_events(self, context: "NarrativeContext") -> list["EventImportance"]:
        """Score each event by importance."""
        from app.world_model.m2_11.models import EventImportance

        scored = []
        for evt in context.event_chain:
            importance = self._calculate_importance(evt, context)
            scored.append(importance)
        return scored

    def _calculate_importance(
        self, event_ctx: "EventContext", context: "NarrativeContext"
    ) -> "EventImportance":
        """Calculate importance score for a single event.

        v1 formula: weighted sum of factors.
        NOTE: This is implementation policy, NOT frozen API.
        """
        from app.world_model.m2_11.models import EventImportance

        # Calculate factor values
        impact_scope = len(event_ctx.entity_ids) / max(len(context.entities), 1)
        dependency_count = self._count_dependencies(event_ctx.event_id, context)
        centrality = event_ctx.depth / max(len(context.event_chain), 1)
        causal_depth = event_ctx.depth

        # Weighted sum (v1)
        score = (
            impact_scope * 0.3
            + min(dependency_count / 10, 1.0) * 0.3
            + (1.0 - centrality) * 0.2
            + min(causal_depth / 5, 1.0) * 0.2
        )
        score = max(0.0, min(1.0, score))

        return EventImportance(
            event_id=event_ctx.event_id,
            score=round(score, 3),
            reasons=[f"impact_scope={impact_scope:.2f}", f"dependency_count={dependency_count}"],
            factors={
                "impact_scope": round(impact_scope, 3),
                "dependency_count": dependency_count,
                "centrality": round(centrality, 3),
                "causal_depth": causal_depth,
            },
        )

    def _count_dependencies(self, event_id: str, context: "NarrativeContext") -> int:
        """Count how many events depend on this event."""
        count = 0
        for evt in context.event_chain:
            # Simple heuristic: events at greater depth with same entity_ids
            if evt.event_id != event_id:
                shared = set(evt.entity_ids) & set(
                    next((e.entity_ids for e in context.event_chain if e.event_id == event_id), [])
                )
                if shared:
                    count += 1
        return count

    def _identify_motivations(self, context: "NarrativeContext") -> list["MotivationAnalysis"]:
        """Identify motivation candidates for each entity."""
        from app.world_model.m2_11.models import MotivationAnalysis, Motivation

        analyses = []
        for entity in context.entities:
            # Simple heuristic: motivations based on recent events
            motivations = []
            entity_events = [
                e for e in context.event_chain if entity.entity_id in e.entity_ids
            ]
            if entity_events:
                motivations.append(Motivation(
                    description=f"Related to {len(entity_events)} events",
                    evidence=[e.event_id for e in entity_events[:3]],
                    confidence=0.5,
                ))
            analyses.append(MotivationAnalysis(
                entity_id=entity.entity_id,
                motivations=motivations,
                confidence=0.5 if motivations else 0.0,
            ))
        return analyses

    def _explain_causal_chains(self, context: "NarrativeContext") -> list["CausalityExplanation"]:
        """Generate causal explanations for event pairs."""
        from app.world_model.m2_11.models import CausalityExplanation

        explanations = []
        for i in range(len(context.event_chain) - 1):
            cause = context.event_chain[i]
            effect = context.event_chain[i + 1]
            explanations.append(CausalityExplanation(
                cause_event_id=cause.event_id,
                effect_event_id=effect.event_id,
                strength=0.5,
                explanation=f"{cause.event_id} leads to {effect.event_id}",
            ))
        return explanations

    def _build_summary(self, context: "NarrativeContext", key_events: list["EventImportance"]) -> str:
        """Build a text summary of the narrative context."""
        if not key_events:
            return "No events to summarize."
        top_events = sorted(key_events, key=lambda e: e.score, reverse=True)[:3]
        return f"Narrative with {len(context.event_chain)} events. Top event: {top_events[0].event_id}"

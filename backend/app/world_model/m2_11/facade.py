# backend/app/world_model/m2_11/facade.py
"""M2.11 NarrativeReasoner — single entry point (Facade).

Orchestrates: ContextBuilder → NarrativeAnalyzer → LLMAdapter

Responsibilities:
- ✅ Assembly pipeline, parameter passthrough, unified exception handling, standardized output
- ❌ No LLM calls, Prompt rendering, Context construction (reuses existing modules)
- ❌ No direct DB operations, WorldModel modifications, Graph API calls, or new NarrativeContext creation
"""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.world_model.event_causality import CausalChainResult
    from app.world_model.m2_11.models import NarrativeOptions, NarrativeResult


class NarrativeReasoner:
    """Single entry point for narrative reasoning.

    External consumers MUST NOT call internal components directly.
    This facade orchestrates the full pipeline:
    CausalChainResult → ContextBuilder → NarrativeAnalyzer → LLMAdapter (optional) → NarrativeResult
    """

    def __init__(
        self,
        builder=None,
        analyzer=None,
        llm_adapter=None,
    ):
        from app.world_model.m2_11.context_builder import ContextBuilder
        from app.world_model.m2_11.narrative_analyzer import NarrativeAnalyzer
        from app.world_model.m2_11.llm_adapter import LLMAdapter

        self._builder = builder or ContextBuilder()
        self._analyzer = analyzer or NarrativeAnalyzer()
        self._llm = llm_adapter or LLMAdapter()

    def analyze(
        self,
        causal_result: "CausalChainResult",
        options: "NarrativeOptions | None" = None,
    ) -> "NarrativeResult":
        """Analyze causal chain and return narrative result.

        Full pipeline:
        1. Build narrative context (read-only projection)
        2. Analyze with deterministic rules
        3. Optional LLM enhancement (controlled by options.enable_llm)
        4. Return structured result

        Args:
            causal_result: M2.10 CausalChainResult with event_path and branch_id
            options: NarrativeOptions controlling pipeline behavior

        Returns:
            NarrativeResult with summary, key_events, motivations, optional llm_output
        """
        from app.world_model.m2_11.models import NarrativeOptions, NarrativeResult

        if options is None:
            options = NarrativeOptions()

        # 1. Build narrative context (read-only projection from M2.10)
        context = self._builder.build(
            causal_result,
            branch_id=causal_result.branch_id,
            focus_entity_ids=options.focus_entity_ids,
        )

        # 2. Analyze with deterministic rules
        result = self._analyzer.analyze(context, task=options.task)

        # 3. Optional LLM enhancement
        if options.enable_llm:
            try:
                # Prepare variables for prompt template
                variables = self._prepare_llm_variables(context, result)
                llm_output = self._llm.generate(task=options.task, variables=variables)
                result.llm_output = llm_output
                if llm_output.success is False:
                    result.warnings.append(f"LLM call failed: {llm_output.metadata.get('error', 'unknown')}")
            except Exception as e:
                result.warnings.append(f"LLM call failed: {type(e).__name__}: {e}")

        # 4. Control context return
        if not options.include_context:
            result.context = None
        else:
            result.context = context

        return result

    def _prepare_llm_variables(self, context, result) -> dict:
        """Prepare variables for LLM prompt template."""
        event_chain_str = "\n".join(
            [f"- {e.event_id}: {e.description} (depth={e.depth})" for e in context.event_chain]
        )
        entities_str = "\n".join(
            [f"- {e.name} ({e.entity_id}): {e.state_snapshot}" for e in context.entities]
        )

        return {
            "event_chain": event_chain_str,
            "entities": entities_str,
            "entity_name": context.entities[0].name if context.entities else "Unknown",
            "entity_state": str(context.entities[0].state_snapshot) if context.entities else "{}",
            "timeline": str(context.timeline.event_sequence),
            "cause_event": context.event_chain[0].description if context.event_chain else "",
            "effect_event": context.event_chain[-1].description if context.event_chain else "",
            "causal_evidence": event_chain_str,
        }

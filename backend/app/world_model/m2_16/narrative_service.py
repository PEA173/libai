# backend/app/world_model/m2_16/narrative_service.py
"""M2.16 Narrative Service.

Responsibilities:
- Accept NarrativeRequest
- Build NarrativeInputPackage from SimulationResult + WorldSnapshot + NarrativeContext
- Call AI Provider Adapter (mock in tests)
- Return NarrativeResponse

Does NOT:
- Directly access World DB
- Directly import M2.15 internal modules
- Mutate World state
"""
from datetime import datetime, timezone

from app.world_model.m2_16.context_builder import NarrativeContextBuilder
from app.world_model.m2_16.schemas import (
    AcceptSuggestionRequest,
    AcceptSuggestionResponse,
    NarrativeContextDTO,
    NarrativeContextResponse,
    NarrativeExplainResponse,
    NarrativeRequest,
    NarrativeSuggestResponse,
    SuggestionDetailResponse,
    SuggestionItem,
    SuggestionType,
)
from app.world_model.m2_16.suggestion_store import SuggestionStore


class NarrativeService:
    """M2.16 Narrative Service.

    Interface for AI Narrative generation.
    Uses ContextBuilder and SuggestionStore internally.
    Does not access World DB directly.
    """

    def __init__(self) -> None:
        """Initialize NarrativeService."""
        self._context_builder = NarrativeContextBuilder()
        self._suggestion_store = SuggestionStore()
        self._simulation_results: dict[str, dict] = {}

    def explain(self, request: NarrativeRequest) -> NarrativeExplainResponse:
        """Generate text explanation for simulation result.

        Args:
            request: Narrative request

        Returns:
            Explanation response
        """
        # Get simulation result (from store for now)
        simulation_result = self._simulation_results.get(request.simulation_id, {})

        # Build context
        context = self._context_builder.build_context(
            branch_id=request.source_branch_id,
            focus_entity_ids=request.focus_entity_ids,
            perspective=request.perspective,
        )

        # Call AI (mocked in tests)
        try:
            explanation_text = self._call_ai(
                simulation_result=simulation_result,
                context=context,
                mode="explain",
                style=request.style or "neutral",
                perspective=request.perspective,
                tone=request.tone,
            )
        except Exception:
            explanation_text = ""

        if not explanation_text:
            explanation_text = "无法生成解释，请稍后再试。"

        return NarrativeExplainResponse(
            simulation_id=request.simulation_id,
            explanation=explanation_text,
            style=request.style or "neutral",
            perspective=request.perspective,
            confidence=0.5,
            referenced_entities=request.focus_entity_ids,
            warnings=[],
            created_at=datetime.now(timezone.utc).isoformat(),
        )

    def suggest(self, request: NarrativeRequest) -> NarrativeSuggestResponse:
        """Generate suggestions for simulation result.

        Args:
            request: Narrative request

        Returns:
            Suggestions response
        """
        # Get simulation result
        simulation_result = self._simulation_results.get(request.simulation_id, {})

        # Build context
        context = self._context_builder.build_context(
            branch_id=request.source_branch_id,
            focus_entity_ids=request.focus_entity_ids,
            perspective=request.perspective,
        )

        # Call AI (mocked in tests)
        raw_suggestions = self._call_ai(
            simulation_result=simulation_result,
            context=context,
            mode="suggest",
            max_suggestions=request.max_suggestions,
            perspective=request.perspective,
            tone=request.tone,
        )

        # Parse suggestions
        suggestions = self._parse_suggestions(
            raw_suggestions, request.simulation_id, request.max_suggestions
        )

        return NarrativeSuggestResponse(
            simulation_id=request.simulation_id,
            suggestions=suggestions,
            perspective_used=request.perspective,
        )

    def build_context(
        self,
        branch_id: str,
        chapter_id: str | None = None,
        focus_entity_ids: list[str] | None = None,
        perspective: str | None = None,
    ) -> NarrativeContextResponse:
        """Build narrative context.

        Args:
            branch_id: Branch ID
            chapter_id: Chapter ID
            focus_entity_ids: Focus entity IDs
            perspective: Narrative perspective

        Returns:
            Context response
        """
        context = self._context_builder.build_context(
            branch_id=branch_id,
            focus_entity_ids=focus_entity_ids,
            perspective=perspective,
        )

        return NarrativeContextResponse(
            branch_id=branch_id,
            context=context,
        )

    def accept_suggestion(
        self,
        suggestion_id: str,
        simulation_id: str,
        target_branch_id: str,
        user_comment: str | None = None,
    ) -> AcceptSuggestionResponse:
        """Accept suggestion and create intervention.

        Args:
            suggestion_id: Suggestion ID
            simulation_id: Simulation ID
            target_branch_id: Target branch ID
            user_comment: User comment

        Returns:
            Accept suggestion response
        """
        # Get suggestion
        sugg = self._suggestion_store.get(suggestion_id)
        if sugg is None:
            raise ValueError(f"Suggestion {suggestion_id} not found")

        # Accept in store
        self._suggestion_store.accept(suggestion_id, target_branch_id)

        # Create intervention (simplified)
        intervention = {
            "id": f"int_{suggestion_id}",
            "type": sugg["type"],
            "title": sugg["title"],
            "description": sugg["description"],
            "source": "narrative_suggestion",
            "suggestion_id": suggestion_id,
        }

        # Create new simulation preview
        new_simulation_id = f"sim_{suggestion_id}"
        simulation_preview = {
            "simulation_id": new_simulation_id,
            "source_simulation_id": simulation_id,
            "intervention_id": intervention["id"],
            "diff": {"entities": [], "relationships": []},
        }

        return AcceptSuggestionResponse(
            intervention=intervention,
            simulation_preview=simulation_preview,
            new_simulation_id=new_simulation_id,
        )

    def get_suggestion(self, suggestion_id: str) -> SuggestionDetailResponse:
        """Get suggestion details.

        Args:
            suggestion_id: Suggestion ID

        Returns:
            Suggestion detail response
        """
        sugg = self._suggestion_store.get(suggestion_id)
        if sugg is None:
            raise ValueError(f"Suggestion {suggestion_id} not found")

        item = SuggestionItem(
            id=sugg["id"],
            type=SuggestionType(sugg["type"]),
            title=sugg["title"],
            description=sugg["description"],
            confidence=sugg["confidence"],
            related_entity_ids=sugg["related_entity_ids"],
            potential_chain=sugg.get("potential_chain", []),
            perspective=sugg.get("perspective"),
            tone=sugg.get("tone"),
        )

        return SuggestionDetailResponse(
            suggestion=item,
            status=sugg["status"],
            created_at=sugg["created_at"],
            target_branch_id=sugg.get("target_branch_id"),
        )

    def reject_suggestion(self, suggestion_id: str, reason: str | None = None) -> bool:
        """Reject suggestion.

        Args:
            suggestion_id: Suggestion ID
            reason: Rejection reason

        Returns:
            True if rejected
        """
        self._suggestion_store.reject(suggestion_id, reason)
        return True

    def _call_ai(
        self,
        simulation_result: dict,
        context: NarrativeContextDTO,
        mode: str = "explain",
        style: str = "neutral",
        perspective: str | None = None,
        tone: str | None = None,
        max_suggestions: int = 3,
    ) -> str | list:
        """Call AI provider (to be mocked in tests).

        Args:
            simulation_result: Simulation result data
            context: Narrative context
            mode: Generation mode
            style: Style
            perspective: Perspective
            tone: Tone
            max_suggestions: Max suggestions

        Returns:
            AI response (str or list)
        """
        # Placeholder - actual implementation calls AI Provider Adapter
        # This should be mocked in tests
        if mode == "explain":
            return "默认解释：由于模拟结果的变化，叙事产生了相应改变。"
        return []

    def _parse_suggestions(
        self, raw: str | list, simulation_id: str, max_suggestions: int
    ) -> list[SuggestionItem]:
        """Parse raw AI response into SuggestionItems.

        Args:
            raw: Raw AI response
            simulation_id: Simulation ID
            max_suggestions: Max suggestions

        Returns:
            List of SuggestionItem
        """
        suggestions = []

        if isinstance(raw, list):
            for i, item in enumerate(raw[:max_suggestions]):
                if isinstance(item, dict):
                    sugg_id = self._suggestion_store.create(
                        type=item.get("type", "event_creation"),
                        title=item.get("title", f"建议 {i+1}"),
                        description=item.get("description", ""),
                        confidence=item.get("confidence", 0.5),
                        related_entity_ids=item.get("related_entity_ids", []),
                        source_simulation_id=simulation_id,
                    )
                    sugg = self._suggestion_store.get(sugg_id)
                    if sugg:
                        suggestions.append(SuggestionItem(
                            id=sugg["id"],
                            type=SuggestionType(sugg["type"]),
                            title=sugg["title"],
                            description=sugg["description"],
                            confidence=sugg["confidence"],
                            related_entity_ids=sugg["related_entity_ids"],
                            potential_chain=sugg.get("potential_chain", []),
                            perspective=sugg.get("perspective"),
                            tone=sugg.get("tone"),
                        ))
        elif isinstance(raw, str):
            # Parse text response (simplified)
            for i, line in enumerate(raw.split("\n")[:max_suggestions]):
                line = line.strip()
                if line:
                    sugg_id = self._suggestion_store.create(
                        type="event_creation",
                        title=line,
                        description="",
                        confidence=0.5,
                        source_simulation_id=simulation_id,
                    )
                    sugg = self._suggestion_store.get(sugg_id)
                    if sugg:
                        suggestions.append(SuggestionItem(
                            id=sugg["id"],
                            type=SuggestionType(sugg["type"]),
                            title=sugg["title"],
                            description=sugg["description"],
                            confidence=sugg["confidence"],
                            related_entity_ids=sugg["related_entity_ids"],
                            potential_chain=sugg.get("potential_chain", []),
                        ))

        return suggestions

    @property
    def snapshot_resolver(self) -> bool:
        """Indicates this service uses snapshot resolver."""
        return True

    @property
    def _get_snapshot(self):
        """Get snapshot method."""
        return self._context_builder._get_snapshot

    @property
    def _get_simulation(self):
        """Get simulation method."""
        return self._get_simulation_result

    def _get_simulation_result(self, simulation_id: str) -> dict:
        """Get simulation result by ID."""
        return self._simulation_results.get(simulation_id, {})

# backend/app/world_model/m2_16/context_builder.py
"""M2.16 Narrative Context Builder.

Builds NarrativeContext from:
- WorldSnapshot (M2.14/M2.15)
- User settings
- Novel metadata

Does NOT directly access World DB.
Uses Snapshot Resolver to get read-only data.
"""
from app.world_model.m2_16.schemas import NarrativeContextDTO


class NarrativeContextBuilder:
    """Builds NarrativeContext for Narrative API.

    Responsibility:
    - Converts M2.15 output → NarrativeContext
    - Applies user overrides
    - Does NOT directly access World DB
    """

    def __init__(self) -> None:
        """Initialize ContextBuilder."""
        self._default_perspective = "third_person"
        self._default_pace = "normal"
        self._available_perspectives = [
            "first_person",
            "third_person",
            "omniscient",
        ]
        self._available_tones = [
            "neutral",
            "dramatic",
            "concise",
            "dark",
            "light",
            "epic",
            "realistic",
        ]

    def build_context(
        self,
        branch_id: str,
        world_snapshot: dict | None = None,
        focus_entity_ids: list[str] | None = None,
        user_overrides: dict | None = None,
        perspective: str | None = None,
    ) -> NarrativeContextDTO:
        """Build NarrativeContext.

        Args:
            branch_id: Branch ID
            world_snapshot: World snapshot data
            focus_entity_ids: Focus entity IDs
            user_overrides: User override settings
            perspective: Narrative perspective

        Returns:
            NarrativeContextDTO
        """
        # Start with defaults
        ctx = NarrativeContextDTO(
            branch_id=branch_id,
            perspective=perspective or self._default_perspective,
            pace=self._default_pace,
            focus_entity_ids=focus_entity_ids or [],
            available_perspectives=self._available_perspectives,
            available_tones=self._available_tones,
        )

        # Apply world snapshot data if available
        if world_snapshot:
            # Extract recent events from snapshot
            ctx.recent_event_ids = world_snapshot.get("recent_event_ids", [])
            # Extract style tags from snapshot metadata
            ctx.style_tags = world_snapshot.get("style_tags", [])

        # Apply user overrides
        if user_overrides:
            if "perspective" in user_overrides:
                ctx.perspective = user_overrides["perspective"]
            if "pace" in user_overrides:
                ctx.pace = user_overrides["pace"]
            if "style_tags" in user_overrides:
                ctx.style_tags = user_overrides["style_tags"]
            if "focus_entity_ids" in user_overrides:
                ctx.focus_entity_ids = user_overrides["focus_entity_ids"]
            # Store remaining overrides
            ctx.user_settings = {
                k: v
                for k, v in user_overrides.items()
                if k not in ("perspective", "pace", "style_tags", "focus_entity_ids")
            }

        return ctx

    def _get_snapshot(self, branch_id: str) -> dict:
        """Get world snapshot from resolver (internal).

        This method should use Snapshot Resolver,
        NOT direct database access.

        Args:
            branch_id: Branch ID

        Returns:
            World snapshot dict
        """
        # Placeholder - actual implementation uses Snapshot Resolver
        return {}

    @property
    def snapshot_resolver(self) -> bool:
        """Indicates this builder uses snapshot resolver."""
        return True

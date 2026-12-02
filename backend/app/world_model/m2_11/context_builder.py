# backend/app/world_model/m2_11/context_builder.py
"""M2.11 ContextBuilder — deterministic world-state projection."""
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.world_model.event_causality import CausalChainResult
    from app.world_model.m2_11.models import (
        NarrativeContext, EventContext, EntityState, TimelineContext,
    )


class ContextBuilder:
    """Deterministic context construction: CausalChainResult → NarrativeContext.

    Allowed:
    - event_path → EventContext conversion
    - entity_id collection
    - entity_versions query
    - timeline construction
    - branch state resolution
    - data pruning

    Forbidden:
    - inferring motivations
    - judging conflicts
    - supplementing hidden causes
    - creating new events
    - modifying entity_versions
    - modifying causal graph
    """

    def build(
        self,
        causal_result: "CausalChainResult",
        branch_id: str,
        focus_entity_ids: list[str] | None = None,
    ) -> "NarrativeContext":
        """Build narrative context from M2.10 CausalChainResult."""
        from app.world_model.m2_11.models import (
            NarrativeContext, EventContext, EntityState, TimelineContext,
        )

        # Build event chain
        event_chain = self._build_event_chain(causal_result.event_path)

        # Resolve entities from event chain
        entity_ids = self._resolve_entity_ids(causal_result.event_path)
        entities = [self._get_entity_state(eid, branch_id) for eid in entity_ids]
        entities = [e for e in entities if e is not None]

        # Build timeline
        timeline = self._build_timeline(event_chain)

        return NarrativeContext(
            event_chain=event_chain,
            entities=entities,
            timeline=timeline,
            branch_id=causal_result.branch_id or branch_id,
            root_event_id=causal_result.root_event_id or "",
        )

    def _build_event_chain(self, event_path: list[dict]) -> list["EventContext"]:
        """Convert raw event_path to EventContext list."""
        from app.world_model.m2_11.models import EventContext

        event_chain = []
        # Track depth by event_id
        depth_map = {}
        for evt in event_path:
            eid = evt["id"]
            parent_id = evt.get("parent_event_id")
            if parent_id is None or parent_id not in depth_map:
                depth_map[eid] = 0
            else:
                depth_map[eid] = depth_map.get(parent_id, 0) + 1

        for evt in event_path:
            event_chain.append(EventContext(
                event_id=evt["id"],
                event_type=evt.get("event_type", ""),
                description=evt.get("description", ""),
                story_position=evt.get("story_position", 0),
                entity_ids=evt.get("entity_ids", []),
                depth=depth_map.get(evt["id"], 0),
            ))
        return event_chain

    def _resolve_entity_ids(self, event_path: list[dict]) -> list[str]:
        """Extract unique entity IDs from entity_versions via trigger_event_id."""
        import sqlite3
        from app.world_model.event_causality import _current_db_path

        event_ids = [evt["id"] for evt in event_path]
        if not event_ids:
            return []

        # Query entity_versions for entities triggered by these events
        conn = sqlite3.connect(_current_db_path())
        conn.row_factory = sqlite3.Row
        placeholders = ",".join("?" * len(event_ids))
        rows = conn.execute(
            f"""SELECT DISTINCT entity_id FROM entity_versions
                WHERE trigger_event_id IN ({placeholders})""",
            event_ids,
        ).fetchall()
        conn.close()

        return [row["entity_id"] for row in rows]

    def _get_entity_state(self, entity_id: str, branch_id: str) -> "EntityState | None":
        """Fetch entity state snapshot from M2.10 entity_versions."""
        import sqlite3
        from app.world_model.m2_11.models import EntityState

        conn = sqlite3.connect(_current_db_path())
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """SELECT ei.id, ei.entity_type, ei.name, ev.version, ev.snapshot
               FROM entities_index ei
               JOIN entity_versions ev ON ev.entity_id = ei.id
               WHERE ei.id = ? AND ev.branch_id = ?
               ORDER BY ev.version DESC LIMIT 1""",
            (entity_id, branch_id),
        ).fetchone()
        conn.close()

        if not row:
            return None
        import json
        snapshot = json.loads(row["snapshot"]) if isinstance(row["snapshot"], str) else row["snapshot"]
        return EntityState(
            entity_id=row["id"],
            entity_type=row["entity_type"],
            name=row["name"],
            version=row["version"],
            state_snapshot=snapshot if isinstance(snapshot, dict) else {},
        )

    def _build_timeline(self, event_chain: list["EventContext"]) -> "TimelineContext":
        """Build timeline context from event chain."""
        from app.world_model.m2_11.models import TimelineContext

        # Sort by story_position, using event_id as fallback for stable ordering
        sorted_events = sorted(event_chain, key=lambda e: (e.story_position if e.story_position is not None else 0, e.event_id))
        return TimelineContext(
            current_chapter=0,
            event_sequence=[e.event_id for e in sorted_events],
        )

"""M2.13 WorldService — World Model public API layer.

Provides stable World Write Boundary for Obsidian Importer.
Wraps Entity / Relationship creation with upsert semantics.

Note: Entity model maps to entities_index table (no properties JSON column).
Custom frontmatter attributes (age, faction, etc.) are deferred until
a properties JSON column is added via migration.
"""
import sqlite3
import logging
import json
from typing import Any

from app.world_model.models import Entity, Relationship
from app.world_model.indexer import _upsert_entity

logger = logging.getLogger(__name__)


def _generate_id(name: str, entity_type: str = "character") -> str:
    """Generate entity_id from name with proper prefix.

    Prefix rules (from Entity.id pattern):
        character → char_
        location → loc_
        event → evt_
        faction → faction_
        item → item_

    For Chinese names, use a short hash to ensure uniqueness.
    """
    import hashlib

    prefix_map = {
        "character": "char",
        "location": "loc",
        "event": "evt",
        "faction": "faction",
        "item": "item",
    }
    prefix = prefix_map.get(entity_type, "char")

    # Generate ASCII-safe ID from name
    ascii_part = "".join(c for c in name if c.isascii() and (c.isalnum() or c == "_"))
    if ascii_part:
        return f"{prefix}_{ascii_part.lower()}"

    # For non-ASCII names (Chinese, etc.), use hash
    name_hash = hashlib.md5(name.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{name_hash}"


class WorldService:
    """World Model public API for M2.13 Obsidian Integration.

    Responsibilities:
    - Entity creation / upsert / lookup
    - Relationship creation / dedup
    - Identity resolution (name + entity_type as identity key)
    - Transaction boundary managed by caller (ImportSession)
    """

    def __init__(self, novel_id: str, db_path: str, branch_id: str = "main"):
        self.novel_id = novel_id
        self.db_path = db_path
        self.branch_id = branch_id

    def create_entity(
        self,
        name: str,
        entity_type: str,
        attributes: dict[str, Any] | None = None,
        entity_id: str | None = None,
    ) -> Entity:
        """Create a new Entity.

        Args:
            name: Entity name (e.g. "张三")
            entity_type: Entity type (e.g. "character")
            attributes: Optional attributes dict (stored in aliases for MVP)
            entity_id: Optional explicit ID (e.g. "char_001")

        Returns:
            Created Entity
        """
        # Generate ID if not provided
        if not entity_id:
            entity_id = _generate_id(name, entity_type)

        # Build aliases from custom attributes (MVP workaround)
        aliases = []
        if attributes:
            aliases = [f"{k}:{v}" for k, v in attributes.items()]

        entity = Entity(
            id=entity_id,
            entity_type=entity_type,
            name=name,
            aliases=aliases,
            branch_id=self.branch_id,
        )

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            _upsert_entity(conn, entity)

        return entity

    def upsert_entity(
        self,
        name: str,
        entity_type: str,
        attributes: dict[str, Any] | None = None,
    ) -> Entity:
        """Create or update Entity (identity key = name + type).

        If Entity with same name + type exists, update it.
        Otherwise create new Entity.

        Args:
            name: Entity name
            entity_type: Entity type
            attributes: Optional attributes dict

        Returns:
            Created or updated Entity
        """
        existing = self.find_entity(name=name, entity_type=entity_type)
        if existing is not None:
            # Merge attributes (stored in aliases for MVP)
            merged_aliases = list(existing.aliases) if existing.aliases else []
            if attributes:
                for k, v in attributes.items():
                    merged_aliases.append(f"{k}:{v}")

            entity = Entity(
                id=existing.id,
                name=name,
                entity_type=entity_type,
                aliases=merged_aliases,
                branch_id=self.branch_id,
            )

            with sqlite3.connect(self.db_path) as conn:
                conn.execute("PRAGMA foreign_keys = ON")
                _upsert_entity(conn, entity)

            return entity
        else:
            return self.create_entity(
                name=name,
                entity_type=entity_type,
                attributes=attributes,
            )

    def find_entity(
        self,
        name: str,
        entity_type: str | None = None,
    ) -> Entity | None:
        """Find Entity by name (and optionally type).

        Args:
            name: Entity name
            entity_type: Optional type filter

        Returns:
            First matching Entity, or None
        """
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            if entity_type:
                row = conn.execute(
                    "SELECT id, entity_type, name, aliases FROM entities_index "
                    "WHERE name = ? AND entity_type = ?",
                    (name, entity_type),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, entity_type, name, aliases FROM entities_index "
                    "WHERE name = ?",
                    (name,),
                ).fetchone()

        if row is None:
            return None

        return Entity(
            id=row["id"],
            name=row["name"],
            entity_type=row["entity_type"],
            aliases=self._parse_aliases(row["aliases"]),
        )

    def create_relationship(
        self,
        source_id: str,
        target_id: str,
        relation_type: str = "unknown",
        attributes: dict[str, Any] | None = None,
    ) -> Relationship:
        """Create a Relationship.

        Note: Deduplication (same source + target + type) should be handled
        by caller via find_relationship() before calling this method.

        Args:
            source_id: Source entity ID
            target_id: Target entity ID
            relation_type: Relationship type
            attributes: Optional attributes

        Returns:
            Created Relationship
        """
        # Generate deterministic ID for dedup
        rel_id = f"rel_{source_id}_{target_id}_{relation_type}"

        rel = Relationship(
            id=rel_id,
            source_id=source_id,
            target_id=target_id,
            relation_type=relation_type,
            branch_id=self.branch_id,
        )

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            # Use INSERT OR REPLACE for idempotency
            conn.execute(
                """INSERT OR REPLACE INTO relationships
                   (id, source_id, target_id, relation_type, branch_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (rel.id, rel.source_id, rel.target_id, rel.relation_type, rel.branch_id),
            )

        return rel

    def find_relationship(
        self,
        source_id: str,
        target_id: str,
        relation_type: str = "unknown",
    ) -> Relationship | None:
        """Find Relationship by source + target + type.

        Returns:
            First matching Relationship, or None
        """
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, source_id, target_id, relation_type FROM relationships "
                "WHERE source_id = ? AND target_id = ? AND relation_type = ?",
                (source_id, target_id, relation_type),
            ).fetchone()

        if row is None:
            return None

        return Relationship(
            id=row["id"],
            source_id=row["source_id"],
            target_id=row["target_id"],
            relation_type=row["relation_type"],
        )

    @staticmethod
    def _parse_aliases(raw: str | None) -> list[str]:
        """Parse aliases JSON string to list."""
        if not raw:
            return []
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return []

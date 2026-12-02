"""M2.13 Entity Mapper — map VaultDocument to EntityCreateRequest.

Responsibilities:
- Infer entity_type (frontmatter.type > folder mapping > unknown)
- Resolve name (frontmatter.name > filename stem)
- Preserve frontmatter attributes (excluding type/name/id)
- Extract wikilinks (mechanical, not semantic)

NOT responsibilities:
- Entity creation (WorldService)
- Relationship creation (RelationshipMapper)
- AI attribute extraction (M2.16)
"""
from dataclasses import dataclass, field
from pathlib import Path
import re

from app.world_model.m2_13.vault_scanner import VaultDocument

# Directory name → entity_type mapping (configurable)
DIRECTORY_TYPE_MAP: dict[str, str] = {
    "Characters": "character",
    "Character": "character",
    "Locations": "location",
    "Location": "location",
    "Events": "event",
    "Event": "event",
    "Factions": "faction",
    "Faction": "faction",
    "Items": "item",
    "Item": "item",
    "Organizations": "organization",
    "Organization": "organization",
}

# Wikilink regex: [[target]]
WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


@dataclass
class EntityCreateRequest:
    """DTO for creating Entity via WorldService."""
    entity_id: str | None
    entity_type: str
    name: str
    attributes: dict = field(default_factory=dict)
    source_file: str = ""
    wikilinks: list[str] = field(default_factory=list)


class EntityMapper:
    """Maps VaultDocument to EntityCreateRequest."""

    def map_to_entity_create_request(self, doc: VaultDocument) -> EntityCreateRequest:
        """Convert VaultDocument to EntityCreateRequest.

        Follows frozen contract:
        - type: frontmatter > folder > unknown
        - name: frontmatter.name > filename stem
        - id: frontmatter.id passed through (None if absent)
        - attributes: frontmatter minus type/name/id
        - wikilinks: extracted from content
        """
        entity_type = self._infer_entity_type(doc)
        name = self._resolve_name(doc)
        entity_id = doc.frontmatter.get("id")
        attributes = self._extract_attributes(doc)
        wikilinks = self._extract_wikilinks(doc)

        return EntityCreateRequest(
            entity_id=entity_id if entity_id else None,
            entity_type=entity_type,
            name=name,
            attributes=attributes,
            source_file=doc.relative_path,
            wikilinks=wikilinks,
        )

    def _infer_entity_type(self, doc: VaultDocument) -> str:
        """Infer entity_type with frozen priority."""
        # 1. frontmatter.type (explicit)
        explicit_type = doc.frontmatter.get("type")
        if explicit_type:
            return str(explicit_type)

        # 2. folder mapping
        parts = doc.relative_path.split("/")
        if parts:
            dir_name = parts[0]
            mapped = DIRECTORY_TYPE_MAP.get(dir_name)
            if mapped:
                return mapped

        # 3. default fallback
        return "unknown"

    def _resolve_name(self, doc: VaultDocument) -> str:
        """Resolve name with frozen priority."""
        # 1. frontmatter.name
        fm_name = doc.frontmatter.get("name")
        if fm_name:
            return str(fm_name)

        # 2. filename stem (strip .md extension)
        stem = Path(doc.filename).stem
        return stem

    def _extract_attributes(self, doc: VaultDocument) -> dict:
        """Extract attributes from frontmatter, excluding type/name/id."""
        excluded_keys = {"type", "name", "id"}
        return {
            k: v for k, v in doc.frontmatter.items()
            if k not in excluded_keys
        }

    def _extract_wikilinks(self, doc: VaultDocument) -> list[str]:
        """Extract wikilinks from content (mechanical only)."""
        if not doc.content:
            return []
        return WIKILINK_RE.findall(doc.content)

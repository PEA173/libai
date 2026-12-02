"""M2.13 Validation Layer - data safety check before WorldService.

Responsibilities:
- Validate EntityCreateRequest (name, type, id pattern)
- Validate RelationshipCandidate (no self-link, no empty target)
- Collect errors/warnings without raising exceptions

NOT responsibilities:
- Entity creation (WorldService)
- Relationship creation (RelationshipMapper)
- Type inference (EntityMapper)
"""
from dataclasses import dataclass, field
import re

from app.world_model.m2_13.entity_mapper import EntityCreateRequest

# Valid entity types (must match Entity model Literal)
VALID_ENTITY_TYPES = frozenset([
    "character", "location", "event", "faction", "item",
    "organization",
])

# Entity ID pattern (same as models.py)
_ENTITY_ID_PATTERN = re.compile(
    r"^(char|loc|evt|faction|item|rel|prop|mr|ver|ebr|eim|wsn|rv)_[A-Za-z0-9_]+$"
)


@dataclass
class ValidationResult:
    """Result of validation — collects errors and warnings."""
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ImportValidator:
    """Validates import requests before passing to WorldService.

    Accumulates all errors/warnings rather than raising immediately,
    so that batch import can report all problematic files.
    """

    def validate_entity(self, req: EntityCreateRequest) -> ValidationResult:
        """Validate EntityCreateRequest.

        Checks:
        - name: must be non-empty
        - entity_type: unknown is valid; other invalid types → warning
        - entity_id: if present, must match ID pattern
        """
        errors: list[str] = []
        warnings: list[str] = []

        # 1. Name validation
        if not req.name or not req.name.strip():
            errors.append("name is required and cannot be empty")

        # 2. Entity type validation
        if req.entity_type not in VALID_ENTITY_TYPES:
            warnings.append(
                f"entity_type '{req.entity_type}' is not a standard type; "
                f"expected one of: {', '.join(sorted(VALID_ENTITY_TYPES))}"
            )

        # 3. Entity ID pattern validation
        if req.entity_id is not None:
            if not _ENTITY_ID_PATTERN.match(req.entity_id):
                errors.append(
                    f"entity_id '{req.entity_id}' does not match required pattern "
                    f"(e.g., char_001, loc_001, evt_001)"
                )

        return ValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
        )

    def validate_relationship_candidate(
        self,
        source_id: str,
        target_id: str,
        relation_type: str = "unknown",
    ) -> ValidationResult:
        """Validate relationship candidate.

        Checks:
        - target_id: must be non-empty
        - no self-links: source_id != target_id
        """
        errors: list[str] = []

        # 1. Target must not be empty
        if not target_id or not target_id.strip():
            errors.append("relationship target cannot be empty")

        # 2. No self-links
        if source_id and target_id and source_id == target_id:
            errors.append("self-link detected: source_id equals target_id")

        return ValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=[],
        )

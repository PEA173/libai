# backend/app/world_model/m2_16/intervention/models.py
"""M2.16 Intervention Models.

Mutable entity + status enum. Uses integration layer contracts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from app.world_model.m2_16.integration.contracts import (
    SuggestionContract,
    InterventionContract,
    PreviewResult,
    CommitReceipt,
)


class InterventionStatus(Enum):
    """Intervention lifecycle status (FP7 + Amendment A1).

    Symmetric design:
        ACCEPTED → PREVIEWING → PREVIEWED → COMMITTING → COMMITTED
                        │                          │
                        ▼                          ▼
                  PREVIEW_FAILED             COMMIT_FAILED
    """
    PENDING = "pending"
    ACCEPTED = "accepted"
    PREVIEWING = "previewing"
    PREVIEWED = "previewed"
    PREVIEW_FAILED = "preview_failed"
    COMMITTING = "committing"
    COMMITTED = "committed"
    COMMIT_FAILED = "commit_failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


@dataclass
class Intervention:
    """Mutable intervention entity — tracks lifecycle state."""
    id: str
    suggestion_id: str
    target_branch_id: str
    status: InterventionStatus
    suggestion: SuggestionContract
    preview: PreviewResult | None = None
    commit_receipt: CommitReceipt | None = None
    error: str | None = None
    retry_count: int = 0

    @property
    def commit_event_id(self) -> str | None:
        """Access commit receipt event ID directly."""
        return self.commit_receipt.commit_event_id if self.commit_receipt else None

    def to_contract(self) -> InterventionContract:
        """Convert to public contract."""
        return InterventionContract(
            intervention_id=self.id,
            suggestion_id=self.suggestion_id,
            target_branch_id=self.target_branch_id,
        )
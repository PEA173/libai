"""Intervention layer errors (creation, lifecycle)."""
from dataclasses import dataclass


class InterventionError(Exception):
    """Intervention stage error."""
    pass


@dataclass
class InterventionCreationError(InterventionError):
    """Intervention creation failed."""
    suggestion_id: str
    reason: str